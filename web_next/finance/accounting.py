"""Posting engine: every financial event becomes one balanced voucher.

  شهریه           Dr حساب‌های دریافتنی شهریه (دانش‌آموز) + Dr تخفیفات   / Cr درآمد (بر اساس نوع)
  دریافت نقدی/بانکی Dr صندوق یا بانک                                     / Cr دریافتنی شهریه (دانش‌آموز)
  دریافت چکی       Dr اسناد دریافتنی                                    / Cr دریافتنی شهریه
  چک → خواباندن    Dr اسناد در جریان وصول / Cr اسناد دریافتنی
  چک → وصول        Dr بانک / Cr اسناد در جریان وصول (یا اسناد دریافتنی)
  چک → برگشت       Dr دریافتنی شهریه (دانش‌آموز) / Cr حساب نگهدارنده‌ی چک
  هزینه            Dr حساب هزینه / Cr صندوق یا بانک (یا حساب‌های پرداختنی برای نسیه)
  پرداخت به طرف حساب Dr حساب‌های پرداختنی / Cr صندوق یا بانک (یا اسناد پرداختنی برای چک)
  حقوق             Dr حقوق و دستمزد / Cr بیمه، مالیات، مساعده و صندوق یا بانک (خالص)
"""
from django.db import transaction
from django.db.models import Max

from .models import (EXPENSE_CATEGORIES, Account, FiscalYear, MoneyAccount, Voucher, VoucherLine)

# code, name, level, kind, system_key
CHART = [
    ("1", "دارایی‌ها", 1, "asset", ""),
    ("11", "دارایی‌های جاری", 2, "asset", ""),
    ("1101", "صندوق", 3, "asset", "cash"),
    ("1102", "بانک‌ها", 3, "asset", "bank"),
    ("1103", "حساب‌های دریافتنی شهریه", 3, "asset", "tuition_receivable"),
    ("1104", "اسناد دریافتنی (چک‌های دریافتی)", 3, "asset", "cheques_receivable"),
    ("1105", "اسناد در جریان وصول", 3, "asset", "cheques_in_collection"),
    ("1106", "پیش‌پرداخت‌ها", 3, "asset", "prepaid"),
    ("1107", "مساعده و وام کارکنان", 3, "asset", "staff_advances"),
    ("1108", "سایر حساب‌های دریافتنی", 3, "asset", "other_receivable"),
    ("12", "دارایی‌های ثابت", 2, "asset", ""),
    ("1201", "ساختمان و تأسیسات", 3, "asset", "fa_building"),
    ("1202", "اثاثیه و تجهیزات آموزشی", 3, "asset", "fa_equipment"),
    ("1203", "وسایل نقلیه", 3, "asset", "fa_vehicles"),
    ("1204", "استهلاک انباشته", 3, "asset", "fa_depreciation"),
    ("2", "بدهی‌ها", 1, "liability", ""),
    ("21", "بدهی‌های جاری", 2, "liability", ""),
    ("2101", "حساب‌های پرداختنی (طرف حساب‌ها)", 3, "liability", "payables"),
    ("2102", "اسناد پرداختنی (چک‌های صادره)", 3, "liability", "cheques_payable"),
    ("2103", "حقوق پرداختنی", 3, "liability", "salaries_payable"),
    ("2104", "بیمه‌ی پرداختنی", 3, "liability", "insurance_payable"),
    ("2105", "مالیات پرداختنی", 3, "liability", "tax_payable"),
    ("2106", "پیش‌دریافت شهریه", 3, "liability", "tuition_prepaid"),
    ("2107", "ودیعه و سپرده‌ها", 3, "liability", "deposits"),
    ("3", "حقوق صاحبان سرمایه", 1, "equity", ""),
    ("31", "سرمایه و نتایج", 2, "equity", ""),
    ("3101", "سرمایه", 3, "equity", "capital"),
    ("3102", "برداشت مؤسس", 3, "equity", "drawings"),
    ("3103", "سود و زیان انباشته", 3, "equity", "retained"),
    ("4", "درآمدها", 1, "income", ""),
    ("41", "درآمدهای آموزشی", 2, "income", ""),
    ("4101", "درآمد شهریه", 3, "income", "income_tuition"),
    ("4102", "درآمد سرویس مدارس", 3, "income", "income_service"),
    ("4103", "درآمد کتاب و لوازم", 3, "income", "income_books"),
    ("4104", "درآمد فوق‌برنامه و اردو", 3, "income", "income_extra"),
    ("4105", "سایر درآمدهای آموزشی", 3, "income", "income_other"),
    ("4106", "تخفیفات شهریه (کاهنده‌ی درآمد)", 3, "income", "discounts"),
    ("42", "سایر درآمدها", 2, "income", ""),
    ("4201", "سود سپرده‌ی بانکی", 3, "income", "income_bank"),
    ("4202", "کمک‌های مردمی و هدایا", 3, "income", "income_donations"),
    ("5", "هزینه‌ها", 1, "expense", ""),
    ("51", "هزینه‌های پرسنلی", 2, "expense", ""),
    ("5101", "حقوق و دستمزد", 3, "expense", "exp_salary"),
    ("5102", "بیمه‌ی سهم کارفرما", 3, "expense", "exp_insurance_employer"),
    ("5103", "پاداش و عیدی", 3, "expense", "exp_bonus"),
    ("52", "هزینه‌های اداری و عمومی", 2, "expense", ""),
    ("5201", "اجاره", 3, "expense", "exp_rent"),
    ("5202", "آب و برق و گاز و تلفن", 3, "expense", "exp_utilities"),
    ("5203", "تعمیرات و نگهداری", 3, "expense", "exp_repairs"),
    ("5204", "لوازم‌التحریر و آموزشی", 3, "expense", "exp_supplies"),
    ("5205", "پذیرایی", 3, "expense", "exp_hospitality"),
    ("5206", "حمل و نقل و سرویس", 3, "expense", "exp_transport"),
    ("5207", "تبلیغات", 3, "expense", "exp_ads"),
    ("5208", "مالیات و عوارض", 3, "expense", "exp_taxes"),
    ("5209", "بیمه‌ی اموال", 3, "expense", "exp_insurance"),
    ("5210", "کارمزد بانکی", 3, "expense", "exp_bank"),
    ("5299", "سایر هزینه‌ها", 3, "expense", "exp_other"),
]
EXPENSE_KEYS = dict(zip(EXPENSE_CATEGORIES, ["exp_salary", "exp_rent", "exp_utilities", "exp_repairs", "exp_supplies",
                                             "exp_hospitality", "exp_transport", "exp_ads", "exp_taxes",
                                             "exp_insurance", "exp_other"]))
