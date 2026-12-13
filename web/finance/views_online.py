"""Online tuition payment pages: parent pay box (in «شهریه و پرداخت‌ها»), return from the bank, the pretend bank
for tests, and the accountant's list of all attempts. The money logic lives in finance/online.py."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from core.permissions import finance_branch_ids, has
from core.views_auth import audit, client_ip

from . import online
from .models import OnlinePayment


def _children(user):
    from hub.views_parent import children
    return children(user)


@login_required
def pay_start(request):
    """POST from the parent's tuition page: amount + child → bank."""
    if request.method != "POST":
        return redirect("hub:parent_finance")
    kids = {k.pk: k for k in _children(request.user)}
    child = kids.get(int(request.POST.get("child") or 0))
    if not child:
        raise PermissionDenied
    try:
        amount = int("".join(ch for ch in request.POST.get("amount", "") if ch.isdigit()) or 0)
    except ValueError:
        amount = 0
    if request.POST.get("unit") == "toman":
        amount *= 10
    try:
        op, url = online.start(child, request.user, amount,
                               lambda op: request.build_absolute_uri(reverse("finance:pay_back", args=[op.pk, online.sign(op.pk)])),
                               ip=client_ip(request))
    except online.GatewayError as e:
        messages.error(request, str(e))
        return redirect(reverse("hub:parent_finance") + f"?child={child.pk}")
    audit(request, "online_pay_start", f"{child.full_name}: {op.amount} ریال")
    return redirect(url)


@csrf_exempt
@never_cache
def pay_back(request, pk, sig):
    """The bank sends the parent back here (GET or POST). Only the attempt id is trusted; the payment is verified
    with the gateway server-to-server and recorded once."""
    import hmac as _h
    op = OnlinePayment.objects.select_related("student", "payment").filter(pk=pk).first()
    if not op or not _h.compare_digest(sig, online.sign(op.pk)):
        raise Http404
    params = {**request.GET.dict(), **request.POST.dict()}
    op = online.finish(op, params)
    return render(request, "finance/pay_result.html", {"op": op, "bar_title": "نتیجه‌ی پرداخت",
                                                       "back_url": reverse("hub:parent_finance") + f"?child={op.student_id}"})


@login_required
def test_bank(request, pk):
    """The pretend bank page (only for the «test» gateway)."""
    op = get_object_or_404(OnlinePayment, pk=pk, gateway="test", payer=request.user)
    cb = request.GET.get("cb", "")
    if not cb.startswith(request.build_absolute_uri("/")):
        raise Http404
    return render(request, "finance/test_bank.html", {"op": op, "cb": cb, "authority": request.GET.get("Authority", "")})


# ----------------------------------------------------------------------------- accountant
@login_required
def online_payments(request):
    if not (request.user.is_superuser or has(request.user, "finance.view_all") or has(request.user, "finance.view_branch")):
        raise PermissionDenied
    qs = OnlinePayment.objects.select_related("student__branch", "payer", "payment")
    branches = finance_branch_ids(request.user)
    if branches is not None:
        qs = qs.filter(student__branch_id__in=branches)
    if request.method == "POST" and has(request.user, "finance.edit"):
        op = get_object_or_404(qs, pk=request.POST.get("op"))
        if op.gateway != "test" and op.status in ("pending", "failed", "verifying"):
            if op.status == "verifying":
                OnlinePayment.objects.filter(pk=op.pk).update(status="pending")
                op.refresh_from_db()
            op = online.finish(op, None, request.user)
            messages.success(request, f"وضعیت: {op.get_status_display()}" + (f" — رسید {op.payment.receipt_no}" if op.payment_id else ""))
        return redirect("finance:online_payments")
    st = request.GET.get("s", "")
    if st:
        qs = qs.filter(status=st)
    cfg = online.config()
    return render(request, "finance/online_payments.html", {
        "items": qs[:300], "s": st, "statuses": OnlinePayment.STATUSES, "gateway": online.gateway(), "cfg": cfg,
        "can_edit": has(request.user, "finance.edit") or request.user.is_superuser})
