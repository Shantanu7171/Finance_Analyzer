from django.urls import path
from .views import bank_upload_view, rename_transaction_view

urlpatterns = [
    path('upload/', bank_upload_view, name='bank-upload'),
    path('rename/', rename_transaction_view, name='bank-rename'),
]
