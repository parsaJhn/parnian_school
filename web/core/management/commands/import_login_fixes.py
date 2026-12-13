"""Reads the school's filled-in copy of «اطلاعات لازم برای ورود» (export_login_info) and puts every new value where it
belongs: student / learner national codes and mobiles, staff national codes and mobiles, parents' codes, names and
mobiles. Values are validated (national-code checksum, 09xxxxxxxxx mobiles); bad or conflicting values are never
written — they go to a report for the school.

    python manage.py import_login_fixes <file.xlsx>            # dry run: what would change
    python manage.py import_login_fixes <file.xlsx> --apply    # write + history + report
"""
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from academics.models import Student, StudentHistory
from core.models import Staff

FA = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def digits(v):
    return re.sub(r"\D", "", str(v or "").translate(FA))


def nc_ok(c):
    if not re.fullmatch(r"\d{10}", c or "") or len(set(c)) == 1:
        return False
    s = sum(int(c[i]) * (10 - i) for i in range(9)) % 11
    return int(c[9]) == (s if s < 2 else 11 - s)


def nc(v):
    """a national code from a cell: Excel may have dropped leading zeros (8–9 digits)"""
    d = digits(v)
    if 8 <= len(d) <= 9:
        d = d.zfill(10)
    return d


def mobile(v):
    d = digits(v)
    if len(d) == 10 and d.startswith("9"):
        d = "0" + d
    if d.startswith("98") and len(d) == 12:
        d = "0" + d[2:]
    return d


def mob_ok(m):
    return bool(re.fullmatch(r"09\d{9}", m or ""))


