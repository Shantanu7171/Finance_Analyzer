import datetime
from decimal import Decimal

from django.test import Client, TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import User
from income.models import Income


class IncomeAPITests(TestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(
            name='Income A',
            email='inca@example.com',
            password='Xk9!mQ7#vL2$pR8',
        )
        self.user_b = User.objects.create_user(
            name='Income B',
            email='incb@example.com',
            password='Ym8@pK4$qW3!zN7',
        )
        self.client_a = APIClient()
        self.client_a.force_authenticate(user=self.user_a)

        self.inc_b = Income.objects.create(
            user=self.user_b,
            source='User B Secret Salary',
            amount=Decimal('90000.00'),
            date=datetime.date(2026, 10, 1),
        )

    def test_income_crud_and_positive_amount_validation(self):
        bad = self.client_a.post('/api/income/', {
            'source': 'Invalid',
            'amount': '0.00',
            'date': '2026-10-01',
        }, format='json')
        self.assertEqual(bad.status_code, 400)

        created = self.client_a.post('/api/income/', {
            'source': 'Freelance Project',
            'amount': '15000.00',
            'date': '2026-10-05',
        }, format='json')
        self.assertEqual(created.status_code, 201)
        inc_id = created.data['id']

        updated = self.client_a.patch(f'/api/income/{inc_id}/', {'amount': '18000.00'}, format='json')
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(Decimal(updated.data['amount']), Decimal('18000.00'))

        deleted = self.client_a.delete(f'/api/income/{inc_id}/')
        self.assertEqual(deleted.status_code, 204)

    def test_income_pagination_filtering_search_and_ordering(self):
        for day in range(1, 24):
            Income.objects.create(
                user=self.user_a,
                source='Acme Salary' if day == 1 else f'Client {day}',
                amount=Decimal(str(day * 100)),
                date=datetime.date(2026, 10, day),
            )

        page1 = self.client_a.get('/api/income/')
        self.assertEqual(page1.status_code, 200)
        self.assertEqual(page1.data['count'], 23)
        self.assertEqual(len(page1.data['results']), 20)

        searched = self.client_a.get('/api/income/?search=Acme')
        self.assertEqual(searched.data['count'], 1)

        filtered = self.client_a.get('/api/income/?min_amount=2000&date_to=2026-10-21')
        self.assertEqual(filtered.data['count'], 2)

        ordered = self.client_a.get('/api/income/?ordering=amount&page_size=2')
        amounts = [Decimal(row['amount']) for row in ordered.data['results']]
        self.assertEqual(amounts, [Decimal('100.00'), Decimal('200.00')])

    def test_user_a_cannot_read_or_modify_user_b_income(self):
        self.assertEqual(self.client_a.get('/api/income/').data['count'], 0)
        self.assertEqual(self.client_a.get(f'/api/income/{self.inc_b.pk}/').status_code, 404)
        self.assertEqual(
            self.client_a.patch(f'/api/income/{self.inc_b.pk}/', {'amount': '1.00'}, format='json').status_code,
            404,
        )
        self.assertEqual(self.client_a.delete(f'/api/income/{self.inc_b.pk}/').status_code, 404)
        self.inc_b.refresh_from_db()
        self.assertEqual(self.inc_b.amount, Decimal('90000.00'))

        ui_client_a = Client()
        ui_client_a.force_login(self.user_a)
        rename_res = ui_client_a.post(
            reverse('bank-rename'),
            data={'id': f'inc-{self.inc_b.pk}', 'type': 'income', 'name': 'Hacked'},
            content_type='application/json',
        )
        self.assertEqual(rename_res.status_code, 404)
        self.inc_b.refresh_from_db()
        self.assertEqual(self.inc_b.source, 'User B Secret Salary')
