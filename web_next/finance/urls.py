from django.urls import path
from django.views.generic import RedirectView

from . import views, views_online

app_name = "finance"
urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("students/", views.students, name="students"),
    path("debtors/", RedirectView.as_view(url="/finance/students/?only=debtors"), name="debtors"),
    path("student/<int:pk>/", views.student_ledger, name="student"),
    path("charge-group/", views.charge_group, name="charge_group"),
    path("receipts/", views.receipts, name="receipts"),
    path("payments/", RedirectView.as_view(url="/finance/receipts/"), name="payments"),
    path("receipts/<int:pk>/print/", views.receipt_print, name="receipt_print"),
    path("cheques/", views.cheques, name="cheques"),
    path("expenses/", views.expenses, name="expenses"),
    path("parties/", views.parties, name="parties"),
    path("payroll/", views.payroll, name="payroll"),
    path("payroll/new/", views.payroll_edit, name="payroll_new"),
    path("payroll/<int:pk>/", views.payroll_view, name="payroll_view"),
    path("payroll/<int:pk>/edit/", views.payroll_edit, name="payroll_edit"),
    path("vouchers/", views.vouchers, name="vouchers"),
    path("vouchers/new/", views.voucher_new, name="voucher_new"),
    path("vouchers/<int:pk>/", views.voucher_detail, name="voucher"),
    path("reports/", views.reports, name="reports"),
    path("settings/", views.settings_view, name="settings"),
    path("legacy/", views.legacy, name="legacy"),
    path("archive/", views.archive, name="archive"),
    path("online/", views_online.online_payments, name="online_payments"),
    path("pay/start/", views_online.pay_start, name="pay_start"),
    path("pay/back/<int:pk>/<str:sig>/", views_online.pay_back, name="pay_back"),
    path("pay/test-bank/<int:pk>/", views_online.test_bank, name="test_bank"),
]
