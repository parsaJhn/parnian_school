"""Weekly timetable («برنامه‌ی هفتگی»).

  week (everybody)  the simple day columns: each lesson = subject, from–to and the teacher (or the class for a teacher)
  teacher           an elementary homeroom teacher sees the whole week of their class; a دبیر sees, for every day,
                    in which class they are and from when to when
  master            «برنامه‌ی جامع شعبه» — the school's own table: rows = day × period (time), columns = the classes
                    of the branch, every cell «درس (خ معلم)». Filter buttons: معلم / درس highlight the matching cells,
                    پایه / کلاس keep only those columns. «به تفکیک کلاس»: nested tiles branch → grade → class.
                    A branch manager sees only their branch, the founder / general manager every branch.
"""
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from academics.models import WEEKDAYS, SchoolClass, TimetableSlot
from academics.views import my_classes_qs
from core.jalali import fa
from core.models import Staff
from core.permissions import has, staff_of

from .filters import scope_branches, sees_all_branches

DAY_NAMES = dict(WEEKDAYS)


def today_idx():
    return (timezone.localdate().weekday() + 2) % 7          # python Mon=0 → شنبه=0


def _hm(t):
    return fa(t.strftime("%H:%M").lstrip("0") if t.hour else t.strftime("%H:%M"))


def week_grid(slots, sub=None):
    """the simple week: [{name, today, slots}] (Thursday only if it has lessons); each slot gets .sub"""
    slots = sorted(slots, key=lambda s: (s.weekday, s.start))
    t = today_idx()
    days = []
    for i, name in WEEKDAYS:
        if i == 6 or (i == 5 and not any(s.weekday == 5 for s in slots)):
            continue
        ds = [s for s in slots if s.weekday == i]
        for s in ds:
            s.sub = sub(s) if sub else ""
        days.append({"day": i, "name": name, "today": i == t, "slots": ds})
    return {"days": days, "n": len(slots)}


# subject colours: related subjects share a colour family, so a child recognises «ریاضی» at a glance
_COLORS = {"blue": ("#dbeafe", "#1e40af"), "green": ("#dcfce7", "#166534"), "teal": ("#ccfbf1", "#115e59"),
           "amber": ("#fef3c7", "#92400e"), "orange": ("#ffedd5", "#9a3412"), "indigo": ("#e0e7ff", "#3730a3"),
           "red": ("#fee2e2", "#991b1b"), "pink": ("#fce7f3", "#9d174d"), "violet": ("#ede9fe", "#5b21b6"),
           "lime": ("#ecfccb", "#3f6212"), "sky": ("#e0f2fe", "#075985"), "stone": ("#f1f5f9", "#334155")}
_FAMILY = [(("ریاضی",), "green"), (("فارسی", "ادبیات", "نگارش", "املا"), "blue"),
           (("علوم", "زیست", "فیزیک", "شیمی"), "teal"),
           (("قرآن", "هدیه", "پیام", "معارف", "نماز", "دینی"), "amber"), (("عربی",), "orange"),
           (("مطالعات", "تاریخ", "جغرافی"), "sky"), (("زبان", "انگلیسی", "مکالمه"), "indigo"),
           (("ورزش", "تربیت بدنی", "دفاعی"), "red"), (("هنر", "فرهنگ", "خلاقیت"), "pink"),
           (("کامپیوتر", "فناوری", "رایانه"), "violet"), (("مهارت", "تفکر", "پرورشی", "پژوهش"), "lime")]


def subject_color(name):
    for keys, c in _FAMILY:
        if any(k in (name or "") for k in keys):
            return _COLORS[c]
    return _COLORS["stone"]


def _mins(t):
    return t.hour * 60 + t.minute


def week_matrix(slots, sub=None):
    """the week as ONE table (like the branch master table, bigger): rows = days, columns = the periods (from–to),
    a thin column for each break; every cell = subject + teacher (or class). Also the turned table for phones
    (rows = periods, columns = days)."""
    slots = sorted(slots, key=lambda s: (s.weekday, s.start))
    if not slots:
        return {"n": 0}
    t = today_idx()
    cols, prev_end, n = [], None, 0
    for st, en in sorted({(s.start, s.end) for s in slots}):
        if prev_end is not None and _mins(st) - prev_end >= 10:
            cols.append({"brk": True})
        n += 1
        cols.append({"key": (st, en), "no": fa(n), "time": f"{_hm(st)}–{_hm(en)}", "start": _hm(st)})
        prev_end = max(prev_end or 0, _mins(en))
    for s in slots:
        s.sub = sub(s) if sub else ""
        s.bg, s.ink = subject_color(s.subject)
    days = [(i, name) for i, name in WEEKDAYS
            if i != 6 and not (i == 5 and not any(s.weekday == 5 for s in slots))]
    rows = []
    for i, name in days:
        ds = [s for s in slots if s.weekday == i]
        rows.append({"name": name, "today": i == t,
                     "cells": [None if c.get("brk") else [s for s in ds if (s.start, s.end) == c["key"]] for c in cols]})
    vrows = [{"col": c, "cells": [r["cells"][k] for r in rows]} for k, c in enumerate(cols)]
    return {"n": len(slots), "cols": cols, "rows": rows, "vrows": vrows,
            "days": [{"name": name, "today": i == t} for i, name in days]}


