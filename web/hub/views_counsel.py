"""«مشاوره» — the counsellor's app, built like a counselling centre: one desk, one file per student, one calendar.

  میز کار     /counseling/                 search a student · new referrals · today's sessions (one tap: held / no-show)
                                            · past sessions still waiting for an outcome · due follow-ups
                                            · «دانش‌آموزان من» (open files, filters) · the next 7 days
  پرونده      /counseling/student/<pk>/    header + special conditions · referral cards (open the file / book a
                                            session / close) · «تشکیل پرونده» · ＋ session / note / message
                                            · the upcoming sessions · ONE timeline of everything, by academic year
  تقویم       /counseling/week/            hour × day grid; an empty future cell → a new session at that time
  جلسه        /counseling/session/new/  ·  /counseling/session/<pk>/   (a session in the future = planned; overlapping
                                            planned sessions of the same counsellor are refused)
  ارجاع       /counseling/refer/           any teacher / manager: pick a student, write why → the branch counsellor is
                                            notified; «ارجاع‌های من» shows the referrer only the STATUS (session notes
                                            stay confidential)
"""
import datetime as dt

import jdatetime
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Case, Count, IntegerField, Max, Min, Q, Value, When
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from academics.models import WEEKDAYS, CounselingCase, CounselingSession, Student, TeachingAssignment
from core.jalali import fa, jdate, parse_jalali, to_jalali
from core.models import StaffRole, Task, TaskComment, User
from core.permissions import has, user_branch_ids, visible_students
from core.tiles import mark_seen, notify

from .scope import parents_of_students

DEFAULT_TITLE = "پرونده‌ی مشاوره"
OPEN_REF = ["open", "later", "doing"]
HOURS = list(range(7, 18))                     # calendar rows 07:00 … 17:00


# ============================================================================ helpers
def _counselor(user):
    if not (user.is_superuser or has(user, "counseling.use")):
        raise PermissionDenied


def _students(user):
    base = visible_students(user) if (user.is_superuser or has(user, "students.view_all")) else \
        Student.objects.filter(branch_id__in=user_branch_ids(user))
    return base.filter(status="active").select_related("school_class__grade", "branch", "grade")


def _cls(s):
    return f"{s.grade}{(' · ' + s.school_class.name) if s.school_class_id else ''}"


def _search(qs, q):
    for word in q.split():
        qs = qs.filter(Q(first_name__icontains=word) | Q(last_name__icontains=word) | Q(national_code__icontains=word)
                       | Q(person_no__icontains=word))
    return qs


def _weekday(d):
    return (d.weekday() + 2) % 7                 # python Mon=0 → شنبه=0


def _time(txt):
    try:
        hh, mm = [int(x) for x in (txt or "").split(":")[:2]]
        return dt.time(hh, mm)
    except (ValueError, TypeError):
        return None


def _int(v, default):
    return int(v) if str(v or "").isdigit() else default


def _when(d, t=None):
    return f"{jdate(d, 'long')}" + (f" ساعت {fa(t.strftime('%H:%M'))}" if t else "")


def _next(request, default):
    n = request.POST.get("next") or request.GET.get("next") or ""
    return n if n and url_has_allowed_host_and_scheme(n, allowed_hosts={request.get_host()}) else default


def open_case(s, user, title="", priority="normal"):
    """the student's open file, opened now if there is none → (case, created)"""
    c = s.counseling_cases.filter(is_open=True).order_by("-id").first()
    if c:
        return c, False
    return CounselingCase.objects.create(student=s, counselor=user, title=(title or DEFAULT_TITLE)[:160],
                                         priority=priority if priority in dict(CounselingCase.PRIORITIES) else "normal"
                                         ), True


def busy(user, d, t, minutes, exclude=None):
    """another planned session of this counsellor overlapping [d t, + minutes) → that session, else None"""
    if not t or not d:
        return None
    start = dt.datetime.combine(d, t)
    end = start + dt.timedelta(minutes=minutes or 30)
    qs = CounselingSession.objects.filter(counselor=user, kind="session", status="planned", date=d,
                                          time__isnull=False).select_related("case__student")
    if exclude:
        qs = qs.exclude(pk=exclude)
    for o in qs:
        o_start = dt.datetime.combine(d, o.time)
        if o_start < end and o_start + dt.timedelta(minutes=o.minutes or 30) > start:
            return o
    return None


def _busy_msg(o):
    who = o.case.student.full_name if o.case_id else o.label
    return (f"در این ساعت جلسه‌ی دیگری دارید: {who} ساعت {fa(o.time.strftime('%H:%M'))} ({fa(o.minutes)} دقیقه). "
            f"ساعت دیگری انتخاب کنید.")


def upcoming(user, hours=24):
    """planned sessions of the counsellor: from 30 min ago to the next `hours` hours (home page, timetable)"""
    now = timezone.localtime()
    out = []
    for se in CounselingSession.objects.filter(counselor=user, kind="session", status="planned",
                                               date__gte=now.date(), date__lte=(now + dt.timedelta(hours=hours)).date()
                                               ).select_related("case__student").order_by("date", "time"):
        if not se.time or now - dt.timedelta(minutes=30) <= se.starts_at <= now + dt.timedelta(hours=hours):
            out.append(se)
    return out[:6]


# ---------------------------------------------------------------------------- referrals
def counselors_of(branch_id):
    return list(User.objects.filter(is_active=True, staff__roles__role__code="counselor",
                                    staff__roles__branch_id=branch_id).distinct())


def _team(user):
    """whose counselling work this person's panel shows: a counsellor → their own; a branch manager (and above,
    anybody with «پرونده‌ی مشاوره» who is not a counsellor) → every counsellor of their branch(es) + their own
    (what they record themselves is saved under their own name)"""
    if not hasattr(user, "_counsel_team"):
        from .launcher import is_counselor
        if is_counselor(user):
            ids = {user.pk}
        else:
            qs = User.objects.filter(is_active=True, staff__roles__role__code="counselor")
            if not (user.is_superuser or has(user, "students.view_all")):
                qs = qs.filter(staff__roles__branch_id__in=user_branch_ids(user))
            ids = set(qs.values_list("pk", flat=True)) | {user.pk}
        user._counsel_team = ids
    return user._counsel_team


