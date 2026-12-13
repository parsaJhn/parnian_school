"""Counselling (teacher files + counsellor panel), online classes, weekly timetable, student attendance."""
import datetime as dt

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from academics.forms import OnlineClassForm, TimetableSlotForm
from academics.models import (WEEKDAYS, AttendanceRecord, CounselingCase, OnlineClass, SchoolClass, Student,
                              TeachingAssignment, TimetableSlot)
from academics.views import _grouped, my_classes_qs
from core.jalali import parse_jalali, to_jalali
from core.models import StaffRole, User
from core.permissions import has, staff_of, user_branch_ids, visible_students
from core.tiles import mark_seen, notify
from core.views_auth import audit

from .launcher import is_counselor, is_teacher
from .scope import my_class_ids, parents_of_students


def _weekday(d):
    return (d.weekday() + 2) % 7          # python Mon=0 → شنبه=0


# ============================================================================ teacher: «پرونده‌های مشاوره و شرایط ویژه»
@login_required
def counsel_files(request):
    if not is_teacher(request.user):
        raise PermissionDenied
    studs = Student.objects.filter(school_class_id__in=my_class_ids(request.user), status="active").select_related(
        "school_class__grade").annotate(n_case=Count("counseling_cases", filter=Q(counseling_cases__is_open=True))
                                        ).order_by("school_class__grade__sort_order", "school_class__name", "last_name")
    from .filters import FilterBar
    fbar = FilterBar(request, grade=True, cls=True, search_label="نام دانش‌آموز", class_scope=my_class_ids(request.user))
    studs = fbar.apply(studs, branch="branch", grade="school_class__grade", cls="school_class",
                       search=["first_name", "last_name", "national_code"], scope=False)
    only = request.GET.get("f")
    if only:
        fbar.hidden = [("f", only)]
    if only == "case":
        studs = studs.filter(n_case__gt=0)
    elif only == "special":
        studs = studs.exclude(special_needs="", allergies="", medical_notes="")
    groups = {}
    for s in studs:
        groups.setdefault(s.school_class, []).append(s)
    return render(request, "hub/counsel_files.html", {"groups": list(groups.items()), "f": only, "fbar": fbar,
                                                      "bar_title": "پرونده‌های مشاوره و شرایط ویژه"})


@login_required
def counsel_file(request, pk):
    """What a teacher may see: special conditions + the open case's title, priority and summary (not session notes)."""
    s = get_object_or_404(Student.objects.select_related("school_class__grade", "branch"), pk=pk)
    if not (s.school_class_id in my_class_ids(request.user) or has(request.user, "counseling.use")
            or request.user.is_superuser):
        raise PermissionDenied
    cases = s.counseling_cases.select_related("counselor").order_by("-is_open", "-id")
    open_case = next((c for c in cases if c.is_open and c.counselor_id), None)
    counselor_id = open_case.counselor_id if open_case else StaffRole.objects.filter(
        branch_id=s.branch_id, role__code="counselor", staff__user__is_active=True).values_list(
        "staff__user_id", flat=True).first()
    from core.models import Task
    from .views_counsel import referral_state
    my_refs, seen = [], set()
    for t in Task.objects.filter(kind="referral", student=s, assigned_by=request.user).prefetch_related(
            "comments").order_by("-created_at")[:10]:
        key = timezone.localtime(t.created_at).strftime("%Y%m%d%H%M")
        if key not in seen:
            seen.add(key)
            label, color = referral_state(t)
            my_refs.append({"t": t, "label": label, "color": color})
    from academics.models import CounselingSession
    tips = CounselingSession.objects.filter(case__student=s).exclude(teacher_note="").select_related("counselor")
    if not (has(request.user, "counseling.use") or request.user.is_superuser):
        tips = tips.filter(teacher_to__contains=request.user.display_name)
    return render(request, "hub/counsel_file.html", {
        "s": s, "cases": cases, "counselor_id": counselor_id, "my_refs": my_refs[:3], "tips": list(tips[:20]),
        "bar_title": s.full_name, "back_url": reverse("hub:counsel_files")})


