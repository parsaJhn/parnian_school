"""Transfer of Hana's books (fiscal 1405, snapshot 1405/09/06) into this app as ONE balanced voucher.

Sources (immutable, data/raw/hana/2026-11-27):
  02_trial_balance_1405.csv  — Hana trial balance (معین + تفصیلی), balanced to the rial
  03_cheques_in_hand.csv     — the 650 received cheques still «عادی» (in hand)

What is created
  * accounts mirroring Hana's subsidiary accounts that have no equivalent here (system_key "hana:<code>")
  * money accounts for Hana's four bank accounts, parties for petty-cash holders and the founder's current account
  * one voucher (source «انتقال از سامانه‌ی قبلی») with every balance; students as details of «پیش‌دریافت شهریه»
    (as in Hana's 211015), students missing from this app's base list stay on «پیش‌دریافت شهریه»
  * per student a Payment (method «opening») or TuitionCharge pointing at that voucher, so student pages show it
  * 650 Cheque records (in hand) with due date, serial and student
Run once:  manage.py import_hana   (refuses to run twice; --dry-run prints the plan)
"""
import csv
from collections import defaultdict
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from academics.models import Student
from core.jalali import parse_jalali
from finance import accounting as A
from finance.models import Account, Cheque, MoneyAccount, Party, Payment, TuitionCharge, Voucher

RAW = Path(r"D:\parnian_school\data\raw\hana\2026-11-27")
SNAPSHOT = "1405/09/06"

# Hana code -> our system_key (accounts that already exist here)
MAP = {"111010": "bank", "111111": "cheques_receivable", "111116": "staff_advances", "111110": "tuition_receivable",
       "211015": "tuition_prepaid", "211019": "insurance_payable", "211035": "fa_depreciation", "3102": "retained",
       "621010": "discounts", "631029": "exp_salary", "631016": "exp_insurance_employer"}
# Hana code -> (parent code here, name) for new accounts
NEW = {"111012": ("11", "تنخواه گردان"), "111121": ("11", "حساب جاری آقای جهانبانی"),
       "211029": ("21", "حساب پرداختنی فنی حرفه‌ای"), "211031": ("21", "حساب پرداختنی انتشارات گویش"),
       "411022": ("41", "سایر درآمدها (آموزشگاه زبان)"), "621017": ("42", "تخفیفات نقدی خرید"),
       "631030": ("51", "بیمه ۷٪ سهم شاغل (پرداخت‌شده توسط مدرسه)"), "611028": ("51", "دستمزد کارگران"),
       "611017": ("52", "حق مؤسس")}
BANK_DETAILS = {"11": ("قرض‌الحسنه حسنات ۶۰۰۲۱۴۰", "حسنات", "6002140"), "12": ("بانک تجارت ۷۲۱۱۱", "تجارت", "72111"),
                "15": ("توسعه تعاون ۰۳۵۲/۱", "توسعه تعاون", "141110111903521"),
                "17": ("بانک مهر ایران ۱۰۰۳۴۷۸۷۶۷۱۵", "مهر ایران", "100347876715")}


def _rows():
    lines = [l for l in open(RAW / "02_trial_balance_1405.csv", encoding="utf-8") if not l.startswith("#")]
    return list(csv.DictReader(lines))


def _rials(k):
    return int(round(float(k) * 1000))