def is_supervisor(user):
    from .launcher import is_counselor
    return not is_counselor(user)


def _referrals(user):
    return Task.objects.filter(kind="referral", assignee_id__in=_team(user)).select_related(
        "student__school_class__grade", "student__grade", "student__branch", "assigned_by", "assignee")


def _open_refs(user):
    return _referrals(user).filter(status__in=OPEN_REF)


def close_referral(t, user, outcome):
    """the referral is handled: the referrer is told WHAT happened (not the notes); the copies sent to the other
    counsellors of the branch are closed as well"""
    now = timezone.now()
    for x in Task.objects.filter(kind="referral", student_id=t.student_id, assigned_by_id=t.assigned_by_id,
                                 status__in=OPEN_REF):
        x.status, x.done_at = "done", now
        x.save(update_fields=["status", "done_at"])
        TaskComment.objects.create(task=x, author=user, body=outcome)
    notify(t.assigned_by, "tasks", f"ارجاع «{t.student.full_name if t.student else ''}»: {outcome}", "",
           reverse("hub:counsel_refer"))


def referral_state(t):
    """what the REFERRER sees: a status sentence, never the counsellor's notes"""
    if t.status == "open":
        return "ارسال شد — هنوز دیده نشده", "orange"
    if t.status in ("doing", "later"):
        return "مشاور دیده و در حال بررسی است", "blue"
    if t.status == "cancelled":
        return "لغو شد", ""
    last = sorted(t.comments.all(), key=lambda c: c.pk)[-1:] if t.pk else []
    return (last[0].body if last else "رسیدگی شد"), "green"


# ============================================================================ the panel (shared by every tab)
def _panel(request, template, tab, ctx):
    """every counsellor page: the panel menu (داشبورد · ارجاع‌ها · پرونده‌ها · جلسات · تقویم) + its badges"""
    u = request.user
    ctx.setdefault("n_new_refs", _open_refs(u).count())
    ctx.update({"tab": tab, "here": ctx.get("here") or request.get_full_path()})
    ctx.setdefault("bar_title", "پنل مشاوره")
    ctx["supervisor"] = is_supervisor(u)          # a manager's view: show whose session / referral each row is
    return render(request, template, ctx)


def _week_strip(u, today):
    planned = list(CounselingSession.objects.filter(counselor_id__in=_team(u), kind="session", status="planned", date__gte=today,
                                                    date__lt=today + dt.timedelta(days=7)).values_list("date", flat=True))
    out = []
    for i in range(7):
        d = today + dt.timedelta(days=i)
        out.append({"d": d, "name": dict(WEEKDAYS)[_weekday(d)], "j": fa(f"{to_jalali(d).day}"),
                    "n": sum(1 for x in planned if x == d), "today": i == 0,
                    "w": 1 if _weekday(d) < _weekday(today) else 0})
    return out


# ============================================================================ داشبورد
@login_required
def counseling(request):
    _counselor(request.user)
    mark_seen(request.user, "counseling")
    u = request.user
    today, now = timezone.localdate(), timezone.localtime()
    studs = _students(u)

    q = (request.GET.get("q") or "").strip()[:80]
    found = []
    if q:
        found = list(_search(studs, q).annotate(
            n_open=Count("counseling_cases", filter=Q(counseling_cases__is_open=True))).order_by("last_name")[:25])
        if len(found) == 1:
            return redirect("hub:counsel_student", pk=found[0].pk)

    refs = list(_open_refs(u).order_by("-created_at"))
    mine = CounselingSession.objects.filter(counselor_id__in=_team(u)).select_related(
        "case__student__school_class", "case__student__grade", "counselor")
    today_list = list(mine.filter(kind="session", date=today).exclude(status="cancelled").order_by("time"))
    waiting = list(mine.filter(kind="session", status="planned", date__lt=today).order_by("-date", "-time")[:20])
    due = list(CounselingCase.objects.filter(student__in=studs, is_open=True, follow_up_on__lte=today)
               .select_related("student__school_class", "student__grade").order_by("follow_up_on"))
    recent = list(mine.filter(kind__in=["session", "note"], status__in=["done", "no_show"], case__isnull=False)
                  .order_by("-date", "-time", "-id")[:8])
    n_month = mine.filter(kind="session", status="done", date__gte=today - dt.timedelta(days=30)).count()
    return _panel(request, "hub/counsel_desk.html", "desk", {
        "q": q, "found": found, "refs": refs, "today_list": today_list, "waiting": waiting, "due": due,
        "recent": recent, "week": _week_strip(u, today), "today": today, "now": now, "n_month": n_month,
        "n_open": CounselingCase.objects.filter(student__in=studs, is_open=True).count(),
        "n_follow": len(due) + len(waiting)})


# ============================================================================ ارجاع‌ها
@login_required
def counsel_referrals(request):
    _counselor(request.user)
    u = request.user
    st = request.GET.get("st") if request.GET.get("st") in ("done", "all") else "new"
    qs = _referrals(u).prefetch_related("comments").order_by("-created_at")
    if st == "new":
        qs = qs.filter(status__in=OPEN_REF)
    elif st == "done":
        qs = qs.exclude(status__in=OPEN_REF)
    rows = []
    open_ids = set(CounselingCase.objects.filter(is_open=True, student_id__in=[t.student_id for t in qs[:300]])
                   .values_list("student_id", flat=True))
    for t in qs[:300]:
        c = sorted(t.comments.all(), key=lambda x: x.pk)
        rows.append({"t": t, "outcome": c[-1].body if c else "", "has_case": t.student_id in open_ids})
    return _panel(request, "hub/counsel_referrals.html", "refs", {
        "rows": rows, "st": st, "n_done": _referrals(u).exclude(status__in=OPEN_REF).count()})


