"""Excel for the school: everything still missing so that every person can sign in.

Sign-in = national code (username) + a mobile number that receives the first-time code (or a manager's reset).
  دانش‌آموزان   student's national code + father's or mother's mobile
  زبان‌آموزان    learner's national code + a mobile (own or a parent's)
  پرسنل          staff member's national code + own mobile
  والدین         father: national code + mobile · mother: national code + mobile (each parent gets an own login)
Only people with something missing or invalid are listed. Red = must be filled; pink = recommended.
Column A («کد سامانه») lets the returned file be imported back automatically. Usage: manage.py export_login_info
"""
import re
from pathlib import Path

from django.core.management.base import BaseCommand
from django.utils import timezone

from academics.models import Student
from core.jalali import to_jalali
from core.models import Staff
from core.validators import nc_ok

RED, PINK, HEAD, OKC = "FF8A80", "FFD7D2", "312E81", "C8E6C9"
MOB = re.compile(r"^09\d{9}$")


def nc_state(v):
    return "ok" if v and nc_ok(v) else ("bad" if v else "empty")


def mob_state(v):
    return "ok" if v and MOB.match(v) else ("bad" if v else "empty")


def _is_lang(s):
    return s.branch.kind == "institute" or "زبان" in s.branch.name


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--out", default=r"D:\parnian_school\reports\for_school")

    def handle(self, *a, out=None, **kw):
        from openpyxl import Workbook
        j = to_jalali(timezone.localdate())
        stamp = f"{j.year}-{j.month:02d}-{j.day:02d}"
        path = Path(out) / f"اطلاعات_لازم_برای_ورود_{stamp}.xlsx"
        path.parent.mkdir(parents=True, exist_ok=True)

        studs = list(Student.objects.filter(status="active").select_related("branch", "grade", "school_class", "user")
                     .order_by("branch_id", "grade__sort_order", "school_class__name", "last_name", "first_name"))
        studs = [s for s in studs if not (s.user_id and s.user.is_demo)]
        school = [s for s in studs if not _is_lang(s)]
        lang = [s for s in studs if _is_lang(s)]
        staff = [s for s in Staff.objects.filter(is_active=True).select_related("user").prefetch_related("roles__role", "roles__branch")
                 .order_by("last_name", "first_name") if not (s.user_id and s.user.is_demo)]

        sheets = []
        # ---------------------------------------------------------------- students
        rows = []
        for s in school:
            nc, fm, mm = nc_state(s.national_code), mob_state(s.father_mobile), mob_state(s.mother_mobile)
            prob, marks = [], {}
            if nc != "ok":
                prob.append("کد ملی دانش‌آموز " + ("نامعتبر است" if nc == "bad" else "ندارد"))
                marks[7] = RED
            if fm != "ok" and mm != "ok":
                prob.append("موبایل پدر یا مادر ندارد" if "bad" not in (fm, mm) else "موبایل پدر/مادر نامعتبر است")
                marks[8] = marks[9] = RED
            else:
                if fm == "bad":
                    marks[8] = PINK; prob.append("موبایل پدر نامعتبر است")
                if mm == "bad":
                    marks[9] = PINK; prob.append("موبایل مادر نامعتبر است")
            if not s.last_name.strip():
                prob.append("نام خانوادگی خالی است (نام کامل در «نام» ثبت شده)")
                marks[4] = marks[5] = RED
            if prob:
                rows.append(([s.pk, str(s.branch), str(s.grade), s.school_class.name if s.school_class else "", s.first_name,
                              s.last_name, s.father_name, s.national_code or "", s.father_mobile, s.mother_mobile,
                              "؛ ".join(prob)], marks))
        sheets.append(("دانش‌آموزان", ["کد سامانه", "شعبه", "پایه", "کلاس", "نام", "نام خانوادگی", "نام پدر",
                                         "کد ملی دانش‌آموز", "موبایل پدر", "موبایل مادر", "چه چیزی کم است"],
                       rows, len(school), [9, 22, 14, 12, 14, 16, 14, 16, 15, 15, 44]))
        # ---------------------------------------------------------------- language learners
        rows = []
        for s in lang:
            nc, m1, m2 = nc_state(s.national_code), mob_state(s.father_mobile), mob_state(s.mother_mobile)
            prob, marks = [], {}
            if nc != "ok":
                prob.append("کد ملی " + ("نامعتبر است" if nc == "bad" else "ندارد")); marks[5] = RED
            if m1 != "ok" and m2 != "ok":
                prob.append("شماره موبایل ندارد" if "bad" not in (m1, m2) else "شماره موبایل نامعتبر است")
                marks[6] = RED; marks[7] = PINK
            if not s.last_name.strip():
                prob.append("نام خانوادگی خالی است"); marks[3] = marks[4] = RED
            if prob:
                rows.append(([s.pk, s.school_class.name if s.school_class else "", str(s.grade), s.first_name, s.last_name,
                              s.national_code or "", s.father_mobile, s.mother_mobile, "؛ ".join(prob)], marks))
        sheets.append(("زبان‌آموزان", ["کد سامانه", "کلاس / دوره", "سطح", "نام", "نام خانوادگی", "کد ملی",
                                        "موبایل (خود زبان‌آموز یا ولی)", "موبایل دوم (اختیاری)", "چه چیزی کم است"],
                       rows, len(lang), [9, 22, 14, 14, 16, 16, 24, 20, 40]))
        # ---------------------------------------------------------------- staff
        rows = []
        for s in staff:
            nc, m = nc_state(s.national_code), mob_state(s.mobile)
            prob, marks = [], {}
            if nc != "ok":
                prob.append("کد ملی " + ("نامعتبر است" if nc == "bad" else "ندارد")); marks[5] = RED
            if m != "ok":
                prob.append("موبایل " + ("نامعتبر است" if m == "bad" else "ندارد")); marks[6] = RED
            if prob:
                roles = "، ".join(f"{r.role.name}{' · ' + r.branch.name if r.branch_id else ''}" for r in s.roles.all())
                rows.append(([s.pk, s.first_name, s.last_name, roles, "", s.national_code or "", s.mobile, "؛ ".join(prob)],
                             marks))
        for r, _ in rows:
            r.pop(4)
        rows = [(r, {k - 1 if k > 4 else k: v for k, v in m.items()}) for r, m in rows]
        sheets.append(("پرسنل", ["کد سامانه", "نام", "نام خانوادگی", "سمت و شعبه", "کد ملی", "موبایل شخصی",
                                  "چه چیزی کم است"], rows, len(staff), [9, 14, 18, 40, 16, 16, 30]))
        # ---------------------------------------------------------------- parents (school students)
        rows = []
        for s in school:
            fn, fm = nc_state(s.father_national_code), mob_state(s.father_mobile)
            mn, mm = nc_state(s.mother_national_code), mob_state(s.mother_mobile)
            father_ok, mother_ok = fn == "ok" and fm == "ok", mn == "ok" and mm == "ok"
            if father_ok and mother_ok:
                continue
            colour = PINK if (father_ok or mother_ok) else RED
            marks, prob = {}, []
            if not father_ok:
                if fn != "ok":
                    marks[6] = colour
                if fm != "ok":
                    marks[7] = colour
                prob.append("پدر: " + "، ".join(x for x, st in (("کد ملی", fn), ("موبایل", fm)) if st != "ok"))
            if not mother_ok:
                if mn != "ok":
                    marks[9] = colour
                if mm != "ok":
                    marks[10] = colour
                prob.append("مادر: " + "، ".join(x for x, st in (("کد ملی", mn), ("موبایل", mm)) if st != "ok"))
            note = "؛ ".join(prob) + ("" if (father_ok or mother_ok) else " — هیچ‌کدام از والدین هنوز نمی‌توانند وارد شوند")
            rows.append(([s.pk, str(s.branch), f"{s.grade} {s.school_class.name if s.school_class else ''}".strip(),
                          s.full_name, s.father_name, "", s.father_national_code, s.father_mobile, s.mother_name,
                          s.mother_national_code, s.mother_mobile, note], marks))
        for r, _ in rows:
            r.pop(5)
        rows = [(r, {k - 1 if k > 5 else k: v for k, v in m.items()}) for r, m in rows]
        sheets.append(("والدین", ["کد سامانه (دانش‌آموز)", "شعبه", "پایه و کلاس", "نام دانش‌آموز", "نام پدر",
                                   "کد ملی پدر", "موبایل پدر", "نام و نام خانوادگی مادر", "کد ملی مادر", "موبایل مادر",
                                   "چه چیزی کم است"], rows, len(school), [11, 22, 18, 22, 14, 16, 15, 22, 16, 15, 52]))

        self.write(path, sheets, stamp)
        for name, _, rows, total, _ in sheets:
            self.stdout.write(f"{name}: {len(rows)} of {total} need information")
        self.stdout.write(str(path))

    def write(self, path, sheets, stamp):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        wb = Workbook()
        guide = wb.active
        guide.title = "راهنما"
        guide.sheet_view.rightToLeft = True
        thin = Side(style="thin", color="D0D0D0")
        lines = [
            ("اطلاعات لازم برای ورود همه به سامانه‌ی مجتمع آموزشی پرنیان", True),
            (f"تاریخ تهیه: {stamp}", False), ("", False),
            ("هر نفر با «کد ملی» وارد می‌شود. بار اول یک کد تأیید به «موبایل» ثبت‌شده پیامک می‌شود و خودش رمز می‌سازد.", False),
            ("پس برای هر نفر این دو مورد باید درست و کامل باشد:", False),
            ("  • دانش‌آموزان: کد ملی دانش‌آموز + موبایل پدر یا مادر", False),
            ("  • زبان‌آموزان: کد ملی زبان‌آموز + یک شماره موبایل (خودش یا ولی)", False),
            ("  • پرسنل: کد ملی + موبایل شخصی", False),
            ("  • والدین: پدر = کد ملی پدر + موبایل پدر؛ مادر = کد ملی مادر + موبایل مادر (هر کدام حساب جدا دارند)", False),
            ("", False),
            ("در هر برگه فقط افرادی آمده‌اند که چیزی کم یا اشتباه دارند.", False),
            ("خانه‌ی قرمز = حتماً پر شود · خانه‌ی صورتی = بهتر است پر شود (یک راه ورود دیگر هم هست)", False),
            ("اگر در خانه‌ای مقدار هست ولی قرمز است، آن مقدار نادرست است (مثلاً کد ملی با رقم کنترل اشتباه).", False),
            ("کد ملی ۱۰ رقم؛ موبایل ۱۱ رقم و با ۰۹ شروع شود. ستون «کد سامانه» را تغییر ندهید (برای ورود خودکار فایل است).", False),
            ("", False), ("خلاصه:", True)]
        for t, bold in lines:
            guide.append([t])
            guide.cell(guide.max_row, 1).font = Font(bold=bold, size=13 if bold else 11)
        guide.append(["برگه", "کل افراد", "نیاز به تکمیل", "کامل"])
        for c in guide[guide.max_row]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=HEAD)
        for name, _, rows, total, _ in sheets:
            guide.append([name, total, len(rows), total - len(rows)])
        guide.column_dimensions["A"].width = 30
        for col in "BCD":
            guide.column_dimensions[col].width = 14

        for name, head, rows, total, widths in sheets:
            ws = wb.create_sheet(name)
            ws.sheet_view.rightToLeft = True
            ws.append(head)
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor=HEAD)
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.row_dimensions[1].height = 34
            for vals, marks in rows:
                ws.append(vals)
                r = ws.max_row
                for i in range(len(vals)):
                    cell = ws.cell(r, i + 1)
                    cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
                    if i in marks:
                        cell.fill = PatternFill("solid", fgColor=marks[i])
                    if head[i].startswith(("کد ملی", "موبایل")):
                        cell.number_format = "@"
                        cell.value = str(cell.value or "")
                ws.cell(r, len(vals)).alignment = Alignment(wrap_text=True, vertical="top")
            if not rows:
                ws.append(["همه‌ی اطلاعات این گروه کامل است ✓"])
                ws.cell(2, 1).fill = PatternFill("solid", fgColor=OKC)
            for i, w in enumerate(widths):
                ws.column_dimensions[chr(65 + i)].width = w
            ws.freeze_panes = "B2"
            ws.auto_filter.ref = ws.dimensions
        wb.save(path)
