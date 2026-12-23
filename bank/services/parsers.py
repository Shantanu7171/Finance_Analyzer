import csv
from datetime import date
from decimal import Decimal
import io
import logging
import re

from dateutil import parser as date_parser
import pandas as pd
import pdfplumber
import pypdf

from .name_cleaner import is_ignored_row

logger = logging.getLogger(__name__)

_HEADER_KEYWORDS = (
    'txn date', 'transaction date', 'value date', 'particulars', 'narration',
    'ref.no./chq.no.', 'withdrawal', 'deposit', 'debit', 'credit', 'closing balance',
)

_DATE_PATTERNS = (
    r'\bdate\b', r'\btxn\s*date\b', r'\btrans(action)?\s*date\b',
    r'\bvalue\s*date\b', r'\bposting\s*date\b', r'\bval\s*date\b',
    r'\btran\s*date\b', r'\bpost\s*date\b', r'\bdt\b',
)
_DESC_PATTERNS = (
    r'\bnarration\b', r'\bdescription\b', r'\bparticulars\b',
    r'\bremarks\b', r'\bdetails\b', r'\bdesc\b', r'\btransaction\s*details\b',
    r'\btransaction\s*particulars\b', r'\btransaction\s*reference\b',
)
_DEBIT_PATTERNS = (
    r'\bdebits?\b', r'\bwithdrawals?\b', r'\bpaid\s*out\b', r'\bdr\b',
    r'\bdr\s*amount\b', r'\bdebit\s*amount\b', r'\bwithdrawal\s*amt\b', r'\bdr\.?\b',
)
_CREDIT_PATTERNS = (
    r'\bcredits?\b', r'\bdeposits?\b', r'\bpaid\s*in\b', r'\bcr\b',
    r'\bcr\s*amount\b', r'\bcredit\s*amount\b', r'\bdeposit\s*amt\b', r'\bcr\.?\b',
)
_AMOUNT_PATTERNS = (
    r'\bamounts?\b', r'\btxn\s*amount\b', r'\btransaction\s*amount\b',
    r'\btotal\b', r'\bamt\b',
)
_TYPE_PATTERNS = (
    r'\btype\b', r'\bdr/cr\b', r'\bcr/dr\b', r'\bd/c\b',
    r'\bdr_cr\b', r'\bcr_dr\b',
)
_BALANCE_PATTERNS = (
    r'\bbalance\b', r'\bclosing\s*balance\b', r'\brunning\s*balance\b',
    r'\bopening\s*balance\b', r'\bbal\b', r'\bavail(able)?\s*balance\b', r'\bnet\s*balance\b',
)


def infer_type_from_narration(description):
    """
    Best-effort credit/debit inference used ONLY when the statement has no authoritative
    column value (debit/credit/type/amount-sign). Never flips on honorifics like "DR SHARMA"
    or expenses like "CREDIT CARD".
    """
    upper = (description or '').upper()
    if 'UPI/CR/' in upper or 'NEFT/CR/' in upper or 'IMPS/CR/' in upper or 'RTGS/CR/' in upper:
        return 'income'
    if 'UPI/DR/' in upper or 'NEFT/DR/' in upper or 'IMPS/DR/' in upper or 'RTGS/DR/' in upper:
        return 'expense'
    if re.search(r'(?:^|\s|/)CREDIT\s+INTEREST\b|\bSALARY\b|\bDIVIDEND\b|\bREFUND\b|\bCASHBACK\b|\bSBINT\b', upper):
        return 'income'
    if re.search(r'\bCREDIT\s+CARD\b|\bDEBIT\b|\bWDL\b|\bATM\s+CASH\b|\bPOS\s+|\bEMI\b', upper):
        return 'expense'
    return None


def _is_repeated_header_row(row):
    """Detect repeated table headers without accidentally dropping real transactions."""
    hits = 0
    for cell in row:
        text = str(cell or '').strip().lower()
        if any(kw == text or text.startswith(kw) for kw in _HEADER_KEYWORDS):
            hits += 1
    return hits >= 2