# ============================================================================ پرونده‌ها
@login_required
def counsel_cases(request):
    _counselor(request.user)
    u = request.user
    today = timezone.localdate()
    studs = _students(u)
    from .filters import FilterBar
    fbar = FilterBar(request, grade=True, cls=True, search=True, search_label="نام دانش‌آموز",
                     choices=[("p", "اولویت", CounselingCase.PRIORITIES)])
    st = request.GET.get("st") if request.GET.get("st") in ("closed", "all") else "open"
    if st != "open":
        fbar.hidden = [("st", st)]
    fstuds = fbar.apply(studs, branch="branch", grade="grade", cls="school_class",
                        search=["first_name", "last_name", "national_code"])
    cases = CounselingCase.objects.filter(student__in=fstuds).select_related(
        "student__school_class", "student__grade", "student__branch", "counselor")
    if st == "open":
        cases = cases.filter(is_open=True)
    elif st == "closed":
        cases = cases.filter(is_open=False)
    if fbar.values.get("p"):
        cases = cases.filter(priority=fbar.values["p"])
    held = Q(sessions__kind="session", sessions__status="done")
    cases = cases.annotate(
        last=Max("sessions__date", filter=held), n=Count("sessions", filter=held),
        nxt=Min("sessions__date", filter=Q(sessions__status="planned", sessions__date__gte=today)),
        rank=Case(When(priority="urgent", then=Value(0)), When(priority="watch", then=Value(1)), default=Value(2),
                  output_field=IntegerField()),
    ).order_by("-is_open", "rank", "student__grade__sort_order", "student__school_class__name", "student__last_name")
    base = CounselingCase.objects.filter(student__in=studs)
    return _panel(request, "hub/counsel_cases.html", "cases", {
        "cases": cases, "fbar": fbar, "st": st, "today": today,
        "n": {"open": base.filter(is_open=True).count(), "closed": base.filter(is_open=False).count(),
              "urgent": base.filter(is_open=True, priority="urgent").count()}})


@login_required
def counsel_new(request):
    """«پرونده‌ی جدید»: every student of the counsellor, by class, with a live filter → the student's file"""
    _counselor(request.user)
    studs = _students(request.user).annotate(
        n_open=Count("counseling_cases", filter=Q(counseling_cases__is_open=True))
    ).order_by("branch_id", "grade__sort_order", "school_class__name", "last_name")
    groups = {}
    for x in studs:
        groups.setdefault(f"{x.branch} — {_cls(x)}" if x.branch_id else _cls(x), []).append(x)
    return _panel(request, "hub/counsel_new.html", "cases", {"groups": list(groups.items()), "n": len(studs),
                                                             "bar_title": "پرونده‌ی جدید"})


# ============================================================================ جلسات (all of them, in one list)
@login_required
def counsel_sessions(request):
    _counselor(request.user)
    u = request.user
    today = timezone.localdate()
    G = request.GET
    per = G.get("per") if G.get("per") in ("week", "month", "year", "all") else "month"
    kind = G.get("k") if G.get("k") in ("session", "note", "planned", "no_show") else ""
    who = G.get("with") if G.get("with") in dict(CounselingSession.WITH) else ""
    q = (G.get("q") or "").strip()[:60]
    qs = CounselingSession.objects.filter(
        case__student__in=_students(u), kind__in=["session", "note", "message"]
    ).select_related("case__student__school_class", "case__student__grade", "counselor")
    start = {"week": today - dt.timedelta(days=_weekday(today)), "month": today - dt.timedelta(days=30),
             "year": today - dt.timedelta(days=365)}.get(per)
    if start:
        qs = qs.filter(date__gte=start)
    if kind == "planned":
        qs = qs.filter(kind="session", status="planned")
    elif kind == "no_show":
        qs = qs.filter(kind="session", status="no_show")
    elif kind == "session":
        qs = qs.filter(kind="session", status="done")
    elif kind == "note":
        qs = qs.filter(kind__in=["note", "message"])
    else:
        qs = qs.exclude(status="cancelled")
    if who:
        qs = qs.filter(kind="session", with_whom=who)
    if q:
        for w in q.split():
            qs = qs.filter(Q(case__student__first_name__icontains=w) | Q(case__student__last_name__icontains=w)
                           | Q(title__icontains=w) | Q(notes__icontains=w))
    qs = qs.order_by("-date", "-time", "-id")
    from django.core.paginator import Paginator
    page = Paginator(qs, 40).get_page(G.get("page"))
    keep = "&".join(f"{k}={v}" for k, v in (("per", per), ("k", kind), ("with", who), ("q", q)) if v)
    return _panel(request, "hub/counsel_sessions.html", "sessions", {
        "page": page, "per": per, "k": kind, "pers": [("week", "این هفته"), ("month", "۳۰ روز اخیر"),
                                                ("year", "یک سال اخیر"), ("all", "همه")], "who": who, "q": q, "keep": keep, "withs": CounselingSession.WITH,
        "today": today})


# ============================================================================ one student's file
def _recipients(s, user):
    """groups for the shared notes: parents, teachers (homeroom first), managers of the branch, the student"""
    parents = list(parents_of_students([s.pk]))
    hr = s.school_class.homeroom_teacher.user_id if s.school_class_id and s.school_class.homeroom_teacher_id else None
    t_ids = set(TeachingAssignment.objects.filter(school_class_id=s.school_class_id).values_list("teacher__user_id", flat=True))
    if hr:
        t_ids.add(hr)
    teachers = sorted(User.objects.filter(pk__in=[i for i in t_ids if i], is_active=True),
                      key=lambda x: (x.pk != hr, x.display_name))
    for t in teachers:
        t.is_homeroom = t.pk == hr
    m_ids = StaffRole.objects.filter(branch_id=s.branch_id, role__code__in=["branch_manager", "deputy", "deputy_edu"]
                                     ).values_list("staff__user_id", flat=True)
    managers = list(User.objects.filter(pk__in=[i for i in m_ids if i], is_active=True).exclude(pk=user.pk)
                    .exclude(pk__in=[t.pk for t in teachers]))
    groups = [("parents", "والدین", parents), ("teachers", "معلمان", teachers), ("managers", "مدیران", managers)]
    if s.user_id and s.user.is_active:
        groups.append(("student", "خود دانش‌آموز", [s.user]))
    return groups


