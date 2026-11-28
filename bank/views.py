from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status
from .services import BankStatementParser
from django.shortcuts import render, redirect
from django.urls import reverse
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.contrib import messages


class BankStatementUploadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if 'file' not in request.FILES:
            return Response({"error": "No file uploaded"}, status=status.HTTP_400_BAD_REQUEST)

        file_obj = request.FILES['file']
        password = request.data.get('password', '').strip() or None

        try:
            result = BankStatementParser.parse_and_categorize(file_obj, request.user, password=password)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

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

        file_obj = request.FILES.get('file')
        password = request.POST.get('password', '').strip() or None

        if not file_obj:
            if is_ajax:
                return JsonResponse({"status": "error", "error": "Please select a file to upload."}, status=400)
            messages.error(request, "Please select a bank statement file to upload.")
            return redirect('bank-upload')

        try:
            result = BankStatementParser.parse_and_categorize(file_obj, request.user, password=password)
        except Exception as e:
            if is_ajax:
                return JsonResponse({"status": "error", "error": f"Upload failed: {str(e)}"}, status=400)
            messages.error(request, f"Upload failed: {str(e)}")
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
        import json
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except Exception:
            payload = request.POST

        txn_id = payload.get('txn_id') or payload.get('id')
        txn_type = payload.get('type')
        new_name = (payload.get('name') or '').strip()

        if not txn_id or not txn_type or not new_name:
            return JsonResponse({'status': 'error', 'error': 'Missing transaction ID, type, or new name.'}, status=400)

        raw_id = txn_id
        if isinstance(raw_id, str):
            if raw_id.startswith('inc-') or raw_id.startswith('exp-'):
                raw_id = raw_id.split('-', 1)[1]

        if txn_type == 'income':
            from income.models import Income
            inc = Income.objects.filter(id=raw_id, user=request.user).first()
            if not inc:
                return JsonResponse({'status': 'error', 'error': 'Income record not found.'}, status=404)
            inc.source = new_name[:255]
            inc.save(update_fields=['source'])
            return JsonResponse({'status': 'success', 'name': inc.source, 'id': f"inc-{inc.id}"})
        elif txn_type == 'expense':
            from expenses.models import Expense
            exp = Expense.objects.filter(id=raw_id, user=request.user).first()
            if not exp:
                return JsonResponse({'status': 'error', 'error': 'Expense record not found.'}, status=404)
            exp.description = new_name
            exp.save(update_fields=['description'])
            return JsonResponse({'status': 'success', 'name': exp.description, 'id': f"exp-{exp.id}"})
        else:
            return JsonResponse({'status': 'error', 'error': 'Invalid transaction type.'}, status=400)

    return JsonResponse({'status': 'error', 'error': 'POST method required.'}, status=405)