class Command(BaseCommand):
    help = "Transfers Hana's balances (fiscal 1405, 1405/09/06) into one opening voucher + cheques"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def account(self, hana_code, name):
        if hana_code in MAP:
            return Account.key(MAP[hana_code])
        acc = Account.objects.filter(system_key=f"hana:{hana_code}").first()
        if acc:
            return acc
        if hana_code in NEW:
            pcode, nm = NEW[hana_code]
        else:                                           # other Hana expense accounts keep their own name
            pcode, nm = ("51" if hana_code.startswith("63") else "52"), name.strip()
        parent = Account.objects.get(code=pcode)
        n = parent.children.count() + 1
        code = f"{pcode}{n:02d}"
        while Account.objects.filter(code=code).exists():
            n += 1
            code = f"{pcode}{n:02d}"
        return Account.objects.create(code=code, name=nm, level=3, kind=parent.kind, parent=parent,
                                      system_key=f"hana:{hana_code}")

    def handle(self, *args, dry_run=False, **kw):
        A.ensure_setup()
        if Voucher.objects.filter(source="import", description__startswith="انتقال مانده‌ها از هانا").exists():
            raise CommandError("انتقال از هانا قبلاً انجام شده است.")
        date = parse_jalali(SNAPSHOT)
        rows = _rows()
        by_nc = {}
        for s in Student.objects.exclude(national_code__isnull=True):
            by_nc[s.national_code] = s
            by_nc[s.national_code.lstrip("0")] = s
        find = lambda nc: by_nc.get(nc) or by_nc.get(nc.zfill(10)) or by_nc.get(nc.lstrip("0"))
        lines, stats = [], defaultdict(int)

        def line(acc, bal, **kw):
            if bal:
                lines.append({"account": acc, "debit": bal if bal > 0 else 0, "credit": -bal if bal < 0 else 0, **kw})

        with transaction.atomic():
            # ---------------- general accounts (except those split into details below)
            split = {"111010", "111012", "111110", "211015", "111111", "111121", "211029", "211031"}
            for r in rows:
                if r["kind"] == "general" and r["code"] not in split:
                    line(self.account(r["code"], r["name"]), _rials(r["balance_k"]),
                         description=f"مانده‌ی هانا: {r['name'].strip()} ({r['code']})")
                    stats["general"] += 1
            # ---------------- banks
            for r in rows:
                if r["kind"] == "detail" and r["code"] in BANK_DETAILS:
                    name, bank, number = BANK_DETAILS[r["code"]]
                    ma, _ = MoneyAccount.objects.get_or_create(name=name, defaults={
                        "kind": "bank", "bank": bank, "number": number, "account": Account.key("bank")})
                    line(ma.account, _rials(r["balance_k"]), money_account=ma, description=f"مانده‌ی {name} در هانا")
            MoneyAccount.objects.filter(name="حساب بانکی اصلی").update(is_active=False)
            # ---------------- petty cash holders, founder's account, small payables
            petty = self.account("111012", "")
            for code, pname in (("81", "احمد جهانبانی"), ("82", "آقای ملک")):
                r = next(x for x in rows if x["kind"] == "detail" and x["code"] == code)
                p, _ = Party.objects.get_or_create(name=pname, defaults={"kind": "سایر", "note": "تنخواه‌دار"})
                line(petty, _rials(r["balance_k"]), party=p, description=f"تنخواه {pname} (هانا)")
            jah, _ = Party.objects.get_or_create(name="آقای جهانبانی", defaults={"kind": "سایر", "note": "حساب جاری"})
            gen = {r["code"]: r for r in rows if r["kind"] == "general"}
            line(self.account("111121", ""), _rials(gen["111121"]["balance_k"]), party=jah,
                 description="حساب دریافتنی آقای جهانبانی (هانا)")
            for code, pname in (("211029", "فنی و حرفه‌ای"), ("211031", "انتشارات گویش")):
                p, _ = Party.objects.get_or_create(name=pname, defaults={"kind": "تأمین‌کننده"})
                line(self.account(code, ""), _rials(gen[code]["balance_k"]), party=p, description=f"مانده‌ی {pname} (هانا)")
            # ---------------- students (net of پیش دریافت + دریافتنی)
            receivable, prepaid = Account.key("tuition_receivable"), Account.key("tuition_prepaid")
            per_student = []
            for r in rows:
                if r["kind"] != "student":
                    continue
                bal = _rials(r["balance_k"])
                s = find(r["code"])
                if s:
                    line(prepaid, bal, student=s, description="پیش‌دریافت شهریه‌ی دانش‌آموز در هانا")
                    per_student.append((s, bal))
                    stats["students_matched"] += 1
                else:
                    line(prepaid, bal, description=f"دانش‌آموز هانا با کد ملی {r['code']} (در فهرست پایه نیست)")
                    stats["students_unmatched"] += 1
                    stats["unmatched_amount"] += bal
            for code, desc in (("70", "پیش‌دریافت بدون دانش‌آموز («مجتمع آموزشی پرنیان»)"),
                               ("211015", "پیش‌دریافت بدون تفصیل در هانا")):
                r = next(x for x in rows if x["kind"] == "detail" and x["code"] == code)
                line(prepaid, _rials(r["balance_k"]), description=desc)
            r = next(x for x in rows if x["kind"] == "detail" and x["code"] == "111110")
            line(receivable, _rials(r["balance_k"]), description="حساب‌های دریافتنی بدون تفصیل در هانا")
            # ---------------- cheques in hand
            cheques = list(csv.DictReader(l for l in open(RAW / "03_cheques_in_hand.csv", encoding="utf-8")
                                          if not l.startswith("#")))
            chq_acc = Account.key("cheques_receivable")
            per_st = defaultdict(int)
            for c in cheques:
                per_st[c["issuer_detail"]] += int(c["amount"])
            listed = 0
            for nc, amt in per_st.items():
                s = find(nc)
                line(chq_acc, amt, student=s, description="چک‌های نزد صندوق (هانا)" + ("" if s else f" — کد {nc}"))
                listed += amt
            total_chq = _rials(gen["111111"]["balance_k"])
            line(chq_acc, total_chq - listed,
                 description="مانده‌ی اسناد دریافتنی بدون فهرست چک در هانا — نیاز به بررسی حسابدار")
            # ---------------- post
            d, c = sum(l["debit"] for l in lines), sum(l["credit"] for l in lines)
            self.stdout.write(f"lines {len(lines)} · debit {d:,} · credit {c:,} · {dict(stats)}")
            if d != c:
                raise CommandError(f"سند تراز نیست: {d - c:,}")
            v = A.post(date, f"انتقال مانده‌ها از هانا (تراز {SNAPSHOT}، سال مالی ۱۴۰۵)", lines, "import", None, None)
            for s, bal in per_student:
                if bal < 0:
                    Payment.objects.create(student=s, amount=-bal, method="opening", date=date, voucher=v,
                                           note="مانده‌ی پرداختی منتقل‌شده از هانا")
                elif bal > 0:
                    TuitionCharge.objects.create(student=s, kind="سایر", title="مانده‌ی بدهی منتقل‌شده از هانا",
                                                 amount=bal, academic_year="1405-1406", voucher=v)
            n = 0
            for c in cheques:
                s = find(c["issuer_detail"])
                Cheque.objects.create(direction="in", number=c["serial"] or "—", amount=int(c["amount"]), student=s,
                                      due_date=parse_jalali(c["due_date"]), status="in_hand",
                                      owner="" if s else f"کد {c['issuer_detail']}",
                                      note=f"از هانا · دریافت {c['received_date']}")
                n += 1
            self.stdout.write(self.style.SUCCESS(f"سند {v.number} · {len(per_student)} دانش‌آموز · {n} چک"))
            if dry_run:
                transaction.set_rollback(True)
                self.stdout.write("dry run: rolled back")