def _year_of(d):
    """the academic year (from 1 Mehr) of a date, e.g. «1405-1406»"""
    j = to_jalali(d)
    y = j.year if j.month >= 7 else j.year - 1
    return f"{y}-{y + 1}"


def _timeline(s):
    """everything about the student, newest first: sessions, notes, messages, referrals, files opened"""
    items = []
    for se in CounselingSession.objects.filter(case__student=s).select_related("counselor", "case"):
        items.append({"type": se.kind, "at": se.starts_at, "d": se.date, "se": se})
    seen = set()
    for t in Task.objects.filter(kind="referral", student=s).select_related("assigned_by").prefetch_related(
            "comments").order_by("-created_at"):
        key = (t.assigned_by_id, timezone.localtime(t.created_at).strftime("%Y%m%d%H%M"))
        if key in seen:                              # the same referral sent to two counsellors → once
            continue
        seen.add(key)
        comments = sorted(t.comments.all(), key=lambda c: c.pk)
        items.append({"type": "referral", "at": t.created_at, "d": timezone.localtime(t.created_at).date(), "t": t,
                      "outcome": comments[-1].body if comments else ""})
    for c in s.counseling_cases.select_related("counselor"):
        items.append({"type": "case", "at": c.created_at, "d": timezone.localtime(c.created_at).date(), "c": c})
    items.sort(key=lambda x: x["at"], reverse=True)
    return items


def _start_title(ref):
    if not ref or not ref.description:
        return ""
    return ref.description.strip().splitlines()[0][:80]


@login_required
def counsel_student(request, pk):
    _counselor(request.user)
    u = request.user
    s = get_object_or_404(_students(u), pk=pk)
    groups = _recipients(s, u)
    case = s.counseling_cases.filter(is_open=True).order_by("-id").first()
    refs = list(_open_refs(u).filter(student=s).order_by("-created_at"))
    here = reverse("hub:counsel_student", args=[s.pk])
    now = timezone.localtime()
    err = ""

    if request.method == "POST":
        what = request.POST.get("what")
        ref = next((t for t in refs if str(t.pk) == request.POST.get("ref")), None)
        if what in ("open_case", "start"):
            case, created = open_case(s, u, request.POST.get("title", "").strip() or _start_title(ref),
                                      request.POST.get("priority", "normal"))
            if ref:
                close_referral(ref, u, "پرونده‌ی مشاوره تشکیل شد")
            messages.success(request, "پرونده شروع شد. حالا جلسه‌ی امروز یا یادداشت را در کادر «ثبت جلسه» بنویسید."
                             if created else "این دانش‌آموز از قبل پرونده‌ی باز دارد.")
            return redirect(here + "#compose")
        if what == "case" and case:
            case.title = (request.POST.get("title") or case.title)[:160]
            if request.POST.get("priority") in dict(CounselingCase.PRIORITIES):
                case.priority = request.POST["priority"]
            case.follow_up_on = parse_jalali(request.POST.get("follow_up_on") or "") or None
            case.summary = request.POST.get("summary", case.summary)
            case.save()
            messages.success(request, "پرونده به‌روز شد.")
            return redirect(here)
        if what == "close_case" and case:
            case.is_open = False
            case.follow_up_on = None
            if request.POST.get("summary", "").strip():
                case.summary = request.POST["summary"].strip()
            case.save()
            messages.success(request, "پرونده بسته شد. همه‌ی سوابق در تاریخچه می‌ماند و هر وقت لازم شد دوباره باز می‌شود.")
            return redirect(here)
        if what == "reopen" and not case:
            c = s.counseling_cases.filter(is_open=False).order_by("-id").first()
            if c:
                c.is_open = True
                c.save(update_fields=["is_open"])
                messages.success(request, "پرونده دوباره باز شد.")
            return redirect(here + "#compose")
        if what == "ref_close" and ref:
            reason = request.POST.get("reason", "").strip()
            close_referral(ref, u, "مشاور ارجاع را بررسی کرد" + (f" — {reason}" if reason else ""))
            messages.success(request, "ارجاع بسته شد و به ارجاع‌دهنده خبر داده شد.")
            return redirect(_next(request, here))
        if what == "entry":
            err = _save_entry(request, s, groups, ref)
            if not err:
                return redirect(here + "#history")
        if what == "book":
            err = _book(request, s, ref)
            if not err:
                return redirect(here)
        if what in ("session", "note", "message"):              # the earlier forms (kept for old links / tests)
            err = _add_entry(request, s, what, groups, ref)
            if not err:
                return redirect(here + "#history")
        if err:
            messages.error(request, err)

    # opening the file = the counsellor has SEEN the referral
    for t in refs:
        if t.status == "open":
            Task.objects.filter(kind="referral", student=s, assigned_by_id=t.assigned_by_id, status="open").update(
                status="doing")
            t.status = "doing"

    full = _timeline(s)
    years = sorted({_year_of(x["d"]) for x in full}, reverse=True)
    y = request.GET.get("y", "")
    timeline = [x for x in full if _year_of(x["d"]) == y] if y in years else full
    upcoming_list = sorted([x["se"] for x in full if x["type"] == "session" and x["se"].status == "planned"],
                           key=lambda se: se.starts_at)
    closed = s.counseling_cases.filter(is_open=False).order_by("-id").first() if not case else None
    stats = CounselingSession.objects.filter(case__student=s, kind="session").aggregate(
        held=Count("id", filter=Q(status="done")), no_show=Count("id", filter=Q(status="no_show")),
        last=Max("date", filter=Q(status="done")))
    stats["notes"] = sum(1 for x in full if x["type"] in ("note", "message"))
    # «شروع جلسه» from the desk / calendar: the planned session is completed by the composer
    planned = None
    pid = request.POST.get("se") if request.method == "POST" else request.GET.get("se")
    if pid and str(pid).isdigit():
        planned = next((x for x in upcoming_list if x.pk == int(pid)), None) or CounselingSession.objects.filter(
            pk=int(pid), case__student=s, status="planned").first()
    post = request.POST if request.method == "POST" else {}
    sel = set(request.POST.getlist("to_t") + request.POST.getlist("to_p")) if post else None
    hr = s.school_class.homeroom_teacher if s.school_class_id and s.school_class.homeroom_teacher_id else None
    return _panel(request, "hub/counsel_case.html", "cases", {
        "s": s, "case": case, "closed": closed, "refs": refs, "groups": groups, "timeline": timeline,
        "upcoming": upcoming_list, "years": years, "y": y, "stats": stats, "today": now.date(), "hr": hr,
        "parents": groups[0][2], "teachers": groups[1][2], "managers": groups[2][2], "sel": sel,
        "priorities": CounselingCase.PRIORITIES, "withs": CounselingSession.WITH, "planned": planned,
        "now_date": to_jalali(now.date()).strftime("%Y/%m/%d"), "now_time": now.strftime("%H:%M"),
        "durations": ["15", "30", "45", "60", "90"], "here": here, "post": post,
        "start_title": _start_title(refs[0]) if refs else "",
        "start": request.GET.get("start") == "1", "bar_title": s.full_name, "back_url": reverse("hub:counseling")})


