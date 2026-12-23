import datetime
from decimal import Decimal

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
        'other': 'bi-three-dots',
    }

    @classmethod
    def ensure_default_budgets(cls, user):
        """Explicit helper to seed starter budgets for a user if desired (never called during GET reads)."""
        if not Budget.objects.filter(user=user).exists():
            for cat, limit in cls.DEFAULT_STARTER_BUDGETS:
                Budget.objects.get_or_create(
                    user=user,
                    category=cat,
                    defaults={'monthly_limit': limit},
                )

    @classmethod
    def get_budget_analysis(cls, user, month=None):
        """
        Read-only budget analysis comparing budget limits against spending.
        Uses a single GROUP BY query instead of one aggregate query per budget category.
        """
        year = None
        m_num = None
        month_label = "All Time"

        if month and month != 'all':
            try:
                parts = str(month).split('-')
                if len(parts) != 2:
                    raise ValueError('Invalid month format')
                year = int(parts[0])
                m_num = int(parts[1])
                d_obj = datetime.date(year, m_num, 1)
                month_label = d_obj.strftime('%B %Y')
            except (ValueError, TypeError):
                year = None
                m_num = None
                month_label = "All Time"

        budgets = list(Budget.objects.filter(user=user).order_by('category', 'id'))

        exp_qs = Expense.objects.filter(user=user)
        if year and m_num:
            exp_qs = exp_qs.filter(date__year=year, date__month=m_num)

        # Single GROUP BY query to eliminate N+1 budget aggregation queries
        spent_by_category = {
            row['category']: round(Decimal(str(row['total'] or '0.00')), 2)
            for row in exp_qs.values('category').annotate(total=Sum('amount'))
        }

        items = []
        total_budget = Decimal('0.00')
        total_spent = Decimal('0.00')
        total_overspent = Decimal('0.00')

        for b in budgets:
            limit = round(Decimal(str(b.monthly_limit)), 2)
            total_budget += limit

            spent = spent_by_category.get(b.category, Decimal('0.00'))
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

        status_priority = {'over': 0, 'warning': 1, 'safe': 2}
        items.sort(key=lambda x: (status_priority.get(x['status'], 3), -x['percentage']))

        total_remaining = max(total_budget - total_spent, Decimal('0.00'))
        overall_percentage = (
            round((total_spent / total_budget) * Decimal('100.00'), 1)
            if total_budget > Decimal('0.00')
            else Decimal('0.0')
        )
        overall_progress_pct = min(float(overall_percentage), 100.0)

        over_categories = [it for it in items if it['is_over']]
        warning_categories = [it for it in items if it['is_warning']]
        safe_categories = [it for it in items if it['status'] == 'safe']

        over_count = len(over_categories)
        warning_count = len(warning_categories)
        has_overbudget = over_count > 0

        if has_overbudget:
            names_str = ', '.join(it['category_name'] for it in over_categories)
            alert_message = (
                f"Over-Budget Alert: You have exceeded your limit in {names_str} "
                f"by ₹{total_overspent:,.2f} ({overall_percentage}% of total budget used)! "
                f"Review expenses to protect your savings."
            )
            overall_status = 'over'
            overall_color = 'danger'
        elif warning_count > 0:
            names_str = ', '.join(it['category_name'] for it in warning_categories)
            alert_message = (
                f"Budget Caution: {names_str} is nearing the 80% limit. "
                f"Keep an eye on non-essential spending."
            )
            overall_status = 'warning'
            overall_color = 'warning'
        elif not items:
            alert_message = "No budgets configured yet. Set category limits to track spending health."
            overall_status = 'safe'
            overall_color = 'success'
        else:
            alert_message = "All Spending on Track: Your expenses are well within budget limits."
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
            'has_overbudget': has_overbudget,
            'has_alerts': has_overbudget or warning_count > 0,
            'alert_message': alert_message,
            'overall_status': overall_status,
            'overall_color': overall_color,
            'month_label': month_label,
        }
