"""Online tuition payment (درگاه پرداخت) — gateway-independent core + adapters.

Flow (the same for every gateway):
  1. start(): an OnlinePayment row is created with the amount (rial) → the gateway gives a token («authority») →
     the parent is sent to the bank page.
  2. The bank sends the parent back to /pay/back/<id>/<signature>/ . Nothing in that redirect is trusted except
     «which attempt is this»: the amount comes from our row, and the payment is VERIFIED server-to-server.
  3. finish(): exactly once per attempt (an atomic status switch created/pending → verifying guards against double
     clicks, page refreshes and the bank calling twice) → Payment (method «درگاه اینترنتی», numbered receipt) →
     accounting voucher via finance.accounting.post_payment (Dr «درگاه اینترنتی» bank account / Cr the student's
     tuition receivable) → notifications. A bank reference can be used only once (DB constraint).
  4. If the verify call cannot reach the bank, the attempt stays «pending» and `manage.py gateway_reconcile`
     (run every few minutes) or the accountant's «بررسی دوباره» finishes it later — no payment is ever lost.

Adapters: «test» (a simulated bank page inside the site — only for demo accounts unless allowed), «zarinpal»
(ZarinPal REST v4, rial). Another Iranian gateway (IDPay, Pay.ir, a bank's own IPG…) = one small class with start()
and verify(). Settings live outside the database: data/app/secrets/gateway.json (manage.py gateway_config).
"""
import hashlib
import hmac
import json
import os
import urllib.request
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

MIN_AMOUNT = 10_000          # rial (1,000 toman) — gateways refuse smaller amounts


class GatewayError(Exception):
    pass


# ----------------------------------------------------------------------------- configuration
def config():
    f = Path(settings.BASE_DIR).parent / "data" / "app" / "secrets" / "gateway.json"
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        c = {}
    c["provider"] = os.environ.get("PARNIAN_GATEWAY") or c.get("provider") or ""
    c["merchant_id"] = os.environ.get("PARNIAN_GATEWAY_MERCHANT") or c.get("merchant_id") or ""
    c.setdefault("sandbox", False)
    c.setdefault("demo_only", True)            # the «test» bank only for demo accounts
    c.setdefault("money_account", None)        # MoneyAccount id that receives gateway payments
    return c


def gateway():
    c = config()
    cls = ADAPTERS.get(c["provider"])
    return cls(c) if cls else None


def available_for(student):
    """Can this child's tuition be paid online right now?"""
    g = gateway()
    if not g:
        return False
    if g.code == "test" and config()["demo_only"]:
        return bool(student.user_id and student.user.is_demo)
    return True


def sign(op_id):
    return hmac.new(settings.SECRET_KEY.encode(), f"pay:{op_id}".encode(), hashlib.sha256).hexdigest()[:24]