# ============================================================================ counsellor: «مدیریت مشاوره»
def _counselor(user):
    if not (user.is_superuser or has(user, "counseling.use")):
        raise PermissionDenied


def _my_students(user):
    return visible_students(user).filter(status="active") if (user.is_superuser or has(user, "students.view_all")) \
        else Student.objects.filter(branch_id__in=user_branch_ids(user), status="active").select_related(
            "school_class__grade", "branch")


def upcoming_appointments(user):
    """For the counsellor's home / timetable: planned sessions, today + next 24 h."""
    from .views_counsel import upcoming
    return upcoming(user)


# ============================================================================ weekly timetable
def _can_edit_class(user, c):
    """the weekly timetable is changed only by the unit manager and above; teachers and students only see it"""
    return user.is_superuser or has(user, "classes.manage")


def timetable(request):
    from .views_timetable import timetable as v
    return v(request)


@login_required
def timetable_class(request, pk):
    c = get_object_or_404(my_classes_qs(request.user), pk=pk)
    can = _can_edit_class(request.user, c)
    form = TimetableSlotForm(request.POST or None, school_class=c)
    if request.method == "POST" and can:
        if request.POST.get("delete"):
            TimetableSlot.objects.filter(pk=request.POST["delete"], school_class=c).delete()
            messages.success(request, "زنگ حذف شد.")
            return redirect("hub:timetable_class", pk=pk)
        if form.is_valid():
            s = form.save(commit=False)
            s.school_class = c
            s.save()
            notify([x.user for x in c.students.filter(status="active", user__isnull=False)], "schedule",
                   "برنامه‌ی هفتگی به‌روز شد", str(c), "/my/schedule/")
            messages.success(request, "زنگ اضافه شد.")
            return redirect("hub:timetable_class", pk=pk)
    from .views_timetable import is_manager, teacher_name, week_grid, week_matrix
    grid = week_grid(c.slots.select_related("teacher"), teacher_name)
    matrix = week_matrix(c.slots.select_related("teacher"), teacher_name)
    back = reverse("academics:master_timetable") if is_manager(request.user) else reverse("hub:timetable")
    return render(request, "hub/timetable_class.html", {"c": c, "grid": grid, "matrix": matrix, "form": form, "can": can,
                                                        "bar_title": f"برنامه‌ی {c.grade} {c.name}",
                                                        "back_url": back})


# ============================================================================ student attendance
MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]


def attendance_summary(student, request=None):
    """A Jalali month calendar: present green · absent red · late yellow · excused blue · day off grey."""
    import jdatetime
    from academics.holidays import days_off
    today = timezone.localdate()
    jt = jdatetime.date.fromgregorian(date=today)
    y, m = jt.year, jt.month
    ym = (request.GET.get("m") if request else "") or ""
    if "-" in ym:
        try:
            y, m = [int(x) for x in ym.split("-")[:2]]
            jdatetime.date(y, m, 1)
        except ValueError:
            y, m = jt.year, jt.month
    first = jdatetime.date(y, m, 1)
    n_days = 31 if m <= 6 else (30 if m < 12 else (30 if first.isleap() else 29))
    g1, g2 = first.togregorian(), jdatetime.date(y, m, n_days).togregorian()
    recs = {r.session.date: r for r in AttendanceRecord.objects.filter(student=student, session__date__gte=g1,
                                                                         session__date__lte=g2).select_related("session")}
    off = days_off(g1, g2, student.branch_id)
    labels = dict(AttendanceRecord.STATUSES)
    cells = [None] * first.weekday()                     # jdatetime: Saturday = 0
    counts = {k: 0 for k in labels}
    for d in range(1, n_days + 1):
        j = jdatetime.date(y, m, d)
        g = j.togregorian()
        r = recs.get(g)
        if r:
            state, label = r.status, labels[r.status]
            counts[r.status] += 1
        elif g in off:
            state, label = "off", off[g]
        elif g > today:
            state, label = "future", ""
        else:
            state, label = "none", "ثبت نشده"
        cells.append({"day": d, "state": state, "label": label, "note": r.note if r else "", "today": g == today,
                      "date": f"{d} {MONTHS[m - 1]} {y}", "off": off.get(g, "")})
    while len(cells) % 7:
        cells.append(None)
    prev_m = (y, m - 1) if m > 1 else (y - 1, 12)
    next_m = (y, m + 1) if m < 12 else (y + 1, 1)
    return {"cal": [cells[i:i + 7] for i in range(0, len(cells), 7)], "month_title": f"{MONTHS[m - 1]} {y}",
            "prev": f"{prev_m[0]}-{prev_m[1]}", "next": f"{next_m[0]}-{next_m[1]}",
            "is_current": (y, m) == (jt.year, jt.month),
            "counts": [(k, labels[k], counts[k]) for k in ("present", "absent", "late", "excused")]}