def short_teacher(t):
    if not t:
        return ""
    title = "آ" if t.gender == "M" else "خ"
    return f"{title} {t.last_name}"


def teacher_name(s):
    return short_teacher(s.teacher)


def class_name(s):
    return f"{s.school_class.grade} {s.school_class.name}"


def is_manager(user):
    return user.is_superuser or has(user, "classes.manage") or has(user, "timetable.view_branch")


# ============================================================================ my timetable (staff)
@login_required
def timetable(request):
    from core.tiles import mark_seen
    from .launcher import is_counselor
    from .views_school import upcoming_appointments
    st = staff_of(request.user)
    if not st and not request.user.is_superuser:
        kind = getattr(request.user, "kind", "")
        if kind == "student":                    # an old link / bookmark → their own class timetable
            return redirect("academics:my_schedule")
        if kind == "parent":
            return redirect("hub:parent_timetable")
        raise PermissionDenied
    mark_seen(request.user, "schedule")
    own = TimetableSlot.objects.filter(teacher=st).select_related("school_class__grade") if st else TimetableSlot.objects.none()
    homeroom = [c for c in SchoolClass.objects.filter(homeroom_teacher=st, is_active=True).select_related("grade__level")
                if c.grade.level.name in ("دبستان", "کودکستان")] if st else []
    if is_manager(request.user) and not own.exists() and not homeroom:
        return redirect("academics:master_timetable")
    blocks = []
    for c in homeroom:                       # elementary: the whole week of the class (incl. sport, English …)
        blocks.append({"title": f"برنامه‌ی کلاس {c.grade} {c.name}",
                       "grid": week_matrix(c.slots.select_related("teacher"), teacher_name)})
    others = own.exclude(school_class__in=homeroom)
    if others.exists() or not blocks:
        blocks.append({"title": "زنگ‌های من در کلاس‌ها" if blocks else "",
                       "grid": week_matrix(others.select_related("school_class__grade"), class_name)})
    appts = upcoming_appointments(request.user) if is_counselor(request.user) else []
    return render(request, "hub/timetable.html", {
        "blocks": blocks, "appts": appts, "manager": is_manager(request.user), "bar_title": "برنامه‌ی هفتگی"})


# ============================================================================ master timetable (managers)
def _scope(request):
    if not is_manager(request.user):
        raise PermissionDenied
    return my_classes_qs(request.user).order_by("branch__name", "grade__sort_order", "name")


def _classes_view(request, classes, ctx):
    """nested tiles: branch → grade → class"""
    from .mosaic import tile
    g = request.GET
    counts = dict(TimetableSlot.objects.filter(school_class__in=classes).values_list("school_class")
                  .order_by().annotate(n=Count("id")))
    cl = list(classes)
    bsel, gsel = g.get("b", ""), g.get("g", "")
    bids = []
    for c in cl:
        if c.branch_id not in bids:
            bids.append(c.branch_id)
    if len(bids) == 1:
        bsel = str(bids[0])
    crumbs, tiles = [], []
    if not bsel:
        for bid in bids:
            cs = [c for c in cl if c.branch_id == bid]
            tiles.append(tile(f"?v=classes&b={bid}", cs[0].branch.name, "🏫", "indigo", label="شعبه",
                              foot=f"{fa(len(cs))} کلاس"))
    else:
        cl = [c for c in cl if str(c.branch_id) == bsel]
        if cl and len(bids) > 1:
            crumbs.append((f"?v=classes&b={bsel}", cl[0].branch.name))
        if not gsel:
            seen = []
            for c in cl:
                if c.grade_id not in seen:
                    seen.append(c.grade_id)
                    cs = [x for x in cl if x.grade_id == c.grade_id]
                    tiles.append(tile(f"?v=classes&b={bsel}&g={c.grade_id}", c.grade.name, "🎓", "teal",
                                      label="پایه", foot=f"{fa(len(cs))} کلاس"))
        else:
            cl = [c for c in cl if str(c.grade_id) == gsel]
            if cl:
                crumbs.append((f"?v=classes&b={bsel}&g={gsel}", cl[0].grade.name))
            for c in cl:
                n = counts.get(c.pk, 0)
                tiles.append(tile(reverse("hub:timetable_class", args=[c.pk]), f"{c.grade.name} · {c.name}",
                                  "🗓️", "blue" if n else "slate", label=c.branch.name,
                                  foot=f"{fa(n)} زنگ" if n else "هنوز برنامه ندارد", state="ok" if n else "soon"))
    ctx.update(tiles=tiles, crumbs=crumbs)
    return render(request, "hub/tt_master.html", ctx)


