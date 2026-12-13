"""Finance v2 screens. Every page shares the same section tabs (templates/finance/_base.html) so nothing disappears
when moving between دانش‌آموزان، دریافت‌ها، چک‌ها، هزینه‌ها، حقوق، اسناد و گزارش‌ها. Every list exports to Excel."""
import datetime as dt

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from academics.models import SchoolClass, Student
from core.export import wants_xlsx, xlsx_response
from core.jalali import JalaliDateField, parse_jalali
from core.models import Branch, Grade, Staff
from core.permissions import finance_branch_ids, has, require
from core.views_auth import audit

from . import accounting as A
from . import reports as R
from .models import (Account, Cheque, DiscountType, Expense, FiscalYear, Installment, MoneyAccount, Party, Payment,
                     PayrollRun, Payslip, TuitionCharge, Voucher, VoucherLine, student_balance)

VIEW = ("finance.view_all", "finance.view_branch")


def _setup():
    if not Account.objects.exists():
        A.ensure_setup()


def _students(user):
    ids = finance_branch_ids(user)
    qs = Student.objects.select_related("branch", "grade", "school_class")
    return qs if ids is None else qs.filter(branch_id__in=ids)


def _branches(user):
    ids = finance_branch_ids(user)
    return Branch.objects.all() if ids is None else Branch.objects.filter(pk__in=ids)


def _edit(request):
    if not has(request.user, "finance.edit"):
        raise PermissionDenied


