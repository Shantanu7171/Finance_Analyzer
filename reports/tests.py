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

    def test_monthly_report_rejects_invalid_month(self):
        res_high = self.client.get('/reports/monthly/?year=2026&month=13&output_format=json')
        res_zero = self.client.get('/reports/monthly/?year=2026&month=0&output_format=json')
        self.assertEqual(res_high.status_code, 400)
        self.assertEqual(res_zero.status_code, 400)

    def test_monthly_report_subscription_does_not_substring_match_vivek(self):
        # Netflix in Oct only; Vivek in Nov must not be matched as any subscription
        Expense.objects.create(user=self.user, amount=Decimal('199.00'), category='bills', description='Vi Recharge', date=datetime.date(2026, 10, 1))
        Expense.objects.create(user=self.user, amount=Decimal('500.00'), category='shopping', description='Vivek Sharma', date=datetime.date(2026, 11, 2))
        res = self.client.get('/reports/monthly/?year=2026&month=11&output_format=json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['subscriptions'], [])

    def test_monthly_report_isolates_user_data(self):
        other_user = User.objects.create_user(
            email='rep_other@example.com',
            password='Ym8@pK4$qW3!zN7',
            name='Other Reporter',
        )
        other_client = Client()
        other_client.force_login(other_user)
        res = other_client.get('/reports/monthly/?year=2026&month=11&output_format=json')
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(Decimal(body['total_income']), Decimal('0.00'))
        self.assertEqual(Decimal(body['total_expenses']), Decimal('0.00'))
