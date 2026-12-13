"""«اطلاعات ناقص»: what the school still has to collect, per group, with an Excel file to hand out."""
import io

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from . import completeness as C
from .permissions import require

GROUPS = [("students", "دانش‌آموزان"), ("teachers", "معلمان و مربیان"), ("managers", "مدیران"),
          ("others", "سایر پرسنل")]


def collect():
    st = C.student_rows()
    sf = C.staff_rows()
    data = {"students": st}
    for g in ("teachers", "managers", "others"):
        data[g] = [r for r in sf if r["group"] == g]
    fields = {"students": C.STUDENT_FIELDS, "teachers": C.STAFF_FIELDS + C.TEACHER_FIELDS,
              "managers": C.STAFF_FIELDS, "others": C.STAFF_FIELDS}
    return data, fields


@login_required
@require("dashboard.founder", "staff.edit", "students.edit")
def missing_info(request):
    data, fields = collect()
    if request.GET.get("export") == "xlsx":
        return _excel(data, fields)
    g = request.GET.get("g", "students")
    g = g if g in data else "students"
    rows = sorted(data[g], key=lambda r: (-len(r["essential"]), -len(r["missing"])))
    labels = {k: lbl for k, lbl, _e, _w in fields[g]}
    only = request.GET.get("only") == "essential"
    if only:
        rows = [r for r in rows if r["essential"]]
    for r in rows:
        r["labels"] = [labels.get(k, k) for k in r["missing"]]
        r["ess_labels"] = [labels.get(k, k) for k in r["essential"]]
    tabs = [(k, t, len(data[k]), C.overall(data[k])) for k, t in GROUPS]
    return render(request, "core/missing_info.html", {
        "tabs": tabs, "g": g, "rows": rows[:400], "n_rows": len(rows), "only": only,
        "summary": C.summary(data[g], fields[g]), "overall": C.overall(data[g]), "gaps": C.org_gaps(),
        "n_people": len(data[g])})


def _excel(data, fields):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    yellow = PatternFill("solid", fgColor="FFF3B0")
    red = PatternFill("solid", fgColor="FFD6D6")
    head = Font(bold=True)
    ws = wb.active
    ws.title = "خلاصه"
    ws.sheet_view.rightToLeft = True
    ws.append(["گروه", "اطلاعات", "ضروری؟", "تعداد افرادی که ندارند", "درصد", "کاربرد"])
    for k, title in GROUPS:
        for label, ess, why, n, pct, _key in C.summary(data[k], fields[k]):
            if n:
                ws.append([title, label, "ضروری" if ess else "", n, f"{pct}%", why])
    ws.append([])
    ws.append(["کمبودهای سازمانی"])
    for kind, name, what in C.org_gaps():
        ws.append([kind, name, what])
    for row in ws.iter_rows(min_row=1, max_row=1):
        for c in row:
            c.font = head
    for k, title in GROUPS:
        sh = wb.create_sheet(title)
        sh.sheet_view.rightToLeft = True
        f = fields[k]
        cols = ["ردیف", "نام و نام خانوادگی", "کد ملی", "شعبه / کلاس / نقش", "درصد کامل بودن"] + [lbl for _k, lbl, _e, _w in f]
        sh.append(cols)
        for i, r in enumerate(sorted(data[k], key=lambda r: r["where"]), 1):
            o = r["obj"]
            vals = []
            for key, _l, ess, _w in f:
                if key in r["missing"]:
                    vals.append("")
                elif key == "parent_mobile":
                    vals.append(o.father_mobile or o.mother_mobile)
                elif key == "school_class":
                    vals.append(o.school_class.name if o.school_class else "")
                elif key in ("role", "subject", "classes"):
                    vals.append("✓")
                else:
                    v = getattr(o, key, "")
                    vals.append(str(v) if v not in (None, "") else "")
            sh.append([i, o.full_name, o.national_code or "", r["where"], f"{r['pct']}%"] + vals)
            for j, (key, _l, ess, _w) in enumerate(f):
                if key in r["missing"]:
                    sh.cell(row=i + 1, column=6 + j).fill = red if ess else yellow
        for c in sh[1]:
            c.font = head
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for j in range(1, len(cols) + 1):
            sh.column_dimensions[get_column_letter(j)].width = 14 if j > 5 else (6 if j == 1 else 24)
        sh.freeze_panes = "C2"
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 18, 30
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="missing_info_{timezone.localdate():%Y%m%d}.xlsx"'
    return resp
