"""Accounting reports. Each report returns {"title", "headers", "rows", "totals", "note", "links"}; the same dict is
rendered as an HTML table (templates/finance/report.html) and exported to Excel (?export=xlsx)."""
from collections import defaultdict

from django.db.models import Q, Sum
from django.utils import timezone

from academics.models import Student
from core.jalali import parse_jalali, to_jalali
from core.models import Branch

from .models import (Account, Cheque, Expense, FiscalYear, MoneyAccount, Party, Payment, Payslip, TuitionCharge,
                     VoucherLine)


class Filters:
    def __init__(self, request, branch_ids):
        g = request.GET
        today = timezone.localdate()
        fy = FiscalYear.for_date(today)
        self.start = parse_jalali(g.get("from")) or (fy.start if fy else today.replace(month=1, day=1))
        self.end = parse_jalali(g.get("to")) or today
        self.branch_ids = branch_ids                     # None = every branch
        b = g.get("branch")
        self.branch = Branch.objects.filter(pk=b).first() if b and b.isdigit() else None
        if self.branch and branch_ids is not None and self.branch.pk not in branch_ids:
            self.branch = None
        self.g = g

    @staticmethod
    def jtext(d):
        j = to_jalali(d)
        return f"{j.year}/{j.month:02d}/{j.day:02d}"

    @property
    def from_text(self):
        return self.jtext(self.start)

    @property
    def to_text(self):
        return self.jtext(self.end)

    def lines(self, upto=False, before=False):
        qs = VoucherLine.objects.all()
        if before:
            qs = qs.filter(voucher__date__lt=self.start)
        elif upto:
            qs = qs.filter(voucher__date__lte=self.end)
        else:
            qs = qs.filter(voucher__date__gte=self.start, voucher__date__lte=self.end)
        if self.branch:
            qs = qs.filter(branch=self.branch)
        elif self.branch_ids is not None:
            qs = qs.filter(branch_id__in=self.branch_ids)
        return qs

    def students(self):
        qs = Student.objects.all()
        if self.branch:
            qs = qs.filter(branch=self.branch)
        elif self.branch_ids is not None:
            qs = qs.filter(branch_id__in=self.branch_ids)
        return qs


def _bal(acc_kind, d, c):
    return d - c if acc_kind in ("asset", "expense") else c - d


# ----------------------------------------------------------------------------- general ledger reports
def journal(f):
    qs = f.lines().select_related("voucher", "account", "student", "staff", "party", "money_account").order_by(
        "voucher__date", "voucher__number", "id")[:5000]
    rows, td, tc = [], 0, 0
    for l in qs:
        rows.append([l.voucher.date, l.voucher.number, l.account.code, l.account.name, str(l.detail),
                     l.description or l.voucher.description, l.debit, l.credit])
        td += l.debit
        tc += l.credit
    return {"title": "دفتر روزنامه", "headers": ["تاریخ", "سند", "کد", "حساب", "تفصیلی", "شرح", "بدهکار", "بستانکار"],
            "rows": rows, "totals": ["جمع", "", "", "", "", "", td, tc]}


def trial_balance(f):
    level = int(f.g.get("level") or 3)
    accounts = list(Account.objects.filter(level=level))
    per = f.lines().values("account__code").annotate(d=Sum("debit"), c=Sum("credit"))
    opening = f.lines(before=True).values("account__code").annotate(d=Sum("debit"), c=Sum("credit"))
    agg, op = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0])
    for src, dst in ((per, agg), (opening, op)):
        for r in src:
            for a in accounts:
                if r["account__code"].startswith(a.code):
                    dst[a.code][0] += r["d"] or 0
                    dst[a.code][1] += r["c"] or 0
    rows, tot = [], [0] * 6
    for a in accounts:
        od, oc = op[a.code]
        d, c = agg[a.code]
        end = (od + d) - (oc + c)
        vals = [max(od - oc, 0), max(oc - od, 0), d, c, max(end, 0), max(-end, 0)]
        if any(vals):
            rows.append([a.code, a.name] + vals)
            tot = [x + y for x, y in zip(tot, vals)]
    return {"title": f"تراز آزمایشی ({dict(Account.LEVELS)[level]})",
            "headers": ["کد", "حساب", "مانده‌ی اول دوره بدهکار", "مانده‌ی اول دوره بستانکار", "گردش بدهکار",
                        "گردش بستانکار", "مانده بدهکار", "مانده بستانکار"],
            "rows": rows, "totals": ["", "جمع"] + tot,
            "note": "اگر جمع ستون‌های بدهکار و بستانکار برابر باشد، دفاتر تراز است.", "level": level}


