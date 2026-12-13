"""Hana, second pass (run once after import_hana):
1. national codes Hana knows for students that have none here (unique name match + valid checksum)
2. move those students' advance lines from the anonymous «پیش‌دریافت» to their own account (+ opening payment)
3. Hana's tuition charges of 1405-1406 (student module: grades 4–6, 500,000,000 rials each) posted as charges
4. advances applied to tuition (Dr پیش‌دریافت / Cr دریافتنی) so every student's two accounts net correctly
"""
import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from academics.models import Student
from core.jalali import parse_jalali
from finance import accounting as A
from finance.models import Payment, TuitionCharge, Voucher, VoucherLine

RAW = Path(r"D:\parnian_school\data\raw\hana\2026-11-27")
DATE = "1405/09/06"
TITLE = "شهریه مصوب دبستان ۱۴۰۵-۱۴۰۶ (هانا)"


def valid_nc(nc):
    if not nc or len(nc) != 10 or not nc.isdigit() or len(set(nc)) == 1:
        return False
    s = sum(int(nc[i]) * (10 - i) for i in range(9)) % 11
    c = int(nc[9])
    return (s < 2 and c == s) or (s >= 2 and c == 11 - s)


def norm(s):
    return " ".join(str(s).replace("ي", "ی").replace("ك", "ک").split())


def _csv(name):
    return list(csv.DictReader(l for l in open(RAW / name, encoding="utf-8") if not l.startswith("#")))


class Command(BaseCommand):
    def handle(self, *a, **kw):
        if TuitionCharge.objects.filter(title=TITLE).exists():
            raise CommandError("این مرحله قبلاً اجرا شده است.")
        date = parse_jalali(DATE)
        opening = Voucher.objects.get(source="import", description__startswith="انتقال مانده‌ها از هانا")
        names = _csv("04_unmatched_student_names.csv")
        idx = {}
        for s in Student.objects.all():
            idx.setdefault(norm(s.full_name), []).append(s)
        dup = {norm(r["full_name"]) for r in names if sum(norm(x["full_name"]) == norm(r["full_name"]) for x in names) > 1}
        used = set(Student.objects.exclude(national_code__isnull=True).values_list("national_code", flat=True))
        linked = unknown = 0
        with transaction.atomic():
            for r in names:
                nc, nm = r["national_code"].zfill(10), norm(r["full_name"])
                hits = idx.get(nm, [])
                line = VoucherLine.objects.filter(voucher=opening, student__isnull=True,
                                                  description__contains=r["national_code"]).first()
                if len(hits) == 1 and nm not in dup and valid_nc(nc) and nc not in used:
                    s = hits[0]
                    if s.national_code and valid_nc(s.national_code):
                        pass                                      # both valid but different: keep ours, link anyway
                    else:
                        s.national_code = nc
                        s.save(update_fields=["national_code"])
                        used.add(nc)
                    if line:
                        line.student = s
                        line.description = "پیش‌دریافت شهریه‌ی دانش‌آموز در هانا"
                        line.save(update_fields=["student", "description"])
                        bal = line.debit - line.credit
                        if bal < 0:
                            Payment.objects.create(student=s, amount=-bal, method="opening", date=date, voucher=opening,
                                                   note="مانده‌ی پرداختی منتقل‌شده از هانا")
                        elif bal > 0:
                            TuitionCharge.objects.create(student=s, kind="سایر", amount=bal, voucher=opening,
                                                         title="مانده‌ی بدهی منتقل‌شده از هانا", academic_year="1405-1406")
                    linked += 1
                elif line:
                    line.description = f"دانش‌آموز هانا: {r['full_name']} — کد ملی {nc} (در فهرست پایه نیست)"
                    line.save(update_fields=["description"])
                    unknown += 1
            # ---- tuition charges from Hana's student module
            by_nc = {s.national_code: s for s in Student.objects.exclude(national_code__isnull=True)}
            charged = missing = 0
            for r in _csv("01_students_bill_1405_1406.csv"):
                amt = int(float(r["debit_k"]) * 1000)
                if amt <= 0:
                    continue
                s = by_nc.get(r["national_code"].zfill(10))
                if not s:
                    missing += 1
                    continue
                ch = TuitionCharge(student=s, kind="شهریه", title=TITLE, amount=amt, academic_year="1405-1406",
                                   due_date=date)
                ch.save()
                ch.created_at = ch.created_at.replace(year=date.year, month=date.month, day=date.day)
                A.post_charge(ch)
                charged += 1
            # ---- apply advances to tuition, per student
            applied = 0
            for s in Student.objects.filter(charges__title=TITLE).distinct():
                adv = -sum(l.debit - l.credit for l in VoucherLine.objects.filter(student=s,
                                                                                   account__system_key="tuition_prepaid"))
                rec = sum(l.debit - l.credit for l in VoucherLine.objects.filter(student=s,
                                                                                 account__system_key="tuition_receivable"))
                amt = min(adv, rec)
                if amt > 0:
                    A.post(date, f"تخصیص پیش‌دریافت به شهریه — {s.full_name}", [
                        {"key": "tuition_prepaid", "debit": amt, "student": s, "description": "تخصیص پیش‌دریافت"},
                        {"key": "tuition_receivable", "credit": amt, "student": s, "description": "تخصیص پیش‌دریافت"}],
                        "import", s.branch)
                    applied += amt
        self.stdout.write(self.style.SUCCESS(
            f"کد ملی/اتصال: {linked} · بدون تطبیق: {unknown} · شهریه: {charged} (بی‌دانش‌آموز {missing}) · "
            f"تخصیص پیش‌دریافت: {applied:,}"))
