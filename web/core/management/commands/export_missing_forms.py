"""Excel forms for the school to complete missing data (one file for students, one for staff).

Every row = one person with something missing. Red cells = must be filled (essential), light-red = please fill.
Filled cells show the current value so the school can also correct mistakes. Column A («کد سامانه») lets the
returned file be imported back without guessing. Usage: manage.py export_missing_forms [--out DIR]
"""
from pathlib import Path

from django.core.management.base import BaseCommand
from django.utils import timezone

from core import completeness as C
from core.jalali import to_jalali
from core.models import EDUCATION, MARITAL

RED = "FF8A80"        # essential
PINK = "FFD7D2"       # nice to have
HEAD = "263238"


def jd(d):
    if not d:
        return ""
    j = to_jalali(d)
    return f"{j.year}/{j.month:02d}/{j.day:02d}"


def val(obj, key):
    if key == "parent_mobile":
        return obj.father_mobile or obj.mother_mobile
    if key == "school_class":
        return obj.school_class.name if obj.school_class else ""
    if key in ("role", "subject", "classes"):
        return "✓"
    v = getattr(obj, key, "")
    if hasattr(v, "year"):
        return jd(v)
    if key == "gender":
        return {"F": "زن", "M": "مرد"}.get(v, "")
    return "" if v is None else v


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--out", default=r"D:\parnian_school\reports\for_school")

    def handle(self, *a, out=None, **kw):
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        stamp = jd(timezone.localdate()).replace("/", "-")
        demo = lambda o: bool(o.user_id and o.user.is_demo)          # test accounts are not sent to the school
        st_rows = [r for r in C.student_rows() if not demo(r["obj"])]
        sf_rows = [r for r in C.staff_rows() if not demo(r["obj"])]
        f1 = out / f"اطلاعات_ناقص_دانش‌آموزان_{stamp}.xlsx"
        f2 = out / f"اطلاعات_ناقص_پرسنل_{stamp}.xlsx"
        groups = {}
        for r in st_rows:
            if r["missing"]:
                groups.setdefault(str(r["obj"].branch), []).append(r)
        skip = {"school_class", "parent_mobile"}   # class is set in the app; «one parent mobile» → both mobile cells red
        st_fields = [f for f in C.STUDENT_FIELDS if f[0] not in skip]
        n1 = self.book(f1, "دانش‌آموزان", [(name, sorted(rows, key=lambda r: (str(r["obj"].grade), r["obj"].last_name)))
                                            for name, rows in sorted(groups.items())],
                       st_fields, lambda o: [o.first_name, o.last_name, str(o.grade),
                                             o.school_class.name if o.school_class else ""],
                       ["نام", "نام خانوادگی", "پایه", "کلاس"], student=True)
        titles = {"managers": "مدیران", "teachers": "معلمان و مربیان", "others": "سایر پرسنل"}
        sheets = []
        for g in ("managers", "teachers", "others"):
            rows = [r for r in sf_rows if r["group"] == g and r["missing"]]
            if rows:
                sheets.append((titles[g], sorted(rows, key=lambda r: r["obj"].last_name)))
        sf_fields = [f for f in C.STAFF_FIELDS + C.TEACHER_FIELDS if f[0] != "role"]
        n2 = self.book(f2, "پرسنل", sheets, sf_fields,
                       lambda o: [o.first_name, o.last_name, ""], ["نام", "نام خانوادگی", "سمت / شعبه"], student=False)
        self.stdout.write(self.style.SUCCESS(f"{f1} ({n1} نفر)\n{f2} ({n2} نفر)"))

    # ------------------------------------------------------------------
    def book(self, path, who, sheets, fields, ident, ident_heads, student):
        from openpyxl import Workbook
        from openpyxl.comments import Comment
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.datavalidation import DataValidation
        red, pink = PatternFill("solid", fgColor=RED), PatternFill("solid", fgColor=PINK)
        head = PatternFill("solid", fgColor=HEAD)
        thin = Border(*(Side(style="thin", color="CFD8DC"),) * 4)
        wb = Workbook()
        g = wb.active
        g.title = "راهنما"
        g.sheet_view.rightToLeft = True
        guide = [
            (f"فرم تکمیل اطلاعات {who} — مجتمع آموزشی پرنیان", True),
            ("", False),
            ("لطفاً فقط خانه‌های رنگی را پر کنید:", True),
            ("   قرمز = ضروری (بدون آن ورود به سامانه، پیامک یا پرونده ممکن نیست)", False),
            ("   صورتی = لازم برای تکمیل پرونده", False),
            ("خانه‌های سفید اطلاعات فعلی است؛ اگر اشتباه است، اصلاح کنید.", False),
            ("ستون «کد سامانه» را تغییر ندهید و ردیف‌ها را حذف یا جابه‌جا نکنید.", False),
            ("", False),
            ("راهنمای نوشتن:", True),
            ("   تاریخ‌ها شمسی و به شکل ۱۳۹۸/۰۶/۱۵", False),
            ("   موبایل ۱۱ رقم و با ۰۹ شروع شود، مثل ۰۹۱۲۳۴۵۶۷۸۹", False),
            ("   کد ملی ۱۰ رقم (اگر با صفر شروع می‌شود، صفر را هم بنویسید)", False),
            ("   شبا ۲۴ رقم بعد از IR", False),
            ("   برای تحصیلات، جنسیت و وضعیت تأهل از فهرست کشویی انتخاب کنید", False),
            ("", False),
            ("هر برگه (شیت) یک گروه است؛ پایین صفحه‌ی اکسل بین برگه‌ها جابه‌جا شوید.", False),
        ]
        for text, bold in guide:
            g.append([text])
            g.cell(g.max_row, 1).font = Font(bold=bold, size=13 if bold else 12)
        g.column_dimensions["A"].width = 95
        g.append([])
        g.append(["برگه", "تعداد نفر"])
        for name, rows in sheets:
            g.append([name, len(rows)])
        total = 0
        for name, rows in sheets:
            ws = wb.create_sheet(name[:31])
            ws.sheet_view.rightToLeft = True
            heads = ["کد سامانه", "ردیف"] + ident_heads + [f[1] for f in fields]
            ws.append(heads)
            for i, c in enumerate(ws[1], 1):
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = head
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                c.border = thin
            first_field_col = 3 + len(ident_heads)
            for j, (key, label, ess, why) in enumerate(fields):
                ws.cell(1, first_field_col + j).comment = Comment(f"{'ضروری — ' if ess else ''}{why}", "Parnian")
            for n, r in enumerate(rows, 1):
                o = r["obj"]
                idv = ident(o)
                if not student:
                    idv[-1] = r["where"]
                row = [f"{'S' if student else 'P'}{o.pk}", n] + idv + [
                    "" if f[0] in r["missing"] else val(o, f[0]) for f in fields]
                ws.append(row)
                rr = ws.max_row
                no_parent = "parent_mobile" in r["missing"]
                for j, (key, label, ess, why) in enumerate(fields):
                    cell = ws.cell(rr, first_field_col + j)
                    if key in r["missing"]:
                        cell.fill = red if (ess or (no_parent and key in ("father_mobile", "mother_mobile"))) else pink
                    cell.number_format = "@"
                for cell in ws[rr]:
                    cell.border = thin
                    cell.alignment = Alignment(vertical="center")
                    if cell.number_format == "General":
                        cell.number_format = "@"
            total += len(rows)
            last = ws.max_row
            # dropdowns
            def dv_for(key, options):
                if key not in [f[0] for f in fields] or last < 2:
                    return
                col = get_column_letter(first_field_col + [f[0] for f in fields].index(key))
                dv = DataValidation(type="list", formula1='"' + ",".join(options) + '"', allow_blank=True)
                ws.add_data_validation(dv)
                dv.add(f"{col}2:{col}{last}")
            dv_for("education", EDUCATION)
            dv_for("father_education", EDUCATION)
            dv_for("mother_education", EDUCATION)
            dv_for("marital_status", MARITAL)
            dv_for("gender", ["زن", "مرد"])
            widths = [11, 6] + [14] * len(ident_heads) + [max(14, min(26, len(f[1]) + 4)) for f in fields]
            if not student:
                widths[2 + len(ident_heads) - 1] = 34
            for i, w in enumerate(widths, 1):
                ws.column_dimensions[get_column_letter(i)].width = w
            ws.row_dimensions[1].height = 42
            ws.freeze_panes = ws.cell(2, 3 + len(ident_heads))
            ws.auto_filter.ref = f"A1:{get_column_letter(len(heads))}{last}"
            ws.print_options.gridLines = True
            ws.page_setup.orientation = "landscape"
            ws.page_setup.fitToWidth = 1
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.page_setup.fitToHeight = 0
        wb.save(path)
        return total
