import datetime
from decimal import Decimal
from django.test import TestCase, Client
from django.urls import reverse
from accounts.models import User
from expenses.models import Expense
from income.models import Income
from analytics.services import AnalyticsService


class AnalyticsDashboardTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='analytics_test@example.com',
            password='TestPassword123!',
            name='Analytics Tester'
        )
        self.client = Client()
        self.client.force_login(self.user)

        # October 2026 transactions
        Income.objects.create(
            user=self.user,
            amount=Decimal('50000.00'),
            source='Salary from Acme Corp',
            raw_source='NEFT/CR/ACME CORP SALARY/12345',
            date=datetime.date(2026, 10, 1)
        )
        Expense.objects.create(
            user=self.user,
            amount=Decimal('5000.00'),
            category='food',
            description='Zomato Order',
            raw_description='UPI/DR/ZOMATO/998877/okaxis',
            date=datetime.date(2026, 10, 5)
        )
        Expense.objects.create(
            user=self.user,
            amount=Decimal('1500.00'),
            category='bills',
            description='Electricity Bill',
            raw_description='BILLDESK/ELEC/OCT2026',
            date=datetime.date(2026, 10, 10)
        )

        # November 2026 transactions
        Income.objects.create(
            user=self.user,
            amount=Decimal('60000.00'),
            source='Freelance Payment',
            raw_source='IMPS/CR/CLIENT FREELANCE/98765',
            date=datetime.date(2026, 11, 2)
        )
        Expense.objects.create(
            user=self.user,
            amount=Decimal('8000.00'),
            category='food',
            description='Swiggy & Grocery',
            raw_description='UPI/DR/SWIGGY/112233/paytm',
            date=datetime.date(2026, 11, 15)
        )

    def test_get_available_months(self):
        months = AnalyticsService.get_available_months(self.user)
        self.assertEqual(len(months), 2)
        # Should be ordered descending
        self.assertEqual(months[0]['value'], '2026-11')
        self.assertEqual(months[1]['value'], '2026-10')
        self.assertEqual(months[0]['label'], 'Nov 2026')
        self.assertEqual(months[1]['label'], 'Oct 2026')

    def test_get_dashboard_data_all_time(self):
        data = AnalyticsService.get_dashboard_data(self.user, month='all')
        # Total Income = 50000 + 60000 = 110000
        self.assertEqual(data['total_income'], Decimal('110000.00'))
        # Total Expense = 5000 + 1500 + 8000 = 14500
        self.assertEqual(data['total_expenses'], Decimal('14500.00'))
        # Net Savings = 110000 - 14500 = 95500
        self.assertEqual(data['savings'], Decimal('95500.00'))
        # Savings rate: (95500 / 110000) * 100 = 86.8%
        self.assertAlmostEqual(float(data['savings_rate']), 86.8, places=1)
        # Transactions count: 2 income + 3 expense = 5
        self.assertEqual(len(data['transactions']), 5)
        self.assertEqual(data['selected_month'], 'all')
        self.assertEqual(data['selected_month_label'], 'All Time')

    def test_get_dashboard_data_filtered_month_october(self):
        data = AnalyticsService.get_dashboard_data(self.user, month='2026-10')
        # Total Income = 50000
        self.assertEqual(data['total_income'], Decimal('50000.00'))
        # Total Expense = 5000 + 1500 = 6500
        self.assertEqual(data['total_expenses'], Decimal('6500.00'))
        # Net Savings = 50000 - 6500 = 43500
        self.assertEqual(data['savings'], Decimal('43500.00'))
        # Transactions count in Oct = 1 income + 2 expense = 3
        self.assertEqual(len(data['transactions']), 3)
        self.assertEqual(data['selected_month'], '2026-10')
        self.assertEqual(data['selected_month_label'], 'October 2026')

    def test_get_dashboard_data_filtered_month_november(self):
        data = AnalyticsService.get_dashboard_data(self.user, month='2026-11')
        # Total Income = 60000
        self.assertEqual(data['total_income'], Decimal('60000.00'))
        # Total Expense = 8000
        self.assertEqual(data['total_expenses'], Decimal('8000.00'))
        # Net Savings = 60000 - 8000 = 52000
        self.assertEqual(data['savings'], Decimal('52000.00'))
        # Transactions count in Nov = 1 income + 1 expense = 2
        self.assertEqual(len(data['transactions']), 2)

    def test_dashboard_view_renders_correctly(self):
        # All time
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'TOTAL INCOME')
        self.assertContains(response, 'NET SAVINGS')
        self.assertContains(response, 'All Time')
        self.assertContains(response, '110000')
        self.assertContains(response, '14500')

        # Filtered month
        response_oct = self.client.get('/?month=2026-10')
        self.assertEqual(response_oct.status_code, 200)
        self.assertContains(response_oct, '50000')
        self.assertContains(response_oct, '6500')
        self.assertContains(response_oct, '43500')

    def test_dashboard_api_view(self):
        response = self.client.get('/api/analytics/dashboard/?month=2026-10')
        self.assertEqual(response.status_code, 200)
        json_data = response.json()
        self.assertEqual(float(json_data['total_income']), 50000.0)
        self.assertEqual(float(json_data['total_expenses']), 6500.0)
        self.assertEqual(float(json_data['savings']), 43500.0)

    def test_dashboard_api_rejects_invalid_month(self):
        response = self.client.get('/api/analytics/dashboard/?month=2026-13')
        self.assertEqual(response.status_code, 400)

    def test_transactions_sorted_by_numeric_id_not_string_id(self):
        # Create 10+ expenses on same day so IDs cross 9 -> 10 boundary
        created_ids = []
        for i in range(12):
            exp = Expense.objects.create(
                user=self.user,
                amount=Decimal('10.00'),
                category='food',
                description=f'Order {i}',
                date=datetime.date(2026, 12, 1),
            )
            created_ids.append(exp.id)
        data = AnalyticsService.get_dashboard_data(self.user, month='2026-12')
        returned_ids = [t['raw_id'] for t in data['transactions']]
        self.assertEqual(returned_ids, sorted(created_ids, reverse=True))

    def test_savings_rate_progress_clamped_on_deficit(self):
        Expense.objects.create(
            user=self.user,
            amount=Decimal('90000.00'),
            category='bills',
            description='Big Bill',
            date=datetime.date(2026, 10, 15),
        )
        data = AnalyticsService.get_dashboard_data(self.user, month='2026-10')
        self.assertLess(data['savings_rate'], Decimal('0.00'))
        self.assertEqual(data['savings_rate_clamped'], Decimal('0.00'))

    def test_dashboard_api_isolates_user_data(self):
        other_user = User.objects.create_user(
            email='other@example.com',
            password='Ym8@pK4$qW3!zN7',
            name='Other User',
        )
        other_client = Client()
        other_client.force_login(other_user)
        res = other_client.get('/api/analytics/dashboard/')
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(float(body['total_income']), 0.0)
        self.assertEqual(float(body['total_expenses']), 0.0)
        self.assertEqual(body['transactions'], [])
