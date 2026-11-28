from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from .services import SubscriptionService
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from expenses.models import Expense


class SubscriptionDetectionAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        month = request.GET.get('month')
        data = SubscriptionService.detect_subscriptions(request.user, month=month)
        return Response(data)


@login_required
def subscription_list_view(request):
    month = request.GET.get('month')
    data = SubscriptionService.detect_subscriptions(request.user, month=month)
    return render(request, 'subscriptions/subscription_list.html', {
        'subscriptions': data['subscriptions'],
        'total_monthly_cost': data['total_monthly_cost']
    })


@login_required
def subscription_detail_view(request):
    desc = request.GET.get('description', '')
    amount = request.GET.get('amount')
    category = request.GET.get('category')

    expenses = Expense.objects.filter(
        user=request.user
    )
    if desc:
        expenses = expenses.filter(description__icontains=desc) | expenses.filter(raw_description__icontains=desc)
    if category:
        expenses = expenses.filter(category=category)

    expenses = expenses.order_by('-date')

    context = {
        'description': desc if desc else f"Recurring {category.title() if category else ''} Expense",
        'amount': amount,
        'category': category,
        'expenses': expenses
    }
    return render(request, 'subscriptions/subscription_detail.html', context)
