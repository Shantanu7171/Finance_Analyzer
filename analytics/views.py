from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .services import AnalyticsService, parse_month_param


class DashboardAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter('month', str, description="Optional month filter (YYYY-MM or 'all')"),
        ],
        responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        month = request.GET.get('month', 'all')
        try:
            normalized_month, _, _, _ = parse_month_param(month)
        except (ValueError, TypeError) as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        data = AnalyticsService.get_dashboard_data(request.user, month=normalized_month)
        return Response(data)


class RecommendationAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter('month', str, description="Optional month filter (YYYY-MM or 'all')"),
        ],
        responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        month = request.GET.get('month', 'all')
        try:
            normalized_month, _, _, _ = parse_month_param(month)
        except (ValueError, TypeError) as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        recommendations = AnalyticsService.get_recommendations(request.user, month=normalized_month)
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
        'account_holder': account_holder,
    })
