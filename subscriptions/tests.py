import datetime
from decimal import Decimal
from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.urls import reverse

# Create your tests here.
from expenses.models import Expense
from subscriptions.services import SubscriptionService

User = get_user_model()


class SubscriptionDetectionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            name='Test User',
            email='subscriber@example.com',
            password='Password123!'
        )
        self.client = Client()
        self.client.force_login(self.user)

    def test_known_service_subscription_detected(self):
        # Netflix payment twice
        Expense.objects.create(
            user=self.user,
            date=datetime.date(2026, 8, 15),
            amount=Decimal('649.00'),
            category='entertainment',
            description='Netflix Entertainment Services',
            raw_description='ACH D- NETFLIX ENTERTAINMENT SERVICES'
        )
        Expense.objects.create(
            user=self.user,
            date=datetime.date(2026, 9, 15),
            amount=Decimal('649.00'),
            category='entertainment',
            description='Netflix Entertainment Services',
            raw_description='ACH D- NETFLIX ENTERTAINMENT SERVICES'
        )

        res = SubscriptionService.detect_subscriptions(self.user)
        subs = res['subscriptions']
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0]['merchant_name'], 'Netflix')
        self.assertEqual(subs[0]['monthly_amount'], Decimal('649.00'))
        self.assertEqual(subs[0]['billing_cycle'], 'Monthly')
        self.assertEqual(subs[0]['occurrences'], 2)
        self.assertEqual(subs[0]['next_expected_date'], datetime.date(2026, 10, 15))

    def test_general_merchant_three_month_rule(self):
        # Gym membership: 3 consecutive months, ~30 days gap, +-5% amount
        Expense.objects.create(
            user=self.user,
            date=datetime.date(2026, 7, 5),
            amount=Decimal('1500.00'),
            category='bills',
            description='Gold Gym Koramangala'
        )
        Expense.objects.create(
            user=self.user,
            date=datetime.date(2026, 8, 4),
            amount=Decimal('1500.00'),
            category='bills',
            description='Gold Gym Koramangala'
        )
        Expense.objects.create(
            user=self.user,
            date=datetime.date(2026, 9, 3),
            amount=Decimal('1500.00'),
            category='bills',
            description='Gold Gym Koramangala'
        )

        res = SubscriptionService.detect_subscriptions(self.user)
        subs = [s for s in res['subscriptions'] if 'Gold Gym' in s['merchant_name']]
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0]['monthly_amount'], Decimal('1500.00'))
        self.assertEqual(subs[0]['billing_cycle'], 'Monthly')
        self.assertEqual(subs[0]['occurrences'], 3)

    def test_random_food_orders_not_detected_as_subscription(self):
        # Swiggy multiple orders in a month with varying amounts and random dates
        Expense.objects.create(user=self.user, date=datetime.date(2026, 8, 1), amount=Decimal('350.00'), category='food', description='Swiggy')
        Expense.objects.create(user=self.user, date=datetime.date(2026, 8, 5), amount=Decimal('420.00'), category='food', description='Swiggy')
        Expense.objects.create(user=self.user, date=datetime.date(2026, 8, 12), amount=Decimal('180.00'), category='food', description='Swiggy')
        Expense.objects.create(user=self.user, date=datetime.date(2026, 9, 2), amount=Decimal('550.00'), category='food', description='Swiggy')

        res = SubscriptionService.detect_subscriptions(self.user)
        swiggy_subs = [s for s in res['subscriptions'] if 'Swiggy' in s['merchant_name']]
        # Random Swiggy orders should NOT be counted as a subscription!
        self.assertEqual(len(swiggy_subs), 0)

    def test_subscription_views(self):
        # Add a known subscription
        Expense.objects.create(
            user=self.user,
            date=datetime.date(2026, 9, 1),
            amount=Decimal('199.00'),
            category='entertainment',
            description='Spotify India'
        )

        # List view
        response = self.client.get(reverse('subscription-list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Spotify')
        self.assertContains(response, '199.00')

        # API view
        api_res = self.client.get(reverse('api-subscriptions:subscriptions'))
        self.assertEqual(api_res.status_code, 200)
        self.assertEqual(len(api_res.data['subscriptions']), 1)

    def test_known_keywords_match_whole_words_only(self):
        Expense.objects.create(user=self.user, date=datetime.date(2026, 9, 1), amount=Decimal('500.00'), category='shopping', description='Vivek Sharma')
        Expense.objects.create(user=self.user, date=datetime.date(2026, 9, 2), amount=Decimal('300.00'), category='shopping', description='Ravi Kumar')
        Expense.objects.create(user=self.user, date=datetime.date(2026, 9, 3), amount=Decimal('800.00'), category='shopping', description='Primer Paint Store')
        Expense.objects.create(user=self.user, date=datetime.date(2026, 9, 4), amount=Decimal('120.00'), category='food', description='Pineapple Juice')

        res = SubscriptionService.detect_subscriptions(self.user)
        self.assertEqual(res['subscriptions'], [])

    def test_detect_subscriptions_respects_month_filter(self):
        Expense.objects.create(user=self.user, date=datetime.date(2026, 8, 1), amount=Decimal('649.00'), category='entertainment', description='Netflix')
        Expense.objects.create(user=self.user, date=datetime.date(2026, 9, 1), amount=Decimal('649.00'), category='entertainment', description='Netflix')
        Expense.objects.create(user=self.user, date=datetime.date(2026, 8, 5), amount=Decimal('199.00'), category='entertainment', description='Spotify')

        res_sep = SubscriptionService.detect_subscriptions(self.user, month='2026-09')
        names_sep = [s['merchant_name'] for s in res_sep['subscriptions']]
        self.assertEqual(names_sep, ['Netflix'])

        res_aug = SubscriptionService.detect_subscriptions(self.user, month='2026-08')
        names_aug = {s['merchant_name'] for s in res_aug['subscriptions']}
        self.assertEqual(names_aug, {'Netflix', 'Spotify'})