def ledger(f):
    code = f.g.get("account") or "1103"
    acc = Account.objects.filter(code=code).first() or Account.objects.get(code="1103")
    qs = f.lines().filter(account__code__startswith=acc.code)
    op = f.lines(before=True).filter(account__code__startswith=acc.code)
    for key, model in (("student", Student), ("party", Party), ("money", MoneyAccount)):
        v = f.g.get(key)
        if v and v.isdigit():
            field = {"money": "money_account_id"}.get(key, f"{key}_id")
            qs, op = qs.filter(**{field: int(v)}), op.filter(**{field: int(v)})
    o = op.aggregate(d=Sum("debit"), c=Sum("credit"))
    bal = _bal(acc.kind, o["d"] or 0, o["c"] or 0)
    rows = [["", "", "مانده‌ی اول دوره", "", "", "", bal]]
    td = tc = 0
    for l in qs.select_related("voucher", "student", "staff", "party", "money_account", "account").order_by(
            "voucher__date", "voucher__number", "id")[:5000]:
        bal += _bal(acc.kind, l.debit, l.credit)
        td += l.debit
        tc += l.credit
        rows.append([l.voucher.date, l.voucher.number, l.description or l.voucher.description, str(l.detail),
                     l.debit, l.credit, bal])
    return {"title": f"دفتر حساب {acc}", "headers": ["تاریخ", "سند", "شرح", "تفصیلی", "بدهکار", "بستانکار", "مانده"],
            "rows": rows, "totals": ["", "", "جمع گردش", "", td, tc, bal], "account": acc,
            "note": "مانده‌ی مثبت = مطابق ماهیت حساب (بدهکار برای دارایی و هزینه، بستانکار برای بدهی، سرمایه و درآمد)."}


def income_statement(f):
    rows, totals = [], {"income": 0, "expense": 0}
    for kind, title in (("income", "درآمدها"), ("expense", "هزینه‌ها")):
        rows.append([title, "", ""])
        for a in Account.objects.filter(level=3, kind=kind):
            t = f.lines().filter(account=a).aggregate(d=Sum("debit"), c=Sum("credit"))
            v = _bal(kind, t["d"] or 0, t["c"] or 0)
            if v:
                rows.append(["", f"{a.code} · {a.name}", v])
                totals[kind] += v
        rows.append(["", f"جمع {title}", totals[kind]])
    net = totals["income"] - totals["expense"]
    return {"title": "صورت سود و زیان", "headers": ["بخش", "حساب", "مبلغ (ریال)"], "rows": rows,
            "totals": ["", "سود (زیان) خالص دوره" if net >= 0 else "زیان خالص دوره", net]}


def balance_sheet(f):
    rows, sums = [], {}
    upto = f.lines(upto=True)
    for kind, title in (("asset", "دارایی‌ها"), ("liability", "بدهی‌ها"), ("equity", "حقوق صاحبان سرمایه")):
        rows.append([title, "", ""])
        sums[kind] = 0
        for a in Account.objects.filter(level=3, kind=kind):
            t = upto.filter(account=a).aggregate(d=Sum("debit"), c=Sum("credit"))
            v = _bal(kind, t["d"] or 0, t["c"] or 0)
            if v:
                rows.append(["", f"{a.code} · {a.name}", v])
                sums[kind] += v
        if kind == "equity":
            inc = upto.filter(account__kind="income").aggregate(d=Sum("debit"), c=Sum("credit"))
            exp = upto.filter(account__kind="expense").aggregate(d=Sum("debit"), c=Sum("credit"))
            res = ((inc["c"] or 0) - (inc["d"] or 0)) - ((exp["d"] or 0) - (exp["c"] or 0))
            rows.append(["", "سود (زیان) انباشته‌ی تا این تاریخ", res])
            sums[kind] += res
        rows.append(["", f"جمع {title}", sums[kind]])
    return {"title": f"ترازنامه تا {f.to_text}", "headers": ["بخش", "حساب", "مبلغ (ریال)"], "rows": rows,
            "totals": ["", "بدهی + سرمایه", sums["liability"] + sums["equity"]],
            "note": "جمع دارایی‌ها باید با جمع بدهی‌ها و حقوق صاحبان سرمایه برابر باشد."}