def _shared(request, s, groups, code, field):
    """the users ticked in one «نکته برای …» box → (users, error)"""
    ids = set(request.POST.getlist(field))
    pool = {x.pk: x for c, _, us in groups if c in code for x in us}
    return [pool[i] for i in pool if str(i) in ids]


def _save_entry(request, s, groups, ref=None):
    """the composer: one held session (or a note) + optional notes for the teachers and the parents → error or ''"""
    P, u = request.POST, request.user
    now = timezone.localtime()
    kind = "note" if P.get("kind") == "note" else "session"
    d = parse_jalali(P.get("date") or "") or now.date()
    t = _time(P.get("time")) or now.time().replace(second=0, microsecond=0)
    if d > now.date():
        return "تاریخ ثبت جلسه نمی‌تواند در آینده باشد. برای وقت آینده از «تنظیم وقت جلسه» استفاده کنید."
    notes = P.get("notes", "").strip()
    no_show = kind == "session" and P.get("status") == "no_show"
    tn, pn = P.get("teacher_note", "").strip(), P.get("parent_note", "").strip()
    to_t = _shared(request, s, groups, ("teachers", "managers"), "to_t") if tn else []
    to_p = _shared(request, s, groups, ("parents", "student"), "to_p") if pn else []
    if not (notes or tn or pn or no_show):
        return "دست‌کم یکی از کادرها را بنویسید: شرح جلسه، نکته برای معلم یا نکته برای والدین."
    if tn and not to_t:
        return "برای «نکته برای معلم» دست‌کم یک معلم را تیک بزنید."
    if pn and not to_p:
        return ("برای «نکته برای والدین» دست‌کم یکی از والدین را تیک بزنید."
                if any(g[2] for g in groups if g[0] == "parents")
                else "والدین این دانش‌آموز هنوز حساب کاربری در سامانه ندارند؛ نکته برای والدین فرستاده نمی‌شود.")
    case, created = open_case(s, u)
    se = None
    pid = P.get("se")
    if kind == "session" and pid and pid.isdigit():
        se = CounselingSession.objects.filter(pk=int(pid), case__student=s, status="planned").first()
    if not se:
        se = CounselingSession(case=case, counselor=u, kind=kind)
    se.case, se.kind = se.case or case, kind
    se.status = "no_show" if no_show else "done"
    se.date, se.time = d, t
    se.minutes = _int(P.get("minutes"), se.minutes or 45)
    se.with_whom = P.get("with_whom") if P.get("with_whom") in dict(CounselingSession.WITH) else "student"
    se.title = P.get("title", "").strip()[:160] or se.title
    se.notes, se.next_step = notes, P.get("next_step", "").strip()[:200]
    from .views_messages import deliver
    sent = []
    if tn:
        deliver(u, to_t, f"از طرف مشاور — {s.full_name}", tn, request=request, audience=f"معلمان {s.full_name}")
        se.teacher_note, se.teacher_to = tn, "، ".join(x.display_name for x in to_t)[:300]
        sent.append(f"{fa(len(to_t))} معلم")
    if pn:
        deliver(u, to_p, f"از طرف مشاور مدرسه — {s.full_name}", pn, request=request, audience=f"والدین {s.full_name}")
        se.parent_note, se.parent_to = pn, "، ".join(x.display_name for x in to_p)[:300]
        sent.append(f"{fa(len(to_p))} نفر از والدین")
    se.save()
    fu = parse_jalali(P.get("follow_up_on") or "")
    if fu:
        case.follow_up_on = fu
        case.save(update_fields=["follow_up_on"])
    if ref:
        close_referral(ref, u, "دانش‌آموز با مشاور جلسه داشت" if kind == "session" else "مشاور پیگیری را شروع کرد")
    msg = ("یادداشت ثبت شد." if kind == "note" else "جلسه ثبت شد.") + (" پرونده‌ی مشاوره هم تشکیل شد." if created else "")
    if sent:
        msg += " نکته برای " + " و ".join(sent) + " فرستاده شد."
    messages.success(request, msg)
    return ""


