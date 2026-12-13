"""Online tuition payment: one verified payment = one receipt + one balanced voucher, never twice, never forged."""
from unittest import mock

from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse

from academics.models import Student
from core.models import User
from finance import accounting as A
from finance import online
from finance.models import OnlinePayment, Payment, TuitionCharge, VoucherLine, student_balance
from hub.models import ParentLink

TEST_CFG = {"provider": "test", "merchant_id": "", "sandbox": False, "demo_only": True, "money_account": None}
ZP_CFG = {"provider": "zarinpal", "merchant_id": "11111111-2222-3333-4444-555555555555", "sandbox": True,
          "demo_only": True, "money_account": None}


class OnlinePaymentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)
        cls.student = Student.objects.get(national_code="0000000078")
        ch = TuitionCharge.objects.create(student=cls.student, title="شهریه‌ی آزمایشی", amount=50_000_000)
        A.post_charge(ch)
        cls.parent = User.objects.create(username="0000000094", kind="parent", first_name="پدر")
        ParentLink.objects.create(user=cls.parent, student=cls.student, relation="father")

    def setUp(self):
        self.client.force_login(self.parent)
        p = mock.patch.object(online, "config", lambda: dict(TEST_CFG))
        p.start()
        self.addCleanup(p.stop)

    def pay(self, amount):
        r = self.client.post(reverse("finance:pay_start"), {"child": self.student.pk, "amount": str(amount)})
        op = OnlinePayment.objects.order_by("-id").first()
        return r, op

    def back(self, op, status="OK", authority=None, sig=None):
        return self.client.get(reverse("finance:pay_back", args=[op.pk, sig or online.sign(op.pk)]),
                               {"Authority": authority or op.authority, "Status": status, "Amount": "1"})

    def test_successful_payment_posts_once_and_balances_the_books(self):
        r = self.client.get(reverse("hub:parent_finance"))
        self.assertContains(r, "پرداخت آنلاین شهریه")
        before = student_balance(self.student)["balance"]
        r, op = self.pay(12_000_000)
        self.assertEqual(op.status, "pending")
        self.assertIn("/finance/pay/test-bank/", r["Location"])
        self.assertEqual(self.client.get(r["Location"]).status_code, 200)          # the pretend bank page
        r = self.back(op)
        self.assertContains(r, "پرداخت با موفقیت انجام شد")
        op.refresh_from_db()
        self.assertEqual(op.status, "paid")
        p = op.payment
        self.assertEqual((p.amount, p.method, p.student_id), (12_000_000, "online", self.student.pk))
        self.assertTrue(p.receipt_no)
        self.assertEqual(p.money_account.kind, "online")
        # the voucher: Dr gateway bank account / Cr this student's tuition receivable, balanced
        lines = VoucherLine.objects.filter(voucher=p.voucher)
        self.assertEqual(lines.aggregate(d=Sum("debit"))["d"], lines.aggregate(c=Sum("credit"))["c"])
        self.assertEqual(lines.get(debit__gt=0).account, p.money_account.account)
        cr = lines.get(credit__gt=0)
        self.assertEqual((cr.account.system_key, cr.student_id, cr.credit), ("tuition_receivable", self.student.pk, 12_000_000))
        self.assertEqual(student_balance(self.student)["balance"], before - 12_000_000)
        # the bank calls again / the parent refreshes: still ONE payment
        self.back(op)
        self.back(op)
        online.finish(op, {"Authority": op.authority, "Status": "OK"})
        self.assertEqual(Payment.objects.filter(student=self.student, method="online").count(), 1)
        self.assertTrue(self.parent.notifications.filter(title__contains="پرداخت شهریه").exists())
        # whole books still balanced
        allv = VoucherLine.objects.aggregate(d=Sum("debit"), c=Sum("credit"))
        self.assertEqual(allv["d"], allv["c"])

    def test_cancel_forgery_and_amount_rules(self):
        r, op = self.pay(5_000_000)
        self.back(op, status="NOK")
        op.refresh_from_db()
        self.assertEqual(op.status, "cancelled")
        r, op2 = self.pay(5_000_000)
        self.assertEqual(self.back(op2, sig="forged").status_code, 404)              # someone else's link
        self.back(op2, authority="tampered")                                           # wrong bank token
        op2.refresh_from_db()
        self.assertEqual(op2.status, "failed")
        self.assertFalse(Payment.objects.filter(method="online").exists())
        n = OnlinePayment.objects.count()
        self.pay(999_999_999)                                                          # more than the debt
        self.pay(5_000)                                                                # below the minimum
        self.assertEqual(OnlinePayment.objects.count(), n)
        # someone else's child
        other = Student.objects.exclude(pk=self.student.pk).first()
        self.assertEqual(self.client.post(reverse("finance:pay_start"), {"child": other.pk, "amount": "20000"}).status_code, 403)

    def test_real_families_wait_for_a_real_gateway(self):
        real = Student.objects.exclude(pk=self.student.pk).filter(user__isnull=False).first()
        self.assertFalse(online.available_for(real))                                   # test bank = demo only

    def test_zarinpal_verify_lost_then_reconciled_once(self):
        calls = []

        def fake(url, data, timeout=20):
            calls.append(url.rsplit("/", 1)[1])
            if url.endswith("request.json"):
                self.assertEqual((data["amount"], data["currency"]), (7_000_000, "IRR"))
                return {"data": {"code": 100, "authority": "A000000000000000000000000000000abcde"}, "errors": []}
            if len([c for c in calls if c == "verify.json"]) == 1:
                raise online.GatewayError("ارتباط با درگاه برقرار نشد.")
            self.assertEqual(data["amount"], 7_000_000)                                # amount from OUR record
            return {"data": {"code": 100, "ref_id": 201, "card_pan": "502229******5995"}, "errors": []}

        with mock.patch.object(online, "config", lambda: dict(ZP_CFG)), mock.patch.object(online, "_post_json", fake):
            r, op = self.pay(7_000_000)
            self.assertTrue(r["Location"].startswith("https://sandbox.zarinpal.com/pg/StartPay/"))
            self.back(op)                                                              # bank unreachable on verify
            op.refresh_from_db()
            self.assertEqual(op.status, "pending")
            self.assertFalse(Payment.objects.filter(method="online").exists())
            OnlinePayment.objects.filter(pk=op.pk).update(created_at=op.created_at - online.timezone.timedelta(minutes=20))
            self.assertEqual(online.reconcile(), 1)
            self.assertEqual(online.reconcile(), 0)
            op.refresh_from_db()
            self.assertEqual((op.status, op.ref_id, op.card), ("paid", "201", "502229******5995"))
            self.assertEqual(Payment.objects.filter(method="online").count(), 1)

    def test_accountant_sees_attempts(self):
        r, op = self.pay(3_000_000)
        self.back(op)
        acc = User.objects.get(username="0000000043")
        self.client.force_login(acc)
        r = self.client.get(reverse("finance:online_payments"))
        self.assertContains(r, self.student.full_name)
        self.assertContains(r, "پرداخت موفق")