def text(v):
    return re.sub(r"\s+", " ", str(v or "")).strip()


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("file")
        p.add_argument("--apply", action="store_true")

    def handle(self, file, apply=False, **kw):
        import openpyxl
        wb = openpyxl.load_workbook(file, read_only=True, data_only=True)
        self.changes, self.problems = [], []
        sheets = {ws.title: [r for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
        with transaction.atomic():
            self.students(sheets.get("دانش‌آموزان", []), "دانش‌آموز")
            self.students(sheets.get("زبان‌آموزان", []), "زبان‌آموز", learners=True)
            self.staff(sheets.get("پرسنل", []))
            self.parents(sheets.get("والدین", []))
            if not apply:
                transaction.set_rollback(True)
        self.stdout.write(f"changes: {len(self.changes)}   problems: {len(self.problems)}   {'APPLIED' if apply else 'dry run'}")
        for c in self.changes:
            self.stdout.write("  + " + " | ".join(str(x) for x in c))
        for p in self.problems:
            self.stdout.write("  ! " + " | ".join(str(x) for x in p))
        if apply:
            self.report()

    # ------------------------------------------------------------------ helpers
    def set(self, obj, field, new, who, label, by_user=None):
        old = getattr(obj, field) or ""
        if not new or new == old:
            return
        if old and old != new:
            self.problems.append((who, label, f"در سامانه «{old}» است ولی در فایل «{new}» آمده؛ تغییری داده نشد"))
            return
        setattr(obj, field, new)
        obj.save(update_fields=[field])
        self.changes.append((who, label, new))
        if isinstance(obj, Student):
            StudentHistory.objects.create(student=obj, change=f"تکمیل از فایل مدرسه: {label} = {new}")

    def code(self, obj, field, raw, who, label, others=Student):
        if raw in (None, ""):
            return
        c = nc(raw)
        if not nc_ok(c):
            self.problems.append((who, label, f"«{raw}» کد ملی معتبر نیست"))
            return
        if others is Student and field == "national_code" and Student.objects.filter(national_code=c).exclude(pk=obj.pk).exists():
            self.problems.append((who, label, f"کد {c} قبلاً برای دانش‌آموز دیگری ثبت شده"))
            return
        if others is Staff and Staff.objects.filter(national_code=c).exclude(pk=obj.pk).exists():
            self.problems.append((who, label, f"کد {c} قبلاً برای همکار دیگری ثبت شده"))
            return
        self.set(obj, field, c, who, label)

    def mob(self, obj, field, raw, who, label):
        if raw in (None, ""):
            return
        m = mobile(raw)
        if not mob_ok(m):
            self.problems.append((who, label, f"«{raw}» شماره موبایل معتبر نیست"))
            return
        self.set(obj, field, m, who, label)

    # ------------------------------------------------------------------ sheets
    def students(self, rows, kind, learners=False):
        head = [text(h) for h in rows[0]] if rows else []
        for r in rows[1:]:
            row = dict(zip(head, r))
            pk = row.get("کد سامانه")
            if not pk:
                continue
            s = Student.objects.filter(pk=pk).first()
            if not s:
                self.problems.append((f"{kind} {pk}", "", "در سامانه پیدا نشد"))
                continue
            who = f"{kind} {s.full_name} ({pk})"
            if not learners:
                ln = text(row.get("نام خانوادگی"))
                if ln and not s.last_name:
                    self.set(s, "last_name", ln, who, "نام خانوادگی")
                self.code(s, "national_code", row.get("کد ملی دانش‌آموز"), who, "کد ملی")
                self.mob(s, "father_mobile", row.get("موبایل پدر"), who, "موبایل پدر")
                self.mob(s, "mother_mobile", row.get("موبایل مادر"), who, "موبایل مادر")
            else:
                self.code(s, "national_code", row.get("کد ملی"), who, "کد ملی")
                self.mob(s, "father_mobile", row.get("موبایل (خود زبان‌آموز یا ولی)"), who, "موبایل")
                self.mob(s, "mother_mobile", row.get("موبایل دوم (اختیاری)"), who, "موبایل دوم")

    def staff(self, rows):
        head = [text(h) for h in rows[0]] if rows else []
        for r in rows[1:]:
            row = dict(zip(head, r))
            pk = row.get("کد سامانه")
            if not pk:
                continue
            st = Staff.objects.filter(pk=pk).first()
            if not st:
                self.problems.append((f"همکار {pk}", "", "در سامانه پیدا نشد"))
                continue
            who = f"همکار {st.first_name} {st.last_name} ({pk})"
            self.code(st, "national_code", row.get("کد ملی"), who, "کد ملی", others=Staff)
            self.mob(st, "mobile", row.get("موبایل شخصی"), who, "موبایل")

    def parents(self, rows):
        head = [text(h) for h in rows[0]] if rows else []
        for r in rows[1:]:
            row = dict(zip(head, r))
            pk = row.get("کد سامانه (دانش‌آموز)")
            if not pk:
                continue
            s = Student.objects.filter(pk=pk).first()
            if not s:
                self.problems.append((f"دانش‌آموز {pk}", "", "در سامانه پیدا نشد"))
                continue
            who = f"والدین {s.full_name} ({pk})"
            mname = text(row.get("نام و نام خانوادگی مادر"))
            mcode = row.get("کد ملی مادر")
            m = re.search(r"[\d۰-۹]{8,11}", mname)              # a code typed into the name cell
            if m and not mcode:
                mcode, mname = m.group(0), text(mname.replace(m.group(0), ""))
            self.code(s, "father_national_code", row.get("کد ملی پدر"), who, "کد ملی پدر", others=None)
            self.mob(s, "father_mobile", row.get("موبایل پدر"), who, "موبایل پدر")
            if mname and not s.mother_name:
                self.set(s, "mother_name", mname, who, "نام مادر")
            self.code(s, "mother_national_code", mcode, who, "کد ملی مادر", others=None)
            self.mob(s, "mother_mobile", row.get("موبایل مادر"), who, "موبایل مادر")

    def report(self):
        from openpyxl import Workbook
        out = Path(settings.BASE_DIR).parent / "reports" / "for_school" / "نتیجه‌ی_ورود_اطلاعات_تکمیلی.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.title = "ثبت شد"
        ws.sheet_view.rightToLeft = True
        ws.append(["شخص", "مورد", "مقدار ثبت‌شده"])
        for c in self.changes:
            ws.append(list(c))
        ws2 = wb.create_sheet("نیاز به اصلاح")
        ws2.sheet_view.rightToLeft = True
        ws2.append(["شخص", "مورد", "مشکل"])
        for p in self.problems:
            ws2.append(list(p))
        for w in (ws, ws2):
            for col, width in zip("ABC", (40, 18, 70)):
                w.column_dimensions[col].width = width
        wb.save(out)
        self.stdout.write(f"report → {out}")
