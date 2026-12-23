from decimal import Decimal, InvalidOperation

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import IntegrityError
from django.urls import reverse_lazy
from django.utils.dateparse import parse_date
from django.views.generic import CreateView, DeleteView, ListView, UpdateView
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import filters, permissions, serializers as drf_serializers, viewsets

from .forms import BudgetForm, ExpenseForm
from .models import Budget, Expense
from .serializers import BudgetSerializer, ExpenseSerializer
from .services import BudgetService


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
            OpenApiParameter('category', str, description='Filter by category (food, transport, shopping, bills, entertainment, other)'),
            OpenApiParameter('date_from', str, description='Start date (YYYY-MM-DD)'),
            OpenApiParameter('date_to', str, description='End date (YYYY-MM-DD)'),
            OpenApiParameter('min_amount', str, description='Minimum amount'),
            OpenApiParameter('max_amount', str, description='Maximum amount'),
            OpenApiParameter('search', str, description='Search description or raw bank narration'),
            OpenApiParameter('ordering', str, description='Sort by date, -date, amount, -amount, created_at, -created_at'),
        ]
    )
)
class ExpenseViewSet(viewsets.ModelViewSet):
    serializer_class = ExpenseSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['description', 'raw_description', 'category']
    ordering_fields = ['date', 'amount', 'created_at', 'id']
    ordering = ['-date', '-id']

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Expense.objects.none()
        qs = Expense.objects.filter(user=self.request.user)
        params = self.request.query_params

        category = params.get('category')
        if category:
            qs = qs.filter(category=category.strip().lower())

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


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter('category', str, description='Filter by category'),
            OpenApiParameter('search', str, description='Search by category'),
            OpenApiParameter('ordering', str, description='Sort by category or monthly_limit'),
        ]
    )
)
class BudgetViewSet(viewsets.ModelViewSet):
    serializer_class = BudgetSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['category']
    ordering_fields = ['category', 'monthly_limit', 'id']
    ordering = ['category', 'id']

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Budget.objects.none()
        qs = Budget.objects.filter(user=self.request.user)
        category = self.request.query_params.get('category')
        if category:
            qs = qs.filter(category=category.strip().lower())
        return qs

    def perform_create(self, serializer):
        try:
            serializer.save(user=self.request.user)
        except IntegrityError:
            raise drf_serializers.ValidationError({
                'category': 'You already have a budget set for this category.'
            })

    def perform_update(self, serializer):
        try:
            serializer.save()
        except IntegrityError:
            raise drf_serializers.ValidationError({
                'category': 'You already have a budget set for this category.'
            })


class ExpenseListView(LoginRequiredMixin, ListView):
    model = Expense
    template_name = 'expenses/expense_list.html'
    context_object_name = 'expenses'

    def get_queryset(self):
        return Expense.objects.filter(user=self.request.user).order_by('-date', '-id')


class ExpenseCreateView(LoginRequiredMixin, CreateView):
    model = Expense
    form_class = ExpenseForm
    template_name = 'expenses/expense_form.html'
    success_url = reverse_lazy('expense-list')

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)


class ExpenseUpdateView(LoginRequiredMixin, UpdateView):
    model = Expense
    form_class = ExpenseForm
    template_name = 'expenses/expense_form.html'
    success_url = reverse_lazy('expense-list')

    def get_queryset(self):
        return Expense.objects.filter(user=self.request.user)


class ExpenseDeleteView(LoginRequiredMixin, DeleteView):
    model = Expense
    template_name = 'expenses/expense_confirm_delete.html'
    success_url = reverse_lazy('expense-list')

    def get_queryset(self):
        return Expense.objects.filter(user=self.request.user)


class BudgetListView(LoginRequiredMixin, ListView):
    model = Budget
    template_name = 'expenses/budget_list.html'
    context_object_name = 'budgets'

    def get_queryset(self):
        return Budget.objects.filter(user=self.request.user).order_by('category', 'id')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['budget_analysis'] = BudgetService.get_budget_analysis(self.request.user)
        return context


class BudgetCreateView(LoginRequiredMixin, CreateView):
    model = Budget
    form_class = BudgetForm
    template_name = 'expenses/budget_form.html'
    success_url = reverse_lazy('budget-list')

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.user = self.request.user
        try:
            return super().form_valid(form)
        except IntegrityError:
            form.add_error('category', 'You already have a budget set for this category.')
            return self.form_invalid(form)


class BudgetUpdateView(LoginRequiredMixin, UpdateView):
    model = Budget
    form_class = BudgetForm
    template_name = 'expenses/budget_form.html'
    success_url = reverse_lazy('budget-list')

    def get_queryset(self):
        return Budget.objects.filter(user=self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except IntegrityError:
            form.add_error('category', 'You already have a budget set for this category.')
            return self.form_invalid(form)


class BudgetDeleteView(LoginRequiredMixin, DeleteView):
    model = Budget
    template_name = 'expenses/budget_confirm_delete.html'
    success_url = reverse_lazy('budget-list')

    def get_queryset(self):
        return Budget.objects.filter(user=self.request.user)
