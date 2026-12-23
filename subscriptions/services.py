from collections import defaultdict
import datetime
from decimal import Decimal
import re

from bank.services.categorizer import compile_keyword_pattern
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
    'vi': 'Vodafone Idea',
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

_KNOWN_SERVICE_PATTERNS = [
    (keyword, display_name, compile_keyword_pattern((keyword,)))
    for keyword, display_name in sorted(KNOWN_SERVICES.items(), key=lambda item: len(item[0]), reverse=True)
]


def _parse_month(month):
    if not month or month == 'all':
        return None
    parts = str(month).strip().split('-')
    if len(parts) != 2:
        raise ValueError("Invalid month format. Use YYYY-MM or 'all'.")
    year = int(parts[0])
    m_num = int(parts[1])
    datetime.date(year, m_num, 1)
    return (year, m_num)


class SubscriptionService:
    @staticmethod
    def normalize_merchant(description):
        d = (description or '').lower().strip()
        d = re.sub(r'^(?:upi[\s/-]|by[\s/-]|to[\s/-]|txn[\s/-]|transfer[\s/-])+', '', d).strip()
        d = re.sub(r'@[a-z0-9_-]+', '', d).strip()

        for _, display_name, pattern in _KNOWN_SERVICE_PATTERNS:
            if pattern.search(d):
                return display_name

        cleaned = re.sub(r'[^a-z0-9\s]', '', d)
        cleaned = ' '.join(cleaned.split())
        return cleaned.title() if cleaned else (description or 'Recurring Expense').title()

    @staticmethod
    def detect_subscriptions(user, month=None):
        """
        Detect recurring subscriptions across the user's expense history using whole-word
        keyword matching for known services and a 3-month cadence/variance rule otherwise.
        When `month` ('YYYY-MM') is provided, returns only subscriptions active in that month.
        """
        target_ym = None
        if month and month != 'all':
            try:
                target_ym = _parse_month(month)
            except (ValueError, TypeError):
                target_ym = None

        all_expenses = list(Expense.objects.filter(user=user).order_by('date', 'id'))
        if not all_expenses:
            return {'subscriptions': [], 'total_monthly_cost': Decimal('0.00')}

        groups = defaultdict(list)
        for exp in all_expenses:
            merchant = SubscriptionService.normalize_merchant(exp.description)
            groups[merchant].append(exp)

        subscriptions = []

        for merchant, exps in groups.items():
            exps.sort(key=lambda x: x.date)
            dates = [x.date for x in exps]
            distinct_months = {(d.year, d.month) for d in dates}

            if target_ym and target_ym not in distinct_months:
                continue

            count = len(exps)
            amounts = [x.amount for x in exps]
            mean_amt = sum(amounts) / Decimal(str(count))
            last_exp = exps[-1]
            last_date = last_exp.date

            is_known = any(
                pattern.search(merchant) or any(pattern.search(e.description or '') for e in exps)
                for _, _, pattern in _KNOWN_SERVICE_PATTERNS
            )

            intervals = [(dates[i] - dates[i - 1]).days for i in range(1, count)]
            avg_gap = (sum(intervals) / len(intervals)) if intervals else 30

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
                is_sub = True
            elif len(distinct_months) >= 3:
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
                    'raw_description': getattr(last_exp, 'raw_description', '') or last_exp.description,
                })

        subscriptions.sort(key=lambda x: x['monthly_amount'], reverse=True)
        total_monthly_cost = round(
            sum((s['monthly_amount'] for s in subscriptions), Decimal('0.00')),
            2,
        )

        return {
            'subscriptions': subscriptions,
            'total_monthly_cost': total_monthly_cost,
        }
