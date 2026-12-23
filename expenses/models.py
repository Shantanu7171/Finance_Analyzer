from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


class Expense(models.Model):
    CATEGORY_CHOICES = [
        ('food', 'Food'),
        ('transport', 'Transport'),
        ('shopping', 'Shopping'),
        ('bills', 'Bills'),
        ('entertainment', 'Entertainment'),
        ('other', 'Other'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='expenses')
    category = models.CharField(max_length=50, choices=CATEGORY_CHOICES, default='other')
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    date = models.DateField()
    description = models.TextField(blank=True)
    raw_description = models.TextField(blank=True, default='')
    fingerprint = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-id']
        indexes = [
            models.Index(fields=['user', '-date'], name='exp_user_date_idx'),
            models.Index(fields=['user', 'category', 'date'], name='exp_user_cat_date_idx'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'fingerprint'],
                condition=Q(fingerprint__isnull=False),
                name='unique_user_expense_fingerprint',
            ),
        ]

    def __str__(self):
        return f"{self.user} - {self.category} - {self.amount}"


class Budget(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='budgets')
    category = models.CharField(max_length=50, choices=Expense.CATEGORY_CHOICES)
    monthly_limit = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00'))],
    )

    class Meta:
        ordering = ['category', 'id']
        constraints = [
            models.UniqueConstraint(fields=['user', 'category'], name='unique_user_budget_category'),
        ]

    def __str__(self):
        return f"{self.user} - {self.category} Budget: {self.monthly_limit}"
