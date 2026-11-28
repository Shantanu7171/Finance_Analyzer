from django.test import TestCase, Client
from accounts.models import User
from expenses.models import Expense
from income.models import Income
from decimal import Decimal
import datetime


class ReportsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='reports_tester@example.com',
            password='TestPassword123!',
            name='Reports Tester'
        )
        self.client = Client()
        self.client.force_login(self.user)

        Income.objects.create(
            user=self.user,
            amount=Decimal('45000.00'),
            source='Salary',
            date=datetime.date(2026, 11, 1)
        )
        Expense.objects.create(
            user=self.user,
            amount=Decimal('2500.00'),
            category='food',
            description='Restaurant',
            date=datetime.date(2026, 11, 5)
        )

    def test_report_page_view(self):
        response = self.client.get('/reports/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Monthly Financial Performance Review')

    def test_monthly_report_json(self):
        response = self.client.get('/reports/monthly/?year=2026&month=11&output_format=json')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['year'], 2026)
        self.assertEqual(data['month'], 11)
        self.assertEqual(float(data['total_income']), 45000.00)
        self.assertEqual(float(data['total_expenses']), 2500.00)
        self.assertEqual(float(data['savings']), 42500.00)

    def test_monthly_report_pdf(self):
        response = self.client.get('/reports/monthly/?year=2026&month=11&output_format=pdf')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(len(response.content) > 1000)
