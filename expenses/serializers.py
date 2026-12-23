from decimal import Decimal

from rest_framework import serializers

from .models import Budget, Expense


class ExpenseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Expense
        fields = '__all__'
        read_only_fields = ('user', 'fingerprint', 'created_at')

    def validate_amount(self, value):
        if value <= Decimal('0.00'):
            raise serializers.ValidationError("Expense amount must be greater than zero.")
        return value


class BudgetSerializer(serializers.ModelSerializer):
    class Meta:
        model = Budget
        fields = '__all__'
        read_only_fields = ('user',)

    def validate_monthly_limit(self, value):
        if value < Decimal('0.00'):
            raise serializers.ValidationError("Budget limit cannot be negative.")
        return value

    def validate(self, attrs):
        request = self.context.get('request')
        user = getattr(request, 'user', None) or getattr(self.instance, 'user', None)
        category = attrs.get('category', getattr(self.instance, 'category', None))

        if user and user.is_authenticated and category:
            qs = Budget.objects.filter(user=user, category=category)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError({
                    'category': 'You already have a budget set for this category.'
                })
        return attrs
