"""The ONE «today + archive» pattern used by every app (messages, circulars, requests, daily reports, attendance,
staff punches, counselling sessions…).

    top = today_block(request, tiles, title="امروز")                       # at most 5 tiles + «بیشتر»
    arc = archive(request, qs, "created_at", make_tile, title="بایگانی")      # range calendar + 10 / 50 / 100
    render(..., {"top": top, "arc": arc})
    {% include "hub/_today.html" %}  {% include "hub/_archive.html" %}

The archive always shows a visible date RANGE (default: one month ago → today) that can be changed with the popup
calendar; picking the same day twice shows a single day. Inside the range the newest 10 are shown, with «۵۰» and
«۱۰۰» buttons. Parameters are prefixed (?from=…&to=…&n=…, or ?<prefix>from=… when a page has two archives).
"""
import datetime as dt

from django.utils import timezone
from django.utils.http import urlencode

from core.jalali import parse_jalali, to_jalali

LIMITS = (10, 50, 100)
TODAY_MAX = 5


def jtext(d):
    j = to_jalali(d)
    return f"{j.year:04d}/{j.month:02d}/{j.day:02d}"


def date_range(request, prefix="", days=30):
    """(start, end, start_text, end_text, is_default) from ?<prefix>from / ?<prefix>to; default = last month."""
    today = timezone.localdate()
    g = request.GET
    start, end = parse_jalali(g.get(prefix + "from", "")), parse_jalali(g.get(prefix + "to", ""))
    legacy = parse_jalali(g.get(prefix + "day", ""))           # old single-day links keep working
    if legacy and not (start or end):
        start = end = legacy
    default = not (start or end)
    start = start or (today - dt.timedelta(days=days))
    end = end or today
    if start > end:
        start, end = end, start
    return start, end, jtext(start), jtext(end), default


def filter_range(qs, date_field, start, end):
    f = date_field if date_field.endswith("date") or date_field == "date" else f"{date_field}__date"
    return qs.filter(**{f + "__gte": start, f + "__lte": end})


def archive(request, qs, date_field, make_tile, title="بایگانی", empty="در این بازه موردی نیست.", prefix="",
            days=30):
    g = request.GET
    raw_n = str(g.get(prefix + "n", ""))
    n = int(raw_n) if raw_n.isdigit() and int(raw_n) in LIMITS else LIMITS[0]
    start, end, s_txt, e_txt, default = date_range(request, prefix, days)
    qs = filter_range(qs, date_field, start, end)
    total = qs.count()
    rows = list(qs[:n])
    own = (prefix + "n", prefix + "from", prefix + "to", prefix + "day")
    keep = [(k, v) for k, v in g.items() if k not in own and v]
    rng = [(prefix + "from", s_txt), (prefix + "to", e_txt)]
    today = timezone.localdate()
    quick = [("امروز", today, today), ("۷ روز", today - dt.timedelta(days=6), today),
             ("یک ماه", today - dt.timedelta(days=days), today), ("سه ماه", today - dt.timedelta(days=90), today),
             ("یک سال", today - dt.timedelta(days=365), today)]
    return {"tiles": [make_tile(x) for x in rows], "n": n, "total": total, "shown": len(rows), "title": title,
            "empty": empty, "prefix": prefix, "from": s_txt, "to": e_txt, "single": start == end,
            "default": default, "keep": keep,
            "limits": [(x, "?" + urlencode(keep + rng + [(prefix + "n", x)])) for x in LIMITS],
            "quick": [(lbl, "?" + urlencode(keep + [(prefix + "from", jtext(a)), (prefix + "to", jtext(b))]),
                       a == start and b == end) for lbl, a, b in quick],
            "clear": "?" + urlencode(keep), "more": total > n}


def today_block(request, tiles, title="امروز", empty="", more_label="بیشتر", key="all", limit=TODAY_MAX):
    """Top section: at most `limit` tiles side by side; «بیشتر» shows the rest on the same page."""
    show_all = request.GET.get(key) == "1"
    tiles = list(tiles)
    keep = [(k, v) for k, v in request.GET.items() if k != key and v]
    return {"tiles": tiles if show_all else tiles[:limit], "total": len(tiles), "title": title, "empty": empty,
            "more": (not show_all) and len(tiles) > limit, "more_label": more_label,
            "more_url": "?" + urlencode(keep + [(key, "1")]),
            "less_url": "?" + urlencode(keep) if show_all and len(tiles) > limit else ""}
