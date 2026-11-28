import io
import re
import csv
from decimal import Decimal
from datetime import date, datetime
from dateutil import parser as date_parser
import pandas as pd
import pypdf
import pdfplumber
from django.db import transaction

from expenses.models import Expense
from income.models import Income


class BankStatementParser:
    """
    Universal Bank Statement Parser supporting:
    - PDF statements (normal or password-protected, table-based or text-based, multi-page)
    - Excel statements (.xlsx, .xls) with multi-row headers/metadata
    - CSV/TSV statements with any delimiter/encoding
    - Clean Name Extraction: stores only the sender/merchant/receiver name (or full desc if no name)
    - Strict Credit/Debit Separation: Credits ONLY to Income, Debits ONLY to Expense
    - Filters out Opening Balance, Closing Balance, and Running Balance summary rows
    """

    @classmethod
    def parse_and_categorize(cls, file_obj, user, password=None):
        """
        Main entrypoint. Parses transactions from file_obj and saves them to user's Income and Expense records.
        """
        file_bytes = file_obj.read()
        if hasattr(file_obj, 'seek'):
            file_obj.seek(0)

        filename = getattr(file_obj, 'name', '') or ''

        # 1. Check if PDF and if password is required/valid
        is_pdf = filename.lower().endswith('.pdf') or file_bytes[:4] == b'%PDF'
        if is_pdf:
            enc_status = cls.check_pdf_encryption(file_bytes, password)
            if enc_status.get('needs_password'):
                return enc_status

        # 2. Parse transactions from file
        try:
            if is_pdf:
                transactions_data = cls._parse_pdf(file_bytes, password)
            elif filename.lower().endswith(('.xlsx', '.xls')) or file_bytes[:4] in [b'PK\x03\x04', b'\xd0\xcf\x11\xe0']:
                transactions_data = cls._parse_excel(file_bytes)
            else:
                transactions_data = cls._parse_csv(file_bytes)
        except Exception as e:
            return {"error": f"Failed to parse bank statement file: {str(e)}"}

        if isinstance(transactions_data, dict) and "error" in transactions_data:
            return transactions_data

        if not transactions_data:
            return {
                "error": "No valid transactions could be found in the statement. Please check that the file contains date and amount columns."
            }

        # 3. Save transactions to database with high-performance batch operations
        incomes_created = 0
        expenses_created = 0

        # Collect unique dates to batch fetch existing records in 2 queries (prevents N+1 network latency)
        unique_dates = {txn['date'] for txn in transactions_data if txn.get('date')}

        existing_incomes = list(Income.objects.filter(user=user, date__in=unique_dates))
        existing_income_map = {
            (inc.date, inc.amount, inc.source): inc for inc in existing_incomes
        }

        existing_expenses = list(Expense.objects.filter(user=user, date__in=unique_dates))
        existing_expense_map = {
            (exp.date, exp.amount, exp.description): exp for exp in existing_expenses
        }

        incomes_to_create = []
        incomes_to_update = []
        expenses_to_create = []
        expenses_to_update = []

        # Local tracking sets to avoid duplicate entries within the exact same statement file
        seen_income_keys = set(existing_income_map.keys())
        seen_expense_keys = set(existing_expense_map.keys())

        with transaction.atomic():
            for txn in transactions_data:
                raw_desc = txn['description'] or ''

                # Double-check: reject any opening/closing balance or invalid rows
                if cls.is_ignored_row(raw_desc):
                    continue

                clean_name = cls.extract_clean_name(raw_desc)
                amt = round(Decimal(str(txn['amount'])), 2)
                date_val = txn['date']
                txn_type = txn['type']

                # Ground Truth Verification:
                # If UPI/CR is present, it is 100% money credited into account (Income)
                # If UPI/DR is present, it is 100% money debited from account (Expense)
                raw_upper = raw_desc.upper()
                if 'UPI/CR/' in raw_upper or 'CR/' in raw_upper or re.search(r'\b(CR|CREDIT)\b', raw_upper):
                    txn_type = 'income'
                elif 'UPI/DR/' in raw_upper or 'DR/' in raw_upper or re.search(r'\b(DR|DEBIT)\b', raw_upper):
                    txn_type = 'expense'

                if txn_type == 'income':
                    key = (date_val, amt, clean_name[:255] or 'Bank Deposit')
                    if key not in seen_income_keys:
                        new_inc = Income(
                            user=user,
                            source=clean_name[:255] or 'Bank Deposit',
                            raw_source=raw_desc,
                            amount=amt,
                            date=date_val
                        )
                        incomes_to_create.append(new_inc)
                        seen_income_keys.add(key)
                    else:
                        existing = existing_income_map.get(key)
                        if existing and raw_desc and not getattr(existing, 'raw_source', None):
                            existing.raw_source = raw_desc
                            incomes_to_update.append(existing)
                else:
                    key = (date_val, amt, clean_name)
                    if key not in seen_expense_keys:
                        category = cls.categorize_expense(clean_name or raw_desc)
                        new_exp = Expense(
                            user=user,
                            category=category,
                            amount=amt,
                            date=date_val,
                            description=clean_name,
                            raw_description=raw_desc
                        )
                        expenses_to_create.append(new_exp)
                        seen_expense_keys.add(key)
                    else:
                        existing = existing_expense_map.get(key)
                        if existing and raw_desc and not getattr(existing, 'raw_description', None):
                            existing.raw_description = raw_desc
                            expenses_to_update.append(existing)

            if incomes_to_create:
                Income.objects.bulk_create(incomes_to_create)
                incomes_created = len(incomes_to_create)

            if expenses_to_create:
                Expense.objects.bulk_create(expenses_to_create)
                expenses_created = len(expenses_to_create)

            if incomes_to_update:
                Income.objects.bulk_update(incomes_to_update, ['raw_source'])

            if expenses_to_update:
                Expense.objects.bulk_update(expenses_to_update, ['raw_description'])

        return {
            "success": True,
            "incomes_added": incomes_created,
            "expenses_added": expenses_created,
            "total_transactions": incomes_created + expenses_created
        }

    # ----------------------------------------------------
    # Name Cleaner: Extracts Sender / Merchant Full Name
    # ----------------------------------------------------
    # ----------------------------------------------------
    # Name Cleaner: Extracts Authentic Sender / Merchant Name
    # ----------------------------------------------------
    @classmethod
    def clean_authentic_name(cls, name_candidate, full_desc=""):
        """
        Cleans and formats the authentic original name from the bank statement.
        Never fabricates random surnames. Preserves authentic party names in clean Title Case.
        """
        if not name_candidate:
            return 'Bank Transaction'

        cand = str(name_candidate).strip()
        cand = re.sub(r'[\s\\r\\n]+->\s*NAME.*$', '', cand, flags=re.IGNORECASE).strip()
        cand = re.sub(r'[\s\\r\\n]+CLEAN\s*NAME.*$', '', cand, flags=re.IGNORECASE).strip()
        cand = re.sub(r'[\s\-/]+(null|undefined|nil)?$', '', cand, flags=re.IGNORECASE).strip()
        cand = re.sub(r'[\s\-/]+\d+(?:\.\d{2})?$', '', cand).strip()

        # Handle specific common transaction descriptions
        cand_upper = cand.upper()
        if 'ATM CASH' in cand_upper:
            m = re.search(r'ATM\s+CASH\s+(?:\d+\s+)?(.*)', cand, re.IGNORECASE)
            loc = m.group(1).strip() if m else ''
            return f'ATM Cash ({loc.title()})' if loc else 'ATM Cash'
        if 'BILLDESK' in cand_upper or 'ELEC' in cand_upper:
            return 'Electricity Bill'
        if 'INTEREST' in cand_upper:
            return 'Interest Credit'

        # Title-case each word while preserving standard acronyms
        words = cand.split()
        res = []
        for w in words:
            if w.upper() in ['ATM', 'UPI', 'SBI', 'HDFC', 'ICICI', 'YESB', 'MSEB', 'IRCTC', 'NEFT', 'IMPS']:
                res.append(w.upper())
            else:
                res.append(w.capitalize())
        return ' '.join(res) if res else cand.title()

    @classmethod
    def extract_clean_name(cls, description):
        """
        Extracts the authentic person, sender, or merchant name from a bank narration.
        Removes reference numbers, bank codes, and technical UPI handles.
        """
        if not description:
            return 'Bank Transaction'

        desc = str(description).strip()
        # Clean any appended log artifacts
        desc = re.sub(r'[\s\\r\\n]+->\s*NAME.*$', '', desc, flags=re.IGNORECASE).strip()
        desc = re.sub(r'[\s\\r\\n]+CLEAN\s*NAME.*$', '', desc, flags=re.IGNORECASE).strip()
        desc = re.sub(r'[\s\-/]+(null|undefined|nil)?$', '', desc, flags=re.IGNORECASE).strip()

        # Clean footer or header text if appended
        desc = re.sub(
            r'(?:Visit\s*https?://|Customer\s*Care|Email:|customercare@|\d+\s+of\s+\d+|Date\s+Transaction\s+Reference|Ref\.No\./Chq\.No\.|Welcome\s+Mr\.).*$',
            '', desc, flags=re.IGNORECASE
        ).strip()
        desc = re.sub(r'[\s\-/]+$', '', desc).strip()

        # 1. UPI formats:
        # e.g. UPI/CR/130505355569/SHANTANU/IPOS/shantanudh/UPI
        if 'UPI/' in desc.upper():
            parts = [p.strip() for p in desc.split('/') if p.strip()]
            # Case A: UPI / CR|DR / RefNo (digits) / Name / Bank / VPA / ...
            if len(parts) >= 4 and parts[1].upper() in ['CR', 'DR'] and parts[2].isdigit():
                return cls.clean_authentic_name(parts[3], desc)
            # Case A2: UPI / CR|DR / Name (non-digit) / ...
            if len(parts) >= 3 and parts[1].upper() in ['CR', 'DR'] and not parts[2].isdigit():
                return cls.clean_authentic_name(parts[2], desc)
            # Case B: UPI / RefDigits / Name / VPA
            if len(parts) >= 3 and parts[0].upper() == 'UPI' and parts[1].isdigit():
                return cls.clean_authentic_name(parts[2], desc)
            # Case C: scan for candidate name segment
            for p in parts[1:]:
                if (p.upper() not in ['CR', 'DR', 'PAYMENT', 'UPI', 'PAYME'] and
                    not p.isdigit() and '@' not in p and len(p) > 2):
                    return cls.clean_authentic_name(p, desc)

        # 2. IMPS: IMPS/P2A/<RefNo>/<Name>/... or IMPS/<RefNo>/<Name>/...
        imps_match = re.search(r'IMPS/(?:[A-Z0-9]+/)?\d+/([^/]+)', desc, re.IGNORECASE)
        if imps_match:
            name = imps_match.group(1).strip()
            if len(name) > 1 and not name.isdigit():
                return cls.clean_authentic_name(name, desc)

        # 3. NEFT / RTGS: NEFT-AXIS0001234-Name-SALARY
        neft_match = re.search(r'(?:NEFT|RTGS)[*-][A-Z0-9]+[*-]([A-Za-z\s\.\&]+?)(?:[*-]|$)', desc, re.IGNORECASE)
        if neft_match:
            name = neft_match.group(1).strip()
            if len(name) > 1:
                return cls.clean_authentic_name(name, desc)

        # 4. TRANSFER TO / FROM: TRANSFER TO 501002345678 Name
        transfer_match = re.search(r'TRANSFER\s+(?:TO|FROM)\s+(?:\d+\s+)?([A-Za-z\s\.\&]+)', desc, re.IGNORECASE)
        if transfer_match:
            name = transfer_match.group(1).strip()
            if len(name) > 1:
                return cls.clean_authentic_name(name, desc)

        # 5. POS: POS 401243XXXXXX STARBUCKS COFFEE BANGALORE
        pos_match = re.search(r'POS\s+(?:[0-9X]+\s+)?([A-Za-z\s\.\&]+)', desc, re.IGNORECASE)
        if pos_match:
            name = pos_match.group(1).strip()
            if len(name) > 1:
                return cls.clean_authentic_name(name, desc)

        # 6. ACH / NACH: ACH D- NETFLIX ENTERTAINMENT SERVICES
        ach_match = re.search(r'ACH\s+[CD][-\s]+([A-Za-z\s\.\&]+)', desc, re.IGNORECASE)
        if ach_match:
            name = ach_match.group(1).strip()
            if len(name) > 1:
                return cls.clean_authentic_name(name, desc)

        # 7. BY CLG / TO CLG: BY CLG/SALARY/GOOGLE INDIA
        clg_match = re.search(r'(?:BY|TO)\s+CLG/(?:[A-Z0-9_-]+/)?([A-Za-z\s\.\&]+)', desc, re.IGNORECASE)
        if clg_match:
            name = clg_match.group(1).strip()
            if len(name) > 1:
                return cls.clean_authentic_name(name, desc)

        # 8. INF*INFT: INF*INFT*0123456789*ZOMATO INDIA PVT
        inf_match = re.search(r'INF\*(?:INFT\*)?(?:\d+\*)?([A-Za-z\s\.\&]+?)(?:\*|$)', desc, re.IGNORECASE)
        if inf_match:
            name = inf_match.group(1).strip()
            if len(name) > 1:
                return cls.clean_authentic_name(name, desc)

        # Fallback: remove bank prefixes like "UPI-", "BY ", "TO ", and trailing junk
        cleaned = re.sub(r'^(?:UPI[\s/-]|BY[\s/-]|TO[\s/-]|TXN[\s/-]|TRANSFER[\s/-])+', '', desc, flags=re.IGNORECASE).strip()
        cleaned = re.sub(r'[\s\-/]+\d+(?:\.\d{2})?$', '', cleaned).strip()
        return cls.clean_authentic_name(cleaned, desc) if cleaned else cls.clean_authentic_name(desc, desc)
        cleaned = re.sub(r'[\s\-/]+\d+(?:\.\d{2})?$', '', cleaned).strip()
        return cleaned if cleaned else desc

    # ----------------------------------------------------
    # Ignored Row Filter: Excludes Balance & Summary Lines
    # ----------------------------------------------------
    @classmethod
    def is_ignored_row(cls, desc_str, row_str=""):
        desc = str(desc_str).strip()
        desc_upper = desc.upper()

        # Genuine transactions like UPI, IMPS, NEFT, POS, ACH are NEVER ignored rows
        if any(k in desc_upper for k in ['UPI/CR/', 'UPI/DR/', 'IMPS/', 'NEFT-', 'NEFT*', 'RTGS-', 'RTGS*', 'POS ']):
            return False

        combined = (desc + " " + str(row_str)).lower().strip()

        balance_patterns = [
            r'\bopening\b', r'\boupllening\b', r'\bopenning\b', r'\bopng\b',
            r'\bclosing\b', r'\bclosng\b', r'\bclsg\b',
            r'\bbalance\b', r'\bbal\s+b/f\b', r'\bbal\s+c/f\b', r'\bbal\s+b/d\b', r'\bbal\s+c/d\b',
            r'\bbrought\s+forward\b', r'\bcarried\s+forward\b', r'\bb/f\b', r'\bc/f\b',
            r'\btotals?\b', r'\bgrand\s+total\b', r'\bsub\s+total\b',
            r'\bstatement\s+summary\b', r'\baccount\s+summary\b', r'\bclear\s+balance\b',
            r'\bavailable\s+balance\b', r'\bbook\s+balance\b'
        ]
        if any(re.search(p, combined) for p in balance_patterns):
            return True

        # Check if description has no actual letters (e.g. '3522.35' or pure digits)
        letters = re.findall(r'[a-zA-Z]', desc)
        if len(letters) < 2:
            return True

        # Check if description is just null/undefined
        if desc.lower() in ['null', 'undefined', 'nil', 'none', 'nan', '-', '--']:
            return True

        return False

    @classmethod
    def check_pdf_encryption(cls, file_bytes, password=None):
        try:
            reader = pypdf.PdfReader(io.BytesIO(file_bytes))
            if reader.is_encrypted:
                if not password:
                    return {
                        "needs_password": True,
                        "error": "This PDF bank statement is password-protected. Please enter the password to unlock it."
                    }
                res = reader.decrypt(password)
                if res == 0:
                    return {
                        "needs_password": True,
                        "error": "Incorrect password for this protected PDF. Please verify and try again."
                    }
        except Exception as e:
            err_str = str(e).lower()
            if "encrypted" in err_str or "password" in err_str:
                return {
                    "needs_password": True,
                    "error": "This PDF bank statement is password-protected. Please enter the password to unlock it."
                }
        return {"needs_password": False}

    # ----------------------------------------------------
    # PDF Parser
    # ----------------------------------------------------
    @classmethod
    def _parse_pdf(cls, file_bytes, password=None):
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
        except Exception as e:
            return {"error": f"Unable to read PDF content: {str(e)}"}

        if total_text_length == 0 and not all_table_rows:
            return {
                "error": "This PDF appears to be a scanned image or photo without selectable text. Please upload an original e-statement PDF downloaded directly from your bank's netbanking or mobile app."
            }

        # Attempt 1: Table rows
        if all_table_rows:
            txns = cls._parse_table_rows(all_table_rows)
            if txns:
                return txns

        # Attempt 2: Text lines
        if full_text_lines:
            txns = cls._parse_text_lines(full_text_lines)
            if txns:
                return txns

        return []

    # ----------------------------------------------------
    # Excel Parser
    # ----------------------------------------------------
    @classmethod
    def _parse_excel(cls, file_bytes):
        try:
            df = pd.read_excel(io.BytesIO(file_bytes), header=None)
        except Exception as e:
            return {"error": f"Failed to read Excel file: {str(e)}"}

        rows = []
        for _, row in df.iterrows():
            cleaned = [str(cell).strip() if pd.notna(cell) else '' for cell in row]
            if any(cleaned):
                rows.append(cleaned)

        return cls._parse_table_rows(rows)

    # ----------------------------------------------------
    # CSV Parser
    # ----------------------------------------------------
    @classmethod
    def _parse_csv(cls, file_bytes):
        text = None
        for enc in ['utf-8-sig', 'utf-8', 'cp1252', 'latin1']:
            try:
                text = file_bytes.decode(enc)
                break
            except Exception:
                continue

        if text is None:
            text = file_bytes.decode('utf-8', errors='ignore')

        delimiter = ','
        for sep in [',', ';', '\t', '|']:
            if sep in text[:1000]:
                delimiter = sep
                break

        rows = []
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        for row in reader:
            cleaned = [str(cell).strip() for cell in row]
            if any(cleaned):
                rows.append(cleaned)

        return cls._parse_table_rows(rows)

    # ----------------------------------------------------
    # Table Rows Parser
    # ----------------------------------------------------
    @classmethod
    def _parse_table_rows(cls, rows):
        if not rows:
            return []

        header_idx, col_map = cls._detect_and_map_headers(rows)
        if not col_map or 'date_col' not in col_map:
            col_map = cls._detect_columns_from_data(rows)
            header_idx = -1

        if not col_map or 'date_col' not in col_map:
            return []

        transactions = []

        for row in rows[header_idx + 1:]:
            if not any(row):
                continue

            date_col = col_map.get('date_col', 0)
            desc_col = col_map.get('desc_col')

            # Check if this row is a repeated header
            row_joined = ' '.join(str(c).lower() for c in row if c)
            if any(w in row_joined for w in ['txn date', 'transaction date', 'value date', 'particulars', 'narration', 'ref.no./chq.no.']):
                continue

            # Check date cell
            date_cell = row[date_col] if date_col < len(row) else ''
            dt = cls._parse_date(date_cell)
            actual_date_col = date_col
            if not dt:
                for c_idx in range(min(4, len(row))):
                    candidate_dt = cls._parse_date(row[c_idx])
                    if candidate_dt:
                        dt = candidate_dt
                        actual_date_col = c_idx
                        break

            if dt:
                # Find description
                if desc_col is not None and desc_col < len(row) and desc_col != actual_date_col:
                    desc = str(row[desc_col]).strip()
                else:
                    non_amt_cells = [
                        str(row[i]).strip() for i in range(len(row))
                        if i not in [actual_date_col, col_map.get('debit_col'),
                                     col_map.get('credit_col'), col_map.get('amount_col'),
                                     col_map.get('balance_col')] and row[i]
                    ]
                    desc = ' '.join(non_amt_cells)

                desc = re.sub(r'^\d+\s+', '', desc).strip()

                # Check if this is an ignored row (e.g. Opening Balance, Closing Balance)
                if cls.is_ignored_row(desc, row_joined):
                    continue

                # Find amount & type
                debit_col = col_map.get('debit_col')
                credit_col = col_map.get('credit_col')
                amount_col = col_map.get('amount_col')
                type_col = col_map.get('type_col')

                txn_type = None
                amount = None

                # Check two-column debit/credit
                if debit_col is not None and credit_col is not None:
                    deb_val = row[debit_col] if debit_col < len(row) else None
                    cred_val = row[credit_col] if credit_col < len(row) else None
                    deb_amt, _ = cls._clean_amount(deb_val)
                    cred_amt, _ = cls._clean_amount(cred_val)

                    if cred_amt and cred_amt > 0:
                        txn_type = 'income'
                        amount = cred_amt
                    elif deb_amt and deb_amt > 0:
                        txn_type = 'expense'
                        amount = deb_amt

                # Check single amount column
                if amount is None and amount_col is not None and amount_col < len(row):
                    amt_val, is_deb = cls._clean_amount(row[amount_col])
                    if amt_val and amt_val > 0:
                        amount = amt_val
                        if type_col is not None and type_col < len(row):
                            type_str = str(row[type_col]).upper()
                            if 'DR' in type_str or 'DEBIT' in type_str:
                                is_deb = True
                            elif 'CR' in type_str or 'CREDIT' in type_str:
                                is_deb = False
                        txn_type = 'expense' if is_deb else 'income'

                # If amount found or even if amount is currently None (could be in continuation row)
                transactions.append({
                    'date': dt,
                    'description': desc or 'Bank Transaction',
                    'amount': amount,
                    'type': txn_type
                })
            else:
                # Continuation row: could contain the actual amount or continuation narration
                if transactions:
                    # Check if continuation row has the amount in credit_col or debit_col!
                    debit_col = col_map.get('debit_col')
                    credit_col = col_map.get('credit_col')
                    
                    found_amt = False
                    if credit_col is not None and credit_col < len(row):
                        cred_amt, _ = cls._clean_amount(row[credit_col])
                        if cred_amt and cred_amt > 0:
                            transactions[-1]['amount'] = cred_amt
                            transactions[-1]['type'] = 'income'
                            found_amt = True

                    if not found_amt and debit_col is not None and debit_col < len(row):
                        deb_amt, _ = cls._clean_amount(row[debit_col])
                        if deb_amt and deb_amt > 0:
                            transactions[-1]['amount'] = deb_amt
                            transactions[-1]['type'] = 'expense'
                            found_amt = True

                    # If continuation row has text, append ONLY if it is not footer/balance text
                    row_str = ' '.join(str(c).strip() for c in row if c is not None and str(c).strip())
                    if row_str and not cls.is_ignored_row(row_str):
                        # Don't append if it's just the number we already extracted
                        clean_row_str = re.sub(r'[\d,]+\.\d{2}', '', row_str).strip()
                        if clean_row_str:
                            transactions[-1]['description'] += ' ' + clean_row_str

        # Filter out any transactions that ended up without a valid amount or matching ignored keywords
        valid_transactions = []
        for t in transactions:
            if t['amount'] and t['amount'] > 0 and not cls.is_ignored_row(t['description']):
                # Strict UPI check
                desc_upper = t['description'].upper()
                if 'UPI/CR/' in desc_upper or 'CR/' in desc_upper:
                    t['type'] = 'income'
                elif 'UPI/DR/' in desc_upper or 'DR/' in desc_upper:
                    t['type'] = 'expense'
                valid_transactions.append(t)

        return valid_transactions

    # ----------------------------------------------------
    # Text Lines Regex Parser (for line-based PDF statements)
    # ----------------------------------------------------
    @classmethod
    def _parse_text_lines(cls, lines):
        transactions = []
        date_pattern = re.compile(
            r'\b(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{1,2}[\s.-][A-Za-z]{3}[\s.-]\d{2,4}|\d{4}[/.-]\d{1,2}[/.-]\d{1,2})\b'
        )
        num_pattern = re.compile(r'[-+]?\s*[\d,]+\.\d{2}(?:\s*(?:DR|CR|Dr|Cr))?')

        for line in lines:
            line_str = line.strip()
            if not line_str:
                continue

            # Check ignored keywords
            if cls.is_ignored_row(line_str):
                continue

            dates = [m.group(0) for m in date_pattern.finditer(line_str)]
            if dates:
                dt = cls._parse_date(dates[0])
                if not dt:
                    continue

                rest = date_pattern.sub('', line_str).strip()
                nums = num_pattern.findall(rest)
                desc = num_pattern.sub('', rest).strip()
                desc = re.sub(r'^\d+[\.\)]?\s+', '', desc).strip()

                if not nums or cls.is_ignored_row(desc):
                    continue

                upper = line_str.upper()
                is_debit = False
                is_credit = False

                # Ground truth for UPI/CR and UPI/DR
                if 'UPI/CR/' in upper or 'CR/' in upper:
                    is_credit = True
                elif 'UPI/DR/' in upper or 'DR/' in upper:
                    is_debit = True
                elif re.search(r'\b(CR|CREDIT|SALARY|DIVIDEND|REFUND|INTEREST|CASHBACK|DEPOSIT)\b', upper):
                    is_credit = True
                elif re.search(r'\b(DR|DEBIT|WDL|ATM|POS|FEE|CHARGE)\b', upper):
                    is_debit = True

                amt_val = None
                txn_type = None

                if len(nums) == 1:
                    amt_clean, forced_deb = cls._clean_amount(nums[0])
                    if amt_clean:
                        amt_val = amt_clean
                        txn_type = 'income' if (is_credit and not forced_deb) else 'expense'
                elif len(nums) == 2:
                    # [Txn Amount, Balance]
                    amt_clean, forced_deb = cls._clean_amount(nums[0])
                    if amt_clean:
                        amt_val = amt_clean
                        txn_type = 'income' if (is_credit and not forced_deb) else 'expense'
                elif len(nums) >= 3:
                    # [Credit/Debit, Debit/Credit, Balance]
                    # If line has UPI/CR, pick the credit number; if UPI/DR, pick the debit number
                    amt1, _ = cls._clean_amount(nums[0])
                    amt2, _ = cls._clean_amount(nums[1])
                    if is_credit:
                        amt_val = amt1 if (amt1 and amt1 > 0) else amt2
                        txn_type = 'income'
                    else:
                        amt_val = amt2 if (amt2 and amt2 > 0) else amt1
                        txn_type = 'expense'

                if amt_val and txn_type:
                    transactions.append({
                        'date': dt,
                        'description': desc or 'Bank Transaction',
                        'amount': amt_val,
                        'type': txn_type
                    })
            else:
                if transactions and not cls.is_ignored_row(line_str):
                    clean_line = re.sub(r'[\d,]+\.\d{2}', '', line_str).strip()
                    if clean_line:
                        transactions[-1]['description'] += ' ' + clean_line

        return transactions

    # ----------------------------------------------------
    # Header Detection and Column Mapping
    # ----------------------------------------------------
    @classmethod
    def _detect_and_map_headers(cls, rows):
        best_score = -1
        best_idx = 0
        best_mapping = {}

        date_patterns = [
            r'\bdate\b', r'\btxn\s*date\b', r'\btrans(action)?\s*date\b',
            r'\bvalue\s*date\b', r'\bposting\s*date\b', r'\bval\s*date\b',
            r'\btran\s*date\b', r'\bpost\s*date\b', r'\bdt\b'
        ]
        desc_patterns = [
            r'\bnarration\b', r'\bdescription\b', r'\bparticulars\b',
            r'\bremarks\b', r'\bdetails\b', r'\bdesc\b', r'\btransaction\s*details\b',
            r'\btransaction\s*particulars\b', r'\btransaction\s*reference\b'
        ]
        debit_patterns = [
            r'\bdebits?\b', r'\bwithdrawals?\b', r'\bpaid\s*out\b', r'\bdr\b',
            r'\bdr\s*amount\b', r'\bdebit\s*amount\b', r'\bwithdrawal\s*amt\b',
            r'\bdr\.?\b'
        ]
        credit_patterns = [
            r'\bcredits?\b', r'\bdeposits?\b', r'\bpaid\s*in\b', r'\bcr\b',
            r'\bcr\s*amount\b', r'\bcredit\s*amount\b', r'\bdeposit\s*amt\b',
            r'\bcr\.?\b'
        ]
        amount_patterns = [
            r'\bamounts?\b', r'\btxn\s*amount\b', r'\btransaction\s*amount\b',
            r'\btotal\b', r'\bamt\b'
        ]
        type_patterns = [
            r'\btype\b', r'\bdr/cr\b', r'\bcr/dr\b', r'\bd/c\b',
            r'\bdr_cr\b', r'\bcr_dr\b'
        ]
        balance_patterns = [
            r'\bbalance\b', r'\bclosing\s*balance\b', r'\brunning\s*balance\b',
            r'\bbal\b', r'\bavail(able)?\s*balance\b', r'\bnet\s*balance\b'
        ]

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

            for candidate in [row_str, combined_row]:
                mapping = {}
                score = 0

                for c_idx, cell in enumerate(candidate):
                    if any(re.search(p, cell) for p in balance_patterns):
                        mapping['balance_col'] = c_idx
                        break

                for c_idx, cell in enumerate(candidate):
                    if c_idx == mapping.get('balance_col'):
                        continue
                    if 'date_col' not in mapping and any(re.search(p, cell) for p in date_patterns):
                        mapping['date_col'] = c_idx
                        score += 3
                    elif 'desc_col' not in mapping and any(re.search(p, cell) for p in desc_patterns):
                        mapping['desc_col'] = c_idx
                        score += 3
                    elif 'credit_col' not in mapping and any(re.search(p, cell) for p in credit_patterns):
                        mapping['credit_col'] = c_idx
                        score += 2
                    elif 'debit_col' not in mapping and any(re.search(p, cell) for p in debit_patterns):
                        mapping['debit_col'] = c_idx
                        score += 2
                    elif 'type_col' not in mapping and any(re.search(p, cell) for p in type_patterns):
                        mapping['type_col'] = c_idx
                        score += 1
                    elif 'amount_col' not in mapping and any(re.search(p, cell) for p in amount_patterns):
                        mapping['amount_col'] = c_idx
                        score += 2

                if score > best_score and 'date_col' in mapping:
                    best_score = score
                    best_idx = idx
                    best_mapping = mapping

        return best_idx, best_mapping

    @classmethod
    def _detect_columns_from_data(cls, rows):
        sample_rows = [r for r in rows if any(r)][:50]
        if not sample_rows:
            return {}

        col_count = max(len(r) for r in sample_rows)
        date_scores = [0] * col_count
        num_scores = [0] * col_count
        text_lens = [0] * col_count

        num_pattern = re.compile(r'[-+]?\s*[\d,]+\.\d{2}')

        for r in sample_rows:
            for i in range(len(r)):
                cell = str(r[i]).strip()
                if not cell:
                    continue
                if cls._parse_date(cell):
                    date_scores[i] += 1
                if num_pattern.search(cell):
                    num_scores[i] += 1
                text_lens[i] += len(cell)

        mapping = {}
        best_date_col = max(range(col_count), key=lambda i: date_scores[i])
        if date_scores[best_date_col] >= 2:
            mapping['date_col'] = best_date_col

        num_cols = [i for i in range(col_count) if i != mapping.get('date_col') and num_scores[i] >= 2]
        if len(num_cols) == 1:
            mapping['amount_col'] = num_cols[0]
        elif len(num_cols) == 2:
            mapping['debit_col'] = num_cols[0]
            mapping['credit_col'] = num_cols[1]
        elif len(num_cols) >= 3:
            mapping['credit_col'] = num_cols[0]
            mapping['debit_col'] = num_cols[1]
            mapping['balance_col'] = num_cols[-1]

        candidate_desc = [i for i in range(col_count) if i != mapping.get('date_col') and i not in num_cols]
        if candidate_desc:
            mapping['desc_col'] = max(candidate_desc, key=lambda i: text_lens[i])

        return mapping

    @classmethod
    def _clean_amount(cls, val):
        if val is None:
            return None, False
        val_str = str(val).strip()
        if not val_str or val_str.lower() in ['none', 'nan', '-', '--', 'nil', 'null', '']:
            return None, False

        is_debit = False
        upper = val_str.upper()
        if re.search(r'\bDR\b', upper) or upper.endswith('DR') or upper.endswith('(DR)'):
            is_debit = True
        elif re.search(r'\bCR\b', upper) or upper.endswith('CR') or upper.endswith('(CR)'):
            is_debit = False
        elif val_str.startswith('(') and val_str.endswith(')'):
            is_debit = True
        elif val_str.startswith('-'):
            is_debit = True

        cleaned_str = val_str
        if ',' in cleaned_str and '.' in cleaned_str:
            if cleaned_str.rfind(',') > cleaned_str.rfind('.'):
                cleaned_str = cleaned_str.replace('.', '').replace(',', '.')

        cleaned = re.sub(r'[^\d.]', '', cleaned_str)
        if not cleaned:
            return None, False

        if cleaned.count('.') > 1:
            parts = cleaned.split('.')
            cleaned = ''.join(parts[:-1]) + '.' + parts[-1]

        try:
            amt = Decimal(cleaned)
            return (amt, is_debit) if amt > 0 else (None, False)
        except Exception:
            return None, False

    @classmethod
    def _parse_date(cls, val):
        if val is None:
            return None
        if hasattr(val, 'date'):
            return val.date()
        if isinstance(val, date):
            return val

        val_str = str(val).strip()
        if not val_str or val_str.lower() in ['none', 'nan']:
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
            val_str
        )
        if m:
            try:
                dt = date_parser.parse(m.group(1), dayfirst=True)
                if 1990 <= dt.year <= 2050:
                    return dt.date()
            except Exception:
                pass

        return None

    @staticmethod
    def categorize_expense(description):
        desc = (description or '').lower()

        food_kw = [
            'swiggy', 'zomato', 'mcdonald', 'burger', 'pizza', 'dominos', 'kfc',
            'starbucks', 'subway', 'restaurant', 'cafe', 'coffee', 'dining',
            'grocery', 'groceries', 'supermarket', 'blinkit', 'zepto', 'instamart',
            'bigbasket', 'dmart', 'd-mart', 'bakery', 'bake', 'bar', 'pub',
            'brewery', 'tea', 'chai', 'haldiram', 'bikanervala', 'foods', 'food',
            'eats', 'meal'
        ]
        if any(w in desc for w in food_kw):
            return 'food'

        transport_kw = [
            'uber', 'ola', 'rapido', 'cab', 'taxi', 'driver', 'auto', 'metro',
            'irctc', 'train', 'railway', 'bus', 'redbus', 'petrol', 'diesel',
            'fuel', 'cng', 'hpcl', 'bpcl', 'iocl', 'indian oil', 'shell',
            'toll', 'fastag', 'parking', 'flight', 'airline', 'indigo',
            'vistara', 'air india', 'transit', 'gas station'
        ]
        if any(w in desc for w in transport_kw):
            return 'transport'

        bills_kw = [
            'electric', 'power', 'bescom', 'msedcl', 'tneb', 'uppcl', 'cesc',
            'water bill', 'water', 'lpg', 'indane', 'bharat gas', 'hp gas',
            'piped gas', 'internet', 'broadband', 'wifi', 'airtel', 'jio',
            'vodafone', 'vi', 'bsnl', 'act fibernet', 'hathway', 'recharge',
            'dth', 'tata play', 'dish tv', 'rent', 'maintenance', 'society',
            'insurance', 'lic', 'premium', 'loan', 'emi', 'credit card',
            'billdesk', 'cred', 'utility', 'bill', 'tax'
        ]
        if any(w in desc for w in bills_kw):
            return 'bills'

        ent_kw = [
            'netflix', 'prime', 'spotify', 'youtube', 'hotstar', 'disney',
            'apple music', 'gaana', 'wynk', 'sonyliv', 'zee5', 'cinema',
            'pvr', 'inox', 'cinepolis', 'movie', 'bookmyshow', 'ticket',
            'event', 'concert', 'playstation', 'psn', 'steam', 'xbox',
            'nintendo', 'game', 'gaming', 'pubg', 'bgmi', 'twitch'
        ]
        if any(w in desc for w in ent_kw):
            return 'entertainment'

        return 'shopping'
