from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from .services import AnalyticsService
from django.shortcuts import render
from django.contrib.auth.decorators import login_required


class DashboardAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        month = request.GET.get('month', 'all')
        data = AnalyticsService.get_dashboard_data(request.user, month=month)
        return Response(data)


class RecommendationAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        month = request.GET.get('month', 'all')
        recommendations = AnalyticsService.get_recommendations(request.user, month=month)
        return Response({"recommendations": recommendations})


@login_required
def dashboard_view(request):
    month = request.GET.get('month', 'all')
    data = AnalyticsService.get_dashboard_data(request.user, month=month)
    recommendations = AnalyticsService.get_recommendations(request.user, month=month, data=data)
    account_holder = request.user.name or request.user.email
    return render(request, 'dashboard.html', {
        'data': data,
        'recommendations': recommendations,
        'available_months': data.get('available_months', []),
        'selected_month': data.get('selected_month', 'all'),
        'selected_month_label': data.get('selected_month_label', 'All Time'),
        'account_holder': account_holder
    })