def _book(request, s, ref=None):
    """«تنظیم وقت جلسه»: a planned session in the calendar"""
    P, u = request.POST, request.user
    d = parse_jalali(P.get("date") or "")
    t = _time(P.get("time"))
    minutes = _int(P.get("minutes"), 30)
    if not d or not t:
        return "تاریخ و ساعت جلسه را وارد کنید."
    if dt.datetime.combine(d, t) < timezone.localtime().replace(tzinfo=None) - dt.timedelta(minutes=5):
        return "این زمان گذشته است. برای جلسه‌ای که برگزار شده از کادر «ثبت جلسه» استفاده کنید."
    o = busy(u, d, t, minutes)
    if o:
        return _busy_msg(o)
    case, created = open_case(s, u)
    CounselingSession.objects.create(
        case=case, counselor=u, kind="session", status="planned", date=d, time=t, minutes=minutes,
        with_whom=P.get("with_whom") if P.get("with_whom") in dict(CounselingSession.WITH) else "student",
        place=P.get("place", "")[:80], title=P.get("title", "").strip()[:160])
    if ref:
        close_referral(ref, u, f"جلسه‌ی مشاوره برای {_when(d, t)} تنظیم شد")
    messages.success(request, f"جلسه برای {_when(d, t)} در تقویم ثبت شد.")
    return ""


def _add_entry(request, s, what, groups, ref=None):
    """＋ جلسه / یادداشت / پیام from the file page → error text or ''"""
    P, u = request.POST, request.user
    now = timezone.localtime()
    d = parse_jalali(P.get("date") or "") or now.date()
    t = _time(P.get("time"))
    notes = P.get("notes", "").strip()
    if what == "message":
        ids = set(P.getlist("to"))
        users = {x.pk: x for _, _, us in groups for x in us if str(x.pk) in ids}
        if not notes or not users:
            return "متن پیام را بنویسید و دست‌کم یک گیرنده انتخاب کنید."
        from .views_messages import deliver
        deliver(u, list(users.values()), f"مشاوره — {s.full_name}", notes, request=request,
                audience=f"مشاوره‌ی {s.full_name}")
        case, _ = open_case(s, u)
        names = "، ".join(x.display_name for x in users.values())
        CounselingSession.objects.create(case=case, counselor=u, kind="message", status="done", date=now.date(),
                                         time=now.time().replace(second=0, microsecond=0), notes=notes,
                                         title=f"پیام به {fa(len(users))} نفر", recipients=names[:300])
        messages.success(request, f"پیام برای {fa(len(users))} نفر فرستاده شد و در تاریخچه ثبت شد.")
        return ""
    if what == "note":
        if not notes:
            return "متن یادداشت را بنویسید."
        case, _ = open_case(s, u)
        CounselingSession.objects.create(case=case, counselor=u, kind="note", status="done", date=d,
                                         time=t or now.time().replace(second=0, microsecond=0), notes=notes,
                                         title=P.get("title", "").strip()[:160])
        messages.success(request, "یادداشت ثبت شد.")
        return ""
    # a session: in the future → planned (in the calendar); now / past → held (or «نیامد»)
    minutes = _int(P.get("minutes"), 45)
    naive_now = now.replace(tzinfo=None)
    future = (dt.datetime.combine(d, t) > naive_now + dt.timedelta(minutes=5)) if t else d > now.date()
    status = "planned" if future else ("no_show" if P.get("status") == "no_show" else "done")
    if status == "planned":
        o = busy(u, d, t, minutes)
        if o:
            return _busy_msg(o)
    elif status == "done" and not notes:
        return "برای جلسه‌ای که برگزار شده، شرح جلسه را بنویسید (یا زمان آینده را انتخاب کنید تا در تقویم ثبت شود)."
    case, created = open_case(s, u)
    CounselingSession.objects.create(
        case=case, counselor=u, kind="session", status=status, date=d, time=t, minutes=minutes,
        with_whom=P.get("with_whom") if P.get("with_whom") in dict(CounselingSession.WITH) else "student",
        place=P.get("place", "")[:80], title=P.get("title", "").strip()[:160], notes=notes,
        next_step=P.get("next_step", "")[:200])
    fu = parse_jalali(P.get("follow_up_on") or "")
    if fu:
        case.follow_up_on = fu
        case.save(update_fields=["follow_up_on"])
    if ref:
        close_referral(ref, u, f"جلسه‌ی مشاوره برای {_when(d, t)} تنظیم شد" if status == "planned"
                       else "دانش‌آموز با مشاور جلسه داشت")
    extra = " پرونده‌ی مشاوره هم تشکیل شد." if created else ""
    messages.success(request, (f"جلسه برای {_when(d, t)} در تقویم ثبت شد." if status == "planned"
                               else "جلسه در پرونده ثبت شد.") + extra)
    return ""


# ============================================================================ one session
def _my_session(request, pk):
    se = get_object_or_404(CounselingSession.objects.select_related("case__student", "counselor"), pk=pk)
    if se.case_id:
        if not _students(request.user).filter(pk=se.case.student_id).exists():
            raise PermissionDenied
    elif se.counselor_id not in _team(request.user) and not request.user.is_superuser:
        raise PermissionDenied
    return se


@login_required
def counsel_session_status(request, pk):
    """one tap from the desk / the file / the calendar: held · no-show · cancelled"""
    _counselor(request.user)
    se = _my_session(request, pk)
    default = reverse("hub:counsel_student", args=[se.case.student_id]) if se.case_id else reverse("hub:counsel_week")
    st = request.POST.get("status")
    if request.method == "POST" and st in dict(CounselingSession.STATUSES):
        se.status = st
        se.save(update_fields=["status"])
        if st == "done" and not se.notes:
            messages.success(request, "جلسه «برگزار شد» علامت خورد. حالا شرح جلسه را بنویسید.")
            return redirect(reverse("hub:counsel_session", args=[se.pk]) + "?next=" + _next(request, default))
        messages.success(request, f"وضعیت جلسه: {se.get_status_display()}")
    return redirect(_next(request, default))


