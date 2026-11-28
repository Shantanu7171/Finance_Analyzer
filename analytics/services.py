from decimal import Decimal
import datetime
from django.db.models import Sum
from income.models import Income
from expenses.models import Expense
from subscriptions.services import SubscriptionService


class AnalyticsService:
    @staticmethod
    def get_available_months(user):
        """
        Dynamically discovers all available transaction months from the user's data.
        Returns sorted list of dicts: [{'value': '2026-10', 'label': 'Oct 2026', 'full_label': 'October 2026'}, ...]
        """
        income_dates = list(Income.objects.filter(user=user).values_list('date', flat=True))
        expense_dates = list(Expense.objects.filter(user=user).values_list('date', flat=True))

        month_set = set()
        for d in income_dates:
            if d:
                month_set.add((d.year, d.month))
        for d in expense_dates:
            if d:
                month_set.add((d.year, d.month))

        sorted_months = sorted(list(month_set), reverse=True)

        months_list = []
        for year, month in sorted_months:
            d_obj = datetime.date(year, month, 1)
            months_list.append({
                'value': f"{year:04d}-{month:02d}",
                'label': d_obj.strftime('%b %Y'),
                'full_label': d_obj.strftime('%B %Y'),
                'year': year,
                'month': month
            })
        return months_list

    @staticmethod
    def get_dashboard_data(user, month=None):
        """
        Fetches all dashboard metrics with monthly filtering support:
        - Total Income (sum of all credits/deposits)
        - Total Expenses (sum of all debits)
        - Net Savings (Income - Expense)
        - Savings Rate
        - Category Breakdown
        - Transactions list with Clean Full Name and raw bank narration
        - Subscriptions summary
        """
        available_months = AnalyticsService.get_available_months(user)

        income_qs = Income.objects.filter(user=user)
        expense_qs = Expense.objects.filter(user=user)

        selected_month = month or 'all'
        selected_month_label = "All Time"

        if selected_month and selected_month != 'all':
            try:
                parts = selected_month.split('-')
                year = int(parts[0])
                m_num = int(parts[1])
                income_qs = income_qs.filter(date__year=year, date__month=m_num)
                expense_qs = expense_qs.filter(date__year=year, date__month=m_num)
                d_obj = datetime.date(year, m_num, 1)
                selected_month_label = d_obj.strftime('%B %Y')
            except Exception:
                selected_month = 'all'

        # 1. Total Income
        income_agg = income_qs.aggregate(total=Sum('amount'))
        total_income = round(Decimal(str(income_agg['total'] or '0.00')), 2)

        # 2. Total Expenses
        expense_agg = expense_qs.aggregate(total=Sum('amount'))
        total_expenses = round(Decimal(str(expense_agg['total'] or '0.00')), 2)

        # 3. Net Savings = Income - Expense
        savings = round(total_income - total_expenses, 2)

        # 4. Savings Rate
        savings_rate = Decimal('0.00')
        if total_income > Decimal('0.00'):
            savings_rate = round((savings / total_income) * Decimal('100.00'), 2)

        # 5. Category Breakdown
        breakdown_qs = expense_qs.values('category').annotate(
            total=Sum('amount')
        ).order_by('-total')
        breakdown = []
        for item in breakdown_qs:
            breakdown.append({
                'category': item['category'],
                'total': round(Decimal(str(item['total'])), 2)
            })

        # 6. Transactions list (combines Income & Expenses for selected period)
        transactions = []
        for inc in income_qs.order_by('-date', '-id')[:60]:
            transactions.append({
                'id': f"inc-{inc.id}",
                'raw_id': inc.id,
                'date': inc.date,
                'name': inc.source,
                'raw_description': getattr(inc, 'raw_source', '') or inc.source,
                'type': 'income',
                'category': 'Income',
                'account_holder': user.name or user.email,
                'amount': round(Decimal(str(inc.amount)), 2),
            })
        for exp in expense_qs.order_by('-date', '-id')[:60]:
            transactions.append({
                'id': f"exp-{exp.id}",
                'raw_id': exp.id,
                'date': exp.date,
                'name': exp.description,
                'raw_description': getattr(exp, 'raw_description', '') or exp.description,
                'type': 'expense',
                'category': exp.get_category_display(),
                'account_holder': user.name or user.email,
                'amount': round(Decimal(str(exp.amount)), 2),
            })

        # Sort transactions by date descending
        transactions.sort(key=lambda t: (t['date'], t['id']), reverse=True)
        transactions = transactions[:40]

        # 7. Subscriptions
        sub_data = SubscriptionService.detect_subscriptions(user, month=selected_month)
        total_sub_cost = round(Decimal(str(sub_data.get('total_monthly_cost', '0.00'))), 2)

        # 8. Budget Health Analysis
        from expenses.services import BudgetService
        budget_analysis = BudgetService.get_budget_analysis(user, month=selected_month)

        return {
            'total_income': total_income,
            'total_expenses': total_expenses,
            'savings': savings,
            'savings_rate': savings_rate,
            'expense_breakdown': breakdown,
            'available_months': available_months,
            'selected_month': selected_month,
            'selected_month_label': selected_month_label,
            'transactions': transactions,
            'subscriptions': sub_data.get('subscriptions', []),
            'total_monthly_subscription_cost': total_sub_cost,
            'budget_analysis': budget_analysis
        }

    @staticmethod
    def get_recommendations(user, month=None, data=None):
        if data is None:
            data = AnalyticsService.get_dashboard_data(user, month=month)
        total_income = data['total_income']
        savings = data['savings']
        savings_rate = data['savings_rate']
        expense_breakdown = data['expense_breakdown']

        recommendations = []

        if total_income == Decimal('0.00'):
            recommendations.append("No recorded income for this period. Upload statements or add income to analyze savings.")
            return recommendations

        if savings < Decimal('0.00'):
            recommendations.append(f"Expenses exceeded income by ₹{abs(savings):.2f} in this period. Review discretionary spending.")
        elif savings_rate < Decimal('20.00'):
            recommendations.append(f"Your savings rate is {savings_rate:.2f}%. Target at least 20% savings for financial security.")
        else:
            recommendations.append(f"Excellent! You saved ₹{savings:.2f} ({savings_rate:.2f}% of your income) this period.")

        for expense in expense_breakdown:
            category = expense['category']
            amount = expense['total']
            percentage = (amount / total_income) * Decimal('100.00')

            if category == 'food' and percentage > Decimal('30.00'):
                recommendations.append(f"Food expenses are high ({round(percentage, 1)}% of income). Cooking more at home can help save.")
            elif category == 'entertainment' and percentage > Decimal('15.00'):
                recommendations.append(f"Entertainment is {round(percentage, 1)}% of income. Look for bundled or lower-tier subscriptions.")
            elif category == 'shopping' and percentage > Decimal('20.00'):
                recommendations.append(f"Shopping accounts for {round(percentage, 1)}% of income. Consider a cooling-off period before non-essential purchases.")

        if not recommendations:
            recommendations.append("Great job! Your spending is well-balanced and within healthy limits.")

        return recommendations