def _post_json(url, data, timeout=20):
    req = urllib.request.Request(url, data=json.dumps(data).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "User-Agent": "parnian-school"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:                     # ZarinPal answers errors with 4xx + JSON
        try:
            return json.loads(e.read().decode() or "{}")
        except ValueError:
            raise GatewayError(f"پاسخ نامعتبر از درگاه ({e.code})") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise GatewayError("ارتباط با درگاه برقرار نشد.") from e


# ----------------------------------------------------------------------------- adapters
class TestGateway:
    """A pretend bank inside the site, to try the whole flow without money. Real payments are never possible."""
    code, name = "test", "درگاه آزمایشی"

    def __init__(self, cfg):
        self.cfg = cfg

    def start(self, op, callback_url, description, mobile=""):
        from django.urls import reverse
        token = hmac.new(settings.SECRET_KEY.encode(), f"test-bank:{op.pk}".encode(), hashlib.sha256).hexdigest()[:20]
        return token, reverse("finance:test_bank", args=[op.pk]) + f"?Authority={token}&cb={callback_url}"

    def callback_ok(self, params):
        return params.get("Status") == "OK"

    def verify(self, op, params):
        expected = hmac.new(settings.SECRET_KEY.encode(), f"test-bank:{op.pk}".encode(), hashlib.sha256).hexdigest()[:20]
        if params.get("Authority") != expected or op.authority != expected:
            return False, "", "", "شناسه‌ی تراکنش آزمایشی نادرست است."
        return True, f"TEST-{op.pk:06d}", "6037-99**-****-1234", ""


class ZarinPal:
    """ZarinPal REST v4 (https://www.zarinpal.com/docs/). Amounts in rial (currency IRR)."""
    code, name = "zarinpal", "زرین‌پال"

    def __init__(self, cfg):
        self.cfg = cfg
        host = "sandbox.zarinpal.com" if cfg.get("sandbox") else "payment.zarinpal.com"
        self.api = f"https://{host}/pg/v4/payment/"
        self.pay = f"https://{host}/pg/StartPay/"

    def start(self, op, callback_url, description, mobile=""):
        data = {"merchant_id": self.cfg["merchant_id"], "amount": op.amount, "currency": "IRR",
                "callback_url": callback_url, "description": description[:250],
                "metadata": {"order_id": str(op.pk), **({"mobile": mobile} if mobile else {})}}
        r = _post_json(self.api + "request.json", data)
        d = r.get("data") or {}
        if d.get("code") != 100 or not d.get("authority"):
            raise GatewayError(_zp_error(r))
        return d["authority"], self.pay + d["authority"]

    def callback_ok(self, params):
        return params.get("Status") == "OK"

    def verify(self, op, params):
        if params.get("Authority") and params.get("Authority") != op.authority:
            return False, "", "", "شناسه‌ی تراکنش با درخواست یکی نیست."
        r = _post_json(self.api + "verify.json", {"merchant_id": self.cfg["merchant_id"], "amount": op.amount,
                                                  "authority": op.authority})
        d = r.get("data") or {}
        if d.get("code") in (100, 101) and d.get("ref_id"):      # 101 = already verified (e.g. retried)
            return True, str(d["ref_id"]), d.get("card_pan", ""), ""
        return False, "", "", _zp_error(r)


def _zp_error(r):
    errs = r.get("errors")
    if isinstance(errs, dict) and errs.get("message"):
        return f"زرین‌پال: {errs.get('message')} ({errs.get('code')})"
    return "درگاه پرداخت درخواست را نپذیرفت."


ADAPTERS = {"test": TestGateway, "zarinpal": ZarinPal}


# ----------------------------------------------------------------------------- flow
def start(student, payer, amount, callback_builder, ip=None):
    """Creates the attempt and returns the bank URL. callback_builder(op) → absolute return URL."""
    from .models import OnlinePayment, student_balance
    g = gateway()
    if not g or not available_for(student):
        raise GatewayError("پرداخت اینترنتی هنوز فعال نشده است.")
    amount = int(amount)
    balance = student_balance(student)["balance"]
    if amount < MIN_AMOUNT:
        raise GatewayError("مبلغ از حداقل مجاز (۱۰٬۰۰۰ ریال) کمتر است.")
    if amount > balance:
        raise GatewayError("مبلغ از مانده‌ی بدهی بیشتر است.")
    op = OnlinePayment.objects.create(student=student, payer=payer, amount=amount, gateway=g.code, ip=ip)
    try:
        token, url = g.start(op, callback_builder(op), f"شهریه‌ی {student.full_name}",
                             getattr(payer, "mobile", "") or "")
    except GatewayError as e:
        op.status, op.error = "failed", str(e)[:250]
        op.save(update_fields=["status", "error"])
        raise
    op.authority, op.status = token, "pending"
    op.save(update_fields=["authority", "status"])
    return op, url


def finish(op, params, user=None):
    """Called when the parent comes back from the bank (or by reconcile). Returns the (refreshed) attempt."""
    from .models import OnlinePayment
    g = ADAPTERS.get(op.gateway, lambda c: None)(config())
    if op.status == "paid" or g is None:
        return op
    if params is not None and not g.callback_ok(params):
        OnlinePayment.objects.filter(pk=op.pk, status__in=["created", "pending"]).update(
            status="cancelled", error="پرداخت در بانک انجام نشد یا لغو شد.")
        op.refresh_from_db()
        return op
    # only one request may verify and record this attempt
    if not OnlinePayment.objects.filter(pk=op.pk, status__in=["created", "pending", "failed"]).update(status="verifying"):
        op.refresh_from_db()
        return op
    try:
        ok, ref_id, card, err = g.verify(op, params or {"Authority": op.authority, "Status": "OK"})
    except GatewayError as e:                      # bank unreachable: try again later, never lose the payment
        OnlinePayment.objects.filter(pk=op.pk).update(status="pending", error=str(e)[:250])
        op.refresh_from_db()
        return op
    if not ok:
        OnlinePayment.objects.filter(pk=op.pk).update(status="failed", error=(err or "تأیید نشد")[:250])
        op.refresh_from_db()
        return op
    _record(op, ref_id, card, user)
    op.refresh_from_db()
    return op


def _record(op, ref_id, card, user=None):
    from . import accounting as A
    from .models import MoneyAccount, OnlinePayment, Payment
    with transaction.atomic():
        op = OnlinePayment.objects.select_for_update().get(pk=op.pk)
        if op.payment_id:
            return
        today = timezone.localdate()
        cfg = config()
        ma = MoneyAccount.objects.filter(pk=cfg.get("money_account") or 0, is_active=True).first() \
            or A.default_money("online")
        p = Payment.objects.create(
            student=op.student, amount=op.amount, method="online", money_account=ma, date=today,
            receipt_no=A.next_receipt_no(today), reference=ref_id[:60],
            note=f"پرداخت اینترنتی ({ADAPTERS[op.gateway].name}){' — کارت ' + card if card else ''}"[:200],
            recorded_by=op.payer)
        A.post_payment(p, user or op.payer)
        op.payment, op.ref_id, op.card, op.status, op.paid_at, op.error = p, ref_id[:60], card[:30], "paid", \
            timezone.now(), ""
        op.save(update_fields=["payment", "ref_id", "card", "status", "paid_at", "error"])
    _announce(op, p)


def _announce(op, p):
    try:
        from core.permissions import users_with_perm
        from core.tiles import notify
        from hub.scope import parents_of_students
        s = op.student
        text = f"{p.amount:,} ریال — رسید {p.receipt_no} — کد پیگیری {op.ref_id}"
        notify(list(parents_of_students([s.pk])), "messages", f"✅ پرداخت شهریه‌ی {s.first_name} ثبت شد", text,
               "/family/finance/")
        notify(list(users_with_perm("finance.edit", s.branch_id)), "messages", f"💳 پرداخت اینترنتی: {s.full_name}",
               text, f"/finance/student/{s.pk}/")
    except Exception:                                    # noqa: BLE001 — notifications never block a payment
        pass


def reconcile(older_than_minutes=10):
    """Finish attempts whose return from the bank was lost (closed browser, network)."""
    from .models import OnlinePayment
    cutoff = timezone.now() - timezone.timedelta(minutes=older_than_minutes)
    done = 0
    for op in OnlinePayment.objects.filter(status__in=["pending", "verifying"], created_at__lt=cutoff,
                                           created_at__gt=timezone.now() - timezone.timedelta(days=2)):
        if op.gateway == "test":                         # the pretend bank has nothing to ask
            continue
        if op.status == "verifying":                     # a crash in the middle: allow a new try
            OnlinePayment.objects.filter(pk=op.pk, status="verifying").update(status="pending")
            op.refresh_from_db()
        if finish(op, None).status == "paid":
            done += 1
    return done