CHARGE_INCOME = {"شهریه": "income_tuition", "سرویس": "income_service", "کتاب و لوازم": "income_books",
                 "فوق‌برنامه": "income_extra", "اردو": "income_extra"}
METHOD_MONEY_KIND = {"cash": "cash", "card": "pos", "transfer": "bank", "online": "online"}


class PostingError(Exception):
    pass


# ----------------------------------------------------------------------------- setup
def ensure_setup():
    """Chart of accounts, fiscal years (Tir → Khordad, as the school's books in Hana) and default cash/bank."""
    import jdatetime
    by_code = {}
    for code, name, level, kind, key in CHART:
        parent = by_code.get(code[:-1] if level == 2 else code[:2]) if level > 1 else None
        a, _ = Account.objects.get_or_create(code=code, defaults={"name": name, "level": level, "kind": kind,
                                                                  "parent": parent, "system_key": key})
        by_code[code] = a
    for y in (1403, 1404, 1405, 1406):
        start = jdatetime.date(y, 4, 1).togregorian()
        end = (jdatetime.date(y + 1, 4, 1) - jdatetime.timedelta(days=1)).togregorian()
        fy, made = FiscalYear.objects.get_or_create(name=f"{y}-{y + 1}", defaults={"start": start, "end": end})
        if not made and (fy.start, fy.end) != (start, end) and not fy.vouchers.exists():
            fy.start, fy.end = start, end
            fy.save(update_fields=["start", "end"])
    defaults = [("صندوق مرکزی", "cash", "cash"), ("حساب بانکی اصلی", "bank", "bank"),
                ("کارتخوان", "pos", "bank"), ("درگاه اینترنتی", "online", "bank")]
    for name, kind, key in defaults:
        if not MoneyAccount.objects.filter(kind=kind).exists():
            MoneyAccount.objects.create(name=name, kind=kind, account=Account.key(key))


def default_money(method):
    kind = METHOD_MONEY_KIND.get(method, "bank")
    return MoneyAccount.objects.filter(kind=kind, is_active=True).first() or \
        MoneyAccount.objects.filter(is_active=True).first()


