from decimal import Decimal, InvalidOperation

from django.contrib.auth.mixins import LoginRequiredMixin
from django.urls import reverse_lazy
from django.utils.dateparse import parse_date
from django.views.generic import CreateView, DeleteView, ListView, UpdateView
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import filters, permissions, serializers as drf_serializers, viewsets

from .forms import IncomeForm
from .models import Income
from .serializers import IncomeSerializer


def _parse_decimal_param(value):
    if value is None or value == '':
        return None
    try:
        return Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        raise drf_serializers.ValidationError({'detail': 'Invalid numeric filter value.'})


def _parse_date_param(value, param_name):
    if not value:
        return None
    parsed = parse_date(value)
    if parsed is None:
        raise drf_serializers.ValidationError({param_name: 'Use YYYY-MM-DD date format.'})
    return parsed


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter('date_from', str, description='Start date (YYYY-MM-DD)'),
            OpenApiParameter('date_to', str, description='End date (YYYY-MM-DD)'),
            OpenApiParameter('min_amount', str, description='Minimum amount'),
            OpenApiParameter('max_amount', str, description='Maximum amount'),
            OpenApiParameter('search', str, description='Search source or raw bank narration'),
            OpenApiParameter('ordering', str, description='Sort by date, -date, amount, -amount, created_at, -created_at'),
        ]
    )
)
class IncomeViewSet(viewsets.ModelViewSet):
    serializer_class = IncomeSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['source', 'raw_source']
    ordering_fields = ['date', 'amount', 'created_at', 'id']
    ordering = ['-date', '-id']

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Income.objects.none()
        qs = Income.objects.filter(user=self.request.user)
        params = self.request.query_params

        date_from = _parse_date_param(params.get('date_from'), 'date_from')
        if date_from:
            qs = qs.filter(date__gte=date_from)

        date_to = _parse_date_param(params.get('date_to'), 'date_to')
        if date_to:
            qs = qs.filter(date__lte=date_to)

        min_amount = _parse_decimal_param(params.get('min_amount'))
        if min_amount is not None:
            qs = qs.filter(amount__gte=min_amount)

        max_amount = _parse_decimal_param(params.get('max_amount'))
        if max_amount is not None:
            qs = qs.filter(amount__lte=max_amount)

        return qs

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class IncomeListView(LoginRequiredMixin, ListView):
    model = Income
    template_name = 'income/income_list.html'
    context_object_name = 'incomes'

    def get_queryset(self):
        return Income.objects.filter(user=self.request.user).order_by('-date', '-id')


class IncomeCreateView(LoginRequiredMixin, CreateView):
    model = Income
    form_class = IncomeForm
    template_name = 'income/income_form.html'
    success_url = reverse_lazy('income-list')

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)


class IncomeUpdateView(LoginRequiredMixin, UpdateView):
    model = Income
    form_class = IncomeForm
    template_name = 'income/income_form.html'
    success_url = reverse_lazy('income-list')

    def get_queryset(self):
        return Income.objects.filter(user=self.request.user)


class IncomeDeleteView(LoginRequiredMixin, DeleteView):
    model = Income
    template_name = 'income/income_confirm_delete.html'
    success_url = reverse_lazy('income-list')

    def get_queryset(self):
        return Income.objects.filter(user=self.request.user)
