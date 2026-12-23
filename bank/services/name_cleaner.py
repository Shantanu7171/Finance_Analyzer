import re

_ACRONYMS = frozenset({'ATM', 'UPI', 'SBI', 'HDFC', 'ICICI', 'YESB', 'MSEB', 'MSEDCL', 'IRCTC', 'NEFT', 'IMPS', 'RTGS', 'EMI'})

_ELECTRICITY_BILL_PATTERN = re.compile(
    r'(?<!\w)(?:electricity|electric\s+bill|elec\s+bill|power\s+bill|mseb|msedcl|bescom|tneb|uppcl|cesc)(?!\w)',
    re.IGNORECASE,
)

_CREDIT_INTEREST_PATTERN = re.compile(
    r'(?<!\w)(?:sbint|int\.?\s*pd|interest\s+credit(?:ed)?|credit\s+interest|interest\s+paid|savings\s+interest|interest)(?!\w)',
    re.IGNORECASE,
)

_LOAN_DEBIT_INTEREST_PATTERN = re.compile(
    r'(?<!\w)(?:loan|emi|overdraft|od|penalty|penal|late|card|mortgage|finance\s+charge)(?!\w)',
    re.IGNORECASE,
)

_GENUINE_TXN_MARKERS = ('UPI/CR/', 'UPI/DR/', 'IMPS/', 'NEFT-', 'NEFT*', 'RTGS-', 'RTGS*', 'POS ')

_SUMMARY_ROW_PATTERNS = (
    re.compile(
        r'^(?:opening|openning|oupllening|opng|closing|closng|clsg|available|clear|book|running)\s+(?:balance|bal)\b',
        re.IGNORECASE,
    ),
    re.compile(r'^(?:balance|bal)(?:\s+(?:b/f|c/f|b/d|c/d|brought\s+forward|carried\s+forward))?(?:\s*[:=-]|\s*[\d,.\s]*$)', re.IGNORECASE),
    re.compile(r'^(?:grand\s+|sub\s+)?totals?(?:\s*[:=-]|\s*[\d,.\s]*$)', re.IGNORECASE),
    re.compile(r'^(?:statement|account)\s+summary\b', re.IGNORECASE),
    re.compile(r'^(?:brought|carried)\s+forward\b', re.IGNORECASE),
    re.compile(r'^(?:b/f|c/f|b/d|c/d)$', re.IGNORECASE),
    re.compile(r'^(?:opening|closing)\s*$', re.IGNORECASE),
)

_NULL_DESCRIPTIONS = frozenset({'null', 'undefined', 'nil', 'none', 'nan', '-', '--'})


def clean_authentic_name(name_candidate, full_desc="", txn_type=None):
    """
    Clean and format the authentic original party/merchant name from the bank statement.
    Never fabricates surnames or converts unrelated merchants (like "Rahul Electronics"
    or "Interest on loan EMI") into generic utility/interest labels.
    """
    if not name_candidate:
        return 'Bank Transaction'

    cand = str(name_candidate).strip()
    cand = re.sub(r'[\s\\r\\n]+->\s*NAME.*$', '', cand, flags=re.IGNORECASE).strip()
    cand = re.sub(r'[\s\\r\\n]+CLEAN\s*NAME.*$', '', cand, flags=re.IGNORECASE).strip()
    cand = re.sub(r'[\s\-/]+(null|undefined|nil)?$', '', cand, flags=re.IGNORECASE).strip()
    cand = re.sub(r'[\s\-/]+\d+(?:\.\d{2})?$', '', cand).strip()

    cand_upper = cand.upper()
    if 'ATM CASH' in cand_upper:
        m = re.search(r'ATM\s+CASH\s+(?:\d+\s+)?(.*)', cand, re.IGNORECASE)
        loc = m.group(1).strip() if m else ''
        return f'ATM Cash ({loc.title()})' if loc else 'ATM Cash'

    context_text = f"{cand} {full_desc or ''}"
    if _ELECTRICITY_BILL_PATTERN.search(cand) or (
        'BILLDESK' in cand_upper and _ELECTRICITY_BILL_PATTERN.search(context_text)
    ):
        return 'Electricity Bill'

    if (
        _CREDIT_INTEREST_PATTERN.search(cand)
        and not _LOAN_DEBIT_INTEREST_PATTERN.search(context_text)
        and txn_type != 'expense'
    ):
        return 'Interest Credit'

    words = cand.split()
    res = []
    for word in words:
        if word.upper() in _ACRONYMS:
            res.append(word.upper())
        else:
            res.append(word.capitalize())
    return ' '.join(res) if res else cand.title()


