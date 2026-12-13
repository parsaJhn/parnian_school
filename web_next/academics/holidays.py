"""Days without school: Fridays, official holidays (imported once a year), and closures set by a manager
(air pollution, snow, school events). Branch-specific or for all branches."""
import datetime as dt
import json
import urllib.request

import jdatetime

from .models import Holiday

# fixed solar-calendar holidays (month, day, title) — lunar ones move every year and come from the importer
FIXED = [(1, 1, "عید نوروز"), (1, 2, "عید نوروز"), (1, 3, "عید نوروز"), (1, 4, "عید نوروز"),
         (1, 12, "روز جمهوری اسلامی"), (1, 13, "روز طبیعت"), (3, 14, "رحلت امام خمینی"), (3, 15, "قیام ۱۵ خرداد"),
         (11, 22, "پیروزی انقلاب اسلامی"), (12, 29, "ملی شدن صنعت نفت")]


def days_off(start, end, branch_id=None):
    """{date: title} for every day off in [start, end] (Fridays included)."""
    out = {}
    d = start
    while d <= end:
        if d.weekday() == 4:                       # Friday
            out[d] = "جمعه"
        d += dt.timedelta(days=1)
    qs = Holiday.objects.filter(date__gte=start, date__lte=end)
    qs = qs.filter(branch__isnull=True) | qs.filter(branch_id=branch_id) if branch_id else qs.filter(branch__isnull=True)
    for h in qs:
        out[h.date] = h.title
    return out


def is_day_off(day, branch_id=None):
    return day in days_off(day, day, branch_id)


def import_year(jyear, use_api=True, timeout=8):
    """Official holidays of a Jalali year. Tries holidayapi.ir day by day (lunar holidays); falls back to the fixed
    solar list. Never duplicates; never touches closures a manager has entered. Returns (added, source)."""
    added, source = 0, "fixed"
    found = {}
    if use_api:
        try:
            d = jdatetime.date(jyear, 1, 1)
            while d.year == jyear:
                url = f"https://holidayapi.ir/jalali/{d.year}/{d.month:02d}/{d.day:02d}"
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "parnian-school"}),
                                            timeout=timeout) as r:
                    data = json.loads(r.read().decode())
                if data.get("is_holiday") and d.togregorian().weekday() != 4:
                    ev = next((e.get("description") for e in data.get("events", []) if e.get("is_holiday")), "تعطیل رسمی")
                    found[d.togregorian()] = (ev or "تعطیل رسمی")[:120]
                d += jdatetime.timedelta(days=1)
            source = "holidayapi.ir"
        except Exception:                          # noqa: BLE001 — offline / API changed: fixed list only
            found = {}
    for m, day, title in FIXED:
        g = jdatetime.date(jyear, m, day).togregorian() if not (m == 12 and day == 29 and not _has(jyear, 12, 29)) else None
        if g and g not in found:
            found[g] = title
    for g, title in found.items():
        if not Holiday.objects.filter(date=g, branch__isnull=True).exists():
            Holiday.objects.create(date=g, title=title, kind="official")
            added += 1
    return added, source


def _has(y, m, d):
    try:
        jdatetime.date(y, m, d)
        return True
    except ValueError:
        return False