def cashbook(f):
    mid = f.g.get("money")
    accounts = MoneyAccount.objects.all()
    if mid and mid.isdigit():
        ma = MoneyAccount.objects.get(pk=mid)
        f.g = f.g.copy()
        f.g["account"], f.g["money"] = ma.account.code, mid
        rep = ledger(f)
        rep["title"] = f"گردش {ma}"
        return rep
    rows, tot = [], [0, 0, 0, 0]
    for ma in accounts:
        o = f.lines(before=True).filter(money_account=ma).aggregate(d=Sum("debit"), c=Sum("credit"))
        p = f.lines().filter(money_account=ma).aggregate(d=Sum("debit"), c=Sum("credit"))
        vals = [(o["d"] or 0) - (o["c"] or 0), p["d"] or 0, p["c"] or 0]
        vals.append(vals[0] + vals[1] - vals[2])
        rows.append([ma.name, ma.get_kind_display()] + vals)
        tot = [x + y for x, y in zip(tot, vals)]
    return {"title": "صندوق و بانک", "headers": ["حساب", "نوع", "مانده‌ی اول دوره", "دریافت", "پرداخت", "مانده"],
            "rows": rows, "totals": ["جمع", ""] + tot,
            "links": [f"?r=cashbook&money={ma.pk}&from={f.from_text}&to={f.to_text}" for ma in accounts]}


# ----------------------------------------------------------------------------- school reports
def _student_money(students):
    ids = [s.pk for s in students]
    ch = {r["student_id"]: r for r in TuitionCharge.objects.filter(student_id__in=ids).values("student_id").annotate(
        a=Sum("amount"), d=Sum("discount"))}
    pa = dict(Payment.objects.filter(student_id__in=ids).values("student_id").annotate(a=Sum("amount"))
              .values_list("student_id", "a"))
    bo = dict(Cheque.objects.filter(student_id__in=ids, status__in=["bounced", "returned"]).values("student_id")
              .annotate(a=Sum("amount")).values_list("student_id", "a"))
    out = {}
    for i in ids:
        a, d = (ch.get(i) or {}).get("a") or 0, (ch.get(i) or {}).get("d") or 0
        paid = (pa.get(i) or 0) - (bo.get(i) or 0)
        out[i] = {"amount": a, "discount": d, "net": a - d, "paid": paid, "rest": a - d - paid}
    return out


def collection(f):
    by = f.g.get("by", "grade")
    studs = list(f.students().filter(status="active").select_related("grade", "school_class", "branch"))
    money = _student_money(studs)
    groups = defaultdict(lambda: [0, 0, 0, 0, 0, 0])
    for s in studs:
        key = (s.branch.name, str(s.grade) if by == "grade" else f"{s.grade} {s.school_class.name if s.school_class else '—'}")
        m = money[s.pk]
        g = groups[key]
        g[0] += 1
        g[1] += m["amount"]
        g[2] += m["discount"]
        g[3] += m["net"]
        g[4] += m["paid"]
        g[5] += m["rest"]
    rows, tot = [], [0] * 6
    for (b, name), v in sorted(groups.items()):
        rows.append([b, name] + v + [round(100 * v[4] / v[3]) if v[3] else 0])
        tot = [x + y for x, y in zip(tot, v)]
    return {"title": "وصول شهریه به تفکیک " + ("پایه" if by == "grade" else "کلاس"),
            "headers": ["شعبه", "پایه" if by == "grade" else "کلاس", "دانش‌آموز", "شهریه", "تخفیف", "خالص", "دریافتی",
                        "مانده", "درصد وصول"],
            "rows": rows, "totals": ["جمع", ""] + tot + [round(100 * tot[4] / tot[3]) if tot[3] else 0]}


def aging(f):
    today = f.end
    studs = list(f.students().filter(status="active").select_related("grade", "branch"))
    money = _student_money(studs)
    rows, tot = [], [0] * 6
    charges = defaultdict(list)
    for ch in TuitionCharge.objects.filter(student__in=studs).prefetch_related("installments"):
        inst = list(ch.installments.all())
        if inst:
            charges[ch.student_id] += [(i.due_date, i.amount) for i in inst]
        else:
            charges[ch.student_id].append((ch.due_date or ch.created_at.date(), ch.net))
    for s in studs:
        rest = money[s.pk]["rest"]
        if rest <= 0:
            continue
        paid = money[s.pk]["paid"]
        buckets = [0] * 5
        for due, amt in sorted(charges[s.pk]):
            take = min(paid, amt)
            paid -= take
            owe = amt - take
            if owe <= 0:
                continue
            days = (today - due).days
            idx = 0 if days <= 0 else 1 if days <= 30 else 2 if days <= 60 else 3 if days <= 90 else 4
            buckets[idx] += owe
        vals = [rest] + buckets
        rows.append([s.full_name, str(s.branch), str(s.grade), s.father_mobile or s.mother_mobile] + vals)
        tot = [x + y for x, y in zip(tot, vals)]
    rows.sort(key=lambda r: -r[-1])
    return {"title": "سن بدهی دانش‌آموزان", "headers": ["دانش‌آموز", "شعبه", "پایه", "موبایل ولی", "کل مانده",
                                                       "سررسید نشده", "۱ تا ۳۰ روز", "۳۱ تا ۶۰ روز", "۶۱ تا ۹۰ روز",
                                                       "بیش از ۹۰ روز"],
            "rows": rows, "totals": ["جمع", "", "", ""] + tot,
            "note": "بدهی بر اساس سررسید قسط‌ها (یا سررسید شهریه) و با تسویه‌ی قدیمی‌ترین قسط اول محاسبه شده است."}


