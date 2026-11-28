from decimal import Decimal
import datetime
import re
from collections import defaultdict
from expenses.models import Expense

KNOWN_SERVICES = {
    'netflix': 'Netflix',
    'spotify': 'Spotify',
    'prime': 'Amazon Prime',
    'amazon prime': 'Amazon Prime',
    'hotstar': 'Disney+ Hotstar',
    'disney': 'Disney+ Hotstar',
    'youtube': 'YouTube Premium',
    'yt premium': 'YouTube Premium',
    'google one': 'Google One',
    'icloud': 'Apple iCloud',
    'apple': 'Apple Services',
    'jio': 'Jio Recharge',
    'airtel': 'Airtel Bill / Recharge',
    'vodafone': 'Vodafone Idea',
    'vi ': 'Vodafone Idea',
    'bsnl': 'BSNL',
    'tata play': 'Tata Play DTH',
    'dish tv': 'Dish TV',
    'act fibernet': 'ACT Fibernet',
    'hathway': 'Hathway Broadband',
    'sonyliv': 'SonyLIV',
    'zee5': 'Zee5',
    'chatgpt': 'ChatGPT Plus',
    'openai': 'OpenAI',
    'github': 'GitHub Copilot',
    'coursera': 'Coursera',
    'linkedin': 'LinkedIn Premium',
}


class SubscriptionService:
    @staticmethod
    def normalize_merchant(description):
        d = (description or '').lower().strip()
        d = re.sub(r'^(?:upi[\s/-]|by[\s/-]|to[\s/-]|txn[\s/-]|transfer[\s/-])+', '', d).strip()
        d = re.sub(r'@[a-z0-9_-]+', '', d).strip()

        # Check known services first
        for kw, display_name in KNOWN_SERVICES.items():
            if kw in d:
                return display_name

        # Clean non-alphanumeric chars but keep spaces
        cleaned = re.sub(r'[^a-z0-9\s]', '', d)
        cleaned = ' '.join(cleaned.split())
        return cleaned.title() if cleaned else (description or 'Recurring Expense').title()

    @staticmethod
    def detect_subscriptions(user, month=None):
        """
        Detects subscriptions with standard financial rules:
        - Known services (Netflix, Spotify, Prime, Hotstar, etc.) matched by keywords
        - Same merchant paid:
          a) in at least 3 distinct calendar months
          b) amounts within +-5% of mean
          c) periodic interval (monthly ~28-32 days, weekly ~7 days, yearly ~365 days)
        - Discards random 1-off transactions (Swiggy, Zomato, retail shopping).
        """
        all_expenses = list(Expense.objects.filter(user=user).order_by('date'))
        if not all_expenses:
            return {'subscriptions': [], 'total_monthly_cost': Decimal('0.00')}

        # Group expenses by normalized merchant name
        groups = defaultdict(list)
        for exp in all_expenses:
            merchant = SubscriptionService.normalize_merchant(exp.description)
            groups[merchant].append(exp)

        subscriptions = []

        for merchant, exps in groups.items():
            exps.sort(key=lambda x: x.date)
            count = len(exps)
            amounts = [x.amount for x in exps]
            mean_amt = sum(amounts) / Decimal(str(count))
            dates = [x.date for x in exps]
            distinct_months = {(d.year, d.month) for d in dates}
            last_exp = exps[-1]
            last_date = last_exp.date

            # Check if known subscription service
            is_known = False
            for kw in KNOWN_SERVICES.keys():
                if kw in merchant.lower() or any(kw in e.description.lower() for e in exps):
                    is_known = True
                    break

            # Calculate intervals
            intervals = []
            for i in range(1, count):
                gap = (dates[i] - dates[i-1]).days
                intervals.append(gap)
            avg_gap = (sum(intervals) / len(intervals)) if intervals else 30

            # Determine billing cycle
            if 5 <= avg_gap <= 9:
                cycle = 'Weekly'
                cycle_days = 7
                monthly_equiv = mean_amt * Decimal('4.33')
            elif 340 <= avg_gap <= 380:
                cycle = 'Yearly'
                cycle_days = 365
                monthly_equiv = mean_amt / Decimal('12')
            else:
                cycle = 'Monthly'
                cycle_days = 30
                monthly_equiv = mean_amt

            is_sub = False
            if is_known:
                # Known service: even 1 or 2 occurrences qualify
                is_sub = True
            else:
                # Standard Rule for general recurring payments:
                # 1. At least 3 distinct calendar months
                # 2. Amounts within +-5% tolerance
                # 3. Periodic interval (monthly 25-35 days, weekly 5-9 days, or yearly)
                if len(distinct_months) >= 3:
                    tolerance = Decimal('0.05') * mean_amt
                    within_tolerance = sum(1 for a in amounts if abs(a - mean_amt) <= tolerance)
                    if (within_tolerance / count) >= 0.75:
                        if (22 <= avg_gap <= 38) or (5 <= avg_gap <= 9) or (340 <= avg_gap <= 380):
                            is_sub = True

            if is_sub:
                next_date = last_date + datetime.timedelta(days=cycle_days)
                subscriptions.append({
                    'name': merchant,
                    'merchant_name': merchant,
                    'amount': round(monthly_equiv, 2),
                    'actual_amount': round(mean_amt, 2),
                    'monthly_amount': round(monthly_equiv, 2),
                    'billing_cycle': cycle,
                    'last_payment_date': last_date,
                    'next_expected_date': next_date,
                    'occurrences': count,
                    'category': last_exp.category,
                    'raw_description': getattr(last_exp, 'raw_description', '') or last_exp.description
                })

        # Sort subscriptions by monthly cost descending
        subscriptions.sort(key=lambda x: x['monthly_amount'], reverse=True)
        total_monthly_cost = sum(s['monthly_amount'] for s in subscriptions)

        return {
            'subscriptions': subscriptions,
            'total_monthly_cost': total_monthly_cost
        }