@login_required
def counsel_session(request, pk):
    _counselor(request.user)
    se = _my_session(request, pk)
    s = se.case.student if se.case_id else None
    back = reverse("hub:counsel_student", args=[s.pk]) if s else reverse("hub:counsel_week")
    if request.method == "POST":
        P = request.POST
        if P.get("delete"):
            se.delete()
            messages.success(request, "حذف شد.")
            return redirect(back)
        d = parse_jalali(P.get("date") or "") or se.date
        t = _time(P.get("time")) if P.get("time") else None
        minutes = _int(P.get("minutes"), se.minutes)
        status = P.get("status") if P.get("status") in dict(CounselingSession.STATUSES) else se.status
        o = busy(se.counselor or request.user, d, t, minutes, exclude=se.pk) \
            if se.kind == "session" and status == "planned" else None
        if o:
            messages.error(request, _busy_msg(o))
        else:
            se.date, se.time, se.minutes, se.status = d, t, minutes, status
            se.title = P.get("title", "").strip()[:160]
            se.notes = P.get("notes", "")
            se.next_step = P.get("next_step", "")[:200]
            se.place = P.get("place", "")[:80]
            if P.get("with_whom") in dict(CounselingSession.WITH):
                se.with_whom = P["with_whom"]
            se.save()
            messages.success(request, "ذخیره شد.")
            return redirect(_next(request, back))
    return _panel(request, "hub/counsel_session.html", "sessions", {
        "se": se, "s": s, "withs": CounselingSession.WITH, "statuses": CounselingSession.STATUSES,
        "next": request.GET.get("next", ""), "bar_title": se.label, "back_url": _next(request, back)})


@login_required
def counsel_session_new(request):
    """a session from the calendar / the desk: with a student (the file opens if needed) or another meeting"""
    _counselor(request.user)
    u = request.user
    studs = _students(u).order_by("grade__sort_order", "school_class__name", "last_name")
    G = request.POST if request.method == "POST" else request.GET
    s = studs.filter(pk=_int(G.get("student"), 0)).first()
    if request.method == "POST":
        d = parse_jalali(G.get("date") or "")
        t = _time(G.get("time"))
        minutes = _int(G.get("minutes"), 45)
        title = G.get("title", "").strip()[:160]
        o = busy(u, d, t, minutes)
        if not d or not t:
            messages.error(request, "تاریخ و ساعت جلسه را وارد کنید.")
        elif not s and not title:
            messages.error(request, "دانش‌آموز را انتخاب کنید، یا برای جلسه‌ی دیگر یک موضوع بنویسید.")
        elif o:
            messages.error(request, _busy_msg(o))
        else:
            case = open_case(s, u)[0] if s else None
            future = dt.datetime.combine(d, t) > timezone.localtime().replace(tzinfo=None)
            CounselingSession.objects.create(
                case=case, counselor=u, kind="session", status="planned" if future else "done", date=d, time=t,
                minutes=minutes, title=title, place=G.get("place", "")[:80], notes=G.get("notes", ""),
                with_whom=G.get("with_whom") if G.get("with_whom") in dict(CounselingSession.WITH) else "student")
            messages.success(request, f"جلسه برای {_when(d, t)} ثبت شد.")
            return redirect(_next(request, reverse("hub:counsel_student", args=[s.pk]) if s else reverse("hub:counsel_week")))
    groups = {}
    for x in studs:
        groups.setdefault(_cls(x), []).append(x)
    return _panel(request, "hub/counsel_session_new.html", "week", {
        "s": s, "groups": list(groups.items()), "withs": CounselingSession.WITH, "sel_with": G.get("with_whom", "student"),
        "date": G.get("date") or to_jalali(timezone.localdate()).strftime("%Y/%m/%d"), "time": G.get("time", ""),
        "minutes": G.get("minutes", "45"), "title": G.get("title", ""), "place": G.get("place", ""),
        "next": G.get("next", ""), "bar_title": "جلسه‌ی جدید", "back_url": _next(request, reverse("hub:counsel_week"))})


# ============================================================================ the calendar
@login_required
def counsel_week(request):
    _counselor(request.user)
    today, now = timezone.localdate(), timezone.localtime()
    w = request.GET.get("w", "0")
    w = int(w) if w.lstrip("-").isdigit() else 0
    start = today - dt.timedelta(days=_weekday(today)) + dt.timedelta(days=7 * w)       # from Saturday
    sessions = list(CounselingSession.objects.filter(
        counselor_id__in=_team(request.user), kind="session", date__gte=start, date__lt=start + dt.timedelta(days=7)
    ).exclude(status="cancelled").select_related("case__student__school_class", "case__student__grade", "counselor"
                                                 ).order_by("time"))
    n_days = 7 if any(x.date == start + dt.timedelta(days=6) for x in sessions) else 6      # Friday only when used
    names = dict(WEEKDAYS)
    days = []
    for i in range(n_days):
        d = start + dt.timedelta(days=i)
        days.append({"d": d, "jd": to_jalali(d).strftime("%Y/%m/%d"), "name": names[_weekday(d)],
                     "j": jdate(d), "today": d == today, "past": d < today,
                     "allday": [x for x in sessions if x.date == d and not x.time]})
    rows = []
    naive_now = now.replace(tzinfo=None)
    for h in HOURS:
        cells = []
        for day in days:
            d = day["d"]
            items = [x for x in sessions if x.date == d and x.time and (
                x.time.hour == h or (h == HOURS[0] and x.time.hour < h) or (h == HOURS[-1] and x.time.hour > h))]
            free = dt.datetime.combine(d, dt.time(h, 59)) > naive_now
            cells.append({"items": items, "free": free, "jd": day["jd"], "today": day["today"]})
        rows.append({"h": fa(f"{h:02d}:00"), "hh": f"{h:02d}:00", "cells": cells})
    end = start + dt.timedelta(days=n_days - 1)
    return _panel(request, "hub/counsel_week.html", "week", {
        "days": days, "rows": rows, "w": w, "title": f"{jdate(start)} تا {jdate(end)}",
        "any_allday": any(d["allday"] for d in days), "here": request.get_full_path(),
        "n_planned": sum(1 for x in sessions if x.status == "planned"),
        "bar_title": "تقویم مشاوره", "back_url": reverse("hub:counseling")})