def receipts_daily(f):
    qs = Payment.objects.filter(date__gte=f.start, date__lte=f.end).exclude(method="opening")
    if f.branch:
        qs = qs.filter(student__branch=f.branch)
    elif f.branch_ids is not None:
        qs = qs.filter(student__branch_id__in=f.branch_ids)
    methods = [m for m, _l in Payment._meta.get_field("method").choices if m != "opening"]
    table = defaultdict(lambda: defaultdict(int))
    for r in qs.values("date", "method").annotate(a=Sum("amount")):
        table[r["date"]][r["method"]] += r["a"]
    rows, tot = [], [0] * (len(methods) + 1)
    for d in sorted(table):
        vals = [table[d][m] for m in methods]
        vals.append(sum(vals))
        rows.append([d] + vals)
        tot = [x + y for x, y in zip(tot, vals)]
    labels = dict(Payment._meta.get_field("method").choices)
    return {"title": "دریافت‌های روزانه", "headers": ["تاریخ"] + [labels[m] for m in methods] + ["جمع روز"],
            "rows": rows, "totals": ["جمع"] + tot}


def expenses_matrix(f):
    qs = Expense.objects.filter(date__gte=f.start, date__lte=f.end)
    if f.branch:
        qs = qs.filter(branch=f.branch)
    elif f.branch_ids is not None:
        qs = qs.filter(branch_id__in=f.branch_ids)
    months, table = [], defaultdict(lambda: defaultdict(int))
    for e in qs.values("date", "category", "amount"):
        j = to_jalali(e["date"])
        key = f"{j.year}/{j.month:02d}"
        if key not in months:
            months.append(key)
        table[e["category"]][key] += e["amount"]
    months.sort()
    rows, tot = [], [0] * (len(months) + 1)
    for cat in sorted(table):
        vals = [table[cat][m] for m in months]
        vals.append(sum(vals))
        rows.append([cat] + vals)
        tot = [x + y for x, y in zip(tot, vals)]
    return {"title": "هزینه‌ها به تفکیک نوع و ماه", "headers": ["نوع هزینه"] + months + ["جمع"], "rows": rows,
            "totals": ["جمع"] + tot}


def cheques_report(f):
    qs = Cheque.objects.select_related("student", "party", "money_account")
    st = f.g.get("status")
    if st:
        qs = qs.filter(status=st)
    if f.g.get("due") == "range":
        qs = qs.filter(due_date__gte=f.start, due_date__lte=f.end)
    rows = [[c.get_direction_display(), c.number, c.bank, str(c.student or c.party or ""), c.due_date, c.amount,
             c.get_status_display()] for c in qs[:3000]]
    return {"title": "چک‌ها", "headers": ["نوع", "شماره", "بانک", "طرف", "سررسید", "مبلغ", "وضعیت"], "rows": rows,
            "totals": ["جمع", "", "", "", "", sum(r[5] for r in rows), ""]}


def parties_report(f):
    rows, tot = [], 0
    for p in Party.objects.all():
        t = f.lines(upto=True).filter(party=p, account__system_key="payables").aggregate(d=Sum("debit"), c=Sum("credit"))
        bal = (t["c"] or 0) - (t["d"] or 0)
        rows.append([p.name, p.kind, p.phone, bal])
        tot += bal
    return {"title": "مانده‌ی طرف حساب‌ها (بدهی ما)", "headers": ["طرف حساب", "نوع", "تلفن", "مانده"], "rows": rows,
            "totals": ["جمع", "", "", tot],
            "links": [f"?r=ledger&account=2101&party={p.pk}&from={f.from_text}&to={f.to_text}" for p in Party.objects.all()]}


