from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


class Income(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='incomes')
    source = models.CharField(max_length=255)
    raw_source = models.TextField(blank=True, default='')
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    date = models.DateField()
    fingerprint = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-id']
        indexes = [
            models.Index(fields=['user', '-date'], name='inc_user_date_idx'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'fingerprint'],
                condition=Q(fingerprint__isnull=False),
                name='unique_user_income_fingerprint',
            ),
        ]

    def __str__(self):
        return f"{self.user} - {self.source} - {self.amount}"
