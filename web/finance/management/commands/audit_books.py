"""Integrity audit of the books and the student/finance data. Prints every problem; exit code 1 if any ERROR.
Run any time:  manage.py audit_books
"""
import sys
from collections import Counter, defaultdict

from django.core.management.base import BaseCommand
from django.db.models import Count, Q, Sum

from academics.models import ClassEnrollment, SchoolClass, Student
from core.models import Staff
from finance.models import (Account, Cheque, FiscalYear, Payment, TuitionCharge, Voucher, VoucherLine,
                            student_balance)


class Command(BaseCommand):
    def handle(self, *a, **kw):
        self.errors, self.warnings = [], []
        E, W = self.errors.append, self.warnings.append
        ok = lambda m: self.stdout.write(f"  ✓ {m}")
        self.stdout.write("== vouchers")
        t = VoucherLine.objects.aggregate(d=Sum("debit"), c=Sum("credit"))
        t = {k: v or 0 for k, v in t.items()}
        (ok if t["d"] == t["c"] else E)(f"books balance: debit {t['d']:,} = credit {t['c']:,}")
        bad = Voucher.objects.annotate(d=Sum("lines__debit"), c=Sum("lines__credit")).exclude(d=models_F("c"))
        for v in bad:
            E(f"voucher {v.number} not balanced")
        if not bad:
            ok(f"each of {Voucher.objects.count()} vouchers is balanced")
        empty = Voucher.objects.annotate(n=Count("lines")).filter(n__lt=2).count()
        (ok if not empty else E)(f"vouchers with < 2 lines: {empty}")
        dup = Voucher.objects.values("fiscal_year", "number").annotate(n=Count("id")).filter(n__gt=1).count()
        (ok if not dup else E)(f"duplicate voucher numbers: {dup}")
        both = VoucherLine.objects.filter(Q(debit__gt=0, credit__gt=0) | Q(debit=0, credit=0) | Q(debit__lt=0) | Q(credit__lt=0)).count()
        (ok if not both else E)(f"invalid lines (both/none/negative): {both}")
        lvl = VoucherLine.objects.exclude(account__level=3).count()
        (ok if not lvl else E)(f"lines on non-subsidiary accounts: {lvl}")
        nofy = Voucher.objects.exclude(date__gte=models_F("fiscal_year__start"), date__lte=models_F("fiscal_year__end")).count()
        (ok if not nofy else E)(f"vouchers outside their fiscal year: {nofy}")

        self.stdout.write("== Hana transfer still intact")
        def bal(key):
            x = VoucherLine.objects.filter(account__system_key=key).aggregate(d=Sum("debit"), c=Sum("credit"))
            return (x["d"] or 0) - (x["c"] or 0)
        if Voucher.objects.filter(source="import", description__startswith="انتقال مانده‌ها از هانا").exists():
            for key, want in (("bank", 36_375_015_314), ("retained", -16_221_032_050)):
                (ok if bal(key) == want else W)(f"{key}: {bal(key):,} (Hana {want:,})")
        chq = bal("cheques_receivable")
        in_hand = Cheque.objects.filter(direction="in", status="in_hand").aggregate(a=Sum("amount"))["a"] or 0
        ok(f"cheques receivable {chq:,} · cheques in hand listed {in_hand:,} · without list {chq - in_hand:,}")

        self.stdout.write("== tuition and students")
        dupc = TuitionCharge.objects.filter(kind="شهریه").values("student", "academic_year").annotate(n=Count("id")).filter(n__gt=1)
        for d in dupc:
            E(f"student {d['student']} has {d['n']} tuition charges in {d['academic_year']}")
        if not dupc:
            ok("no student has two tuition charges for the same year")
        dupo = Payment.objects.filter(method="opening").values("student").annotate(n=Count("id")).filter(n__gt=1)
        for d in dupo:
            E(f"student {d['student']} has {d['n']} opening payments")
        if not dupo:
            ok("one opening balance per student at most")
        neg = TuitionCharge.objects.filter(Q(amount__lte=0) | Q(discount__lt=0) | Q(discount__gt=models_F("amount"))).count()
        (ok if not neg else E)(f"invalid charges (amount/discount): {neg}")
        nov = TuitionCharge.objects.filter(voucher__isnull=True).count() + Payment.objects.filter(voucher__isnull=True).count()
        (ok if not nov else E)(f"charges/payments without a voucher: {nov}")
        school = Student.objects.filter(status="active", grade__level__name__in=["دبستان", "متوسطه اول"])
        missing = school.exclude(charges__kind="شهریه", charges__academic_year="1405-1406").count()
        (ok if not missing else W)(f"active school students without 1405-1406 tuition: {missing}")
        mism = []
        for s in Student.objects.filter(Q(charges__isnull=False) | Q(payments__isnull=False)).distinct():
            led = sum((l.debit - l.credit) for l in VoucherLine.objects.filter(
                student=s, account__system_key__in=["tuition_receivable", "tuition_prepaid"]))
            sb = student_balance(s)["balance"]
            if led != sb:
                mism.append((s.pk, str(s), sb, led))
        for m in mism[:20]:
            E(f"student page balance ≠ ledger: {m}")
        if not mism:
            ok("for every student, the balance on the student page equals the ledger")
        both_open = 0
        for s in school:
            rec = sum(l.debit - l.credit for l in VoucherLine.objects.filter(student=s, account__system_key="tuition_receivable"))
            pre = sum(l.debit - l.credit for l in VoucherLine.objects.filter(student=s, account__system_key="tuition_prepaid"))
            if rec > 0 and pre < 0:
                both_open += 1
        (ok if not both_open else W)(f"students with open tuition AND unused advance: {both_open}")
        inact = TuitionCharge.objects.filter(kind="شهریه", academic_year="1405-1406").exclude(student__status="active").count()
        (ok if not inact else W)(f"1405-1406 tuition on inactive students: {inact}")

        self.stdout.write("== people")
        nc = Student.objects.exclude(national_code__isnull=True).values("national_code").annotate(n=Count("id")).filter(n__gt=1).count()
        (ok if not nc else E)(f"duplicate student national codes: {nc}")
        names = Counter((s.first_name.strip(), s.last_name.strip(), s.father_name.strip(), s.branch_id)
                        for s in Student.objects.filter(status="active"))
        dn = [k for k, v in names.items() if v > 1]
        for k in dn:
            W(f"same name + father in one branch (check if duplicate): {k[0]} {k[1]} / {k[2] or '—'}")
        if not dn:
            ok("no duplicated active students (name + father + branch)")
        nocls = Student.objects.filter(status="active", school_class__isnull=True).count()
        (ok if not nocls else W)(f"active students without class: {nocls}")
        badcls = Student.objects.filter(status="active", school_class__is_active=False).count()
        (ok if not badcls else W)(f"active students in an inactive (old) class: {badcls}")
        mixed = Student.objects.filter(school_class__isnull=False).exclude(school_class__branch=models_F("branch")).count()
        (ok if not mixed else E)(f"students whose class is in another branch: {mixed}")
        sdup = Staff.objects.values("national_code").annotate(n=Count("id")).filter(n__gt=1).count()
        (ok if not sdup else E)(f"duplicate staff national codes: {sdup}")
        enr = ClassEnrollment.objects.values("student", "school_class").annotate(n=Count("id")).filter(n__gt=1, school_class__isnull=False).count()
        (ok if not enr else W)(f"duplicate class enrolments: {enr}")

        self.stdout.write(f"\nERRORS: {len(self.errors)}")
        for e in self.errors:
            self.stdout.write(self.style.ERROR(f"  ✗ {e}"))
        self.stdout.write(f"WARNINGS: {len(self.warnings)}")
        for w in self.warnings:
            self.stdout.write(self.style.WARNING(f"  ! {w}"))
        if self.errors:
            sys.exit(1)


def models_F(name):
    from django.db.models import F
    return F(name)