def _strip_serial_prefix(desc):
    """
    Remove a leading row serial number only when formatted like '1.' / '12)' / '001 -'.
    Preserves merchant names starting with numbers such as '7 Eleven Mart' or '24 Seven'.
    """
    return re.sub(r'^\d+[\.\)]\s+|\b^\d{1,3}\s*[-:]\s+', '', desc).strip()


def check_pdf_encryption(file_bytes, password=None):
    try:
        reader = pypdf.PdfReader(io.BytesIO(file_bytes))
        if reader.is_encrypted:
            if not password:
                return {
                    "needs_password": True,
                    "error": "This PDF bank statement is password-protected. Please enter the password to unlock it.",
                }
            res = reader.decrypt(password)
            if res == 0:
                return {
                    "needs_password": True,
                    "error": "Incorrect password for this protected PDF. Please verify and try again.",
                }
    except Exception as exc:
        err_str = str(exc).lower()
        if "encrypted" in err_str or "password" in err_str:
            return {
                "needs_password": True,
                "error": "This PDF bank statement is password-protected. Please enter the password to unlock it.",
            }
        logger.warning("Unexpected error while checking PDF encryption: %s", type(exc).__name__)
    return {"needs_password": False}


def parse_pdf(file_bytes, password=None):
    all_table_rows = []
    full_text_lines = []
    total_text_length = 0

    try:
        with pdfplumber.open(io.BytesIO(file_bytes), password=password) as pdf:
            for page in pdf.pages:
                tables = page.extract_tables()
                if not tables:
                    tables = page.extract_tables(
                        table_settings={"vertical_strategy": "text", "horizontal_strategy": "text"}
                    )
                if tables:
                    for tbl in tables:
                        for row in tbl:
                            if row:
                                cleaned = [str(cell).strip() if cell is not None else '' for cell in row]
                                if any(cleaned):
                                    all_table_rows.append(cleaned)

                page_text = page.extract_text()
                if page_text:
                    total_text_length += len(page_text.strip())
                    full_text_lines.extend(page_text.splitlines())
    except Exception:
        logger.exception("Unable to read PDF content")
        return {"error": "Unable to read PDF content. The file may be corrupted or unsupported."}

    if total_text_length == 0 and not all_table_rows:
        return {
            "error": (
                "This PDF appears to be a scanned image or photo without selectable text. "
                "Please upload an original e-statement PDF downloaded directly from your bank's netbanking or mobile app."
            )
        }

    if all_table_rows:
        txns = parse_table_rows(all_table_rows)
        if txns:
            return txns

    if full_text_lines:
        txns = parse_text_lines(full_text_lines)
        if txns:
            return txns

    return []


def parse_excel(file_bytes):
    try:
        df = pd.read_excel(io.BytesIO(file_bytes), header=None)
    except Exception:
        logger.exception("Failed to read Excel file")
        return {"error": "Failed to read Excel file. Please upload a valid .xlsx or .xls statement."}

    rows = []
    for _, row in df.iterrows():
        cleaned = [str(cell).strip() if pd.notna(cell) else '' for cell in row]
        if any(cleaned):
            rows.append(cleaned)

    return parse_table_rows(rows)


