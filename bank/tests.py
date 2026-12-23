import io
from decimal import Decimal
from pathlib import Path
from unittest import mock
import pandas as pd
import pypdf
from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

from expenses.models import Expense
from income.models import Income
from bank.services import BankStatementParser

User = get_user_model()


class BankStatementParserTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            name='Test User',
            email='test@example.com',
            password='Password123!'
        )
        self.client = Client()
        self.client.force_login(self.user)

    def _create_sample_pdf(self, password=None):
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter)
        data = [
            ['Bank Statement Header', '', '', '', ''],
            ['Customer Account: 987654321', '', '', '', ''],
            ['Date', 'Narration', 'Debit', 'Credit', 'Balance'],
            ['01/10/2024', 'SWIGGY ORDER #1234', '450.00', '', '15000.00'],
            ['02/10/2024', 'SALARY OCTOBER 2024', '', '50000.00', '65000.00'],
            ['03/10/2024', 'UBER RIDE MUMBAI', '320.00', '', '64680.00'],
            ['04/10/2024', 'AIRTEL BROADBAND BILL', '1199.00', '', '63481.00']
        ]
        t = Table(data)
        t.setStyle(TableStyle([
            ('GRID', (0, 2), (-1, -1), 1, colors.black),
        ]))
        doc.build([t])
        buf.seek(0)

        if password:
            reader = pypdf.PdfReader(buf)
            writer = pypdf.PdfWriter()
            for page in reader.pages:
                writer.add_page(page)
            writer.encrypt(password)
            enc_buf = io.BytesIO()
            writer.write(enc_buf)
            enc_buf.seek(0)
            return enc_buf.getvalue()

        return buf.getvalue()

    def _create_sample_excel(self):
        buf = io.BytesIO()
        data = {
            0: ['State Bank of India', 'Account: 11223344', 'Txn Date', '05/10/2024', '06/10/2024'],
            1: ['', '', 'Description', 'NETFLIX SUBSCRIPTION', 'INVESTMENT DIVIDEND'],
            2: ['', '', 'Withdrawals', '649.00', ''],
            3: ['', '', 'Deposits', '', '2500.00'],
            4: ['', '', 'Balance', '20000.00', '22500.00']
        }
        df = pd.DataFrame(data)
        df.to_excel(buf, header=False, index=False)
        buf.seek(0)
        return buf.getvalue()

    def test_parse_simple_csv(self):
        csv_content = (
            "Date,Description,Amount\n"
            "2024-10-01,Zomato Restaurant,-350.00\n"
            "2024-10-02,Client Payment,15000.00\n"
            "2024-10-03,Petrol Pump HPCL,-2000.00\n"
        ).encode('utf-8')

        file_obj = SimpleUploadedFile("statement.csv", csv_content, content_type="text/csv")
        result = BankStatementParser.parse_and_categorize(file_obj, self.user)

        self.assertTrue(result.get('success'))
        self.assertEqual(result.get('incomes_added'), 1)
        self.assertEqual(result.get('expenses_added'), 2)
        self.assertEqual(Income.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 2)

    def test_parse_bank_csv_with_debit_credit_and_preamble(self):
        csv_content = (
            "HDFC Bank Statement,,\n"
            "Account Number: 123456,,\n"
            "Date,Particulars,Debit Amount,Credit Amount,Closing Balance\n"
            "01/10/2024,SWIGGY BANGALORE,450.00,,12000.00\n"
            "02/10/2024,SALARY FOR SEPT,,60000.00,72000.00\n"
        ).encode('utf-8')

        file_obj = SimpleUploadedFile("hdfc.csv", csv_content, content_type="text/csv")
        result = BankStatementParser.parse_and_categorize(file_obj, self.user)

        self.assertTrue(result.get('success'))
        self.assertEqual(result.get('incomes_added'), 1)
        self.assertEqual(result.get('expenses_added'), 1)

    def test_parse_excel_statement(self):
        excel_bytes = self._create_sample_excel()
        file_obj = SimpleUploadedFile("statement.xlsx", excel_bytes, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        result = BankStatementParser.parse_and_categorize(file_obj, self.user)

        self.assertTrue(result.get('success'))
        self.assertEqual(result.get('incomes_added'), 1)
        self.assertEqual(result.get('expenses_added'), 1)
        self.assertTrue(Expense.objects.filter(user=self.user, category='entertainment').exists())

    def test_parse_normal_pdf(self):
        pdf_bytes = self._create_sample_pdf()
        file_obj = SimpleUploadedFile("statement.pdf", pdf_bytes, content_type="application/pdf")
        result = BankStatementParser.parse_and_categorize(file_obj, self.user)

        self.assertTrue(result.get('success'))
        self.assertEqual(result.get('incomes_added'), 1)
        self.assertEqual(result.get('expenses_added'), 3)

    def test_encrypted_pdf_without_password(self):
        enc_pdf_bytes = self._create_sample_pdf(password='Bank1234')
        file_obj = SimpleUploadedFile("locked.pdf", enc_pdf_bytes, content_type="application/pdf")

        result = BankStatementParser.parse_and_categorize(file_obj, self.user)
        self.assertTrue(result.get('needs_password'))
        self.assertIn("password-protected", result.get('error', '').lower())

    def test_encrypted_pdf_with_wrong_password(self):
        enc_pdf_bytes = self._create_sample_pdf(password='Bank1234')
        file_obj = SimpleUploadedFile("locked.pdf", enc_pdf_bytes, content_type="application/pdf")

        result = BankStatementParser.parse_and_categorize(file_obj, self.user, password='wrong_password')
        self.assertTrue(result.get('needs_password'))
        self.assertIn("incorrect password", result.get('error', '').lower())

    def test_encrypted_pdf_with_correct_password(self):
        enc_pdf_bytes = self._create_sample_pdf(password='Bank1234')
        file_obj = SimpleUploadedFile("locked.pdf", enc_pdf_bytes, content_type="application/pdf")

        result = BankStatementParser.parse_and_categorize(file_obj, self.user, password='Bank1234')
        self.assertTrue(result.get('success'))
        self.assertEqual(result.get('incomes_added'), 1)
        self.assertEqual(result.get('expenses_added'), 3)

    def test_ui_upload_encrypted_pdf_ajax_flow(self):
        url = reverse('bank-upload')
        enc_pdf_bytes = self._create_sample_pdf(password='BankPass99')

        # 1. Upload without password -> returns password_required JSON
        file_obj = SimpleUploadedFile("statement.pdf", enc_pdf_bytes, content_type="application/pdf")
        response = self.client.post(
            url,
            {'file': file_obj, 'ajax': '1'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertTrue(data.get('needs_password'))
        self.assertEqual(data.get('status'), 'password_required')

        # 2. Upload with correct password -> returns success JSON
        file_obj2 = SimpleUploadedFile("statement.pdf", enc_pdf_bytes, content_type="application/pdf")
        response2 = self.client.post(
            url,
            {'file': file_obj2, 'password': 'BankPass99', 'ajax': '1'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(response2.status_code, 200)
        data2 = response2.json()
        self.assertEqual(data2.get('status'), 'success')
        self.assertIn('redirect_url', data2)

    def test_api_upload_encrypted_pdf(self):
        url = reverse('bank:bank_upload')
        enc_pdf_bytes = self._create_sample_pdf(password='Secure2024')

        # Without password
        file_obj = SimpleUploadedFile("locked.pdf", enc_pdf_bytes, content_type="application/pdf")
        response = self.client.post(url, {'file': file_obj}, format='multipart')
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.data.get('needs_password'))

        # With correct password
        file_obj2 = SimpleUploadedFile("locked.pdf", enc_pdf_bytes, content_type="application/pdf")
        response2 = self.client.post(url, {'file': file_obj2, 'password': 'Secure2024'}, format='multipart')
        self.assertEqual(response2.status_code, 201)
        self.assertTrue(response2.data.get('success'))

    def test_rename_transaction_views(self):
        inc = Income.objects.create(
            user=self.user,
            source='AYUSH CH',
            raw_source='UPI/CR/365796052946/AYUSH CH/PUNB/impossible/UPI - 20.00',
            amount=Decimal('174.35'),
            date='2026-10-21'
        )
        exp = Expense.objects.create(
            user=self.user,
            category='shopping',
            description='VINOD NA',
            raw_description='UPI/DR/627453792432/VINOD NA/YESB/paytm',
            amount=Decimal('450.00'),
            date='2026-10-22'
        )

        rename_url = reverse('bank-rename')

        # 1. Rename Income
        resp1 = self.client.post(
            rename_url,
            data={'id': f'inc-{inc.id}', 'type': 'income', 'name': 'Ayush Chouhan'},
            content_type='application/json'
        )
        self.assertEqual(resp1.status_code, 200)
        inc.refresh_from_db()
        self.assertEqual(inc.source, 'Ayush Chouhan')

        # 2. Rename Expense
        resp2 = self.client.post(
            rename_url,
            data={'id': f'exp-{exp.id}', 'type': 'expense', 'name': 'Vinod Navnath'},
            content_type='application/json'
        )
        self.assertEqual(resp2.status_code, 200)
        exp.refresh_from_db()
        self.assertEqual(exp.description, 'Vinod Navnath')


class BankUploadSecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            name='Security Tester',
            email='sec@example.com',
            password='Xk9!mQ7#vL2$pR8',
        )
        self.client = Client()
        self.client.force_login(self.user)

    def tearDown(self):
        cache.clear()

    def test_api_rejects_unsupported_file_type(self):
        bad_file = SimpleUploadedFile('malware.exe', b'MZ\x90\x00hello', content_type='application/x-msdownload')
        res = self.client.post(reverse('bank:bank_upload'), {'file': bad_file}, format='multipart')
        self.assertEqual(res.status_code, 400)
        self.assertIn('unsupported file type', res.data.get('error', '').lower())

    def test_api_rejects_valid_csv_with_wrong_extension(self):
        bad_file = SimpleUploadedFile(
            'statement.txt',
            b'Date,Description,Amount\n2024-10-01,Shop,-10.00\n',
            content_type='text/plain',
        )
        res = self.client.post(reverse('bank:bank_upload'), {'file': bad_file}, format='multipart')
        self.assertEqual(res.status_code, 400)
        self.assertIn('unsupported file type', res.data.get('error', '').lower())

    def test_ui_rejects_unsupported_file_type(self):
        bad_file = SimpleUploadedFile('page.html', b'<script>alert(1)</script>', content_type='text/html')
        res = self.client.post(
            reverse('bank-upload'),
            {'file': bad_file, 'ajax': '1'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(res.status_code, 400)

    def test_rejects_empty_file(self):
        empty = SimpleUploadedFile('statement.csv', b'', content_type='text/csv')
        res = self.client.post(reverse('bank:bank_upload'), {'file': empty}, format='multipart')
        self.assertEqual(res.status_code, 400)

    def test_rejects_spoofed_pdf_magic_bytes(self):
        fake_pdf = SimpleUploadedFile('statement.pdf', b'<html>not a pdf</html>', content_type='application/pdf')
        res = self.client.post(reverse('bank:bank_upload'), {'file': fake_pdf}, format='multipart')
        self.assertEqual(res.status_code, 400)
        self.assertIn('invalid pdf', res.data.get('error', '').lower())

    def test_rejects_spoofed_csv_with_binary_header(self):
        fake_csv = SimpleUploadedFile('statement.csv', b'MZ\x90\x00\x03\x00\x00\x00', content_type='text/csv')
        res = self.client.post(reverse('bank:bank_upload'), {'file': fake_csv}, format='multipart')
        self.assertEqual(res.status_code, 400)

    @override_settings(MAX_UPLOAD_SIZE_BYTES=100)
    def test_api_rejects_oversized_file(self):
        big_csv = SimpleUploadedFile(
            'big.csv',
            b'Date,Description,Amount\n' + (b'2024-10-01,Test Item,-10.00\n' * 10),
            content_type='text/csv',
        )
        res = self.client.post(reverse('bank:bank_upload'), {'file': big_csv}, format='multipart')
        self.assertEqual(res.status_code, 413)

    @override_settings(MAX_UPLOAD_SIZE_BYTES=100)
    def test_ui_rejects_oversized_file(self):
        big_csv = SimpleUploadedFile(
            'big.csv',
            b'Date,Description,Amount\n' + (b'2024-10-01,Test Item,-10.00\n' * 10),
            content_type='text/csv',
        )
        res = self.client.post(
            reverse('bank-upload'),
            {'file': big_csv, 'ajax': '1'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(res.status_code, 413)

    def test_api_hides_raw_exception_message(self):
        csv_file = SimpleUploadedFile(
            'statement.csv',
            b'Date,Description,Amount\n2024-10-01,Shop,-10.00\n',
            content_type='text/csv',
        )
        secret_err = 'SECRET_DB_TRACEBACK /opt/secret/file.py'
        with mock.patch('bank.views.BankStatementParser.parse_and_categorize', side_effect=RuntimeError(secret_err)):
            res = self.client.post(reverse('bank:bank_upload'), {'file': csv_file}, format='multipart')
        self.assertEqual(res.status_code, 400)
        self.assertNotIn(secret_err, str(res.content))

    def test_ui_hides_raw_exception_message(self):
        csv_file = SimpleUploadedFile(
            'statement.csv',
            b'Date,Description,Amount\n2024-10-01,Shop,-10.00\n',
            content_type='text/csv',
        )
        secret_err = 'SECRET_DB_TRACEBACK /opt/secret/file.py'
        with mock.patch('bank.views.BankStatementParser.parse_and_categorize', side_effect=RuntimeError(secret_err)):
            res = self.client.post(
                reverse('bank-upload'),
                {'file': csv_file, 'ajax': '1'},
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
        self.assertEqual(res.status_code, 400)
        self.assertNotIn(secret_err, str(res.content))

    def test_parser_hides_raw_exception_message(self):
        csv_file = SimpleUploadedFile(
            'statement.csv',
            b'Date,Description,Amount\n2024-10-01,Shop,-10.00\n',
            content_type='text/csv',
        )
        secret_err = 'INTERNAL_PARSER_SECRET_DETAIL'
        with mock.patch.object(BankStatementParser, '_parse_csv', side_effect=ValueError(secret_err)):
            result = BankStatementParser.parse_and_categorize(csv_file, self.user)
        self.assertIn('error', result)
        self.assertNotIn(secret_err, result['error'])

    def test_api_upload_is_rate_limited(self):
        statuses = []
        for _ in range(12):
            f = SimpleUploadedFile(
                'statement.csv',
                b'Date,Description,Amount\n2024-10-01,Shop,-10.00\n',
                content_type='text/csv',
            )
            res = self.client.post(reverse('bank:bank_upload'), {'file': f}, format='multipart')
            statuses.append(res.status_code)
        self.assertIn(429, statuses)

    @override_settings(UI_UPLOAD_RATE_LIMIT=(3, 60))
    def test_ui_upload_is_rate_limited(self):
        statuses = []
        for _ in range(4):
            f = SimpleUploadedFile(
                'statement.csv',
                b'Date,Description,Amount\n2024-10-01,Shop,-10.00\n',
                content_type='text/csv',
            )
            res = self.client.post(
                reverse('bank-upload'),
                {'file': f, 'ajax': '1'},
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            statuses.append(res.status_code)
        self.assertIn(429, statuses)

    def test_rename_rejects_non_integer_id(self):
        res = self.client.post(
            reverse('bank-rename'),
            data={'id': 'exp-notanint', 'type': 'expense', 'name': 'Clean Name'},
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 400)

    def test_bank_upload_template_does_not_inject_raw_filename_or_message(self):
        tpl = (Path(settings.BASE_DIR) / 'templates' / 'bank' / 'bank_upload.html').read_text(encoding='utf-8')
        self.assertNotIn('${file.name}', tpl)
        self.assertNotIn('${message}', tpl)
        self.assertNotIn('${res.data.message}', tpl)

    def test_dashboard_template_does_not_inject_raw_category_into_innerhtml(self):
        tpl = (Path(settings.BASE_DIR) / 'templates' / 'dashboard.html').read_text(encoding='utf-8')
        self.assertNotIn('${cat}', tpl)


class BankParserBugTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            name='Bug Tester',
            email='bugtest@example.com',
            password='Xk9!mQ7#vL2$pR8',
        )

    def test_two_real_same_day_identical_payments_both_saved_and_reupload_deduped(self):
        csv_content = (
            "Date,Description,Debit,Credit\n"
            "2026-10-05,Chai Stall,20.00,\n"
            "2026-10-05,Chai Stall,20.00,\n"
        ).encode('utf-8')

        f1 = SimpleUploadedFile("oct.csv", csv_content, content_type="text/csv")
        res1 = BankStatementParser.parse_and_categorize(f1, self.user)
        self.assertTrue(res1.get('success'))
        self.assertEqual(res1.get('expenses_added'), 2)
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 2)

        # Re-uploading exact same statement must not create duplicates
        f2 = SimpleUploadedFile("oct.csv", csv_content, content_type="text/csv")
        res2 = BankStatementParser.parse_and_categorize(f2, self.user)
        self.assertTrue(res2.get('success'))
        self.assertEqual(res2.get('expenses_added'), 0)
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 2)

        # Overlapping statement containing a 3rd identical payment adds only 1
        csv_content_3 = (
            "Date,Description,Debit,Credit\n"
            "2026-10-05,Chai Stall,20.00,\n"
            "2026-10-05,Chai Stall,20.00,\n"
            "2026-10-05,Chai Stall,20.00,\n"
        ).encode('utf-8')
        f3 = SimpleUploadedFile("oct_full.csv", csv_content_3, content_type="text/csv")
        res3 = BankStatementParser.parse_and_categorize(f3, self.user)
        self.assertTrue(res3.get('success'))
        self.assertEqual(res3.get('expenses_added'), 1)
        self.assertEqual(Expense.objects.filter(user=self.user).count(), 3)

    def test_credit_debit_comes_from_columns_first_not_dr_sharma_or_credit_card(self):
        csv_content = (
            "Date,Particulars,Debit,Credit\n"
            "2026-10-01,DR SHARMA CONSULTATION,,5000.00\n"
            "2026-10-02,CREDIT CARD BILL PAYMENT,4000.00,\n"
        ).encode('utf-8')

        f = SimpleUploadedFile("cols.csv", csv_content, content_type="text/csv")
        res = BankStatementParser.parse_and_categorize(f, self.user)
        self.assertTrue(res.get('success'))
        self.assertEqual(res.get('incomes_added'), 1)
        self.assertEqual(res.get('expenses_added'), 1)
        self.assertTrue(Income.objects.filter(user=self.user, amount=Decimal('5000.00')).exists())
        self.assertTrue(Expense.objects.filter(user=self.user, amount=Decimal('4000.00')).exists())

    def test_category_keywords_match_whole_words_only(self):
        self.assertNotEqual(BankStatementParser.categorize_expense('Vivek Sharma'), 'bills')
        self.assertNotEqual(BankStatementParser.categorize_expense('Ravi Kumar'), 'bills')
        self.assertNotEqual(BankStatementParser.categorize_expense('Barber Shop'), 'food')
        self.assertNotEqual(BankStatementParser.categorize_expense('Teacher Fees'), 'food')
        self.assertNotEqual(BankStatementParser.categorize_expense('Chocolate Box'), 'transport')
        self.assertNotEqual(BankStatementParser.categorize_expense('Business Service'), 'transport')

        # Genuine whole-word matches still work
        self.assertEqual(BankStatementParser.categorize_expense('Vi Recharge'), 'bills')
        self.assertEqual(BankStatementParser.categorize_expense('Sky Bar'), 'food')
        self.assertEqual(BankStatementParser.categorize_expense('Uber Ride'), 'transport')
        self.assertEqual(BankStatementParser.categorize_expense('Zomato Order'), 'food')

    def test_name_cleaning_avoids_electronics_and_loan_interest_false_positives(self):
        self.assertNotEqual(
            BankStatementParser.extract_clean_name('Rahul Electronics'),
            'Electricity Bill',
        )
        self.assertIn(
            'Rahul Electronics',
            BankStatementParser.extract_clean_name('Rahul Electronics'),
        )
        self.assertNotEqual(
            BankStatementParser.extract_clean_name('Interest on loan EMI', txn_type='expense'),
            'Interest Credit',
        )
        self.assertEqual(
            BankStatementParser.extract_clean_name('SBINT INTEREST', txn_type='income'),
            'Interest Credit',
        )

    def test_total_mobile_store_not_skipped_but_summary_rows_skipped(self):
        csv_content = (
            "Date,Particulars,Debit,Credit\n"
            "2026-10-01,Opening Balance,,10000.00\n"
            "2026-10-02,Total Mobile Store,1200.00,\n"
            "2026-10-03,New Balance Store,3500.00,\n"
            "2026-10-04,Grand Total,4700.00,\n"
            "2026-10-05,Closing Balance,,5300.00\n"
        ).encode('utf-8')
        f = SimpleUploadedFile("merchants.csv", csv_content, content_type="text/csv")
        res = BankStatementParser.parse_and_categorize(f, self.user)
        self.assertTrue(res.get('success'))
        self.assertEqual(res.get('expenses_added'), 2)
        self.assertEqual(res.get('incomes_added'), 0)
        descs = list(Expense.objects.filter(user=self.user).values_list('description', flat=True))
        self.assertTrue(any('Total Mobile Store' in d for d in descs))
        self.assertTrue(any('New Balance Store' in d for d in descs))

    def test_leading_digits_preserved_in_merchant_name(self):
        csv_content = (
            "Date,Particulars,Debit,Credit\n"
            "2026-10-02,7 Eleven Mart,250.00,\n"
        ).encode('utf-8')
        f = SimpleUploadedFile("seven.csv", csv_content, content_type="text/csv")
        res = BankStatementParser.parse_and_categorize(f, self.user)
        self.assertTrue(res.get('success'))
        exp = Expense.objects.get(user=self.user)
        self.assertIn('7 Eleven', exp.description)

    def test_semicolon_csv_with_comma_in_preamble(self):
        csv_content = (
            "Branch: Mumbai, India\n"
            "Date;Particulars;Debit;Credit\n"
            "01/10/2026;Swiggy Lunch;300.00;\n"
        ).encode('utf-8')
        f = SimpleUploadedFile("semi.csv", csv_content, content_type="text/csv")
        res = BankStatementParser.parse_and_categorize(f, self.user)
        self.assertTrue(res.get('success'))
        self.assertEqual(res.get('expenses_added'), 1)

    def test_headerless_three_numeric_columns_defaults_debit_then_credit(self):
        rows = [
            ['01/10/2026', 'Swiggy Order', '450.00', '', '9550.00'],
            ['02/10/2026', 'Salary Credit', '', '50000.00', '59550.00'],
        ]
        txns = BankStatementParser._parse_table_rows(rows)
        self.assertEqual(len(txns), 2)
        self.assertEqual(txns[0]['type'], 'expense')
        self.assertEqual(txns[1]['type'], 'income')

    def test_text_lines_respects_amount_cr_suffix_over_dr_sharma(self):
        lines = ['05/10/2026 DR SHARMA 500.00 CR 10500.00']
        txns = BankStatementParser._parse_text_lines(lines)
        self.assertEqual(len(txns), 1)
        self.assertEqual(txns[0]['type'], 'income')