def extract_clean_name(description, txn_type=None):
    """
    Extract the authentic person, sender, or merchant name from a bank narration.
    Removes reference numbers, bank codes, and technical UPI handles.
    """
    if not description:
        return 'Bank Transaction'

    desc = str(description).strip()
    desc = re.sub(r'[\s\\r\\n]+->\s*NAME.*$', '', desc, flags=re.IGNORECASE).strip()
    desc = re.sub(r'[\s\\r\\n]+CLEAN\s*NAME.*$', '', desc, flags=re.IGNORECASE).strip()
    desc = re.sub(r'[\s\-/]+(null|undefined|nil)?$', '', desc, flags=re.IGNORECASE).strip()

    desc = re.sub(
        r'(?:Visit\s*https?://|Customer\s*Care|Email:|customercare@|\d+\s+of\s+\d+|Date\s+Transaction\s+Reference|Ref\.No\./Chq\.No\.|Welcome\s+Mr\.).*$',
        '',
        desc,
        flags=re.IGNORECASE,
    ).strip()
    desc = re.sub(r'[\s\-/]+$', '', desc).strip()

    # 1. UPI formats
    if 'UPI/' in desc.upper():
        parts = [p.strip() for p in desc.split('/') if p.strip()]
        if len(parts) >= 4 and parts[1].upper() in ('CR', 'DR') and parts[2].isdigit():
            return clean_authentic_name(parts[3], desc, txn_type=txn_type)
        if len(parts) >= 3 and parts[1].upper() in ('CR', 'DR') and not parts[2].isdigit():
            return clean_authentic_name(parts[2], desc, txn_type=txn_type)
        if len(parts) >= 3 and parts[0].upper() == 'UPI' and parts[1].isdigit():
            return clean_authentic_name(parts[2], desc, txn_type=txn_type)
        for p in parts[1:]:
            if (
                p.upper() not in ('CR', 'DR', 'PAYMENT', 'UPI', 'PAYME')
                and not p.isdigit()
                and '@' not in p
                and len(p) > 2
            ):
                return clean_authentic_name(p, desc, txn_type=txn_type)

    # 2. IMPS
    imps_match = re.search(r'IMPS/(?:[A-Z0-9]+/)?\d+/([^/]+)', desc, re.IGNORECASE)
    if imps_match:
        name = imps_match.group(1).strip()
        if len(name) > 1 and not name.isdigit():
            return clean_authentic_name(name, desc, txn_type=txn_type)

    # 3. NEFT / RTGS
    neft_match = re.search(r'(?:NEFT|RTGS)[*-][A-Z0-9]+[*-]([A-Za-z\s.&]+?)(?:[*-]|$)', desc, re.IGNORECASE)
    if neft_match:
        name = neft_match.group(1).strip()
        if len(name) > 1:
            return clean_authentic_name(name, desc, txn_type=txn_type)

    # 4. TRANSFER TO / FROM
    transfer_match = re.search(r'TRANSFER\s+(?:TO|FROM)\s+(?:\d+\s+)?([A-Za-z\s.&]+)', desc, re.IGNORECASE)
    if transfer_match:
        name = transfer_match.group(1).strip()
        if len(name) > 1:
            return clean_authentic_name(name, desc, txn_type=txn_type)

    # 5. POS
    pos_match = re.search(r'POS\s+(?:[0-9X]+\s+)?([A-Za-z\s.&]+)', desc, re.IGNORECASE)
    if pos_match:
        name = pos_match.group(1).strip()
        if len(name) > 1:
            return clean_authentic_name(name, desc, txn_type=txn_type)

    # 6. ACH / NACH
    ach_match = re.search(r'ACH\s+[CD][-\s]+([A-Za-z\s.&]+)', desc, re.IGNORECASE)
    if ach_match:
        name = ach_match.group(1).strip()
        if len(name) > 1:
            return clean_authentic_name(name, desc, txn_type=txn_type)

    # 7. BY CLG / TO CLG
    clg_match = re.search(r'(?:BY|TO)\s+CLG/(?:[A-Z0-9_-]+/)?([A-Za-z\s.&]+)', desc, re.IGNORECASE)
    if clg_match:
        name = clg_match.group(1).strip()
        if len(name) > 1:
            return clean_authentic_name(name, desc, txn_type=txn_type)

    # 8. INF*INFT
    inf_match = re.search(r'INF\*(?:INFT\*)?(?:\d+\*)?([A-Za-z\s.&]+?)(?:\*|$)', desc, re.IGNORECASE)
    if inf_match:
        name = inf_match.group(1).strip()
        if len(name) > 1:
            return clean_authentic_name(name, desc, txn_type=txn_type)

    # Fallback: strip technical transaction prefixes only
    cleaned = re.sub(r'^(?:UPI[\s/-]|BY[\s/-]|TO[\s/-]|TXN[\s/-]|TRANSFER[\s/-])+', '', desc, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r'[\s\-/]+\d+(?:\.\d{2})?$', '', cleaned).strip()
    return clean_authentic_name(cleaned or desc, desc, txn_type=txn_type)


def is_ignored_row(desc_str, row_str=""):
    """
    Return True only for actual balance/summary/footer rows.
    Genuine merchant names such as "Total Mobile Store" or "New Balance Store" are kept.
    """
    desc = str(desc_str or '').strip()
    desc_upper = desc.upper()

    if any(marker in desc_upper for marker in _GENUINE_TXN_MARKERS):
        return False

    if not desc or desc.lower() in _NULL_DESCRIPTIONS:
        return True

    if len(re.findall(r'[a-zA-Z]', desc)) < 2:
        return True

    # Anchor summary checks on the description itself so narration keywords never hide merchants.
    normalized_desc = ' '.join(desc.split())
    if any(pattern.search(normalized_desc) for pattern in _SUMMARY_ROW_PATTERNS):
        return True

    return False
