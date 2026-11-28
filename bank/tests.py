import io
from decimal import Decimal
import pandas as pd
import pypdf
from django.test import TestCase, Client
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
