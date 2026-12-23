import calendar
from decimal import Decimal
import io

from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from rest_framework import status
from rest_framework.authentication import BasicAuthentication, SessionAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from expenses.models import Expense
from income.models import Income
from subscriptions.services import SubscriptionService


class MonthlyReportAPIView(APIView):
    authentication_classes = [SessionAuthentication, BasicAuthentication, JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter('year', int, description='Report year (1900-2100)'),
            OpenApiParameter('month', int, description='Report month (1-12)'),
            OpenApiParameter('output_format', str, description="Output format: 'json' or 'pdf'"),
        ],
        responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        now = timezone.now()
        try:
            year = int(request.query_params.get('year', now.year))
            month = int(request.query_params.get('month', now.month))
        except (ValueError, TypeError):
            return Response(
                {'error': 'Year and month must be valid integers.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not (1900 <= year <= 2100):
            return Response(
                {'error': 'Year must be between 1900 and 2100.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not (1 <= month <= 12):
            return Response(
                {'error': 'Month must be between 1 and 12.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = request.user

        income_agg = Income.objects.filter(
            user=user, date__year=year, date__month=month
        ).aggregate(total=Sum('amount'))
        total_income = round(Decimal(str(income_agg['total'] or '0.00')), 2)

        expense_qs = Expense.objects.filter(user=user, date__year=year, date__month=month)
        expense_agg = expense_qs.aggregate(total=Sum('amount'))
        total_expenses = round(Decimal(str(expense_agg['total'] or '0.00')), 2)

        savings = round(total_income - total_expenses, 2)

        breakdown = list(expense_qs.values('category').annotate(total=Sum('amount')).order_by('-total'))
        top_category = breakdown[0]['category'] if breakdown else 'None'
        top_category_amount = round(Decimal(str(breakdown[0]['total'])), 2) if breakdown else Decimal('0.00')

        # SubscriptionService now strictly filters to subscriptions active in the requested month
        monthly_subs_data = SubscriptionService.detect_subscriptions(user, month=f"{year:04d}-{month:02d}")
        monthly_subs = monthly_subs_data.get('subscriptions', [])
        sub_total = round(Decimal(str(monthly_subs_data.get('total_monthly_cost', '0.00'))), 2)

        top_category_display = (top_category or 'None').title()
        month_name = calendar.month_name[month]

        data = {
            'year': year,
            'month': month,
            'month_name': month_name,
            'total_income': f"{total_income:.2f}",
            'total_expenses': f"{total_expenses:.2f}",
            'savings': f"{savings:.2f}",
            'top_spending_category': top_category_display,
            'top_spending_amount': f"{top_category_amount:.2f}",
            'category_breakdown': [
                {'category': item['category'].title(), 'total': f"{Decimal(str(item['total'])):.2f}"}
                for item in breakdown
            ],
            'subscriptions': monthly_subs,
            'subscription_total': f"{sub_total:.2f}",
        }

        export_format = request.query_params.get('output_format', 'json').strip().lower()
        if export_format == 'pdf':
            return self.generate_pdf(data, user)

        return Response(data)

    def generate_pdf(self, data, user):
        buffer = io.BytesIO()
        p = canvas.Canvas(buffer, pagesize=letter)
        width, height = letter

        total_income = Decimal(data['total_income'])
        total_expenses = Decimal(data['total_expenses'])
        savings_val = Decimal(data['savings'])
        top_amount = Decimal(data['top_spending_amount'])
        sub_total = Decimal(data['subscription_total'])

        # 1. Header Banner
        p.setFillColorRGB(0.06, 0.09, 0.16)
        p.rect(0, height - 100, width, 100, fill=1, stroke=0)

        p.setFillColorRGB(0.95, 0.96, 0.98)
        p.setFont("Helvetica-Bold", 20)
        p.drawString(54, height - 50, "FINANCE AI")
        p.setFont("Helvetica", 12)
        p.setFillColorRGB(0.65, 0.72, 0.82)
        p.drawString(54, height - 72, f"Monthly Financial Report - {data['month_name']} {data['year']}")

        p.setFont("Helvetica", 10)
        p.drawRightString(width - 54, height - 50, f"Account: {user.email}")
        user_name = getattr(user, 'name', '') or ''
        if user_name:
            p.drawRightString(width - 54, height - 68, f"Name: {user_name[:40]}")

        y = height - 130

        # 2. Summary Cards
        card_w = (width - 108 - 24) / 3
        card_h = 70

        p.setFillColorRGB(0.12, 0.15, 0.22)
        p.roundRect(54, y - card_h, card_w, card_h, 6, fill=1, stroke=0)
        p.setFillColorRGB(0.2, 0.8, 0.4)
        p.setFont("Helvetica-Bold", 9)
        p.drawString(64, y - 20, "TOTAL INCOME")
        p.setFont("Helvetica-Bold", 14)
        p.drawString(64, y - 46, f"Rs. {total_income:,.2f}")

        p.setFillColorRGB(0.12, 0.15, 0.22)
        p.roundRect(54 + card_w + 12, y - card_h, card_w, card_h, 6, fill=1, stroke=0)
        p.setFillColorRGB(0.95, 0.35, 0.35)
        p.setFont("Helvetica-Bold", 9)
        p.drawString(64 + card_w + 12, y - 20, "TOTAL EXPENSES")
        p.setFont("Helvetica-Bold", 14)
        p.drawString(64 + card_w + 12, y - 46, f"Rs. {total_expenses:,.2f}")

        p.setFillColorRGB(0.12, 0.15, 0.22)
        p.roundRect(54 + (card_w + 12) * 2, y - card_h, card_w, card_h, 6, fill=1, stroke=0)
        if savings_val >= Decimal('0.00'):
            p.setFillColorRGB(0.3, 0.6, 1.0)
        else:
            p.setFillColorRGB(0.95, 0.35, 0.35)
        p.setFont("Helvetica-Bold", 9)
        p.drawString(64 + (card_w + 12) * 2, y - 20, "NET SAVINGS")
        p.setFont("Helvetica-Bold", 14)
        p.drawString(64 + (card_w + 12) * 2, y - 46, f"Rs. {savings_val:,.2f}")

        y -= (card_h + 30)

        # 3. Top Spending Category
        p.setFillColorRGB(0.15, 0.18, 0.26)
        p.roundRect(54, y - 45, width - 108, 45, 6, fill=1, stroke=0)
        p.setFillColorRGB(0.95, 0.96, 0.98)
        p.setFont("Helvetica-Bold", 11)
        p.drawString(68, y - 22, f"Top Spending Category: {data['top_spending_category']}")
        p.setFont("Helvetica", 11)
        p.setFillColorRGB(0.95, 0.75, 0.3)
        p.drawRightString(width - 68, y - 22, f"Rs. {top_amount:,.2f}")

        y -= 65

        # 4. Category Breakdown
        p.setFillColorRGB(0.2, 0.25, 0.35)
        p.setFont("Helvetica-Bold", 12)
        p.drawString(54, y, "Expense Breakdown by Category")
        y -= 15
        p.setStrokeColorRGB(0.3, 0.35, 0.45)
        p.setLineWidth(0.8)
        p.line(54, y, width - 54, y)
        y -= 18

        breakdown = data.get('category_breakdown', [])
        if breakdown:
            p.setFont("Helvetica", 10)
            for item in breakdown[:7]:
                p.setFillColorRGB(0.3, 0.35, 0.45)
                p.drawString(60, y, f"- {item['category']}")
                p.setFillColorRGB(0.1, 0.1, 0.15)
                p.drawRightString(width - 60, y, f"Rs. {Decimal(item['total']):,.2f}")
                y -= 18
        else:
            p.setFont("Helvetica-Oblique", 10)
            p.setFillColorRGB(0.5, 0.5, 0.6)
            p.drawString(60, y, "No expense transactions recorded for this month.")
            y -= 18

        y -= 15

        # 5. Detected Subscriptions
        p.setFillColorRGB(0.2, 0.25, 0.35)
        p.setFont("Helvetica-Bold", 12)
        p.drawString(54, y, "Recurring Subscriptions Active in Period")
        y -= 15
        p.setStrokeColorRGB(0.3, 0.35, 0.45)
        p.setLineWidth(0.8)
        p.line(54, y, width - 54, y)
        y -= 18

        subs = data.get('subscriptions', [])
        if subs:
            p.setFont("Helvetica", 10)
            for sub in subs[:6]:
                sub_name = (sub.get('name') or sub.get('merchant_name') or 'Service')[:35]
                sub_amt = Decimal(str(sub.get('monthly_amount', sub.get('amount', '0.00'))))
                sub_cat = (sub.get('category') or 'Service').title()
                p.setFillColorRGB(0.3, 0.35, 0.45)
                p.drawString(60, y, f"- {sub_name} ({sub_cat})")
                p.setFillColorRGB(0.1, 0.1, 0.15)
                p.drawRightString(width - 60, y, f"Rs. {sub_amt:,.2f}/mo")
                y -= 18

            y -= 6
            p.setFont("Helvetica-Bold", 10)
            p.setFillColorRGB(0.5, 0.2, 0.7)
            p.drawString(60, y, "Total Monthly Subscriptions:")
            p.drawRightString(width - 60, y, f"Rs. {sub_total:,.2f}")
        else:
            p.setFont("Helvetica-Oblique", 10)
            p.setFillColorRGB(0.5, 0.5, 0.6)
            p.drawString(60, y, "No recurring subscription charges detected for this month.")

        p.setFont("Helvetica", 8)
        p.setFillColorRGB(0.6, 0.65, 0.7)
        p.drawCentredString(
            width / 2,
            30,
            f"Generated automatically by Finance AI on {timezone.now().strftime('%Y-%m-%d %H:%M UTC')}",
        )

        p.showPage()
        p.save()

        buffer.seek(0)
        response = HttpResponse(buffer, content_type='application/pdf')
        filename = f"financial_report_{data['year']}_{data['month']:02d}.pdf"
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response


@login_required
def report_view(request):
    now = timezone.now()
    current_year = now.year
    current_month = now.month
    years = list(range(current_year - 5, current_year + 1))
    years.reverse()
    months = [
        (1, 'January'), (2, 'February'), (3, 'March'), (4, 'April'),
        (5, 'May'), (6, 'June'), (7, 'July'), (8, 'August'),
        (9, 'September'), (10, 'October'), (11, 'November'), (12, 'December'),
    ]

    return render(request, 'reports/report_generator.html', {
        'years': years,
        'months': months,
        'current_year': current_year,
        'current_month': current_month,
    })
