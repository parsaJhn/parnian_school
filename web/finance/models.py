"""Finance v2 — double-entry accounting for a school, kept simple to use.

Everyday screens (tuition, receipts, cheques, expenses, payroll) post balanced vouchers (اسناد حسابداری)
automatically; the accountant can also write manual vouchers. Reports (journal, ledgers, trial balance, income
statement, balance sheet, cash/bank books, aging, …) are computed from the voucher lines.

Chart of accounts: گروه (1 digit) → کل (2) → معین (4). Details (تفصیلی) are kept as optional links on each line:
student, staff, party (supplier), money account (cash box / bank account) and branch (cost centre).
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Sum
from django.utils import timezone

from academics.models import Student, current_year_code
from core.models import Branch, Staff

METHODS = [("cash", "نقد"), ("card", "کارتخوان"), ("transfer", "واریز / کارت به کارت"), ("online", "درگاه اینترنتی"),
           ("cheque", "چک"), ("opening", "انتقال از سامانه‌ی قبلی")]


class FiscalYear(models.Model):
    name = models.CharField("سال مالی", max_length=20, unique=True)
    start = models.DateField("از تاریخ")
    end = models.DateField("تا تاریخ")
    is_closed = models.BooleanField("بسته شده", default=False)

    class Meta:
        ordering = ["-start"]

    def __str__(self):
        return self.name

    @classmethod
    def for_date(cls, d):
        return cls.objects.filter(start__lte=d, end__gte=d).first()


class Account(models.Model):
    LEVELS = [(1, "گروه"), (2, "کل"), (3, "معین")]
    KINDS = [("asset", "دارایی"), ("liability", "بدهی"), ("equity", "سرمایه"), ("income", "درآمد"),
             ("expense", "هزینه")]
    code = models.CharField("کد", max_length=10, unique=True)
    name = models.CharField("نام حساب", max_length=120)
    level = models.PositiveSmallIntegerField("سطح", choices=LEVELS)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children",
                               verbose_name="حساب بالادستی")
    kind = models.CharField("ماهیت", max_length=10, choices=KINDS)
    system_key = models.CharField(max_length=40, blank=True, db_index=True)   # used by automatic postings
    is_active = models.BooleanField("فعال", default=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} · {self.name}"

    @property
    def debit_nature(self):
        return self.kind in ("asset", "expense")

    @classmethod
    def key(cls, k):
        return cls.objects.get(system_key=k)


class MoneyAccount(models.Model):
    """Cash box (صندوق) or bank account — a detail of the cash / bank ledger accounts."""
    KINDS = [("cash", "صندوق"), ("bank", "حساب بانکی"), ("pos", "کارتخوان"), ("online", "درگاه اینترنتی")]
    name = models.CharField("نام", max_length=80)
    kind = models.CharField("نوع", max_length=8, choices=KINDS, default="bank")
    bank = models.CharField("بانک", max_length=40, blank=True)
    number = models.CharField("شماره حساب / شبا", max_length=40, blank=True)
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="شعبه")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, verbose_name="حساب معین")
    is_active = models.BooleanField("فعال", default=True)

    class Meta:
        ordering = ["kind", "name"]

    def __str__(self):
        return self.name


class Party(models.Model):
    """Suppliers, contractors, landlords … (طرف حساب)."""
    name = models.CharField("نام", max_length=120)
    kind = models.CharField("نوع", max_length=20, default="تأمین‌کننده",
                            choices=[(k, k) for k in ["تأمین‌کننده", "پیمانکار", "موجر", "سرویس مدرسه", "سایر"]])
    national_id = models.CharField("کد / شناسه ملی", max_length=11, blank=True)
    phone = models.CharField("تلفن", max_length=20, blank=True)
    iban = models.CharField("شبا", max_length=26, blank=True)
    note = models.CharField("توضیح", max_length=200, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "parties"

    def __str__(self):
        return self.name


class Voucher(models.Model):
    """سند حسابداری. Automatic vouchers point back to their source; manual ones are written by the accountant."""
    SOURCES = [("manual", "دستی"), ("charge", "شهریه"), ("receipt", "دریافت"), ("cheque", "چک"),
               ("expense", "هزینه"), ("payroll", "حقوق"), ("opening", "افتتاحیه"), ("closing", "اختتامیه"),
               ("import", "انتقال از سامانه‌ی قبلی")]
    fiscal_year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="vouchers")
    number = models.PositiveIntegerField("شماره سند")
    date = models.DateField("تاریخ", default=timezone.localdate)
    description = models.CharField("شرح سند", max_length=250)
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="شعبه")
    source = models.CharField(max_length=10, choices=SOURCES, default="manual")
    is_final = models.BooleanField("قطعی", default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-number"]
        unique_together = [("fiscal_year", "number")]

    def __str__(self):
        return f"سند {self.number}"

    def totals(self):
        t = self.lines.aggregate(d=Sum("debit"), c=Sum("credit"))
        return t["d"] or 0, t["c"] or 0


class VoucherLine(models.Model):
    voucher = models.ForeignKey(Voucher, on_delete=models.CASCADE, related_name="lines")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, verbose_name="حساب")
    description = models.CharField("شرح", max_length=200, blank=True)
    debit = models.BigIntegerField("بدهکار", default=0)
    credit = models.BigIntegerField("بستانکار", default=0)
    student = models.ForeignKey(Student, null=True, blank=True, on_delete=models.PROTECT, related_name="ledger_lines")
    staff = models.ForeignKey(Staff, null=True, blank=True, on_delete=models.PROTECT, related_name="ledger_lines")
    party = models.ForeignKey(Party, null=True, blank=True, on_delete=models.PROTECT, related_name="ledger_lines")
    money_account = models.ForeignKey(MoneyAccount, null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="ledger_lines")
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["id"]

    def clean(self):
        if (self.debit and self.credit) or (not self.debit and not self.credit) or self.debit < 0 or self.credit < 0:
            raise ValidationError("هر ردیف فقط بدهکار یا فقط بستانکار است.")

    @property
    def detail(self):
        return self.student or self.staff or self.party or self.money_account or ""


class DiscountType(models.Model):
    name = models.CharField("نوع تخفیف", max_length=60, unique=True)
    percent = models.DecimalField("درصد پیش‌فرض", max_digits=5, decimal_places=2, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class TuitionCharge(models.Model):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="charges", verbose_name="دانش‌آموز")
    title = models.CharField("عنوان", max_length=120, default="شهریه")
    kind = models.CharField("نوع", max_length=20, default="شهریه",
                            choices=[(k, k) for k in ["شهریه", "سرویس", "کتاب و لوازم", "فوق‌برنامه", "اردو", "بیمه",
                                                      "لباس فرم", "سایر"]])
    amount = models.BigIntegerField("مبلغ (ریال)")
    discount = models.BigIntegerField("تخفیف (ریال)", default=0)
    discount_type = models.ForeignKey(DiscountType, null=True, blank=True, on_delete=models.SET_NULL,
                                      verbose_name="نوع تخفیف")
    academic_year = models.CharField("سال تحصیلی", max_length=12, default=current_year_code)
    due_date = models.DateField("سررسید", null=True, blank=True)
    voucher = models.ForeignKey(Voucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    @property
    def net(self):
        return self.amount - self.discount


class Installment(models.Model):
    """Agreed payment plan of a charge (قسط). Payments are matched to installments oldest first."""
    charge = models.ForeignKey(TuitionCharge, on_delete=models.CASCADE, related_name="installments")
    due_date = models.DateField("سررسید")
    amount = models.BigIntegerField("مبلغ")

    class Meta:
        ordering = ["due_date", "id"]


class Payment(models.Model):
    """دریافت از دانش‌آموز (رسید)."""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="payments", verbose_name="دانش‌آموز")
    amount = models.BigIntegerField("مبلغ (ریال)")
    method = models.CharField("روش پرداخت", max_length=10, choices=METHODS, default="transfer")
    money_account = models.ForeignKey(MoneyAccount, null=True, blank=True, on_delete=models.PROTECT,
                                      verbose_name="واریز به (صندوق / بانک)")
    date = models.DateField("تاریخ", default=timezone.localdate)
    receipt_no = models.PositiveIntegerField("شماره رسید", null=True, blank=True)
    reference = models.CharField("شماره پیگیری", max_length=60, blank=True)
    cheque_due = models.DateField("سررسید چک", null=True, blank=True)
    note = models.CharField("توضیح", max_length=200, blank=True)
    voucher = models.ForeignKey(Voucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]


class Cheque(models.Model):
    DIRECTIONS = [("in", "دریافتی"), ("out", "پرداختی")]
    STATUSES = [("in_hand", "در جریان (نزد ما)"), ("deposited", "خوابانده به حساب"), ("cleared", "وصول / پاس شد"),
                ("bounced", "برگشتی"), ("returned", "عودت به صاحب چک"), ("issued", "صادر شده")]
    direction = models.CharField("نوع", max_length=3, choices=DIRECTIONS, default="in")
    number = models.CharField("شماره چک / صیادی", max_length=30)
    bank = models.CharField("بانک", max_length=40, blank=True)
    owner = models.CharField("صاحب حساب", max_length=120, blank=True)
    amount = models.BigIntegerField("مبلغ")
    due_date = models.DateField("سررسید")
    status = models.CharField("وضعیت", max_length=10, choices=STATUSES, default="in_hand")
    student = models.ForeignKey(Student, null=True, blank=True, on_delete=models.PROTECT, related_name="cheques")
    party = models.ForeignKey(Party, null=True, blank=True, on_delete=models.PROTECT, related_name="cheques")
    money_account = models.ForeignKey(MoneyAccount, null=True, blank=True, on_delete=models.PROTECT,
                                      verbose_name="حساب بانکی")
    payment = models.OneToOneField(Payment, null=True, blank=True, on_delete=models.CASCADE, related_name="cheque")
    note = models.CharField("توضیح", max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date"]


class ChequeEvent(models.Model):
    cheque = models.ForeignKey(Cheque, on_delete=models.CASCADE, related_name="events")
    status = models.CharField(max_length=10, choices=Cheque.STATUSES)
    date = models.DateField(default=timezone.localdate)
    voucher = models.ForeignKey(Voucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["date", "id"]


EXPENSE_CATEGORIES = ["حقوق و دستمزد", "اجاره", "آب و برق و گاز", "تعمیرات", "لوازم‌التحریر و آموزشی", "پذیرایی",
                      "حمل و نقل", "تبلیغات", "مالیات و عوارض", "بیمه", "سایر"]


class Expense(models.Model):
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="شعبه")
    category = models.CharField("نوع هزینه", max_length=40, choices=[(c, c) for c in EXPENSE_CATEGORIES])
    account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT, verbose_name="حساب هزینه")
    title = models.CharField("شرح", max_length=160)
    amount = models.BigIntegerField("مبلغ (ریال)")
    date = models.DateField("تاریخ", default=timezone.localdate)
    money_account = models.ForeignKey(MoneyAccount, null=True, blank=True, on_delete=models.PROTECT,
                                      verbose_name="پرداخت از (صندوق / بانک)")
    party = models.ForeignKey(Party, null=True, blank=True, on_delete=models.PROTECT, verbose_name="طرف حساب")
    on_credit = models.BooleanField("نسیه (بعداً پرداخت می‌شود)", default=False)
    invoice_no = models.CharField("شماره فاکتور", max_length=40, blank=True)
    voucher = models.ForeignKey(Voucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]


class PayrollRun(models.Model):
    """حقوق یک ماه (یک شعبه یا کل مجموعه)."""
    year = models.PositiveSmallIntegerField("سال")
    month = models.PositiveSmallIntegerField("ماه")
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="شعبه")
    money_account = models.ForeignKey(MoneyAccount, null=True, blank=True, on_delete=models.PROTECT,
                                      verbose_name="پرداخت از")
    pay_date = models.DateField("تاریخ پرداخت", default=timezone.localdate)
    voucher = models.ForeignKey(Voucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-year", "-month"]
        unique_together = [("year", "month", "branch")]


class Payslip(models.Model):
    run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name="slips")
    staff = models.ForeignKey(Staff, on_delete=models.PROTECT, related_name="payslips")
    base = models.BigIntegerField("حقوق پایه", default=0)
    allowances = models.BigIntegerField("مزایا (حق مسکن، اولاد، بن…)", default=0)
    overtime = models.BigIntegerField("اضافه‌کار / حق‌التدریس", default=0)
    insurance = models.BigIntegerField("بیمه‌ی سهم کارمند", default=0)
    tax = models.BigIntegerField("مالیات", default=0)
    other_deductions = models.BigIntegerField("سایر کسورات (مساعده، وام…)", default=0)

    class Meta:
        unique_together = [("run", "staff")]

    @property
    def gross(self):
        return self.base + self.allowances + self.overtime

    @property
    def net(self):
        return self.gross - self.insurance - self.tax - self.other_deductions


def student_balance(student) -> dict:
    charged = student.charges.aggregate(s=Sum("amount"), d=Sum("discount"))
    paid = student.payments.aggregate(s=Sum("amount"))["s"] or 0
    bounced = student.cheques.filter(status="bounced").aggregate(s=Sum("amount"))["s"] or 0
    total = (charged["s"] or 0) - (charged["d"] or 0)
    return {"charged": total, "paid": paid - bounced, "balance": total - paid + bounced, "bounced": bounced}


class LegacyItem(models.Model):
    """Old debts and bounced cheques from LIMS. Nothing is in the books until the accountant posts an item."""
    KINDS = [("debt", "بدهی شهریه"), ("bounced", "چک برگشتی")]
    STATES = [("pending", "در انتظار بررسی"), ("posted", "ثبت در حساب"), ("collected", "وصول شده / تسویه"),
              ("dismissed", "نامعتبر / بایگانی")]
    source = models.CharField(max_length=10, default="LIMS")
    kind = models.CharField(max_length=8, choices=KINDS, default="debt")
    student = models.ForeignKey(Student, null=True, blank=True, on_delete=models.SET_NULL, related_name="legacy_items")
    national_code = models.CharField(max_length=10, blank=True)
    name = models.CharField(max_length=120)
    father_name = models.CharField(max_length=60, blank=True)
    class_name = models.CharField(max_length=80, blank=True)
    class_code = models.CharField(max_length=10, blank=True)
    amount = models.BigIntegerField("مانده")
    total_debt = models.BigIntegerField(default=0)
    phones = models.CharField(max_length=80, blank=True)
    cheque_no = models.CharField(max_length=30, blank=True)
    due_date = models.DateField(null=True, blank=True)
    state = models.CharField(max_length=10, choices=STATES, default="pending")
    voucher = models.ForeignKey(Voucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=200, blank=True)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    handled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["state", "-amount"]


class ArchiveRecord(models.Model):
    """Read-only history from earlier systems (LIMS journal 1398–1405, cheques, discounts)."""
    KINDS = [("journal", "دفتر روزنامه"), ("cheque", "چک"), ("discount", "تخفیف")]
    source = models.CharField(max_length=10, default="LIMS")
    kind = models.CharField(max_length=10, choices=KINDS, db_index=True)
    date = models.DateField(null=True, blank=True, db_index=True)
    jdate = models.CharField(max_length=10, blank=True)
    doc_no = models.CharField(max_length=20, blank=True, db_index=True)
    account = models.CharField(max_length=120, blank=True, db_index=True)
    detail = models.CharField(max_length=120, blank=True, db_index=True)
    description = models.CharField(max_length=200, blank=True)
    debit = models.BigIntegerField(default=0)
    credit = models.BigIntegerField(default=0)
    amount = models.BigIntegerField(default=0)
    status = models.CharField(max_length=40, blank=True)

    class Meta:
        ordering = ["date", "id"]


class OnlinePayment(models.Model):
    """One attempt to pay tuition through an internet payment gateway (درگاه پرداخت).

    The receipt (Payment + accounting voucher) is created ONLY after the gateway has verified the payment
    server-to-server, exactly once (see finance/online.py). The amount always comes from this row, never from the
    bank's redirect."""
    STATUSES = [("created", "ایجاد شد"), ("pending", "در انتظار پرداخت در بانک"), ("verifying", "در حال تأیید"),
                ("paid", "پرداخت موفق"), ("failed", "ناموفق"), ("cancelled", "انصراف از پرداخت")]
    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name="online_payments", verbose_name="دانش‌آموز")
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    amount = models.BigIntegerField("مبلغ (ریال)")
    gateway = models.CharField("درگاه", max_length=20)
    status = models.CharField("وضعیت", max_length=10, choices=STATUSES, default="created", db_index=True)
    authority = models.CharField("شناسه‌ی تراکنش درگاه", max_length=80, blank=True, db_index=True)
    ref_id = models.CharField("کد پیگیری بانک", max_length=60, blank=True)
    card = models.CharField("کارت (ماسک‌شده)", max_length=30, blank=True)
    error = models.CharField(max_length=250, blank=True)
    payment = models.OneToOneField(Payment, null=True, blank=True, on_delete=models.SET_NULL, related_name="online")
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [models.UniqueConstraint(fields=["gateway", "ref_id"], condition=~models.Q(ref_id=""),
                                               name="online_payment_unique_ref")]

    def __str__(self):
        return f"{self.student} — {self.amount} ({self.get_status_display()})"
