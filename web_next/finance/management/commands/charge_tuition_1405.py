"""Tuition 1405-1406 decided by the owner (2026-11-27): elementary grades 1–6 = 500,000,000 rials,
middle school grades 7–9 = 550,000,000 rials. Every ACTIVE school student without a tuition charge of this year gets
one (Hana's grade 4–6 charges of the same amount are kept, not duplicated); then each student's advance payment
(«پیش‌دریافت شهریه») is applied to the tuition. Idempotent: running it again changes nothing.
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Sum

from academics.models import Student
from core.jalali import parse_jalali
from finance import accounting as A
from finance.models import TuitionCharge, VoucherLine

YEAR = "1405-1406"
TITLE = "شهریه‌ی سال تحصیلی ۱۴۰۵-۱۴۰۶"
AMOUNTS = {"دبستان": 500_000_000, "متوسطه اول": 550_000_000}
DATE = "1405/09/06"


def ledger(student, key):
    t = VoucherLine.objects.filter(student=student, account__system_key=key).aggregate(d=Sum("debit"), c=Sum("credit"))
    return (t["d"] or 0) - (t["c"] or 0)


class Command(BaseCommand):
    def handle(self, *a, **kw):
        date = parse_jalali(DATE)
        made = kept = applied = 0
        with transaction.atomic():
            for s in Student.objects.filter(status="active", grade__level__name__in=list(AMOUNTS)).select_related(
                    "grade__level", "branch"):
                amount = AMOUNTS[s.grade.level.name]
                has = TuitionCharge.objects.filter(student=s, kind="شهریه", academic_year=YEAR)
                if has.exists():
                    kept += 1
                    if has.first().amount != amount:
                        self.stdout.write(self.style.WARNING(f"different tuition: {s} {has.first().amount:,}"))
                else:
                    ch = TuitionCharge.objects.create(student=s, kind="شهریه", title=TITLE, amount=amount,
                                                      academic_year=YEAR, due_date=date)
                    A.post_charge(ch)
                    made += 1
                adv = -ledger(s, "tuition_prepaid")            # credit balance = money paid in advance
                rec = ledger(s, "tuition_receivable")          # debit balance = tuition still open
                amt = min(adv, rec)
                if amt > 0:
                    A.post(date, f"تخصیص پیش‌دریافت به شهریه — {s.full_name}", [
                        {"key": "tuition_prepaid", "debit": amt, "student": s, "description": "تخصیص پیش‌دریافت"},
                        {"key": "tuition_receivable", "credit": amt, "student": s, "description": "تخصیص پیش‌دریافت"}],
                        "import", s.branch)
                    applied += amt
        self.stdout.write(self.style.SUCCESS(f"new tuition {made} · already had {kept} · advances applied {applied:,}"))
