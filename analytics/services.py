import datetime
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import TruncMonth

from expenses.models import Expense
from expenses.services import BudgetService
from income.models import Income
from subscriptions.services import SubscriptionService


def parse_month_param(month):
    """
    Validate a month filter string.
    Returns ('all', None, None, 'All Time') for 'all'/empty, or
    ('YYYY-MM', year, month_num, 'Month YYYY') for valid months.
    Raises ValueError for invalid inputs such as '2026-13' or 'abc'.
    """
    if not month or str(month).strip().lower() == 'all':
        return 'all', None, None, 'All Time'

    raw = str(month).strip()
    parts = raw.split('-')
    if len(parts) != 2:
        raise ValueError("Invalid month format. Use YYYY-MM or 'all'.")
    year = int(parts[0])
    m_num = int(parts[1])
    if year < 1900 or year > 2100:
        raise ValueError("Year must be between 1900 and 2100.")
    d_obj = datetime.date(year, m_num, 1)
    return f"{year:04d}-{m_num:02d}", year, m_num, d_obj.strftime('%B %Y')


class AnalyticsService:
    @staticmethod
    def get_available_months(user):
        """
        Discover available transaction months using database-side TruncMonth aggregation
        instead of loading every transaction date into Python memory.
        """
        inc_months = (
            Income.objects.filter(user=user)
            .annotate(month_start=TruncMonth('date'))
            .values_list('month_start', flat=True)
            .distinct()
        )
        exp_months = (
            Expense.objects.filter(user=user)
            .annotate(month_start=TruncMonth('date'))
            .values_list('month_start', flat=True)
            .distinct()
        )

        month_set = set()
        for dt in inc_months:
            if dt:
                month_set.add((dt.year, dt.month))
        for dt in exp_months:
            if dt:
                month_set.add((dt.year, dt.month))

        sorted_months = sorted(month_set, reverse=True)
        return [
            {
                'value': f"{year:04d}-{month:02d}",
                'label': datetime.date(year, month, 1).strftime('%b %Y'),
                'full_label': datetime.date(year, month, 1).strftime('%B %Y'),
                'year': year,
                'month': month,
            }
            for year, month in sorted_months
        ]

    @staticmethod
    def get_dashboard_data(user, month=None):
        """
        Fetch dashboard metrics with validated monthly filtering, numeric-ID sorting,
        clamped savings rate for progress bars, and single-pass budget analysis.
        """
        available_months = AnalyticsService.get_available_months(user)

        income_qs = Income.objects.filter(user=user)
        expense_qs = Expense.objects.filter(user=user)

        try:
            selected_month, year, m_num, selected_month_label = parse_month_param(month)
        except (ValueError, TypeError):
            selected_month, year, m_num, selected_month_label = 'all', None, None, 'All Time'

        if year and m_num:
            income_qs = income_qs.filter(date__year=year, date__month=m_num)
            expense_qs = expense_qs.filter(date__year=year, date__month=m_num)

        income_agg = income_qs.aggregate(total=Sum('amount'))
        total_income = round(Decimal(str(income_agg['total'] or '0.00')), 2)

        expense_agg = expense_qs.aggregate(total=Sum('amount'))
        total_expenses = round(Decimal(str(expense_agg['total'] or '0.00')), 2)

        savings = round(total_income - total_expenses, 2)

        savings_rate = Decimal('0.00')
        if total_income > Decimal('0.00'):
            savings_rate = round((savings / total_income) * Decimal('100.00'), 2)
        savings_rate_clamped = max(Decimal('0.00'), min(savings_rate, Decimal('100.00')))

        breakdown_qs = expense_qs.values('category').annotate(total=Sum('amount')).order_by('-total')
        breakdown = [
            {'category': item['category'], 'total': round(Decimal(str(item['total'])), 2)}
            for item in breakdown_qs
        ]

        account_holder = user.name or user.email
        transactions = []
        for inc in income_qs.order_by('-date', '-id')[:40]:
            transactions.append({
                'id': f"inc-{inc.id}",
                'raw_id': inc.id,
                'date': inc.date,
                'name': inc.source,
                'raw_description': inc.raw_source or inc.source,
                'type': 'income',
                'category': 'Income',
                'account_holder': account_holder,
                'amount': round(Decimal(str(inc.amount)), 2),
            })
        for exp in expense_qs.order_by('-date', '-id')[:40]:
            transactions.append({
                'id': f"exp-{exp.id}",
                'raw_id': exp.id,
                'date': exp.date,
                'name': exp.description,
                'raw_description': exp.raw_description or exp.description,
                'type': 'expense',
                'category': exp.get_category_display(),
                'account_holder': account_holder,
                'amount': round(Decimal(str(exp.amount)), 2),
            })

        # Sort by date descending, then numeric primary key descending (avoids "9" > "10")
        transactions.sort(key=lambda t: (t['date'], t['raw_id'], t['type']), reverse=True)
        transactions = transactions[:40]

        sub_data = SubscriptionService.detect_subscriptions(user, month=selected_month)
        total_sub_cost = round(Decimal(str(sub_data.get('total_monthly_cost', '0.00'))), 2)

        budget_analysis = BudgetService.get_budget_analysis(user, month=selected_month)

        return {
            'total_income': total_income,
            'total_expenses': total_expenses,
            'savings': savings,
            'savings_rate': savings_rate,
            'savings_rate_clamped': savings_rate_clamped,
            'expense_breakdown': breakdown,
            'available_months': available_months,
            'selected_month': selected_month,
            'selected_month_label': selected_month_label,
            'transactions': transactions,
            'subscriptions': sub_data.get('subscriptions', []),
            'total_monthly_subscription_cost': total_sub_cost,
            'budget_analysis': budget_analysis,
        }

    @staticmethod
    def get_recommendations(user, month=None, data=None):
        if data is None:
            data = AnalyticsService.get_dashboard_data(user, month=month)
        total_income = data['total_income']
        savings = data['savings']
        savings_rate = data['savings_rate']
        expense_breakdown = data['expense_breakdown']

        if total_income == Decimal('0.00'):
            return ["No recorded income for this period. Upload statements or add income to analyze savings."]

        recommendations = []
        if savings < Decimal('0.00'):
            recommendations.append(
                f"Expenses exceeded income by ₹{abs(savings):.2f} in this period. Review discretionary spending."
            )
        elif savings_rate < Decimal('20.00'):
            recommendations.append(
                f"Your savings rate is {savings_rate:.2f}%. Target at least 20% savings for financial security."
            )
        else:
            recommendations.append(
                f"Excellent! You saved ₹{savings:.2f} ({savings_rate:.2f}% of your income) this period."
            )

        for expense in expense_breakdown:
            category = expense['category']
            amount = expense['total']
            percentage = (amount / total_income) * Decimal('100.00')

            if category == 'food' and percentage > Decimal('30.00'):
                recommendations.append(
                    f"Food expenses are high ({round(percentage, 1)}% of income). Cooking more at home can help save."
                )
            elif category == 'entertainment' and percentage > Decimal('15.00'):
                recommendations.append(
                    f"Entertainment is {round(percentage, 1)}% of income. Look for bundled or lower-tier subscriptions."
                )
            elif category == 'shopping' and percentage > Decimal('20.00'):
                recommendations.append(
                    f"Shopping accounts for {round(percentage, 1)}% of income. Consider a cooling-off period before non-essential purchases."
                )

        return recommendations