@login_required
def master(request):
    classes = _scope(request)
    g = request.GET
    view = g.get("v") or "all"
    ctx = {"view": view, "bar_title": "برنامه‌ی هفتگی"}
    if view == "classes":
        return _classes_view(request, classes, ctx)

    # ---- «برنامه‌ی جامع شعبه»: one branch at a time, like the school's printed table
    slots_all = (TimetableSlot.objects.filter(school_class__in=classes)
                 .select_related("teacher", "school_class__grade", "school_class__branch"))
    branch_ids = []
    for c in classes:
        if c.branch_id not in branch_ids:
            branch_ids.append(c.branch_id)
    with_slots = set(slots_all.values_list("school_class__branch_id", flat=True))
    branches = [b for b in scope_branches(request.user) if b.pk in branch_ids]
    b = g.get("branch", "")
    branch = next((x for x in branches if str(x.pk) == b), None) or \
        next((x for x in branches if x.pk in with_slots), None) or (branches[0] if branches else None)
    by, val = g.get("by") or "", g.get("id", "")
    cols = [c for c in classes if branch and c.branch_id == branch.pk]
    slots = [s for s in slots_all if branch and s.school_class.branch_id == branch.pk]
    have = {s.school_class_id for s in slots}
    no_slots = [c for c in cols if c.pk not in have]
    cols = [c for c in cols if c.pk in have]
    teachers = Staff.objects.filter(pk__in={s.teacher_id for s in slots if s.teacher_id}).order_by("last_name")
    subjects = sorted({s.subject for s in slots})
    grades = []
    for c in cols:
        if c.grade not in grades:
            grades.append(c.grade)
    if by == "grade" and val.isdigit():
        cols = [c for c in cols if c.grade_id == int(val)]
    if by == "class" and val.isdigit():
        cols = [c for c in cols if c.pk == int(val)]

    def match(s):
        if by == "teacher" and val.isdigit():
            return s.teacher_id == int(val)
        if by == "subject" and val:
            return s.subject == val
        return None                                         # no highlighting

    for c in cols:
        c.hr_short = short_teacher(c.homeroom_teacher) if c.homeroom_teacher_id else ""
    t = today_idx()
    rows = []
    days = [i for i, _ in WEEKDAYS if i != 6 and any(s.weekday == i for s in slots)]
    n_match = 0
    for d in days:
        pers = sorted({(s.start, s.end) for s in slots if s.weekday == d})
        for pi, (a, z) in enumerate(pers):
            cells = []
            for c in cols:
                items = []
                for s in sorted([s for s in slots if s.weekday == d and s.school_class_id == c.pk
                                 and (s.start, s.end) == (a, z)], key=lambda s: s.pk):
                    m = match(s)
                    n_match += bool(m)
                    # the homeroom teacher is written once in the column head, only other teachers in the cell
                    items.append({"s": s, "t": "" if s.teacher_id and s.teacher_id == c.homeroom_teacher_id
                                  else short_teacher(s.teacher), "m": m})
                cells.append(items)
            rows.append({"day": d, "name": DAY_NAMES[d], "first": pi == 0, "span": len(pers), "today": d == t,
                         "time": f"{_hm(a)}–{_hm(z)}", "cells": cells, "odd": days.index(d) % 2,
                         "dc": days.index(d) % 5, "last": pi == len(pers) - 1})
    keep = [("branch", branch.pk)] if branch and len(branches) > 1 else []
    ctx.update(branches=branches if len(branches) > 1 else [], branch=branch, cols=cols, rows=rows, by=by, val=val,
               teachers=teachers, subjects=subjects, grades=grades, all_cols=[c for c in classes if c.pk in have],
               no_slots=no_slots, n_match=n_match, highlight=by in ("teacher", "subject") and bool(val),
               by_opts=[("", "همه"), ("teacher", "معلم"), ("subject", "درس"), ("grade", "پایه"), ("class", "کلاس")],
               keep=urlencode(keep), year=getattr(request, "view_year", ""))
    return render(request, "hub/tt_master.html", ctx)
