from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import render
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from expenses.models import Expense
from .services import SubscriptionService, _parse_month


class SubscriptionDetectionAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter('month', str, description="Optional month filter (YYYY-MM or 'all')"),
        ],
        responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        month = request.GET.get('month')
        if month and month != 'all':
            try:
                _parse_month(month)
            except (ValueError, TypeError):
                return Response(
                    {'error': "Invalid month format. Use YYYY-MM or 'all'."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        data = SubscriptionService.detect_subscriptions(request.user, month=month)
        return Response(data)


@login_required
def subscription_list_view(request):
    month = request.GET.get('month')
    data = SubscriptionService.detect_subscriptions(request.user, month=month)
    return render(request, 'subscriptions/subscription_list.html', {
        'subscriptions': data['subscriptions'],
        'total_monthly_cost': data['total_monthly_cost'],
    })


@login_required
def subscription_detail_view(request):
    desc = request.GET.get('description', '').strip()
    amount = request.GET.get('amount')
    category = request.GET.get('category')

    expenses = Expense.objects.filter(user=request.user)
    if desc:
        expenses = expenses.filter(Q(description__icontains=desc) | Q(raw_description__icontains=desc))
    if category:
        expenses = expenses.filter(category=category)

    expenses = expenses.order_by('-date', '-id')

    context = {
        'description': desc if desc else f"Recurring {category.title() if category else ''} Expense",
        'amount': amount,
        'category': category,
        'expenses': expenses,
    }
    return render(request, 'subscriptions/subscription_detail.html', context)
