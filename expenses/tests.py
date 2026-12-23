import datetime
from decimal import Decimal

from django.test import Client, TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import User
from expenses.models import Budget, Expense
from expenses.services import BudgetService


class BudgetAndExpenseBugTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            name='Budget Tester',
            email='budget@example.com',
            password='Xk9!mQ7#vL2$pR8',
        )
        self.client = Client()
        self.client.force_login(self.user)
        self.api_client = APIClient()
        self.api_client.force_authenticate(user=self.user)

    def test_duplicate_budget_ui_create_returns_form_error_not_500(self):
        Budget.objects.create(user=self.user, category='food', monthly_limit=Decimal('2000.00'))
        res = self.client.post(reverse('budget-add'), {
            'category': 'food',
            'monthly_limit': '3000.00',
        })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'already have a budget', status_code=200)
        self.assertEqual(Budget.objects.filter(user=self.user, category='food').count(), 1)

    def test_duplicate_budget_ui_update_returns_form_error_not_500(self):
        Budget.objects.create(user=self.user, category='food', monthly_limit=Decimal('2000.00'))
        bills = Budget.objects.create(user=self.user, category='bills', monthly_limit=Decimal('1000.00'))
        res = self.client.post(reverse('budget-edit', args=[bills.pk]), {
            'category': 'food',
            'monthly_limit': '1500.00',
        })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'already have a budget', status_code=200)

    def test_duplicate_budget_api_create_returns_400_not_500(self):
        Budget.objects.create(user=self.user, category='food', monthly_limit=Decimal('2000.00'))
        res = self.api_client.post('/api/expenses/budgets/', {
            'category': 'food',
            'monthly_limit': '3000.00',
        }, format='json')
        self.assertEqual(res.status_code, 400)

    def test_duplicate_budget_api_update_returns_400_not_500(self):
        Budget.objects.create(user=self.user, category='food', monthly_limit=Decimal('2000.00'))
        bills = Budget.objects.create(user=self.user, category='bills', monthly_limit=Decimal('1000.00'))
        res = self.api_client.patch(f'/api/expenses/budgets/{bills.pk}/', {
            'category': 'food',
        }, format='json')
        self.assertEqual(res.status_code, 400)

    def test_budget_analysis_includes_has_overbudget_and_is_read_only(self):
        # Should NOT silently create default budgets on read
        empty_analysis = BudgetService.get_budget_analysis(self.user)
        self.assertEqual(Budget.objects.filter(user=self.user).count(), 0)
        self.assertFalse(empty_analysis['has_overbudget'])

        Budget.objects.create(user=self.user, category='food', monthly_limit=Decimal('1000.00'))
        Expense.objects.create(
            user=self.user,
            category='food',
            amount=Decimal('1500.00'),
            date=datetime.date(2026, 10, 10),
            description='Dinner Party',
        )
        analysis = BudgetService.get_budget_analysis(self.user, month='2026-10')
        self.assertTrue(analysis['has_overbudget'])
        self.assertEqual(analysis['over_count'], 1)

    def test_budget_analysis_all_time_aggregates_all_months(self):
        Budget.objects.create(user=self.user, category='food', monthly_limit=Decimal('5000.00'))
        Expense.objects.create(user=self.user, category='food', amount=Decimal('1000.00'), date=datetime.date(2026, 9, 10), description='Sep')
        Expense.objects.create(user=self.user, category='food', amount=Decimal('2000.00'), date=datetime.date(2026, 10, 10), description='Oct')
        analysis = BudgetService.get_budget_analysis(self.user, month='all')
        self.assertEqual(analysis['total_spent'], Decimal('3000.00'))

    def test_negative_or_zero_expense_amount_rejected_in_api(self):
        res_zero = self.api_client.post('/api/expenses/', {
            'category': 'food',
            'amount': '0.00',
            'date': '2026-10-01',
            'description': 'Invalid zero',
        }, format='json')
        res_neg = self.api_client.post('/api/expenses/', {
            'category': 'food',
            'amount': '-50.00',
            'date': '2026-10-01',
            'description': 'Invalid neg',
        }, format='json')
        self.assertEqual(res_zero.status_code, 400)
        self.assertEqual(res_neg.status_code, 400)