def payroll_report(f):
    qs = Payslip.objects.filter(run__pay_date__gte=f.start, run__pay_date__lte=f.end).select_related("run", "staff")
    if f.branch:
        qs = qs.filter(run__branch=f.branch)
    rows, tot = [], [0] * 7
    for p in qs:
        vals = [p.base, p.allowances, p.overtime, p.insurance, p.tax, p.other_deductions, p.net]
        rows.append([f"{p.run.year}/{p.run.month:02d}", p.staff.full_name] + vals)
        tot = [x + y for x, y in zip(tot, vals)]
    return {"title": "خلاصه‌ی حقوق", "headers": ["ماه", "پرسنل", "پایه", "مزایا", "اضافه‌کار", "بیمه", "مالیات",
                                                "سایر کسورات", "خالص پرداختی"],
            "rows": rows, "totals": ["جمع", ""] + tot}


def student_list(f):
    studs = list(f.students().filter(status="active").select_related("grade", "school_class", "branch"))
    money = _student_money(studs)
    only = f.g.get("only")
    rows = []
    for s in sorted(studs, key=lambda s: -money[s.pk]["rest"]):
        m = money[s.pk]
        if only == "debtors" and m["rest"] <= 0:
            continue
        rows.append([s.full_name, s.national_code or "", str(s.branch), str(s.grade),
                     s.school_class.name if s.school_class else "", s.father_mobile or s.mother_mobile,
                     m["amount"], m["discount"], m["paid"], m["rest"]])
    return {"title": "حساب دانش‌آموزان", "headers": ["دانش‌آموز", "کد ملی", "شعبه", "پایه", "کلاس", "موبایل ولی",
                                                    "شهریه", "تخفیف", "پرداختی", "مانده"],
            "rows": rows, "totals": ["جمع", "", "", "", "", "", sum(r[6] for r in rows), sum(r[7] for r in rows),
                                     sum(r[8] for r in rows), sum(r[9] for r in rows)]}


REPORTS = [
    # slug, title, group, description, function, filters
    ("student_list", "حساب دانش‌آموزان", "شهریه", "شهریه، تخفیف، پرداختی و مانده‌ی هر دانش‌آموز", student_list, "b"),
    ("collection", "وصول به تفکیک پایه/کلاس", "شهریه", "درصد وصول شهریه برای هر پایه یا کلاس", collection, "b"),
    ("aging", "سن بدهی", "شهریه", "بدهی‌ها بر اساس چند روز از سررسید گذشته", aging, "b"),
    ("receipts_daily", "دریافت‌های روزانه", "شهریه", "جمع دریافت هر روز به تفکیک روش پرداخت", receipts_daily, "bd"),
    ("cheques", "چک‌ها", "شهریه", "چک‌های دریافتی و پرداختی و وضعیت آن‌ها", cheques_report, "d"),
    ("journal", "دفتر روزنامه", "دفاتر", "همه‌ی ردیف‌های اسناد به ترتیب تاریخ", journal, "bd"),
    ("ledger", "دفتر کل و معین", "دفاتر", "گردش و مانده‌ی هر حساب (و هر دانش‌آموز / طرف حساب)", ledger, "bda"),
    ("trial", "تراز آزمایشی", "دفاتر", "گردش و مانده‌ی همه‌ی حساب‌ها در سه سطح", trial_balance, "bdl"),
    ("cashbook", "صندوق و بانک", "دفاتر", "موجودی و گردش هر صندوق و حساب بانکی", cashbook, "bd"),
    ("income", "سود و زیان", "صورت‌های مالی", "درآمدها، هزینه‌ها و نتیجه‌ی دوره", income_statement, "bd"),
    ("balance", "ترازنامه", "صورت‌های مالی", "دارایی‌ها، بدهی‌ها و سرمایه تا یک تاریخ", balance_sheet, "bd"),
    ("expenses", "هزینه‌ها به تفکیک ماه", "هزینه و حقوق", "هر نوع هزینه در هر ماه", expenses_matrix, "bd"),
    ("parties", "مانده‌ی طرف حساب‌ها", "هزینه و حقوق", "بدهی ما به تأمین‌کنندگان و پیمانکاران", parties_report, "d"),
    ("payroll", "خلاصه‌ی حقوق", "هزینه و حقوق", "حقوق، کسورات و خالص پرداختی پرسنل", payroll_report, "bd"),
]
BY_SLUG = {r[0]: r for r in REPORTS}