@login_required
def my_attendance(request):
    s = getattr(request.user, "student", None)
    if not s:
        raise PermissionDenied
    mark_seen(request.user, "attendance")
    return render(request, "hub/attendance_view.html", {"s": s, **attendance_summary(s, request),
                                                        "bar_title": "حضور و غیاب من"})


# ============================================================================ managers: days off
@login_required
def holidays(request):
    """Managers set closures (air pollution, snow…) and see official holidays; Fridays are always off."""
    from academics.models import Holiday
    from core.models import Branch
    from .launcher import is_founder, is_manager
    if not is_manager(request.user):
        raise PermissionDenied
    everywhere = is_founder(request.user) or "general_manager" in getattr(request.user, "_role_codes", set())
    branches = Branch.objects.filter(is_active=True) if everywhere else Branch.objects.filter(pk__in=user_branch_ids(request.user))
    if request.method == "POST":
        if request.POST.get("delete"):
            h = get_object_or_404(Holiday, pk=request.POST["delete"])
            if everywhere or (h.branch_id and h.branch_id in [b.pk for b in branches]):
                audit(request, "holiday_deleted", f"{h.title} {h.date}")
                h.delete()
                messages.success(request, "تعطیلی حذف شد.")
            return redirect("hub:holidays")
        d1 = parse_jalali(request.POST.get("date"))
        d2 = parse_jalali(request.POST.get("date_to")) or d1
        title = request.POST.get("title", "").strip()[:120]
        bid = request.POST.get("branch") or ""
        branch = branches.filter(pk=bid).first() if bid else None
        if not d1 or not title or (not branch and not everywhere):
            messages.error(request, "تاریخ، عنوان و شعبه را کامل وارد کنید.")
        else:
            n, d = 0, d1
            while d <= d2 and n < 31:
                Holiday.objects.get_or_create(date=d, branch=branch, defaults={
                    "title": title, "kind": request.POST.get("kind", "closure"), "created_by": request.user})
                d += dt.timedelta(days=1)
                n += 1
            audit(request, "holiday_added", f"{title} {d1}" + (f" تا {d2}" if d2 != d1 else ""))
            if request.POST.get("notify"):
                from core.models import User
                users = User.objects.filter(is_active=True).filter(
                    Q(student__branch=branch, student__status="active") | Q(staff__roles__branch=branch)) if branch \
                    else User.objects.filter(is_active=True, kind__in=["student", "staff"])
                notify(list(users.distinct()), "messages", f"📢 تعطیلی: {title}",
                       f"{to_jalali(d1).strftime('%Y/%m/%d')}" + (f" تا {to_jalali(d2).strftime('%Y/%m/%d')}" if d2 != d1 else ""),
                       "/home/")
            messages.success(request, f"{n} روز تعطیل ثبت شد.")
            return redirect("hub:holidays")
    today = timezone.localdate()
    qs = Holiday.objects.filter(date__gte=today - dt.timedelta(days=30)).select_related("branch")
    if not everywhere:
        qs = qs.filter(Q(branch__isnull=True) | Q(branch__in=branches))
    return render(request, "hub/holidays.html", {"items": qs[:200], "branches": branches, "everywhere": everywhere,
                                                 "kinds": Holiday.KINDS, "bar_title": "تعطیلات"})