class ExpenseAndBudgetAPITests(TestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(
            name='User A',
            email='usera@example.com',
            password='Xk9!mQ7#vL2$pR8',
        )
        self.user_b = User.objects.create_user(
            name='User B',
            email='userb@example.com',
            password='Ym8@pK4$qW3!zN7',
        )
        self.client_a = APIClient()
        self.client_a.force_authenticate(user=self.user_a)
        self.client_b = APIClient()
        self.client_b.force_authenticate(user=self.user_b)

        self.exp_b = Expense.objects.create(
            user=self.user_b,
            category='food',
            amount=Decimal('999.00'),
            date=datetime.date(2026, 10, 10),
            description='User B Private Dinner',
        )
        self.budget_b = Budget.objects.create(
            user=self.user_b,
            category='food',
            monthly_limit=Decimal('5000.00'),
        )

    def test_other_category_supported_and_default_for_unknown_expense(self):
        res = self.client_a.post('/api/expenses/', {
            'category': 'other',
            'amount': '125.50',
            'date': '2026-10-12',
            'description': 'Misc Expense',
        }, format='json')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data['category'], 'other')

    def test_expense_api_pagination_filtering_search_and_ordering(self):
        for day in range(1, 26):
            Expense.objects.create(
                user=self.user_a,
                category='food' if day <= 5 else 'other',
                amount=Decimal(str(day * 10)),
                date=datetime.date(2026, 10, day),
                description=f'Swiggy Meal {day}' if day <= 5 else f'Misc Item {day}',
            )

        # Default pagination page size = 20
        page1 = self.client_a.get('/api/expenses/')
        self.assertEqual(page1.status_code, 200)
        self.assertEqual(page1.data['count'], 25)
        self.assertEqual(len(page1.data['results']), 20)
        self.assertIsNotNone(page1.data['next'])

        # Filter by category and min_amount
        filtered = self.client_a.get('/api/expenses/?category=food&min_amount=30')
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.data['count'], 3)

        # Filter by date range
        ranged = self.client_a.get('/api/expenses/?date_from=2026-10-20&date_to=2026-10-22')
        self.assertEqual(ranged.status_code, 200)
        self.assertEqual(ranged.data['count'], 3)

        # Search
        searched = self.client_a.get('/api/expenses/?search=Swiggy')
        self.assertEqual(searched.status_code, 200)
        self.assertEqual(searched.data['count'], 5)

        # Ordering ascending by amount
        ordered = self.client_a.get('/api/expenses/?ordering=amount&page_size=5')
        self.assertEqual(ordered.status_code, 200)
        amounts = [Decimal(item['amount']) for item in ordered.data['results']]
        self.assertEqual(amounts, [Decimal('10.00'), Decimal('20.00'), Decimal('30.00'), Decimal('40.00'), Decimal('50.00')])

    def test_user_a_cannot_read_or_modify_user_b_expense_or_budget(self):
        # Expense isolation
        self.assertEqual(self.client_a.get('/api/expenses/').data['count'], 0)
        self.assertEqual(self.client_a.get(f'/api/expenses/{self.exp_b.pk}/').status_code, 404)
        self.assertEqual(
            self.client_a.patch(f'/api/expenses/{self.exp_b.pk}/', {'amount': '1.00'}, format='json').status_code,
            404,
        )
        self.assertEqual(self.client_a.delete(f'/api/expenses/{self.exp_b.pk}/').status_code, 404)
        self.exp_b.refresh_from_db()
        self.assertEqual(self.exp_b.amount, Decimal('999.00'))

        # Budget isolation
        self.assertEqual(self.client_a.get('/api/expenses/budgets/').data['count'], 0)
        self.assertEqual(self.client_a.get(f'/api/expenses/budgets/{self.budget_b.pk}/').status_code, 404)
        self.assertEqual(
            self.client_a.patch(f'/api/expenses/budgets/{self.budget_b.pk}/', {'monthly_limit': '1.00'}, format='json').status_code,
            404,
        )
        self.assertEqual(self.client_a.delete(f'/api/expenses/budgets/{self.budget_b.pk}/').status_code, 404)
        self.budget_b.refresh_from_db()
        self.assertEqual(self.budget_b.monthly_limit, Decimal('5000.00'))

        # UI rename isolation
        ui_client_a = Client()
        ui_client_a.force_login(self.user_a)
        rename_res = ui_client_a.post(
            reverse('bank-rename'),
            data={'id': f'exp-{self.exp_b.pk}', 'type': 'expense', 'name': 'Hacked'},
            content_type='application/json',
        )
        self.assertEqual(rename_res.status_code, 404)
        self.exp_b.refresh_from_db()
        self.assertEqual(self.exp_b.description, 'User B Private Dinner')

    def test_budget_analysis_uses_constant_queries(self):
        for cat in ('food', 'transport', 'shopping', 'bills', 'entertainment', 'other'):
            Budget.objects.create(user=self.user_a, category=cat, monthly_limit=Decimal('1000.00'))
            Expense.objects.create(
                user=self.user_a,
                category=cat,
                amount=Decimal('250.00'),
                date=datetime.date(2026, 10, 5),
                description=f'{cat} expense',
            )
        # 1 query for budgets + 1 GROUP BY query for spending = 2 queries total (not 7!)
        with self.assertNumQueries(2):
            analysis = BudgetService.get_budget_analysis(self.user_a, month='2026-10')
        self.assertEqual(len(analysis['items']), 6)
        self.assertEqual(analysis['total_spent'], Decimal('1500.00'))

    def test_unauthenticated_requests_denied(self):
        anon = APIClient()
        self.assertEqual(anon.get('/api/expenses/').status_code, 401)
        self.assertEqual(anon.get('/api/expenses/budgets/').status_code, 401)

    def test_invalid_filter_params_return_400(self):
        self.assertEqual(self.client_a.get('/api/expenses/?date_from=not-a-date').status_code, 400)
        self.assertEqual(self.client_a.get('/api/expenses/?min_amount=abc').status_code, 400)
