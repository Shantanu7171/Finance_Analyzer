import json
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers as drf_serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from finance_ai.ratelimit import is_rate_limited
from .services import BankStatementParser
from .validators import UploadValidationError, validate_statement_upload

logger = logging.getLogger(__name__)


class BankStatementUploadRequestSerializer(drf_serializers.Serializer):
    file = drf_serializers.FileField()
    password = drf_serializers.CharField(required=False, allow_blank=True)


class BankStatementUploadView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_scope = 'upload'

    @extend_schema(
        request={'multipart/form-data': BankStatementUploadRequestSerializer},
        responses={201: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT, 413: OpenApiTypes.OBJECT, 429: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        if 'file' not in request.FILES:
            return Response({"error": "No file uploaded"}, status=status.HTTP_400_BAD_REQUEST)

        file_obj = request.FILES['file']
        try:
            validate_statement_upload(file_obj)
        except UploadValidationError as exc:
            return Response({"error": exc.message}, status=exc.status_code)

        password = request.data.get('password', '').strip() or None

        try:
            result = BankStatementParser.parse_and_categorize(file_obj, request.user, password=password)
        except Exception:
            logger.exception("Bank statement API upload failed for user_id=%s", request.user.pk)
            return Response(
                {"error": "Unable to process the uploaded file. Please verify the file and try again."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if result.get('needs_password') or result.get('error'):
            return Response(result, status=status.HTTP_400_BAD_REQUEST)

        return Response(result, status=status.HTTP_201_CREATED)


@login_required
def bank_upload_view(request):
    if request.method == 'POST':
        is_ajax = (
            request.headers.get('x-requested-with') == 'XMLHttpRequest' or
            'application/json' in request.headers.get('accept', '') or
            request.POST.get('ajax') == '1'
        )

        limit, window = getattr(settings, 'UI_UPLOAD_RATE_LIMIT', (10, 60))
        blocked, retry_after = is_rate_limited(request, 'ui-upload', limit, window, key_by_user=True)
        if blocked:
            msg = "Too many upload attempts. Please wait a moment and try again."
            if is_ajax:
                response = JsonResponse({"status": "error", "error": msg}, status=429)
            else:
                messages.error(request, msg)
                response = render(request, 'bank/bank_upload.html', status=429)
            response['Retry-After'] = str(retry_after)
            return response

        file_obj = request.FILES.get('file')
        password = request.POST.get('password', '').strip() or None

        if not file_obj:
            if is_ajax:
                return JsonResponse({"status": "error", "error": "Please select a file to upload."}, status=400)
            messages.error(request, "Please select a bank statement file to upload.")
            return redirect('bank-upload')

        try:
            validate_statement_upload(file_obj)
        except UploadValidationError as exc:
            if is_ajax:
                return JsonResponse({"status": "error", "error": exc.message}, status=exc.status_code)
            messages.error(request, exc.message)
            return render(request, 'bank/bank_upload.html', status=exc.status_code)

        try:
            result = BankStatementParser.parse_and_categorize(file_obj, request.user, password=password)
        except Exception:
            logger.exception("Bank statement UI upload failed for user_id=%s", request.user.pk)
            err_msg = "Upload failed. Please verify the file format and try again."
            if is_ajax:
                return JsonResponse({"status": "error", "error": err_msg}, status=400)
            messages.error(request, err_msg)
            return redirect('bank-upload')

        # If PDF is password-protected and needs password
        if result.get('needs_password'):
            if is_ajax:
                return JsonResponse({
                    "status": "password_required",
                    "needs_password": True,
                    "error": result.get('error', 'This file is password-protected.')
                }, status=400)
            messages.error(request, result.get('error'))
            return render(request, 'bank/bank_upload.html', {'needs_password': True})

        # If other error occurred
        if result.get('error'):
            if is_ajax:
                return JsonResponse({"status": "error", "error": result['error']}, status=400)
            messages.error(request, f"Error: {result['error']}")
            return redirect('bank-upload')

        # Success
        incomes = result.get('incomes_added', 0)
        expenses = result.get('expenses_added', 0)
        total = result.get('total_transactions', incomes + expenses)
        success_msg = f"Bank statement processed successfully! Recorded {total} transactions ({incomes} income, {expenses} expenses)."

        if is_ajax:
            return JsonResponse({
                "status": "success",
                "message": success_msg,
                "incomes_added": incomes,
                "expenses_added": expenses,
                "total_transactions": total,
                "redirect_url": reverse('dashboard')
            })

        messages.success(request, success_msg)
        return redirect('dashboard')

    return render(request, 'bank/bank_upload.html')


@login_required
def rename_transaction_view(request):
    """
    AJAX endpoint allowing user to rename/expand truncated bank party names
    directly from the transaction modal.
    """
    if request.method == 'POST':
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except Exception:
            payload = request.POST

        if not isinstance(payload, dict):
            return JsonResponse({'status': 'error', 'error': 'Invalid request payload.'}, status=400)

        txn_id = payload.get('txn_id') or payload.get('id')
        txn_type = payload.get('type')
        raw_name = payload.get('name')
        new_name = raw_name.strip() if isinstance(raw_name, str) else ''

        if not txn_id or not txn_type or not new_name:
            return JsonResponse({'status': 'error', 'error': 'Missing transaction ID, type, or new name.'}, status=400)

        raw_id = txn_id
        if isinstance(raw_id, bool):
            return JsonResponse({'status': 'error', 'error': 'Invalid transaction ID.'}, status=400)
        if isinstance(raw_id, str):
            if raw_id.startswith('inc-') or raw_id.startswith('exp-'):
                raw_id = raw_id.split('-', 1)[1]

        try:
            numeric_id = int(raw_id)
        except (ValueError, TypeError):
            return JsonResponse({'status': 'error', 'error': 'Invalid transaction ID.'}, status=400)
        if numeric_id <= 0:
            return JsonResponse({'status': 'error', 'error': 'Invalid transaction ID.'}, status=400)

        if txn_type == 'income':
            from income.models import Income
            inc = Income.objects.filter(id=numeric_id, user=request.user).first()
            if not inc:
                return JsonResponse({'status': 'error', 'error': 'Income record not found.'}, status=404)
            inc.source = new_name[:255]
            inc.save(update_fields=['source'])
            return JsonResponse({'status': 'success', 'name': inc.source, 'id': f"inc-{inc.id}"})
        elif txn_type == 'expense':
            from expenses.models import Expense
            exp = Expense.objects.filter(id=numeric_id, user=request.user).first()
            if not exp:
                return JsonResponse({'status': 'error', 'error': 'Expense record not found.'}, status=404)
            exp.description = new_name
            exp.save(update_fields=['description'])
            return JsonResponse({'status': 'success', 'name': exp.description, 'id': f"exp-{exp.id}"})
        else:
            return JsonResponse({'status': 'error', 'error': 'Invalid transaction type.'}, status=400)

    return JsonResponse({'status': 'error', 'error': 'POST method required.'}, status=405)