# ----------------------------------------------------------------------------- core
def post(date, description, lines, source="manual", branch=None, user=None, is_final=True):
    """lines: dicts {account|key, debit|credit, description, student, staff, party, money_account, branch}."""
    fy = FiscalYear.for_date(date)
    if fy is None:
        raise PostingError("برای این تاریخ سال مالی تعریف نشده است.")
    if fy.is_closed:
        raise PostingError(f"سال مالی {fy} بسته شده و ثبت سند در آن ممکن نیست.")
    rows = []
    for ln in lines:
        d, c = int(ln.get("debit") or 0), int(ln.get("credit") or 0)
        if not d and not c:
            continue
        if d < 0 or c < 0 or (d and c):
            raise PostingError("ردیف نامعتبر.")
        acc = ln.get("account") or Account.key(ln["key"])
        if acc.level != 3:
            raise PostingError(f"ثبت فقط در حساب معین ممکن است ({acc}).")
        rows.append(VoucherLine(account=acc, debit=d, credit=c, description=(ln.get("description") or "")[:200],
                                student=ln.get("student"), staff=ln.get("staff"), party=ln.get("party"),
                                money_account=ln.get("money_account"), branch=ln.get("branch") or branch))
    if len(rows) < 2:
        raise PostingError("سند باید حداقل دو ردیف داشته باشد.")
    if sum(r.debit for r in rows) != sum(r.credit for r in rows):
        raise PostingError("جمع بدهکار و بستانکار برابر نیست.")
    with transaction.atomic():
        n = (Voucher.objects.select_for_update().filter(fiscal_year=fy).aggregate(m=Max("number"))["m"] or 0) + 1
        v = Voucher.objects.create(fiscal_year=fy, number=n, date=date, description=description[:250],
                                   branch=branch, source=source, created_by=user, is_final=is_final)
        for r in rows:
            r.voucher = v
        VoucherLine.objects.bulk_create(rows)
    return v


def drop(voucher):
    if voucher is None:
        return
    if voucher.fiscal_year.is_closed:
        raise PostingError("سند متعلق به سال مالی بسته است و قابل حذف نیست.")
    voucher.delete()


# ----------------------------------------------------------------------------- events
def post_charge(ch, user=None):
    s = ch.student
    income = Account.key(CHARGE_INCOME.get(ch.kind, "income_other"))
    lines = [{"key": "tuition_receivable", "debit": ch.net, "student": s, "description": ch.title},
             {"key": "discounts", "debit": ch.discount, "student": s,
              "description": f"تخفیف{(' ' + ch.discount_type.name) if ch.discount_type else ''}"},
             {"account": income, "credit": ch.amount, "student": s, "description": ch.title}]
    v = post(ch.created_at.date() if ch.created_at else _today(), f"{ch.title} — {s.full_name}", lines, "charge",
             s.branch, user)
    ch.voucher = v
    ch.save(update_fields=["voucher"])
    return v


def post_payment(p, user=None):
    from .models import Cheque
    s = p.student
    if p.method == "cheque":
        debit = {"key": "cheques_receivable", "student": s}
    else:
        ma = p.money_account or default_money(p.method)
        if ma is None:
            raise PostingError("صندوق یا حساب بانکی تعریف نشده است.")
        if p.money_account_id is None:
            p.money_account = ma
        debit = {"account": ma.account, "money_account": ma}
    desc = f"دریافت از {s.full_name}" + (f" — رسید {p.receipt_no}" if p.receipt_no else "")
    lines = [{**debit, "debit": p.amount, "description": desc},
             {"key": "tuition_receivable", "credit": p.amount, "student": s, "description": desc}]
    v = post(p.date, desc, lines, "receipt", s.branch, user)
    p.voucher = v
    p.save(update_fields=["voucher", "money_account"])
    if p.method == "cheque" and not hasattr(p, "cheque"):
        Cheque.objects.create(direction="in", number=p.reference or "—", amount=p.amount, student=s, payment=p,
                              due_date=p.cheque_due or p.date, owner=s.father_name and f"ولی {s.full_name}" or "")
    return v


def _holding_key(status, direction):
    if direction == "out":
        return "cheques_payable" if status == "issued" else None
    return {"in_hand": "cheques_receivable", "deposited": "cheques_in_collection"}.get(status)