def _int(v, default=0):
    try:
        return int(str(v).replace(",", "").replace("٬", "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).strip())
    except (TypeError, ValueError):
        return default


class MoneyField(forms.Field):
    """Accepts «12,500,000», Persian digits or plain numbers; returns int rials."""
    widget = forms.TextInput(attrs={"inputmode": "numeric", "data-money": "1"})

    def __init__(self, *, min_value=None, max_value=None, step_size=None, max_length=None, **kw):
        super().__init__(**kw)

    def to_python(self, value):
        if value in (None, ""):
            return None
        n = _int(value, None)
        if n is None or n < 0:
            raise forms.ValidationError("مبلغ را به ریال و به عدد وارد کنید.")
        return n


def _report_page(request, rep, template="finance/report.html", **extra):
    if wants_xlsx(request):
        return xlsx_response(rep["title"].replace(" ", "_"), [(rep["title"], rep["headers"], rep["rows"],
                                                               rep.get("totals"))])
    return render(request, template, {"rep": rep, **extra})


# ----------------------------------------------------------------------------- dashboard
@login_required
@require(*VIEW)
def dashboard(request):
    _setup()
    f = R.Filters(request, finance_branch_ids(request.user))
    studs = list(f.students().filter(status="active"))
    money = R._student_money(studs)
    charged = {k: m for k, m in money.items() if m["amount"] > 0}
    net = sum(m["net"] for m in charged.values())
    paid = sum(m["paid"] for m in charged.values())
    debt = sum(max(m["rest"], 0) for m in charged.values())
    credit = sum(max(-m["rest"], 0) for m in charged.values())
    nocharge = [m for m in money.values() if m["amount"] == 0 and m["paid"] > 0]
    today = timezone.localdate()
    month = today.replace(day=1)
    pay_q = Payment.objects.filter(student__in=studs).exclude(method="opening")
    exp_q = Expense.objects.all() if f.branch_ids is None else Expense.objects.filter(branch_id__in=f.branch_ids)
    cash = []
    for ma in MoneyAccount.objects.filter(is_active=True):
        t = VoucherLine.objects.filter(money_account=ma).aggregate(d=Sum("debit"), c=Sum("credit"))
        cash.append((ma, (t["d"] or 0) - (t["c"] or 0)))
    overdue = 0
    for ch in TuitionCharge.objects.filter(student__in=studs).prefetch_related("installments"):
        overdue += sum(i.amount for i in ch.installments.all() if i.due_date < today)
    branches = []
    for b in Branch.objects.filter(pk__in={s.branch_id for s in studs}):
        bs = [s for s in studs if s.branch_id == b.pk]
        n = sum(money[s.pk]["net"] for s in bs if s.pk in charged)
        p = sum(money[s.pk]["paid"] for s in bs if s.pk in charged)
        nc_paid = sum(money[s.pk]["paid"] for s in bs if s.pk not in charged)
        branches.append({"b": b, "net": n, "paid": p, "rest": n - p, "pct": round(100 * p / n) if n else None,
                         "students": len(bs), "with_tuition": sum(1 for s in bs if s.pk in charged),
                         "nocharge_paid": nc_paid})
    return render(request, "finance/dashboard.html", {
        "tab": "dashboard", "today": today, "net": net, "paid": paid, "rest": debt, "credit": credit,
        "pct": round(100 * paid / net) if net else None, "n_charged": len(charged), "n_students": len(studs),
        "nocharge_n": len(nocharge), "nocharge_paid": sum(m["paid"] for m in nocharge),
        "month_pay": pay_q.filter(date__gte=month).aggregate(a=Sum("amount"))["a"] or 0,
        "month_exp": exp_q.filter(date__gte=month).aggregate(a=Sum("amount"))["a"] or 0,
        "today_pay": pay_q.filter(date=today).aggregate(a=Sum("amount"))["a"] or 0,
        "cash": cash, "branches": branches,
        "cheques_due": Cheque.objects.filter(status__in=["in_hand", "deposited", "issued"],
                                             due_date__lte=today + dt.timedelta(days=14)).select_related(
            "student", "party").order_by("due_date")[:12],
        "cheques_overdue": Cheque.objects.filter(status__in=["in_hand", "deposited", "issued"], due_date__lt=today).count(),
        "recent": pay_q.select_related("student").order_by("-created_at")[:8],
        "debtors_n": sum(1 for m in charged.values() if m["rest"] > 0)})


# ----------------------------------------------------------------------------- students & tuition
@login_required
@require(*VIEW)
def students(request):
    _setup()
    f = R.Filters(request, finance_branch_ids(request.user))
    qs = f.students().filter(status="active").select_related("grade", "school_class", "branch")
    g, c, q = request.GET.get("grade"), request.GET.get("class"), request.GET.get("q", "").strip()
    if g:
        qs = qs.filter(grade_id=g)
    if c:
        qs = qs.filter(school_class_id=c)
    if q:
        from core.search import smart_search
        qs, fuzzy = smart_search(qs, q, ["first_name", "last_name", "national_code", "father_name"])
        if fuzzy:
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    studs = list(qs)
    money = R._student_money(studs)
    only = request.GET.get("only", "")
    rows = []
    for s in sorted(studs, key=lambda s: (-money[s.pk]["rest"], s.last_name)):
        m = money[s.pk]
        if only == "debtors" and m["rest"] <= 0:
            continue
        if only == "nocharge" and m["amount"] > 0:
            continue
        rows.append((s, m))
    if wants_xlsx(request):
        return xlsx_response("students_finance", [("حساب دانش‌آموزان", [
            "دانش‌آموز", "کد ملی", "شعبه", "پایه", "کلاس", "موبایل ولی", "شهریه", "تخفیف", "پرداختی", "مانده"],
            [[s.full_name, s.national_code, s.branch, s.grade, s.school_class.name if s.school_class else "",
              s.father_mobile or s.mother_mobile, m["amount"], m["discount"], m["paid"], m["rest"]] for s, m in rows],
            ["جمع", "", "", "", "", "", sum(m["amount"] for _s, m in rows), sum(m["discount"] for _s, m in rows),
             sum(m["paid"] for _s, m in rows), sum(m["rest"] for _s, m in rows)])])
    classes = SchoolClass.objects.filter(branch__in=_branches(request.user), is_active=True).select_related("grade")
    return render(request, "finance/students.html", {
        "tab": "students", "rows": rows[:500], "n": len(rows), "f": f, "only": only, "q": q,
        "tot": {k: sum(m[k] for _s, m in rows) for k in ("amount", "discount", "paid", "rest")},
        "branches": _branches(request.user), "grades": Grade.objects.filter(pk__in=classes.values("grade_id")),
        "classes": classes})


class PaymentForm(forms.ModelForm):
    date = JalaliDateField(label="تاریخ", year_from=1400)
    cheque_due = JalaliDateField(label="سررسید چک", required=False, year_from=1400)
    cheque_bank = forms.CharField(label="بانک چک", required=False)

    class Meta:
        model = Payment
        fields = ["amount", "method", "money_account", "date", "reference", "cheque_bank", "cheque_due", "note"]
        labels = {"reference": "شماره پیگیری / شماره چک"}
        field_classes = {"amount": MoneyField}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["money_account"].queryset = MoneyAccount.objects.filter(is_active=True)
        self.fields["money_account"].required = False
        self.fields["money_account"].empty_label = "پیش‌فرض بر اساس روش پرداخت"

    def clean_amount(self):
        v = self.cleaned_data.get("amount")
        if not v:
            raise forms.ValidationError("مبلغ را درست وارد کنید.")
        return v

    def clean(self):
        c = super().clean()
        if c.get("method") == "cheque" and not c.get("cheque_due"):
            self.add_error("cheque_due", "سررسید چک لازم است.")
        return c


class ChargeForm(forms.ModelForm):
    installments = forms.IntegerField(label="تعداد قسط", min_value=1, max_value=12, initial=1)
    first_due = JalaliDateField(label="سررسید قسط اول", required=False, year_from=1400)
    gap_months = forms.IntegerField(label="فاصله‌ی قسط‌ها (ماه)", min_value=1, max_value=6, initial=1)

    class Meta:
        model = TuitionCharge
        fields = ["kind", "title", "amount", "discount_type", "discount", "academic_year"]
        field_classes = {"amount": MoneyField, "discount": MoneyField}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["discount"].required = False
        self.fields["discount_type"].queryset = DiscountType.objects.filter(is_active=True)

    def clean_amount(self):
        v = self.cleaned_data.get("amount")
        if not v:
            raise forms.ValidationError("مبلغ را درست وارد کنید.")
        return v

    def clean_discount(self):
        return self.cleaned_data.get("discount") or 0

    def clean(self):
        c = super().clean()
        if c.get("amount") and c.get("discount", 0) > c["amount"]:
            self.add_error("discount", "تخفیف از مبلغ بیشتر است.")
        return c


def _add_months(d, n):
    import jdatetime
    j = jdatetime.date.fromgregorian(date=d)
    m = j.month - 1 + n
    y, m = j.year + m // 12, m % 12 + 1
    day = min(j.day, 29 if m == 12 else (30 if m > 6 else 31))
    return jdatetime.date(y, m, day).togregorian()


def make_charge(student, cd, user):
    ch = TuitionCharge.objects.create(student=student, kind=cd["kind"], title=cd["title"], amount=cd["amount"],
                                      discount=cd.get("discount") or 0, discount_type=cd.get("discount_type"),
                                      academic_year=cd.get("academic_year") or "", created_by=user,
                                      due_date=cd.get("first_due"))
    n = cd.get("installments") or 1
    if cd.get("first_due"):
        base, rest = divmod(ch.net, n)
        for i in range(n):
            Installment.objects.create(charge=ch, due_date=_add_months(cd["first_due"], i * (cd.get("gap_months") or 1)),
                                       amount=base + (rest if i == n - 1 else 0))
    A.post_charge(ch, user)
    return ch


@login_required
@require(*VIEW)
def student_ledger(request, pk):
    _setup()
    s = get_object_or_404(_students(request.user), pk=pk)
    can_edit = has(request.user, "finance.edit")
    pay_form = PaymentForm(request.POST or None, prefix="p", initial={"date": timezone.localdate()}) if can_edit else None
    charge_form = ChargeForm(request.POST or None, prefix="c") if can_edit else None
    if can_edit and request.method == "POST":
        try:
            with transaction.atomic():
                if request.POST.get("delete_payment"):
                    p = get_object_or_404(Payment, pk=request.POST["delete_payment"], student=s)
                    if hasattr(p, "cheque") and p.cheque.status not in ("in_hand",):
                        raise A.PostingError("چک این دریافت جابه‌جا شده؛ اول وضعیت چک را درست کنید.")
                    A.drop(p.voucher)
                    audit(request, "finance_delete", f"{s.full_name}: دریافت {p.amount}")
                    p.delete()
                    messages.success(request, "دریافت حذف و سند آن برگشت خورد.")
                    return redirect("finance:student", pk=pk)
                if request.POST.get("delete_charge"):
                    ch = get_object_or_404(TuitionCharge, pk=request.POST["delete_charge"], student=s)
                    A.drop(ch.voucher)
                    audit(request, "finance_delete", f"{s.full_name}: {ch.title} {ch.amount}")
                    ch.delete()
                    messages.success(request, "بدهی حذف و سند آن برگشت خورد.")
                    return redirect("finance:student", pk=pk)
                form = pay_form if "p-amount" in request.POST else charge_form
                if form.is_valid():
                    if form is pay_form:
                        p = form.save(commit=False)
                        p.student, p.recorded_by = s, request.user
                        p.receipt_no = A.next_receipt_no(p.date)
                        p.save()
                        A.post_payment(p, request.user)
                        if p.method == "cheque":
                            Cheque.objects.filter(payment=p).update(bank=form.cleaned_data.get("cheque_bank", ""))
                        audit(request, "finance_receipt", f"{s.full_name}: {p.amount} رسید {p.receipt_no}")
                        messages.success(request, f"دریافت ثبت شد — رسید شماره {p.receipt_no}.")
                        return redirect(f"/finance/receipts/{p.pk}/print/")
                    make_charge(s, form.cleaned_data, request.user)
                    audit(request, "finance_charge", f"{s.full_name}: {form.cleaned_data['title']}")
                    messages.success(request, "بدهی ثبت شد.")
                    return redirect("finance:student", pk=pk)
        except A.PostingError as e:
            messages.error(request, str(e))
    lines = VoucherLine.objects.filter(student=s, account__system_key__in=["tuition_receivable", "tuition_prepaid"]).select_related(
        "voucher").order_by("voucher__date", "voucher__number", "id")
    bal, stmt = 0, []
    for l in lines:
        bal += l.debit - l.credit
        stmt.append([l.voucher.date, l.voucher.number, l.description or l.voucher.description, l.debit, l.credit, bal])
    if wants_xlsx(request):
        return xlsx_response(f"statement_{s.national_code or s.pk}", [(f"صورت‌حساب {s.full_name}",
                             ["تاریخ", "سند", "شرح", "بدهکار", "بستانکار", "مانده"], stmt, None)])
    return render(request, "finance/student.html", {
        "tab": "students", "s": s, "bal": student_balance(s), "charges": s.charges.prefetch_related("installments"),
        "payments": s.payments.select_related("money_account"), "cheques": s.cheques.all(), "stmt": stmt,
        "pay_form": pay_form, "charge_form": charge_form, "print": request.GET.get("print")})


@login_required
@require("finance.edit")
def charge_group(request):
    """Tuition (or any fee) for a whole branch / grade / class in one go, with installments; existing same-title
    charges are skipped."""
    _setup()
    branches = _branches(request.user)
    classes = SchoolClass.objects.filter(branch__in=branches, is_active=True).select_related("grade", "branch")
    grades = Grade.objects.filter(Q(pk__in=classes.values("grade_id")) |
                                  Q(pk__in=Student.objects.filter(branch__in=branches).values("grade_id"))).distinct()
    form = ChargeForm(request.POST or None, prefix="c", initial={"title": "شهریه‌ی سال تحصیلی ۱۴۰۵-۱۴۰۶"})
    pick = {k: request.POST.get(k, "") for k in ("branch", "grade", "school_class")}
    preview = None
    if request.method == "POST":
        qs = _students(request.user).filter(status="active", branch__in=branches)
        if pick["branch"]:
            qs = qs.filter(branch_id=pick["branch"])
        if pick["grade"]:
            qs = qs.filter(grade_id=pick["grade"])
        if pick["school_class"]:
            qs = qs.filter(school_class_id=pick["school_class"])
        if not pick["branch"]:
            messages.error(request, "حداقل شعبه را انتخاب کنید.")
        elif form.is_valid():
            cd = form.cleaned_data
            studs = list(qs)
            have = set(TuitionCharge.objects.filter(student__in=studs, title=cd["title"]).values_list("student_id", flat=True))
            todo = [s for s in studs if s.pk not in have]
            if request.POST.get("confirm"):
                try:
                    with transaction.atomic():
                        for s in todo:
                            make_charge(s, cd, request.user)
                except A.PostingError as e:
                    messages.error(request, str(e))
                    return redirect("finance:charge_group")
                audit(request, "charge_group", f"{cd['title']} × {len(todo)} · {cd['amount']:,}")
                messages.success(request, f"«{cd['title']}» برای {len(todo)} دانش‌آموز ثبت شد"
                                          + (f"؛ {len(have)} نفر از قبل داشتند." if have else "."))
                return redirect("finance:students")
            preview = {"n": len(todo), "skip": len(have), "total": (cd["amount"] - (cd.get("discount") or 0)) * len(todo)}
    return render(request, "finance/charge_group.html", {"tab": "students", "branches": branches, "grades": grades,
                                                         "classes": classes, "pick": pick, "form": form,
                                                         "preview": preview})


# ----------------------------------------------------------------------------- receipts
@login_required
@require(*VIEW)
def receipts(request):
    f = R.Filters(request, finance_branch_ids(request.user))
    qs = Payment.objects.filter(date__gte=f.start, date__lte=f.end).select_related(
        "student", "student__branch", "money_account")
    if f.branch:
        qs = qs.filter(student__branch=f.branch)
    elif f.branch_ids is not None:
        qs = qs.filter(student__branch_id__in=f.branch_ids)
    m, ma, q = request.GET.get("method"), request.GET.get("money"), request.GET.get("q", "").strip()
    if m:
        qs = qs.filter(method=m)
    if ma:
        qs = qs.filter(money_account_id=ma)
    if q:
        from core.search import norm, smart_search
        exact = qs.filter(receipt_no=_int(norm(q), -1))
        found, fuzzy = smart_search(qs, q, ["student__last_name", "student__first_name", "reference"])
        qs = qs.filter(Q(pk__in=found.values("pk")) | Q(pk__in=exact.values("pk")))
        if fuzzy and not exact.exists():
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    total = qs.aggregate(a=Sum("amount"))["a"] or 0
    if wants_xlsx(request):
        return xlsx_response("receipts", [("دریافت‌ها", ["تاریخ", "رسید", "دانش‌آموز", "شعبه", "روش", "صندوق/بانک",
                                                       "پیگیری", "مبلغ"],
                                           [[p.date, p.receipt_no, p.student.full_name, p.student.branch,
                                             p.get_method_display(), p.money_account or "", p.reference, p.amount]
                                            for p in qs], ["جمع", "", "", "", "", "", "", total])])
    return render(request, "finance/receipts.html", {
        "tab": "receipts", "items": qs[:400], "total": total, "f": f, "branches": _branches(request.user),
        "methods": Payment._meta.get_field("method").choices, "moneys": MoneyAccount.objects.all()})


@login_required
@require(*VIEW)
def receipt_print(request, pk):
    p = get_object_or_404(Payment.objects.select_related("student", "student__branch", "student__grade",
                                                         "money_account", "recorded_by"), pk=pk)
    if not _students(request.user).filter(pk=p.student_id).exists():
        raise PermissionDenied
    from core.models import SiteSettings
    return render(request, "finance/receipt_print.html", {"p": p, "bal": student_balance(p.student),
                                                          "site": SiteSettings.get()})


# ----------------------------------------------------------------------------- cheques
@login_required
@require(*VIEW)
def cheques(request):
    _setup()
    if request.method == "POST":
        _edit(request)
        c = get_object_or_404(Cheque, pk=request.POST.get("cheque"))
        d = parse_jalali(request.POST.get("date")) or timezone.localdate()
        ma = MoneyAccount.objects.filter(pk=request.POST.get("money") or 0).first()
        try:
            A.change_cheque(c, request.POST.get("status"), d, ma, request.user, request.POST.get("note", ""))
            audit(request, "cheque", f"{c.number} → {c.get_status_display()}")
            messages.success(request, f"وضعیت چک {c.number}: {c.get_status_display()}")
        except A.PostingError as e:
            messages.error(request, str(e))
        return redirect(request.get_full_path())
    st = request.GET.get("status", "open")
    qs = Cheque.objects.select_related("student", "party", "money_account")
    if st == "open":
        qs = qs.filter(status__in=["in_hand", "deposited", "issued"])
    elif st:
        qs = qs.filter(status=st)
    d = request.GET.get("dir")
    if d in ("in", "out"):
        qs = qs.filter(direction=d)
    if wants_xlsx(request):
        return xlsx_response("cheques", [("چک‌ها", ["نوع", "شماره", "بانک", "طرف", "سررسید", "مبلغ", "وضعیت"],
                                          [[c.get_direction_display(), c.number, c.bank, c.student or c.party or "",
                                            c.due_date, c.amount, c.get_status_display()] for c in qs],
                                          ["جمع", "", "", "", "", qs.aggregate(a=Sum("amount"))["a"] or 0, ""])])
    today = timezone.localdate()
    return render(request, "finance/cheques.html", {
        "tab": "cheques", "items": qs[:400], "st": st, "dir": d, "today": today, "soon": today + dt.timedelta(days=7),
        "total": qs.aggregate(a=Sum("amount"))["a"] or 0, "moneys": MoneyAccount.objects.filter(kind="bank"),
        "statuses": Cheque.STATUSES})


# ----------------------------------------------------------------------------- expenses & parties
class ExpenseForm(forms.ModelForm):
    date = JalaliDateField(label="تاریخ", year_from=1400)

    class Meta:
        model = Expense
        fields = ["date", "branch", "category", "title", "amount", "money_account", "party", "on_credit", "invoice_no"]
        field_classes = {"amount": MoneyField}

    def __init__(self, *a, user=None, **kw):
        super().__init__(*a, **kw)
        self.fields["money_account"].queryset = MoneyAccount.objects.filter(is_active=True)
        self.fields["money_account"].required = False
        self.fields["money_account"].empty_label = "صندوق (پیش‌فرض)"
        if user is not None:
            self.fields["branch"].queryset = _branches(user)

    def clean_amount(self):
        v = self.cleaned_data.get("amount")
        if not v:
            raise forms.ValidationError("مبلغ را درست وارد کنید.")
        return v

    def clean(self):
        c = super().clean()
        if c.get("on_credit") and not c.get("party"):
            self.add_error("party", "برای هزینه‌ی نسیه طرف حساب را انتخاب کنید.")
        return c


@login_required
@require(*VIEW)
def expenses(request):
    _setup()
    f = R.Filters(request, finance_branch_ids(request.user))
    form = ExpenseForm(request.POST or None, user=request.user, initial={"date": timezone.localdate()}) \
        if has(request.user, "finance.edit") else None
    if request.method == "POST":
        _edit(request)
        try:
            with transaction.atomic():
                if request.POST.get("delete"):
                    e = get_object_or_404(Expense, pk=request.POST["delete"])
                    A.drop(e.voucher)
                    audit(request, "finance_delete", f"هزینه {e.title} {e.amount}")
                    e.delete()
                    messages.success(request, "هزینه حذف شد.")
                    return redirect("finance:expenses")
                if form.is_valid():
                    e = form.save(commit=False)
                    e.recorded_by = request.user
                    e.save()
                    A.post_expense(e, request.user)
                    audit(request, "finance_expense", f"{e.title} {e.amount}")
                    messages.success(request, "هزینه ثبت شد.")
                    return redirect("finance:expenses")
        except A.PostingError as ex:
            messages.error(request, str(ex))
    qs = Expense.objects.filter(date__gte=f.start, date__lte=f.end).select_related("branch", "party", "money_account")
    if f.branch:
        qs = qs.filter(branch=f.branch)
    elif f.branch_ids is not None:
        qs = qs.filter(branch_id__in=f.branch_ids)
    if request.GET.get("cat"):
        qs = qs.filter(category=request.GET["cat"])
    total = qs.aggregate(a=Sum("amount"))["a"] or 0
    if wants_xlsx(request):
        return xlsx_response("expenses", [("هزینه‌ها", ["تاریخ", "نوع", "شرح", "شعبه", "طرف حساب", "پرداخت از", "فاکتور",
                                                     "مبلغ"],
                                           [[e.date, e.category, e.title, e.branch or "", e.party or "",
                                             "نسیه" if e.on_credit else (e.money_account or ""), e.invoice_no, e.amount]
                                            for e in qs], ["جمع", "", "", "", "", "", "", total])])
    return render(request, "finance/expenses.html", {
        "tab": "expenses", "form": form, "items": qs[:300], "total": total, "f": f,
        "by_cat": qs.values("category").annotate(a=Sum("amount")).order_by("-a"),
        "branches": _branches(request.user), "cats": [c for c, _ in Expense._meta.get_field("category").choices],
        "open_dialog": request.method == "POST"})


class PartyForm(forms.ModelForm):
    class Meta:
        model = Party
        fields = ["name", "kind", "national_id", "phone", "iban", "note"]


@login_required
@require(*VIEW)
def parties(request):
    _setup()
    form = PartyForm(request.POST or None) if has(request.user, "finance.edit") else None
    if request.method == "POST":
        _edit(request)
        if request.POST.get("pay"):
            p = get_object_or_404(Party, pk=request.POST["pay"])
            amount = _int(request.POST.get("amount"), -1)
            d = parse_jalali(request.POST.get("date")) or timezone.localdate()
            if amount <= 0:
                messages.error(request, "مبلغ را درست وارد کنید.")
            else:
                try:
                    A.pay_party(p, amount, d, request.POST.get("method", "transfer"),
                                MoneyAccount.objects.filter(pk=request.POST.get("money") or 0).first(),
                                request.POST.get("cheque_no", ""), parse_jalali(request.POST.get("cheque_due")),
                                request.user, request.POST.get("note", ""))
                    audit(request, "finance_pay_party", f"{p} {amount}")
                    messages.success(request, f"پرداخت به {p} ثبت شد.")
                except A.PostingError as e:
                    messages.error(request, str(e))
            return redirect("finance:parties")
        if form.is_valid():
            form.save()
            messages.success(request, "طرف حساب اضافه شد.")
            return redirect("finance:parties")
    f = R.Filters(request, None)
    rep = R.parties_report(f)
    if wants_xlsx(request):
        return xlsx_response("parties", [(rep["title"], rep["headers"], rep["rows"], rep["totals"])])
    return render(request, "finance/parties.html", {
        "tab": "parties", "form": form, "rows": list(zip(Party.objects.all(), rep["rows"])), "total": rep["totals"][-1],
        "moneys": MoneyAccount.objects.filter(is_active=True), "f": f})


# ----------------------------------------------------------------------------- payroll
@login_required
@require(*VIEW)
def payroll(request):
    _setup()
    runs = PayrollRun.objects.select_related("branch").prefetch_related("slips")
    rows = [(r, sum(s.net for s in r.slips.all()), r.slips.count()) for r in runs[:60]]
    return render(request, "finance/payroll.html", {"tab": "payroll", "rows": rows})


SLIP_FIELDS = ["base", "allowances", "overtime", "insurance", "tax", "other_deductions"]


@login_required
@require("finance.edit")
def payroll_edit(request, pk=None):
    import jdatetime
    _setup()
    run = get_object_or_404(PayrollRun, pk=pk) if pk else None
    today = jdatetime.date.fromgregorian(date=timezone.localdate())
    branches = _branches(request.user)
    head = {"year": run.year if run else today.year, "month": run.month if run else today.month,
            "branch": run.branch_id if run else request.GET.get("branch", ""),
            "money": run.money_account_id if run else ""}
    if request.method == "POST":
        head = {k: request.POST.get(k, "") for k in ("year", "month", "branch", "money")}
    staff = Staff.objects.filter(is_active=True).order_by("last_name")
    if head["branch"]:
        staff = staff.filter(roles__branch_id=head["branch"]).distinct()
    last = {}
    for p in Payslip.objects.filter(staff__in=staff).order_by("run__year", "run__month"):
        last[p.staff_id] = p
    existing = {p.staff_id: p for p in run.slips.all()} if run else {}
    rows = []
    for s in staff:
        src = existing.get(s.pk) or last.get(s.pk)
        vals = {k: (request.POST.get(f"{k}-{s.pk}", "") if request.method == "POST" else
                    (getattr(src, k) if src else "")) for k in SLIP_FIELDS}
        rows.append((s, vals))
    if request.method == "POST":
        y, m = _int(head["year"]), _int(head["month"])
        if not (1400 <= y <= 1450 and 1 <= m <= 12):
            messages.error(request, "سال و ماه را درست وارد کنید.")
        else:
            try:
                with transaction.atomic():
                    if run:
                        A.drop(run.voucher)
                        run.slips.all().delete()
                    else:
                        run = PayrollRun(created_by=request.user)
                    run.year, run.month = y, m
                    run.branch = Branch.objects.filter(pk=head["branch"] or 0).first()
                    run.money_account = MoneyAccount.objects.filter(pk=head["money"] or 0).first()
                    run.pay_date = parse_jalali(request.POST.get("pay_date")) or timezone.localdate()
                    run.save()
                    n = 0
                    for s, vals in rows:
                        nums = {k: _int(vals[k]) for k in SLIP_FIELDS}
                        if not any(nums.values()):
                            continue
                        Payslip.objects.create(run=run, staff=s, **nums)
                        n += 1
                    A.post_payroll(run, request.user)
                audit(request, "payroll", f"{m}/{y} · {n} نفر")
                messages.success(request, f"حقوق {m}/{y} برای {n} نفر ثبت و سند آن صادر شد.")
                return redirect("finance:payroll_view", pk=run.pk)
            except A.PostingError as e:
                messages.error(request, str(e))
            except Exception as e:                       # unique (year, month, branch)
                messages.error(request, "حقوق این ماه برای این شعبه قبلاً ثبت شده است." if "UNIQUE" in str(e) else str(e))
    return render(request, "finance/payroll_edit.html", {
        "tab": "payroll", "run": run, "head": head, "rows": rows, "branches": branches,
        "moneys": MoneyAccount.objects.filter(is_active=True), "fields": [
            (k, Payslip._meta.get_field(k).verbose_name) for k in SLIP_FIELDS]})


@login_required
@require(*VIEW)
def payroll_view(request, pk):
    run = get_object_or_404(PayrollRun.objects.select_related("branch", "money_account", "voucher"), pk=pk)
    if request.method == "POST" and request.POST.get("delete"):
        _edit(request)
        try:
            A.drop(run.voucher)
            run.delete()
            messages.success(request, "حقوق این ماه حذف شد.")
        except A.PostingError as e:
            messages.error(request, str(e))
        return redirect("finance:payroll")
    slips = list(run.slips.select_related("staff"))
    headers = ["پرسنل", "پایه", "مزایا", "اضافه‌کار", "ناخالص", "بیمه", "مالیات", "سایر کسورات", "خالص"]
    rows = [[p.staff.full_name, p.base, p.allowances, p.overtime, p.gross, p.insurance, p.tax, p.other_deductions,
             p.net] for p in slips]
    totals = ["جمع"] + [sum(r[i] for r in rows) for i in range(1, 9)]
    if wants_xlsx(request):
        return xlsx_response(f"payroll_{run.year}_{run.month}", [(f"حقوق {run.month}-{run.year}", headers, rows, totals)])
    return render(request, "finance/payroll_view.html", {"tab": "payroll", "run": run, "headers": headers,
                                                         "rows": rows, "totals": totals, "slips": slips})


# ----------------------------------------------------------------------------- vouchers
@login_required
@require(*VIEW)
def vouchers(request):
    _setup()
    f = R.Filters(request, finance_branch_ids(request.user))
    qs = Voucher.objects.filter(date__gte=f.start, date__lte=f.end).select_related("branch", "created_by")
    src, q = request.GET.get("source"), request.GET.get("q", "").strip()
    if src:
        qs = qs.filter(source=src)
    if q:
        from core.search import norm, smart_search
        exact = qs.filter(number=_int(norm(q), -1))
        found, fuzzy = smart_search(qs, q, ["description"])
        qs = qs.filter(Q(pk__in=found.values("pk")) | Q(pk__in=exact.values("pk")))
        if fuzzy and not exact.exists():
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    qs = qs.annotate(total=Sum("lines__debit"))
    if wants_xlsx(request):
        return xlsx_response("vouchers", [("اسناد", ["شماره", "تاریخ", "شرح", "نوع", "مبلغ"],
                                           [[v.number, v.date, v.description, v.get_source_display(), v.total]
                                            for v in qs], None)])
    return render(request, "finance/vouchers.html", {"tab": "vouchers", "items": qs[:400], "f": f,
                                                     "sources": Voucher.SOURCES})


@login_required
@require(*VIEW)
def voucher_detail(request, pk):
    v = get_object_or_404(Voucher, pk=pk)
    if request.method == "POST" and request.POST.get("delete"):
        _edit(request)
        if v.source != "manual":
            messages.error(request, "سندهای خودکار از صفحه‌ی همان دریافت، هزینه یا حقوق حذف می‌شوند.")
        else:
            try:
                A.drop(v)
                messages.success(request, "سند حذف شد.")
                return redirect("finance:vouchers")
            except A.PostingError as e:
                messages.error(request, str(e))
    lines = v.lines.select_related("account", "student", "staff", "party", "money_account")
    d, c = v.totals()
    return render(request, "finance/voucher_detail.html", {"tab": "vouchers", "v": v, "lines": lines, "d": d, "c": c})


@login_required
@require("finance.edit")
def voucher_new(request):
    _setup()
    accounts = Account.objects.filter(level=3, is_active=True)
    rows, error = [], None
    if request.method == "POST":
        idx = sorted({int(k.split("-")[1]) for k in request.POST if k.startswith("l-") and k.endswith("-account")})
        lines = []
        for i in idx:
            acc = accounts.filter(pk=request.POST.get(f"l-{i}-account") or 0).first()
            d, c = _int(request.POST.get(f"l-{i}-debit")), _int(request.POST.get(f"l-{i}-credit"))
            row = {"account": acc, "debit": d, "credit": c, "description": request.POST.get(f"l-{i}-desc", ""),
                   "party": Party.objects.filter(pk=request.POST.get(f"l-{i}-party") or 0).first(),
                   "money_account": MoneyAccount.objects.filter(pk=request.POST.get(f"l-{i}-money") or 0).first()}
            rows.append(row)
            if acc and (d or c):
                lines.append(row)
        date = parse_jalali(request.POST.get("date")) or timezone.localdate()
        try:
            v = A.post(date, request.POST.get("description", "").strip() or "سند دستی", lines, "manual",
                       Branch.objects.filter(pk=request.POST.get("branch") or 0).first(), request.user)
            audit(request, "voucher_manual", f"سند {v.number}")
            messages.success(request, f"سند شماره {v.number} ثبت شد.")
            return redirect("finance:voucher", pk=v.pk)
        except A.PostingError as e:
            error = str(e)
    return render(request, "finance/voucher_new.html", {
        "tab": "vouchers", "accounts": accounts, "rows": rows or [{}, {}], "error": error,
        "parties": Party.objects.all(), "moneys": MoneyAccount.objects.all(), "branches": _branches(request.user),
        "date": request.POST.get("date", R.Filters.jtext(timezone.localdate())),
        "description": request.POST.get("description", "")})


# ----------------------------------------------------------------------------- reports
@login_required
@require(*VIEW)
def reports(request):
    _setup()
    slug = request.GET.get("r")
    if not slug:
        groups = {}
        for s, title, group, desc, _fn, _flt in R.REPORTS:
            groups.setdefault(group, []).append((s, title, desc))
        return render(request, "finance/reports.html", {"tab": "reports", "groups": groups})
    if slug not in R.BY_SLUG:
        return redirect("finance:reports")
    s, title, group, desc, fn, flt = R.BY_SLUG[slug]
    f = R.Filters(request, finance_branch_ids(request.user))
    rep = fn(f)
    return _report_page(request, rep, tab="reports", slug=slug, flt=flt, f=f, branches=_branches(request.user),
                        accounts=Account.objects.all(), statuses=Cheque.STATUSES, report_title=title)


# ----------------------------------------------------------------------------- settings
@login_required
@require(*VIEW)
def settings_view(request):
    _setup()
    if request.method == "POST":
        _edit(request)
        act = request.POST.get("act")
        if act == "account":
            parent = get_object_or_404(Account, pk=request.POST.get("parent"), level=2)
            name = request.POST.get("name", "").strip()
            n = parent.children.count() + 1
            code = f"{parent.code}{n:02d}"
            while Account.objects.filter(code=code).exists():
                n += 1
                code = f"{parent.code}{n:02d}"
            if name:
                Account.objects.create(code=code, name=name, level=3, kind=parent.kind, parent=parent)
                messages.success(request, f"حساب {code} · {name} اضافه شد.")
        elif act == "money":
            kind = request.POST.get("kind", "bank")
            MoneyAccount.objects.create(name=request.POST.get("name", "").strip() or "حساب جدید", kind=kind,
                                        bank=request.POST.get("bank", ""), number=request.POST.get("number", ""),
                                        branch=Branch.objects.filter(pk=request.POST.get("branch") or 0).first(),
                                        account=Account.key("cash" if kind == "cash" else "bank"))
            messages.success(request, "صندوق / حساب بانکی اضافه شد.")
        elif act == "discount":
            name = request.POST.get("name", "").strip()
            if name:
                DiscountType.objects.get_or_create(name=name)
                messages.success(request, "نوع تخفیف اضافه شد.")
        elif act == "fy":
            fy = get_object_or_404(FiscalYear, pk=request.POST.get("fy"))
            fy.is_closed = not fy.is_closed
            fy.save(update_fields=["is_closed"])
            messages.success(request, f"سال مالی {fy} {'بسته' if fy.is_closed else 'باز'} شد.")
        return redirect("finance:settings")
    return render(request, "finance/settings.html", {
        "tab": "settings", "groups": Account.objects.filter(level=2).prefetch_related("children"),
        "moneys": MoneyAccount.objects.select_related("branch"), "discounts": DiscountType.objects.all(),
        "years": FiscalYear.objects.all(), "branches": Branch.objects.all(), "kinds": MoneyAccount.KINDS})



# ----------------------------------------------------------------------------- legacy (LIMS) follow-up
@login_required
@require(*VIEW)
def legacy(request):
    from .models import LegacyItem
    _setup()
    if request.method == "POST":
        _edit(request)
        it = get_object_or_404(LegacyItem, pk=request.POST.get("item"), state="pending")
        act = request.POST.get("act")
        try:
            if act == "post":
                if not it.student:
                    raise A.PostingError("این مورد به دانش‌آموزی در سامانه وصل نیست؛ ابتدا دانش‌آموز را ثبت کنید.")
                desc = f"بدهی سال‌های قبل از LIMS — {it.class_name} ({it.class_code})"
                vch = A.post(timezone.localdate(), f"{desc} — {it.student.full_name}", [
                    {"key": "tuition_receivable", "debit": it.amount, "student": it.student, "description": desc},
                    {"key": "retained", "credit": it.amount, "description": desc}], "import", it.student.branch,
                    request.user)
                TuitionCharge.objects.create(student=it.student, kind="سایر", title=desc[:120], amount=it.amount,
                                             academic_year="قبلی", voucher=vch, created_by=request.user)
                it.voucher, it.state = vch, "posted"
            elif act in ("collected", "dismissed"):
                it.state = act
            it.note = request.POST.get("note", "")[:200]
            it.handled_by, it.handled_at = request.user, timezone.now()
            it.save()
            audit(request, "legacy", f"{it.name} {it.amount} → {it.get_state_display()}")
            messages.success(request, f"{it.name}: {it.get_state_display()}")
        except A.PostingError as e:
            messages.error(request, str(e))
        return redirect(request.get_full_path())
    st = request.GET.get("state", "pending")
    qs = LegacyItem.objects.select_related("student", "student__branch")
    if st:
        qs = qs.filter(state=st)
    k = request.GET.get("kind")
    if k:
        qs = qs.filter(kind=k)
    m = request.GET.get("match")
    if m == "yes":
        qs = qs.filter(student__isnull=False)
    elif m == "no":
        qs = qs.filter(student__isnull=True)
    if wants_xlsx(request):
        return xlsx_response("lims_legacy", [("معوقات LIMS", ["نوع", "نام", "کد ملی", "نام پدر", "کلاس", "کد کلاس",
                                                             "مانده", "تلفن", "شماره چک", "سررسید", "در سامانه", "وضعیت",
                                                             "یادداشت"],
            [[i.get_kind_display(), i.name, i.national_code, i.father_name, i.class_name, i.class_code, i.amount,
              i.phones, i.cheque_no, i.due_date, i.student.branch if i.student else "", i.get_state_display(), i.note]
             for i in qs], None)])
    return render(request, "finance/legacy.html", {
        "tab": "legacy", "items": qs[:500], "st": st, "states": LegacyItem.STATES,
        "total": qs.aggregate(a=Sum("amount"))["a"] or 0, "n": qs.count()})



# ----------------------------------------------------------------------------- LIMS archive (read-only)
@login_required
@require(*VIEW)
def archive(request):
    from .models import ArchiveRecord
    kind = request.GET.get("kind", "journal")
    kind = kind if kind in dict(ArchiveRecord.KINDS) else "journal"
    qs = ArchiveRecord.objects.filter(kind=kind)
    d1, d2 = parse_jalali(request.GET.get("from")), parse_jalali(request.GET.get("to"))
    if d1:
        qs = qs.filter(date__gte=d1)
    if d2:
        qs = qs.filter(date__lte=d2)
    q = request.GET.get("q", "").strip()
    if q:
        from core.search import smart_search
        qs, fuzzy = smart_search(qs, q, ["detail", "account", "doc_no", "description"])
        if fuzzy:
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    st = request.GET.get("status")
    if st:
        qs = qs.filter(status=st)
    view = request.GET.get("view", "lines")
    totals = qs.aggregate(d=Sum("debit"), c=Sum("credit"), a=Sum("amount"))
    if kind == "journal" and view == "accounts":
        rows = list(qs.values("account").annotate(d=Sum("debit"), c=Sum("credit")).order_by("account"))
        headers = ["حساب", "بدهکار", "بستانکار", "مانده"]
        data = [[r["account"], r["d"], r["c"], r["d"] - r["c"]] for r in rows]
    elif kind == "journal":
        headers = ["تاریخ", "سند", "حساب", "تفصیلی", "بدهکار", "بستانکار"]
        data = [[r.jdate, r.doc_no, r.account, r.detail, r.debit, r.credit] for r in qs[:20000]]
    elif kind == "cheque":
        headers = ["سررسید", "شماره", "صاحب چک", "بانک", "مبلغ", "وضعیت در LIMS"]
        data = [[r.jdate, r.doc_no, r.detail, r.account, r.amount, r.status] for r in qs[:20000]]
    else:
        headers = ["تاریخ", "زبان‌آموز", "دوره", "ترم · کلاس", "نوع", "مبلغ"]
        data = [[r.jdate, r.detail, r.account, r.description, r.status, r.amount] for r in qs[:20000]]
    if wants_xlsx(request):
        return xlsx_response(f"lims_{kind}", [(dict(ArchiveRecord.KINDS)[kind], headers, data, None)])
    statuses = list(ArchiveRecord.objects.filter(kind=kind).values_list("status", flat=True).distinct()) \
        if kind != "journal" else []
    return render(request, "finance/archive.html", {
        "tab": "archive", "kind": kind, "kinds": ArchiveRecord.KINDS, "headers": headers, "rows": data[:500],
        "n": len(data), "totals": totals, "view": view, "statuses": statuses})