def _detect_csv_delimiter(text):
    """Detect CSV delimiter robustly without being fooled by a single comma in a header preamble."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    sample_lines = lines[:25]
    # Prefer the body lines where tabular consistency is strongest
    if len(sample_lines) > 1:
        body_sample = '\n'.join(sample_lines[-min(15, len(sample_lines)):])
    else:
        body_sample = text[:2000]

    candidates = [',', ';', '\t', '|']
    best_sep = ','
    best_score = -1

    for sep in candidates:
        counts = [ln.count(sep) for ln in sample_lines if ln.count(sep) > 0]
        if not counts:
            continue
        # Score rewards consistent column counts across multiple lines
        most_common = max(set(counts), key=counts.count)
        consistent_lines = counts.count(most_common)
        score = consistent_lines * (most_common + 1)
        if score > best_score:
            best_score = score
            best_sep = sep

    if best_score > 0:
        return best_sep

    try:
        return csv.Sniffer().sniff(body_sample, delimiters=''.join(candidates)).delimiter
    except csv.Error:
        return ','


def parse_csv(file_bytes):
    text = None
    for enc in ('utf-8-sig', 'utf-8', 'cp1252', 'latin1'):
        try:
            text = file_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue

    if text is None:
        text = file_bytes.decode('utf-8', errors='ignore')

    delimiter = _detect_csv_delimiter(text)
    rows = []
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    for row in reader:
        cleaned = [str(cell).strip() for cell in row]
        if any(cleaned):
            rows.append(cleaned)

    return parse_table_rows(rows)


def parse_table_rows(rows):
    if not rows:
        return []

    header_idx, col_map = detect_and_map_headers(rows)
    if not col_map or 'date_col' not in col_map:
        col_map = detect_columns_from_data(rows)
        header_idx = -1

    if not col_map or 'date_col' not in col_map:
        return []

    balance_cols = col_map.get('balance_cols', set())
    transactions = []

    for row in rows[header_idx + 1:]:
        if not any(row):
            continue

        if _is_repeated_header_row(row):
            continue

        date_col = col_map.get('date_col', 0)
        desc_col = col_map.get('desc_col')

        date_cell = row[date_col] if date_col < len(row) else ''
        dt = parse_date(date_cell)
        actual_date_col = date_col
        if not dt:
            for c_idx in range(min(4, len(row))):
                candidate_dt = parse_date(row[c_idx])
                if candidate_dt:
                    dt = candidate_dt
                    actual_date_col = c_idx
                    break

        if dt:
            if desc_col is not None and desc_col < len(row) and desc_col != actual_date_col:
                desc = str(row[desc_col]).strip()
            else:
                excluded = {
                    actual_date_col,
                    col_map.get('debit_col'),
                    col_map.get('credit_col'),
                    col_map.get('amount_col'),
                    col_map.get('type_col'),
                    *balance_cols,
                }
                desc = ' '.join(
                    str(row[i]).strip() for i in range(len(row))
                    if i not in excluded and row[i]
                )

            desc = _strip_serial_prefix(desc)

            if is_ignored_row(desc):
                continue

            debit_col = col_map.get('debit_col')
            credit_col = col_map.get('credit_col')
            amount_col = col_map.get('amount_col')
            type_col = col_map.get('type_col')

            txn_type = None
            type_source = None
            amount = None

            # 1. Dual debit / credit columns are authoritative
            if debit_col is not None and credit_col is not None:
                deb_val = row[debit_col] if debit_col < len(row) else None
                cred_val = row[credit_col] if credit_col < len(row) else None
                deb_amt, _ = clean_amount(deb_val)
                cred_amt, _ = clean_amount(cred_val)

                if cred_amt and cred_amt > 0:
                    txn_type = 'income'
                    type_source = 'column'
                    amount = cred_amt
                elif deb_amt and deb_amt > 0:
                    txn_type = 'expense'
                    type_source = 'column'
                    amount = deb_amt

            # 2. Single amount column + optional type column
            if amount is None and amount_col is not None and amount_col < len(row):
                amt_val, is_deb, has_explicit_marker = clean_amount_with_marker(row[amount_col])
                if amt_val and amt_val > 0:
                    amount = amt_val
                    if type_col is not None and type_col < len(row):
                        type_str = str(row[type_col]).strip().upper()
                        if re.search(r'^(?:DR|DEBIT|W|WITHDRAWAL)\b', type_str):
                            txn_type = 'expense'
                            type_source = 'column'
                        elif re.search(r'^(?:CR|CREDIT|D|DEPOSIT)\b', type_str):
                            txn_type = 'income'
                            type_source = 'column'
                    if txn_type is None and has_explicit_marker:
                        txn_type = 'expense' if is_deb else 'income'
                        type_source = 'column'
                    elif txn_type is None:
                        txn_type = 'expense' if is_deb else 'income'
                        type_source = 'inferred'

            transactions.append({
                'date': dt,
                'description': desc or 'Bank Transaction',
                'amount': amount,
                'type': txn_type,
                'type_source': type_source,
            })
        elif transactions:
            debit_col = col_map.get('debit_col')
            credit_col = col_map.get('credit_col')

            found_amt = False
            if transactions[-1]['amount'] is None:
                if credit_col is not None and credit_col < len(row):
                    cred_amt, _ = clean_amount(row[credit_col])
                    if cred_amt and cred_amt > 0:
                        transactions[-1]['amount'] = cred_amt
                        transactions[-1]['type'] = 'income'
                        transactions[-1]['type_source'] = 'column'
                        found_amt = True

                if not found_amt and debit_col is not None and debit_col < len(row):
                    deb_amt, _ = clean_amount(row[debit_col])
                    if deb_amt and deb_amt > 0:
                        transactions[-1]['amount'] = deb_amt
                        transactions[-1]['type'] = 'expense'
                        transactions[-1]['type_source'] = 'column'

            row_str = ' '.join(str(c).strip() for c in row if c is not None and str(c).strip())
            if row_str and not is_ignored_row(row_str):
                clean_row_str = re.sub(r'[\d,]+\.\d{2}', '', row_str).strip()
                if clean_row_str:
                    transactions[-1]['description'] += ' ' + clean_row_str

    valid_transactions = []
    for txn in transactions:
        if not txn['amount'] or txn['amount'] <= 0 or is_ignored_row(txn['description']):
            continue
        # Only fall back to narration heuristics if no authoritative column type was found
        if txn.get('type_source') != 'column':
            inferred = infer_type_from_narration(txn['description'])
            if inferred:
                txn['type'] = inferred
                txn['type_source'] = 'inferred'
        if txn['type'] is None:
            txn['type'] = 'expense'
        valid_transactions.append(txn)

    return valid_transactions


def parse_text_lines(lines):
    transactions = []
    date_pattern = re.compile(
        r'\b(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{1,2}[\s.-][A-Za-z]{3}[\s.-]\d{2,4}|\d{4}[/.-]\d{1,2}[/.-]\d{1,2})\b'
    )
    num_pattern = re.compile(r'[-+]?\s*[\d,]+\.\d{2}(?:\s*\(?(?:DR|CR|Dr|Cr)\)?)?')

    for line in lines:
        line_str = line.strip()
        if not line_str or is_ignored_row(line_str):
            continue

        dates = [m.group(0) for m in date_pattern.finditer(line_str)]
        if dates:
            dt = parse_date(dates[0])
            if not dt:
                continue

            rest = date_pattern.sub('', line_str, count=1).strip()
            nums = num_pattern.findall(rest)
            desc = num_pattern.sub('', rest).strip()
            desc = _strip_serial_prefix(desc)

            if not nums or is_ignored_row(desc):
                continue

            # Explicit DR/CR suffix on the transaction amount itself beats narration text
            amt_clean, forced_deb, has_explicit_marker = clean_amount_with_marker(nums[0])
            inferred_type = infer_type_from_narration(desc)

            amt_val = None
            txn_type = None
            type_source = None

            if len(nums) in (1, 2):
                if amt_clean:
                    amt_val = amt_clean
                    if has_explicit_marker:
                        txn_type = 'expense' if forced_deb else 'income'
                        type_source = 'column'
                    elif inferred_type:
                        txn_type = inferred_type
                        type_source = 'inferred'
                    else:
                        txn_type = 'expense'
                        type_source = 'inferred'
            elif len(nums) >= 3:
                amt1, deb1, marker1 = clean_amount_with_marker(nums[0])
                amt2, deb2, marker2 = clean_amount_with_marker(nums[1])
                if marker1:
                    amt_val, txn_type, type_source = amt1, ('expense' if deb1 else 'income'), 'column'
                elif marker2:
                    amt_val, txn_type, type_source = amt2, ('expense' if deb2 else 'income'), 'column'
                elif inferred_type == 'income':
                    amt_val = amt2 if (amt2 and amt2 > 0) else amt1
                    txn_type, type_source = 'income', 'inferred'
                else:
                    amt_val = amt1 if (amt1 and amt1 > 0) else amt2
                    txn_type, type_source = 'expense', 'inferred'

            if amt_val and txn_type:
                transactions.append({
                    'date': dt,
                    'description': desc or 'Bank Transaction',
                    'amount': amt_val,
                    'type': txn_type,
                    'type_source': type_source,
                })
        elif transactions and not is_ignored_row(line_str):
            clean_line = re.sub(r'[\d,]+\.\d{2}', '', line_str).strip()
            if clean_line:
                transactions[-1]['description'] += ' ' + clean_line

    return transactions


def detect_and_map_headers(rows):
    best_score = -1
    best_idx = 0
    best_mapping = {}

    for idx in range(min(100, len(rows))):
        row = rows[idx]
        next_row = rows[idx + 1] if idx + 1 < len(rows) else []
        combined_row = []
        for c_i in range(max(len(row), len(next_row))):
            c1 = str(row[c_i]).strip() if c_i < len(row) and row[c_i] is not None else ''
            c2 = str(next_row[c_i]).strip() if c_i < len(next_row) and next_row[c_i] is not None else ''
            combined_row.append((c1 + ' ' + c2).lower().strip())

        row_str = [str(c).lower().strip() for c in row if c is not None]
        if not row_str:
            continue

        for candidate in (row_str, combined_row):
            mapping = {}
            balance_cols = set()
            score = 0

            for c_idx, cell in enumerate(candidate):
                if any(re.search(p, cell) for p in _BALANCE_PATTERNS):
                    balance_cols.add(c_idx)

            for c_idx, cell in enumerate(candidate):
                if c_idx in balance_cols:
                    continue
                if 'date_col' not in mapping and any(re.search(p, cell) for p in _DATE_PATTERNS):
                    mapping['date_col'] = c_idx
                    score += 3
                elif 'desc_col' not in mapping and any(re.search(p, cell) for p in _DESC_PATTERNS):
                    mapping['desc_col'] = c_idx
                    score += 3
                elif 'credit_col' not in mapping and any(re.search(p, cell) for p in _CREDIT_PATTERNS):
                    mapping['credit_col'] = c_idx
                    score += 2
                elif 'debit_col' not in mapping and any(re.search(p, cell) for p in _DEBIT_PATTERNS):
                    mapping['debit_col'] = c_idx
                    score += 2
                elif 'type_col' not in mapping and any(re.search(p, cell) for p in _TYPE_PATTERNS):
                    mapping['type_col'] = c_idx
                    score += 1
                elif 'amount_col' not in mapping and any(re.search(p, cell) for p in _AMOUNT_PATTERNS):
                    mapping['amount_col'] = c_idx
                    score += 2

            if balance_cols:
                mapping['balance_cols'] = balance_cols
                mapping['balance_col'] = max(balance_cols)

            if score > best_score and 'date_col' in mapping:
                best_score = score
                best_idx = idx
                best_mapping = mapping

    return best_idx, best_mapping


def detect_columns_from_data(rows):
    sample_rows = [r for r in rows if any(r)][:50]
    if not sample_rows:
        return {}

    col_count = max(len(r) for r in sample_rows)
    date_scores = [0] * col_count
    num_scores = [0] * col_count
    text_lens = [0] * col_count

    num_pattern = re.compile(r'[-+]?\s*[\d,]+\.\d{2}')

    for row in sample_rows:
        for i in range(len(row)):
            cell = str(row[i]).strip()
            if not cell:
                continue
            if parse_date(cell):
                date_scores[i] += 1
            if num_pattern.search(cell):
                num_scores[i] += 1
            text_lens[i] += len(cell)

    mapping = {}
    best_date_col = max(range(col_count), key=lambda i: date_scores[i])
    if date_scores[best_date_col] >= 2:
        mapping['date_col'] = best_date_col

    # Allow numeric columns that appear even once across small headerless samples
    min_num_hits = 2 if len(sample_rows) >= 3 else 1
    num_cols = [i for i in range(col_count) if i != mapping.get('date_col') and num_scores[i] >= min_num_hits]
    if len(num_cols) == 1:
        mapping['amount_col'] = num_cols[0]
    elif len(num_cols) == 2:
        mapping['debit_col'] = num_cols[0]
        mapping['credit_col'] = num_cols[1]
    elif len(num_cols) >= 3:
        # Standard Indian bank statement order: Debit/Withdrawal, Credit/Deposit, Balance
        mapping['debit_col'] = num_cols[0]
        mapping['credit_col'] = num_cols[1]
        mapping['balance_cols'] = {num_cols[-1]}
        mapping['balance_col'] = num_cols[-1]

    candidate_desc = [i for i in range(col_count) if i != mapping.get('date_col') and i not in num_cols]
    if candidate_desc:
        mapping['desc_col'] = max(candidate_desc, key=lambda i: text_lens[i])

    return mapping


def clean_amount_with_marker(val):
    """
    Parse monetary amount string and return (Decimal | None, is_debit: bool, has_explicit_marker: bool).
    """
    if val is None:
        return None, False, False
    val_str = str(val).strip()
    if not val_str or val_str.lower() in ('none', 'nan', '-', '--', 'nil', 'null'):
        return None, False, False

    is_debit = False
    has_marker = False
    upper = val_str.upper()

    if re.search(r'(?:^|[\s\d])\(?\s*DR\s*\)?$', upper) or re.search(r'\bDR\b', upper):
        is_debit = True
        has_marker = True
    elif re.search(r'(?:^|[\s\d])\(?\s*CR\s*\)?$', upper) or re.search(r'\bCR\b', upper):
        is_debit = False
        has_marker = True
    elif val_str.startswith('(') and val_str.endswith(')'):
        is_debit = True
        has_marker = True
    elif val_str.startswith('-'):
        is_debit = True
        has_marker = True
    elif val_str.startswith('+'):
        is_debit = False
        has_marker = True

    cleaned_str = val_str
    if ',' in cleaned_str and '.' in cleaned_str:
        if cleaned_str.rfind(',') > cleaned_str.rfind('.'):
            cleaned_str = cleaned_str.replace('.', '').replace(',', '.')

    cleaned = re.sub(r'[^\d.]', '', cleaned_str)
    if not cleaned:
        return None, False, False

    if cleaned.count('.') > 1:
        parts = cleaned.split('.')
        cleaned = ''.join(parts[:-1]) + '.' + parts[-1]

    try:
        amt = Decimal(cleaned)
        return (amt, is_debit, has_marker) if amt > 0 else (None, False, False)
    except Exception:
        return None, False, False


def clean_amount(val):
    amt, is_debit, _ = clean_amount_with_marker(val)
    return amt, is_debit


def parse_date(val):
    if val is None:
        return None
    if hasattr(val, 'date'):
        return val.date()
    if isinstance(val, date):
        return val

    val_str = str(val).strip()
    if not val_str or val_str.lower() in ('none', 'nan'):
        return None

    m_iso = re.search(r'\b(\d{4}[/-]\d{1,2}[/-]\d{1,2})\b', val_str)
    if m_iso:
        try:
            dt = date_parser.parse(m_iso.group(1), dayfirst=False)
            if 1990 <= dt.year <= 2050:
                return dt.date()
        except Exception:
            pass

    m = re.search(
        r'\b(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{1,2}[\s.-][A-Za-z]{3}[\s.-]\d{2,4})\b',
        val_str,
    )
    if m:
        try:
            dt = date_parser.parse(m.group(1), dayfirst=True)
            if 1990 <= dt.year <= 2050:
                return dt.date()
        except Exception:
            pass

    return None
