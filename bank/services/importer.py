from collections import defaultdict
from decimal import Decimal
import hashlib
import logging

from django.db import transaction

from expenses.models import Expense
from income.models import Income
from .categorizer import categorize_expense
from .name_cleaner import clean_authentic_name, extract_clean_name, is_ignored_row
from .parsers import (
    check_pdf_encryption,
    clean_amount,
    detect_and_map_headers,
    detect_columns_from_data,
    infer_type_from_narration,
    parse_csv,
    parse_date,
    parse_excel,
    parse_pdf,
    parse_table_rows,
    parse_text_lines,
)

logger = logging.getLogger(__name__)


def _build_fingerprint(txn_date, amount, txn_type, raw_desc, occurrence_index):
    """
    Create a stable SHA-256 fingerprint for an imported bank statement row.
    Including occurrence_index ensures:
    - Two genuine identical same-day rows in one statement get #0 and #1 (both saved).
    - Re-uploading the exact same statement reproduces #0 and #1 (both skipped).
    - An overlapping statement with a 3rd identical row adds only #2.
    """
    normalized_raw = ' '.join((raw_desc or '').lower().split())
    payload = f"{txn_date.isoformat()}|{amount:.2f}|{txn_type}|{normalized_raw}|{occurrence_index}"
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


class BankStatementParser:
    """
    Facade over modular parsers, name cleaning, categorization, and idempotent batch import.
    Preserves backwards-compatible classmethod signatures.
    """

    @classmethod
    def parse_and_categorize(cls, file_obj, user, password=None):
        file_bytes = file_obj.read()
        if hasattr(file_obj, 'seek'):
            file_obj.seek(0)

        filename = getattr(file_obj, 'name', '') or ''
        is_pdf = filename.lower().endswith('.pdf') or file_bytes[:4] == b'%PDF'
        if is_pdf:
            enc_status = cls.check_pdf_encryption(file_bytes, password)
            if enc_status.get('needs_password'):
                return enc_status

        try:
            if is_pdf:
                transactions_data = cls._parse_pdf(file_bytes, password)
            elif filename.lower().endswith(('.xlsx', '.xls')) or file_bytes[:4] in (b'PK\x03\x04', b'\xd0\xcf\x11\xe0'):
                transactions_data = cls._parse_excel(file_bytes)
            else:
                transactions_data = cls._parse_csv(file_bytes)
        except Exception:
            logger.exception("Failed to parse bank statement file")
            return {"error": "Failed to parse bank statement file. Please verify the format and try again."}

        if isinstance(transactions_data, dict) and "error" in transactions_data:
            return transactions_data

        if not transactions_data:
            return {
                "error": (
                    "No valid transactions could be found in the statement. "
                    "Please check that the file contains date and amount columns."
                )
            }

        prepared = []
        occurrence_counts = defaultdict(int)

        for txn in transactions_data:
            raw_desc = txn['description'] or ''
            if cls.is_ignored_row(raw_desc):
                continue

            amt = round(Decimal(str(txn['amount'])), 2)
            date_val = txn['date']
            txn_type = txn.get('type')

            # Trust authoritative column type first; only infer when missing.
            if txn.get('type_source') != 'column' and txn_type is None:
                txn_type = infer_type_from_narration(raw_desc)
            if txn_type not in ('income', 'expense'):
                txn_type = 'expense'

            clean_name = cls.extract_clean_name(raw_desc, txn_type=txn_type)
            normalized_raw = ' '.join(raw_desc.lower().split())
            base_key = (date_val, amt, txn_type, normalized_raw)
            occurrence_idx = occurrence_counts[base_key]
            occurrence_counts[base_key] += 1

            fingerprint = _build_fingerprint(date_val, amt, txn_type, raw_desc, occurrence_idx)
            prepared.append({
                'txn_type': txn_type,
                'date': date_val,
                'amount': amt,
                'clean_name': clean_name,
                'raw_desc': raw_desc,
                'fingerprint': fingerprint,
            })

        income_fps = [item['fingerprint'] for item in prepared if item['txn_type'] == 'income']
        expense_fps = [item['fingerprint'] for item in prepared if item['txn_type'] == 'expense']

        existing_income_fps = set(
            Income.objects.filter(user=user, fingerprint__in=income_fps).values_list('fingerprint', flat=True)
        ) if income_fps else set()
        existing_expense_fps = set(
            Expense.objects.filter(user=user, fingerprint__in=expense_fps).values_list('fingerprint', flat=True)
        ) if expense_fps else set()

        incomes_to_create = []
        expenses_to_create = []

        for item in prepared:
            fp = item['fingerprint']
            if item['txn_type'] == 'income':
                if fp not in existing_income_fps:
                    incomes_to_create.append(Income(
                        user=user,
                        source=item['clean_name'][:255] or 'Bank Deposit',
                        raw_source=item['raw_desc'],
                        amount=item['amount'],
                        date=item['date'],
                        fingerprint=fp,
                    ))
                    existing_income_fps.add(fp)
            else:
                if fp not in existing_expense_fps:
                    category = cls.categorize_expense(item['clean_name'] or item['raw_desc'])
                    expenses_to_create.append(Expense(
                        user=user,
                        category=category,
                        amount=item['amount'],
                        date=item['date'],
                        description=item['clean_name'],
                        raw_description=item['raw_desc'],
                        fingerprint=fp,
                    ))
                    existing_expense_fps.add(fp)

        with transaction.atomic():
            if incomes_to_create:
                Income.objects.bulk_create(incomes_to_create)
            if expenses_to_create:
                Expense.objects.bulk_create(expenses_to_create)

        incomes_created = len(incomes_to_create)
        expenses_created = len(expenses_to_create)

        return {
            "success": True,
            "incomes_added": incomes_created,
            "expenses_added": expenses_created,
            "total_transactions": incomes_created + expenses_created,
        }

    # Backwards-compatible delegates to focused submodules
    clean_authentic_name = staticmethod(clean_authentic_name)
    extract_clean_name = staticmethod(extract_clean_name)
    is_ignored_row = staticmethod(is_ignored_row)
    check_pdf_encryption = staticmethod(check_pdf_encryption)
    _parse_pdf = staticmethod(parse_pdf)
    _parse_excel = staticmethod(parse_excel)
    _parse_csv = staticmethod(parse_csv)
    _parse_table_rows = staticmethod(parse_table_rows)
    _parse_text_lines = staticmethod(parse_text_lines)
    _detect_and_map_headers = staticmethod(detect_and_map_headers)
    _detect_columns_from_data = staticmethod(detect_columns_from_data)
    _clean_amount = staticmethod(clean_amount)
    _parse_date = staticmethod(parse_date)
    categorize_expense = staticmethod(categorize_expense)
