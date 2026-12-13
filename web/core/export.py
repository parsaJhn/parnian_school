"""Excel export used by every list and report: `?export=xlsx` on the same URL returns the same table as .xlsx."""
import datetime as dt
import io
import re

from django.http import HttpResponse


def _cell(v):
    from .jalali import to_jalali
    if isinstance(v, dt.datetime):
        from django.utils import timezone
        v = timezone.localtime(v) if timezone.is_aware(v) else v
        j = to_jalali(v.date())
        return f"{j.year}/{j.month:02d}/{j.day:02d} {v:%H:%M}"
    if isinstance(v, dt.date):
        j = to_jalali(v)
        return f"{j.year}/{j.month:02d}/{j.day:02d}"
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        return v
    try:
        from decimal import Decimal
        if isinstance(v, Decimal):
            return float(v)
    except ImportError:
        pass
    return str(v)


def wants_xlsx(request):
    return request.GET.get("export") == "xlsx"


def xlsx_response(filename, sheets):
    """sheets: [(title, headers, rows, totals_row_or_None)]."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    wb.remove(wb.active)
    head_fill = PatternFill("solid", fgColor="E8F0FE")
    for title, headers, rows, totals in sheets:
        ws = wb.create_sheet(re.sub(r"[\[\]\*\?/\\:]", " ", title)[:31] or "sheet")
        ws.sheet_view.rightToLeft = True
        ws.append(list(headers))
        for c in ws[1]:
            c.font, c.fill = Font(bold=True), head_fill
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        widths = [len(str(h)) + 4 for h in headers]
        for r in rows:
            vals = [_cell(v) for v in r]
            ws.append(vals)
            for i, v in enumerate(vals):
                if i < len(widths):
                    widths[i] = min(max(widths[i], len(str(v)) + 2), 60)
        if totals:
            ws.append([_cell(v) for v in totals])
            for c in ws[ws.max_row]:
                c.font = Font(bold=True)
        for row in ws.iter_rows(min_row=2):
            for c in row:
                if isinstance(c.value, int) and abs(c.value) >= 1000:
                    c.number_format = "#,##0"
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
    return resp
