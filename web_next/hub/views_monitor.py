"""«نظارت» for the founder, general manager, branch managers and deputies: what their subordinates do.

Privacy (hub.scope.private_ids): anything involving the founder is visible only to the founder; anything involving
the general manager only to the founder and the general manager; a deputy does not see the branch manager's items.
"""
import datetime as dt

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from academics.models import AttendanceEdit, AttendanceSession, GradeEntry, Homework, Quiz
from core.models import DailyReport, Message, Task

from .launcher import is_manager
from .models import Circular, StaffPunch
from .scope import private_ids, subordinates

KINDS = [
    ("tasks", "کارهای سپرده‌شده", "📋", "#f87171", "#dc2626"),
    ("messages", "پیام‌ها", "💬", "#60a5fa", "#2563eb"),
    ("punches", "ورود و خروج پرسنل", "🕘", "#a5b4fc", "#4338ca"),
    ("daily", "گزارش‌های روزانه", "🗒️", "#fcd34d", "#f59e0b"),
    ("homework", "تکالیف", "📚", "#34d399", "#059669"),
    ("quizzes", "آزمون‌ها", "📝", "#818cf8", "#4338ca"),
    ("grades", "نمره‌ها", "🏅", "#fbbf24", "#d97706"),
    ("attendance", "حضور و غیاب کلاس‌ها", "🙋", "#2dd4bf", "#0d9488"),
    ("att_edits", "ویرایش حضور و غیاب", "✏️", "#fb7185", "#be123c"),
    ("circulars", "بخشنامه‌ها", "📜", "#a78bfa", "#6d28d9"),
]


def _scope(user):
    team = set(subordinates(user).values_list("pk", flat=True))
    hidden = private_ids(user)
    return team - hidden, hidden


def _query(kind, team, hidden, since):
    if kind == "tasks":
        return (Task.objects.filter(Q(assigned_by_id__in=team) | Q(assignee_id__in=team), created_at__gte=since)
                .exclude(assigned_by_id__in=hidden).exclude(assignee_id__in=hidden)
                .select_related("assigned_by", "assignee").order_by("-created_at"))
    if kind == "messages":
        return (Message.objects.filter(Q(sender_id__in=team) | Q(recipients__user_id__in=team), created_at__gte=since)
                .exclude(sender_id__in=hidden).exclude(recipients__user_id__in=hidden).distinct()
                .select_related("sender").annotate(n=Count("recipients", distinct=True)).order_by("-created_at"))
    if kind == "punches":
        return StaffPunch.objects.filter(user_id__in=team, at__gte=since).select_related("user", "branch").order_by("-at")
    if kind == "daily":
        return DailyReport.objects.filter(author_id__in=team, created_at__gte=since).select_related("author").order_by("-created_at")
    if kind == "homework":
        return (Homework.objects.filter(created_by_id__in=team, created_at__gte=since)
                .select_related("created_by", "school_class__grade").order_by("-created_at"))
    if kind == "quizzes":
        return (Quiz.objects.filter(created_by_id__in=team, created_at__gte=since).select_related("created_by")
                .annotate(n=Count("attempts")).order_by("-created_at"))
    if kind == "grades":
        return (GradeEntry.objects.filter(teacher_id__in=team, created_at__gte=since)
                .values("batch", "subject", "title", "teacher__first_name", "teacher__last_name", "school_class__name",
                        "school_class__grade__name").annotate(n=Count("id")).order_by("-batch")[:200])
    if kind == "attendance":
        return (AttendanceSession.objects.filter(taken_by_id__in=team, created_at__gte=since)
                .select_related("school_class__grade", "taken_by")
                .annotate(absent=Count("records", filter=Q(records__status="absent"), distinct=True), n=Count("records", distinct=True),
                          n_edits=Count("edits", distinct=True))
                .order_by("-created_at"))
    if kind == "att_edits":
        return (AttendanceEdit.objects.filter(user_id__in=team, created_at__gte=since)
                .select_related("user", "session__school_class__grade").order_by("-created_at"))
    if kind == "circulars":
        return Circular.objects.filter(sender_id__in=team, created_at__gte=since).select_related("sender").annotate(
            n=Count("recipients"), r=Count("recipients", filter=Q(recipients__read_at__isnull=False)))
    return []


def _since(request):
    days = {"1": 1, "7": 7, "30": 30, "90": 90}.get(request.GET.get("d", "7"), 7)
    return days, timezone.now() - dt.timedelta(days=days)


@login_required
def monitor(request):
    if not is_manager(request.user):
        raise PermissionDenied
    team, hidden = _scope(request.user)
    days, since = _since(request)
    cats = []
    for code, title, emoji, c1, c2 in KINDS:
        qs = _query(code, team, hidden, since)
        n = len(qs) if isinstance(qs, list) else qs.count()
        cats.append({"title": title, "sub": f"{n} مورد در {days} روز گذشته", "emoji": emoji, "c1": c1, "c2": c2,
                     "url": reverse("hub:monitor_list", args=[code]) + f"?d={days}"})
    return render(request, "hub/monitor.html", {"cats": cats, "days": days, "team_n": len(team),
                                                "bar_title": "نظارت"})


@login_required
def monitor_list(request, kind):
    if not is_manager(request.user) or kind not in {k[0] for k in KINDS}:
        raise PermissionDenied
    team, hidden = _scope(request.user)
    days, since = _since(request)
    title = next(k[1] for k in KINDS if k[0] == kind)
    items = list(_query(kind, team, hidden, since)[:200])
    return render(request, "hub/monitor_list.html", {"kind": kind, "items": items, "days": days, "title": title,
                                                     "bar_title": title, "back_url": reverse("hub:monitor") + f"?d={days}"})
