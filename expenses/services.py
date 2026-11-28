from decimal import Decimal
import datetime
from django.db.models import Sum
from .models import Budget, Expense


class BudgetService:
    DEFAULT_STARTER_BUDGETS = [
        ('shopping', Decimal('3000.00')),
        ('food', Decimal('2500.00')),
        ('bills', Decimal('1500.00')),
        ('transport', Decimal('1000.00')),
        ('entertainment', Decimal('1000.00')),
    ]

    CATEGORY_ICONS = {
        'shopping': 'bi-bag-check',
        'food': 'bi-egg-fried',
        'bills': 'bi-receipt',
        'transport': 'bi-car-front',
        'entertainment': 'bi-controller',
    }

    @classmethod
    def ensure_default_budgets(cls, user):
        """Creates starter realistic budgets if user has none configured."""
        if not Budget.objects.filter(user=user).exists():
            for cat, limit in cls.DEFAULT_STARTER_BUDGETS:
                Budget.objects.get_or_create(
                    user=user,
                    category=cat,
                    defaults={'monthly_limit': limit}
                )

    @classmethod
    def get_budget_analysis(cls, user, month=None):
        """
        Analyzes user's monthly spending vs budget limits.
        Detects overspending, calculates remaining safe-to-spend amounts,
        progress percentages, and warning/critical alert statuses.
        """
        cls.ensure_default_budgets(user)

        # Determine target month filtering
        year = None
        m_num = None
        month_label = "Current Month"

        if month and month != 'all':
            try:
                parts = month.split('-')
                year = int(parts[0])
                m_num = int(parts[1])
                d_obj = datetime.date(year, m_num, 1)
                month_label = d_obj.strftime('%B %Y')
            except Exception:
                year = None
                m_num = None
        else:
            # Fallback to latest transaction month or current calendar month
            latest_exp = Expense.objects.filter(user=user).order_by('-date').first()
            if latest_exp and latest_exp.date:
                year = latest_exp.date.year
                m_num = latest_exp.date.month
                month_label = latest_exp.date.strftime('%B %Y')
            else:
                now = datetime.date.today()
                year = now.year
                m_num = now.month
                month_label = now.strftime('%B %Y')

        budgets = Budget.objects.filter(user=user)
        items = []

        total_budget = Decimal('0.00')
        total_spent = Decimal('0.00')
        total_overspent = Decimal('0.00')

        for b in budgets:
            limit = round(Decimal(str(b.monthly_limit)), 2)
            total_budget += limit

            exp_qs = Expense.objects.filter(user=user, category=b.category)
            if year and m_num:
                exp_qs = exp_qs.filter(date__year=year, date__month=m_num)

            agg = exp_qs.aggregate(total=Sum('amount'))
            spent = round(Decimal(str(agg['total'] or '0.00')), 2)
            total_spent += spent

            remaining = max(limit - spent, Decimal('0.00'))
            over_amount = max(spent - limit, Decimal('0.00'))
            total_overspent += over_amount

            percentage = round((spent / limit) * Decimal('100.00'), 1) if limit > Decimal('0.00') else Decimal('0.0')
            progress_pct = min(float(percentage), 100.0)

            is_over = spent > limit
            is_warning = (percentage >= Decimal('80.0')) and not is_over

            if is_over:
                status = 'over'
                color = 'danger'
                badge_text = f"Exceeded by ₹{over_amount:,.2f}"
            elif is_warning:
                status = 'warning'
                color = 'warning'
                badge_text = f"{percentage}% Used (Caution)"
            else:
                status = 'safe'
                color = 'success'
                badge_text = f"₹{remaining:,.2f} Left (Safe)"

            items.append({
                'id': b.id,
                'budget_id': b.id,
                'category': b.category,
                'category_name': b.get_category_display(),
                'icon': cls.CATEGORY_ICONS.get(b.category, 'bi-tag'),
                'limit': limit,
                'spent': spent,
                'remaining': remaining,
                'over_amount': over_amount,
                'percentage': percentage,
                'progress_pct': progress_pct,
                'is_over': is_over,
                'is_warning': is_warning,
                'status': status,
                'color': color,
                'badge_text': badge_text,
            })

        # Sort items: Over-budget first, then Warning, then Safe
        status_priority = {'over': 0, 'warning': 1, 'safe': 2}
        items.sort(key=lambda x: (status_priority.get(x['status'], 3), -x['percentage']))

        total_remaining = max(total_budget - total_spent, Decimal('0.00'))
        overall_percentage = round((total_spent / total_budget) * Decimal('100.00'), 1) if total_budget > Decimal('0.00') else Decimal('0.0')
        overall_progress_pct = min(float(overall_percentage), 100.0)

        over_categories = [it for it in items if it['is_over']]
        warning_categories = [it for it in items if it['is_warning']]
        safe_categories = [it for it in items if it['status'] == 'safe']

        over_count = len(over_categories)
        warning_count = len(warning_categories)

        if over_count > 0:
            names_str = ', '.join(it['category_name'] for it in over_categories)
            alert_message = f"Over-Budget Alert: You have exceeded your monthly limit in {names_str} by ₹{total_overspent:,.2f} ({over_categories[0]['percentage']}% used)! Review expenses to protect your savings."
            overall_status = 'over'
            overall_color = 'danger'
        elif warning_count > 0:
            names_str = ', '.join(it['category_name'] for it in warning_categories)
            alert_message = f"Budget Caution: {names_str} is nearing the 80% monthly limit. Keep an eye on non-essential spending."
            overall_status = 'warning'
            overall_color = 'warning'
        else:
            alert_message = "All Spending on Track: Your expenses are well within monthly budget limits."
            overall_status = 'safe'
            overall_color = 'success'

        return {
            'items': items,
            'total_budget': total_budget,
            'total_spent': total_spent,
            'total_remaining': total_remaining,
            'total_overspent': total_overspent,
            'overall_percentage': overall_percentage,
            'overall_progress_pct': overall_progress_pct,
            'over_count': over_count,
            'warning_count': warning_count,
            'safe_count': len(safe_categories),
            'has_alerts': over_count > 0 or warning_count > 0,
            'alert_message': alert_message,
            'overall_status': overall_status,
            'overall_color': overall_color,
            'month_label': month_label,
        }
