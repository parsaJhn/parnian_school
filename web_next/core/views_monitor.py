"""«نظارت» — the founder (and anyone granted monitor.all) can read everything that happens, organised by category.
Every list shows who → whom, subject, date and time; a row expands to the full text."""
import datetime as dt

from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import render
from django.utils import timezone

from .jalali import parse_jalali
from .models import (AuditLog, Branch, DailyReport, Message, Request, SmsMessage, Survey, Task)
from .permissions import require
from django.contrib.auth.decorators import login_required


def _cfg():
    from academics.models import (AttendanceSession, CounselingSession, GradeEntry, Homework, Quiz, StudentNote)
    return {
        "requests": ("درخواست‌ها", "inbox", "#ff375f", Request.objects.select_related("sender", "recipient"),
                     "created_at", None, ["body", "reply", "sender__last_name", "recipient__last_name"]),
        "messages": ("پیام‌ها", "mail", "#0a84ff", Message.objects.select_related("sender").annotate(n=Count("recipients")),
                     "created_at", None, ["subject", "body", "sender__last_name"]),
        "tasks": ("کارهای سپرده‌شده", "tasks", "#ff453a", Task.objects.select_related("assigned_by", "assignee")
                  .prefetch_related("comments__author"), "created_at", None, ["title", "description", "assignee__last_name"]),
        "homework": ("تکالیف", "book", "#30d158", Homework.objects.select_related("created_by", "school_class__grade",
                     "school_class__branch").prefetch_related("attachments").annotate(
                     done=Count("submissions", filter=Q(submissions__status__in=["done", "checked"])),
                     total=Count("submissions")), "created_at", "school_class__branch", ["title", "subject"]),
        "quizzes": ("آزمون‌ها", "check", "#5e5ce6", Quiz.objects.select_related("created_by").annotate(
                    n=Count("attempts")), "created_at", None, ["title", "subject"]),
        "grades": ("نمره‌ها", "star", "#ff9f0a", GradeEntry.objects.select_related("student", "teacher",
                   "school_class__branch"), "created_at", "student__branch", ["subject", "title", "student__last_name"]),
        "attendance": ("حضور و غیاب", "check", "#34c759", AttendanceSession.objects.select_related(
                       "school_class__grade", "school_class__branch", "taken_by").prefetch_related("records__student").annotate(
                       absent=Count("records", filter=Q(records__status="absent")), n=Count("records")),
                       "created_at", "school_class__branch", []),
        "daily_reports": ("گزارش‌های روزانه", "report", "#ff9500", DailyReport.objects.select_related("author", "branch"),
                          "created_at", "branch", ["body", "author__last_name"]),
        "notes": ("یادداشت‌ها و گزارش‌های معلمان", "edit", "#bf5af2", StudentNote.objects.select_related(
                  "student", "author", "student__branch"), "created_at", "student__branch", ["body", "student__last_name"]),
        "counseling": ("جلسات مشاوره", "heart", "#ff6b9a", CounselingSession.objects.select_related(
                       "case__student", "case__counselor", "case__student__branch"), "created_at", "case__student__branch",
                       ["notes", "case__student__last_name"]),
        "surveys": ("نظرسنجی‌ها", "chat", "#64d2ff", Survey.objects.select_related("created_by").annotate(
                    n=Count("responses", distinct=True), r=Count("recipients", distinct=True)), "created_at", "branch",
                    ["title"]),
        "sms": ("پیامک‌ها", "sms", "#8e8e93", SmsMessage.objects.select_related("sent_by"), "created_at", None, ["to", "text"]),
        "audit": ("رویدادهای سامانه", "clock", "#48484a", AuditLog.objects.select_related("user"), "created_at", None,
                  ["action", "detail", "user__last_name"]),
    }


@login_required
@require("monitor.all")
def hub(request):
    today = timezone.localdate()
    start = timezone.make_aware(dt.datetime.combine(today, dt.time.min))
    tiles = []
    for code, (title, icon, color, qs, dfield, _, _) in _cfg().items():
        base = qs.model.objects
        tiles.append({"code": code, "title": title, "icon": icon, "color": color, "total": base.count(),
                      "today": base.filter(**{f"{dfield}__gte": start}).count()})
    return render(request, "core/monitor_hub.html", {"tiles": tiles})


@login_required
@require("monitor.all")
def listing(request, kind):
    cfg = _cfg()
    if kind not in cfg:
        from django.http import Http404
        raise Http404
    title, icon, color, qs, dfield, bpath, search = cfg[kind]
    f = {k: request.GET.get(k, "") for k in ("branch", "from", "to", "q")}
    if f["branch"] and bpath:
        qs = qs.filter(**{f"{bpath}_id": f["branch"]})
    d1, d2 = parse_jalali(f["from"]), parse_jalali(f["to"])
    if d1:
        qs = qs.filter(**{f"{dfield}__date__gte": d1})
    if d2:
        qs = qs.filter(**{f"{dfield}__date__lte": d2})
    if f["q"] and search:
        cond = Q()
        for s in search:
            cond |= Q(**{f"{s}__icontains": f["q"]})
        qs = qs.filter(cond)
    if kind == "sms":
        qs = qs.exclude(purpose="otp")          # one-time codes stay secret even here
    if request.GET.get("export") == "xlsx":
        from .export import xlsx_response
        rows = [[getattr(x, dfield), *_describe(x)] for x in qs.order_by(f"-{dfield}")[:20000]]
        return xlsx_response(f"monitor_{kind}", [(title, ["زمان", "از / ثبت‌کننده", "به / مربوط به", "عنوان", "متن"],
                                                 rows, None)])
    page = Paginator(qs.order_by(f"-{dfield}"), 50).get_page(request.GET.get("page"))
    return render(request, "core/monitor_list.html", {"kind": kind, "title": title, "icon": icon, "color": color,
                                                      "page": page, "f": f, "has_branch": bool(bpath),
                                                      "branches": Branch.objects.all()})


def _name(u):
    if u is None:
        return ""
    return getattr(u, "display_name", None) or getattr(u, "full_name", None) or str(u)


def _describe(x):
    """(who, whom, title, text) for any monitored object."""
    who = next((_name(getattr(x, a)) for a in ("sender", "assigned_by", "created_by", "author", "teacher", "taken_by",
                                               "user", "sent_by") if getattr(x, a, None)), "")
    whom = next((_name(getattr(x, a)) for a in ("recipient", "assignee", "student", "school_class", "to")
                 if getattr(x, a, None)), "")
    if not whom and getattr(x, "case", None):
        whom = _name(x.case.student)
    title = next((str(getattr(x, a)) for a in ("subject", "title", "action") if getattr(x, a, None)), "")
    text = next((str(getattr(x, a)) for a in ("body", "description", "detail", "notes", "text", "reply")
                 if getattr(x, a, None)), "")
    if hasattr(x, "score") and getattr(x, "score", None) is not None:
        text = f"{x.score} از {getattr(x, 'max_score', '')}"
    return who, whom, title, text[:2000]