# ============================================================================ the file for print / Word / Excel
@login_required
def counsel_dossier(request, pk):
    _counselor(request.user)
    s = get_object_or_404(_students(request.user), pk=pk)
    timeline = list(reversed(_timeline(s)))                            # oldest first, like a paper file
    cases = list(s.counseling_cases.select_related("counselor").order_by("id"))
    ex = request.GET.get("export")
    if ex == "xlsx":
        from io import BytesIO

        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "پرونده‌ی مشاوره"
        ws.sheet_view.rightToLeft = True
        ws.append(["دانش‌آموز", s.full_name, "شماره پرونده", s.person_no, "کلاس", _cls(s)])
        ws.append([])
        ws.append(["تاریخ", "ساعت", "نوع", "وضعیت", "موضوع", "با / گیرنده / ارجاع‌دهنده", "شرح", "اقدام بعدی"])
        for x in timeline:
            j = to_jalali(x["d"]).strftime("%Y/%m/%d")
            if x["type"] == "referral":
                t = x["t"]
                ws.append([j, timezone.localtime(t.created_at).strftime("%H:%M"), "ارجاع",
                           x["outcome"] or t.get_status_display(), "", t.assigned_by.display_name, t.description, ""])
            elif x["type"] == "case":
                ws.append([j, "", "تشکیل پرونده", "باز" if x["c"].is_open else "بسته", x["c"].title,
                           x["c"].counselor.display_name, x["c"].summary, ""])
            else:
                se = x["se"]
                ws.append([j, se.time.strftime("%H:%M") if se.time else "", se.get_kind_display(),
                           se.get_status_display() if se.kind == "session" else "", se.label,
                           se.recipients or se.get_with_whom_display(), se.notes, se.next_step])
        for col, wdt in zip("ABCDEFGH", (12, 8, 12, 14, 26, 22, 70, 30)):
            ws.column_dimensions[col].width = wdt
        buf = BytesIO()
        wb.save(buf)
        r = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        r["Content-Disposition"] = f'attachment; filename="counseling-{s.person_no}.xlsx"'
        return r
    ctx = {"s": s, "cases": cases, "timeline": timeline, "word": ex == "doc", "bar_title": "پرونده‌ی مشاوره — چاپ",
           "back_url": reverse("hub:counsel_student", args=[s.pk])}
    if ex == "doc":
        from django.template.loader import render_to_string
        html = render_to_string("hub/counsel_dossier_doc.html", ctx, request=request)
        r = HttpResponse("﻿" + html, content_type="application/msword; charset=utf-8")
        r["Content-Disposition"] = f'attachment; filename="counseling-{s.person_no}.doc"'
        return r
    return render(request, "hub/counsel_dossier.html", ctx)


# ============================================================================ referral (teachers, managers)
def _referable(user):
    """the students a staff member may refer: a teacher → their classes; a manager → their branch(es)"""
    from .scope import my_class_ids
    if user.is_superuser or has(user, "students.view_all") or has(user, "students.view_branch"):
        return _students(user)
    return Student.objects.filter(school_class_id__in=my_class_ids(user), status="active").select_related(
        "school_class__grade", "branch", "grade")


def can_refer(user):
    if not user.is_authenticated or getattr(user, "kind", "") != "staff":
        return False
    return (user.is_superuser or has(user, "students.view_branch") or has(user, "students.view_all")
            or _referable(user).exists())


@login_required
def counsel_refer(request):
    """«ارجاع به مشاور»: search → pick the student → why → sent. Below: my referrals and their status only."""
    if not can_refer(request.user):
        raise PermissionDenied
    studs = _referable(request.user)
    q = (request.GET.get("q") or "").strip()[:80]
    s = studs.filter(pk=_int(request.GET.get("student"), 0)).first()
    found, show_all = [], False
    if not s:
        if q:
            found = list(_search(studs, q).order_by("grade__sort_order", "school_class__name", "last_name")[:40])
        elif studs.count() <= 80:
            found, show_all = list(studs.order_by("grade__sort_order", "school_class__name", "last_name")), True
    groups = {}
    for x in found:
        groups.setdefault(_cls(x), []).append(x)
    rows, seen = [], set()
    for t in Task.objects.filter(kind="referral", assigned_by=request.user).select_related(
            "student__school_class", "student__grade").prefetch_related("comments").order_by("-created_at")[:200]:
        key = (t.student_id, timezone.localtime(t.created_at).strftime("%Y%m%d%H%M"))
        if key in seen:
            continue
        seen.add(key)
        label, color = referral_state(t)
        rows.append({"t": t, "label": label, "color": color})
    return render(request, "hub/counsel_refer.html", {
        "s": s, "q": q, "groups": list(groups.items()), "show_all": show_all, "rows": rows[:40],
        "counselors": counselors_of(s.branch_id) if s else [], "bar_title": "ارجاع به مشاور"})


# ============================================================================ old addresses (bookmarks, notifications)
@login_required
def legacy(request, pk=None):
    """the pages of the old counselling app → the desk / the student's file"""
    if pk and request.resolver_match.url_name == "counsel_referral":
        t = get_object_or_404(_referrals(request.user), pk=pk)
        if t.student_id:
            return redirect("hub:counsel_student", pk=t.student_id)
    if request.resolver_match.url_name in ("appointment_new", "appointment_edit"):
        return redirect("hub:counsel_week")
    if request.resolver_match.url_name == "counsel_students":
        return redirect("hub:counsel_cases")
    return redirect("hub:counseling")