def change_cheque(cheque, new_status, date, money_account=None, user=None, note=""):
    """Moves a cheque to a new status and posts the matching voucher."""
    from .models import ChequeEvent
    old = cheque.status
    if new_status == old:
        return None
    allowed = {"in_hand": {"deposited", "cleared", "bounced", "returned"}, "deposited": {"cleared", "bounced"},
               "bounced": {"returned", "in_hand"}, "issued": {"cleared"}}
    if new_status not in allowed.get(old, set()):
        raise PostingError("این تغییر وضعیت برای چک مجاز نیست.")
    who = cheque.student or cheque.party
    hold = _holding_key(old, cheque.direction)
    desc = f"چک {cheque.number} ({who or ''}) — {dict(cheque.STATUSES)[new_status]}"
    lines = []
    if cheque.direction == "out":                                  # issued → cleared
        ma = money_account or cheque.money_account or default_money("transfer")
        lines = [{"key": "cheques_payable", "debit": cheque.amount, "party": cheque.party},
                 {"account": ma.account, "credit": cheque.amount, "money_account": ma}]
    elif new_status == "deposited":
        ma = money_account or cheque.money_account or default_money("transfer")
        cheque.money_account = ma
        lines = [{"key": "cheques_in_collection", "debit": cheque.amount, "student": cheque.student},
                 {"key": hold, "credit": cheque.amount, "student": cheque.student}]
    elif new_status == "cleared":
        ma = money_account or cheque.money_account or default_money("transfer")
        cheque.money_account = ma
        lines = [{"account": ma.account, "debit": cheque.amount, "money_account": ma},
                 {"key": hold, "credit": cheque.amount, "student": cheque.student}]
    elif new_status in ("bounced", "returned") and hold:
        lines = [{"key": "tuition_receivable" if cheque.student else "other_receivable", "debit": cheque.amount,
                  "student": cheque.student, "party": cheque.party},
                 {"key": hold, "credit": cheque.amount, "student": cheque.student}]
    elif old == "bounced" and new_status == "in_hand":            # bounced cheque handed in again
        lines = [{"key": "cheques_receivable", "debit": cheque.amount, "student": cheque.student},
                 {"key": "tuition_receivable", "credit": cheque.amount, "student": cheque.student}]
    v = post(date, desc, [{**l, "description": desc} for l in lines], "cheque",
             cheque.student.branch if cheque.student else None, user) if lines else None
    cheque.status = new_status
    cheque.save()
    ChequeEvent.objects.create(cheque=cheque, status=new_status, date=date, voucher=v, by=user, note=note[:200])
    return v


def post_expense(e, user=None):
    acc = e.account or Account.key(EXPENSE_KEYS.get(e.category, "exp_other"))
    if e.account_id is None:
        e.account = acc
    if e.on_credit:
        if not e.party:
            raise PostingError("برای هزینه‌ی نسیه، طرف حساب را انتخاب کنید.")
        credit = {"key": "payables", "party": e.party}
    else:
        ma = e.money_account or default_money("cash")
        e.money_account = ma
        credit = {"account": ma.account, "money_account": ma}
    desc = f"{e.category}: {e.title}" + (f" — {e.party}" if e.party else "")
    lines = [{"account": acc, "debit": e.amount, "party": e.party, "branch": e.branch, "description": desc},
             {**credit, "credit": e.amount, "description": desc}]
    v = post(e.date, desc, lines, "expense", e.branch, user)
    e.voucher = v
    e.save(update_fields=["voucher", "account", "money_account"])
    return v


def pay_party(party, amount, date, method, money_account=None, cheque_no="", cheque_due=None, user=None, note=""):
    from .models import Cheque
    desc = f"پرداخت به {party}" + (f" — {note}" if note else "")
    if method == "cheque":
        Cheque.objects.create(direction="out", number=cheque_no or "—", amount=amount, party=party,
                              due_date=cheque_due or date, status="issued", money_account=money_account)
        credit = {"key": "cheques_payable", "party": party}
    else:
        ma = money_account or default_money(method)
        credit = {"account": ma.account, "money_account": ma}
    return post(date, desc, [{"key": "payables", "debit": amount, "party": party, "description": desc},
                             {**credit, "credit": amount, "description": desc}], "expense", None, user)


def post_payroll(run, user=None):
    slips = list(run.slips.select_related("staff"))
    if not slips:
        raise PostingError("فیش حقوقی ثبت نشده است.")
    ma = run.money_account or default_money("transfer")
    lines = []
    for p in slips:
        d = f"حقوق {run.month}/{run.year} — {p.staff.full_name}"
        lines += [{"key": "exp_salary", "debit": p.gross, "staff": p.staff, "description": d},
                  {"key": "insurance_payable", "credit": p.insurance, "staff": p.staff, "description": d},
                  {"key": "tax_payable", "credit": p.tax, "staff": p.staff, "description": d},
                  {"key": "staff_advances", "credit": p.other_deductions, "staff": p.staff, "description": d},
                  {"account": ma.account, "credit": p.net, "money_account": ma, "staff": p.staff, "description": d}]
    v = post(run.pay_date, f"حقوق ماه {run.month}/{run.year}" + (f" — {run.branch}" if run.branch else ""),
             lines, "payroll", run.branch, user)
    run.voucher, run.money_account = v, ma
    run.save(update_fields=["voucher", "money_account"])
    return v


def next_receipt_no(date):
    from .models import Payment
    fy = FiscalYear.for_date(date)
    qs = Payment.objects.filter(date__gte=fy.start, date__lte=fy.end) if fy else Payment.objects.all()
    return (qs.aggregate(m=Max("receipt_no"))["m"] or 0) + 1


def _today():
    from django.utils import timezone
    return timezone.localdate()
