"""Test accounts for trying the app (one per role), with fresh passwords, written to an Excel file for sharing.

Creates the missing demo people (general manager, deputy, parent of the demo student) and resets the password of
every demo account. Demo accounts are clearly fake (is_demo=True, «نمونه»); delete them before going live:
    python manage.py demo_accounts --delete
"""
import secrets
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from academics.models import Student
from core.models import Branch, OrgRole, Staff, StaffRole, User

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
OUT = Path(settings.BASE_DIR).parent / "reports" / "for_school" / "حساب‌های_آزمایشی.xlsx"

# (national code, first, last, role code, branch?, mobile, login tile)
STAFF = [
    ("0000000019", "موسس", "نمونه", "founder", False, "09120000001"),
    ("0000000061", "مدیر کل", "نمونه", "general_manager", False, "09120000006"),
    ("0000000027", "مدیر", "نمونه", "branch_manager", True, "09120000002"),
    ("0000000086", "معاون", "نمونه", "deputy", True, "09120000007"),
    ("0000000108", "معاون آموزشی", "نمونه", "deputy_edu", True, "09120000010"),
    ("0000000116", "معاون پرورشی", "نمونه", "deputy_cult", True, "09120000011"),
    ("0000000035", "آموزگار", "نمونه", "teacher", True, "09120000003"),
    ("0000000051", "مشاور", "نمونه", "counselor", True, "09120000005"),
    ("0000000043", "حسابدار", "نمونه", "accountant", False, "09120000004"),
]
STUDENT_NC, PARENT_NC = "0000000078", "0000000094"


def _pw():
    return "".join(secrets.choice(ALPHABET) for _ in range(8))


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--delete", action="store_true", help="remove every demo account (before going live)")
        parser.add_argument("--add", action="store_true",
                            help="only create demo accounts that do not exist yet (others keep their passwords)")

    def handle(self, *a, delete=False, add=False, **kw):
        if delete:
            self.purge_demo_finance()
            n = User.objects.filter(is_demo=True).update(is_active=False)
            self.stdout.write(f"deactivated {n} demo accounts")
            return
        if add:
            rows = self.make(only_new=True)
            self.append(rows)
            self.stdout.write(f"{len(rows)} new test accounts → {OUT}")
            return
        rows = self.make()
        self.write(rows)
        self.stdout.write(f"{len(rows)} test accounts → {OUT}")

    @transaction.atomic
    def make(self, only_new=False):
        from .setup_school import Command as Setup
        setup = Setup()
        demo_student = Student.objects.filter(national_code=STUDENT_NC).select_related("branch").first()
        branch = demo_student.branch if demo_student else Branch.objects.order_by("id").first()
        rows = []
        for nc, first, last, code, in_branch, mobile in STAFF:
            if only_new and User.objects.filter(username=nc).exists():
                continue
            role = OrgRole.objects.get(code=code)
            s, _ = Staff.objects.update_or_create(national_code=nc, defaults=dict(
                first_name=first, last_name=last, gender="F", mobile=mobile, extra={"نمونه": "بله"}))
            if not StaffRole.objects.filter(staff=s, role=role).exists():
                StaffRole.objects.filter(staff=s).delete()
                StaffRole.objects.create(staff=s, role=role, branch=branch if (in_branch or role.scope == "branch") else None,
                                         teacher_type="آموزگار" if role.is_teacher else "")
            setup._user_for_staff(s)
            rows.append((role.name, "ورود پرسنل", nc, self._reset(s.user)))
        if demo_student and not only_new:
            setup._user_for_student(demo_student)
            rows.append(("دانش‌آموز", "ورود دانش‌آموزان", STUDENT_NC, self._reset(demo_student.user)))
            if demo_student.father_national_code != PARENT_NC:
                demo_student.father_national_code = PARENT_NC
                demo_student.father_mobile = demo_student.father_mobile or "09120000009"
                demo_student.save(update_fields=["father_national_code", "father_mobile"])
            from hub.parents import ensure_parents
            ensure_parents(demo_student)
            parent = User.objects.get(username=PARENT_NC)
            parent.first_name, parent.last_name = "پدر", "نمونه"
            rows.append(("والدین (پدرِ دانش‌آموز نمونه)", "ورود والدین", PARENT_NC, self._reset(parent)))
        return rows

    @transaction.atomic
    def purge_demo_finance(self):
        """Test payments/charges of demo students (e.g. the pretend online bank) leave the books before launch."""
        from finance import accounting as A
        from finance.models import OnlinePayment, Payment, TuitionCharge
        studs = Student.objects.filter(user__is_demo=True)
        OnlinePayment.objects.filter(student__in=studs).delete()
        n = 0
        for p in Payment.objects.filter(student__in=studs):
            A.drop(p.voucher)
            p.delete()
            n += 1
        for ch in TuitionCharge.objects.filter(student__in=studs):
            A.drop(ch.voucher)
            ch.delete()
            n += 1
        self.stdout.write(f"removed {n} demo finance records (with their vouchers)")

    def _reset(self, u):
        pw = _pw()
        u.set_password(pw)
        u.is_demo, u.is_active = True, True
        u.save()
        return pw

    def append(self, rows):
        """add new rows to the existing sheet and credentials file without touching the old passwords"""
        if not rows:
            return
        if not OUT.exists():
            return self.write(rows)
        from openpyxl import load_workbook
        from openpyxl.styles import Font
        wb = load_workbook(OUT)
        ws = wb.active
        last = max(i for i in range(1, ws.max_row + 1) if ws.cell(i, 3).value) + 1
        ws.insert_rows(last, len(rows))
        for k, r in enumerate(rows):
            for j, v in enumerate(r, start=1):
                c = ws.cell(last + k, j, v)
                if j >= 3:
                    c.font = Font(name="Consolas", size=12, bold=True)
        wb.save(OUT)
        cred = Path(settings.BASE_DIR) / "LOCAL_CREDENTIALS.txt"
        with cred.open("a", encoding="utf-8") as f:
            f.write("".join(f"{r[0]} (نمونه): username={r[2]}  password={r[3]}" + chr(10) for r in rows))

    def write(self, rows):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        wb = Workbook()
        ws = wb.active
        ws.title = "حساب‌های آزمایشی"
        ws.sheet_view.rightToLeft = True
        ws.append(["نقش", "از کدام دکمه‌ی صفحه‌ی اول", "نام کاربری", "رمز عبور"])
        for r in rows:
            ws.append(list(r))
        ws.append([])
        ws.append(["این حساب‌ها فقط برای آزمایش هستند و قبل از راه‌اندازی رسمی غیرفعال می‌شوند."])
        ws.append(["حساب‌های موسس، مدیر کل، مدیر شعبه و حسابدار اطلاعات واقعی دانش‌آموزان و امور مالی را می‌بینند؛ "
                   "فقط به افراد مورد اعتماد بدهید."])
        head = PatternFill("solid", fgColor="4F46E5")
        for c in ws[1]:
            c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), head, Alignment(horizontal="center")
        for col, w in zip("ABCD", (30, 26, 16, 14)):
            ws.column_dimensions[col].width = w
        for row in ws.iter_rows(min_row=2, max_row=len(rows) + 1):
            for c in row[2:]:
                c.font = Font(name="Consolas", size=12, bold=True)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        wb.save(OUT)
        cred = Path(settings.BASE_DIR) / "LOCAL_CREDENTIALS.txt"
        old = cred.read_text(encoding="utf-8").splitlines() if cred.exists() else []
        keep = [l for l in old if l.startswith("Developer")]
        cred.write_text("Local test accounts (do not share; delete demo users before going live)\n\n" + "\n".join(
            keep + [f"{r[0]} (نمونه): username={r[2]}  password={r[3]}" for r in rows]) + "\n", encoding="utf-8")
