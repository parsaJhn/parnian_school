"""Parents' apps: every page works for the selected child (?child=<id>, remembered in the session)."""
import datetime as dt

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from academics.models import WEEKDAYS, HomeworkSubmission, Quiz, QuizAttempt, TimetableSlot
from core.tiles import mark_seen

from .views_exams import _report_page
from .views_school import attendance_summary


def children(user):
    if user.kind != "parent":
        return []
    return [l.student for l in user.children_links.select_related("student__school_class__grade", "student__branch")
            .order_by("student__first_name")]


def current_child(request):
    kids = children(request.user)
    if not kids:
        raise PermissionDenied
    want = request.GET.get("child") or request.session.get("child")
    child = next((k for k in kids if str(k.pk) == str(want)), kids[0])
    request.session["child"] = child.pk
    return child, kids


def _ctx(request, title):
    child, kids = current_child(request)
    return child, {"child": child, "children": kids if len(kids) > 1 else [], "bar_title": f"{title} · {child.first_name}"}


@login_required
def parent_report(request):
    child, ctx = _ctx(request, "کارنامه")
    mark_seen(request.user, "grades")
    extra = {k: v for k, v in ctx.items() if k != "bar_title"}
    from .views_reportcard import _student_page
    return _student_page(request, child, reverse("core:home"), ctx["bar_title"], **extra)


@login_required
def parent_attendance(request):
    child, ctx = _ctx(request, "حضور و غیاب")
    mark_seen(request.user, "attendance")
    return render(request, "hub/attendance_view.html", {"s": child, **attendance_summary(child, request), **ctx})


@login_required
def parent_exams(request):
    child, ctx = _ctx(request, "آزمون و تکلیف")
    mark_seen(request.user, "quizzes")
    mark_seen(request.user, "homework")
    now = timezone.now()
    quizzes = list(Quiz.objects.filter(classes=child.school_class_id).order_by("-opens_at")[:30]) if child.school_class_id else []
    atts = {a.quiz_id: a for a in QuizAttempt.objects.filter(student=child, quiz__in=quizzes)}
    qrows = []
    for q in quizzes:
        a = atts.get(q.pk)
        shown = a and a.submitted_at and (q.release == "immediate" or q.is_published)
        qrows.append({"q": q, "a": a, "score": a.score if shown else None, "open": q.opens_at <= now <= q.closes_at,
                      "future": q.opens_at > now})
    hw = HomeworkSubmission.objects.filter(student=child).select_related("homework").order_by("-homework__due_date")[:40]
    from .mosaic import due, fa, look, tile, when
    qt, ht = [], []
    for r in qrows:
        q = r["q"]
        emoji, col = look(q.subject, "📝")
        if r["score"] is not None:
            foot, state, done = f"نمره {fa(f'{r['score']:g}')} از {fa(f'{q.max_score:g}')}", "good", True
        elif r["a"] and r["a"].submitted_at:
            foot, state, done = "انجام داد ✓", "good", True
        elif r["open"]:
            foot, state, done = "باز است", "today", False
        elif r["future"]:
            foot, state, done = "به‌زودی", "ok", False
        else:
            foot, state, done = "انجام نداد", "late", False
        qt.append(tile("#", q.title, emoji, col, f"{q.subject} · {q.get_category_display()}", when(q.opens_at),
                       foot=foot, state=state, done=done))
    today = timezone.localdate()
    for s in hw:
        h = s.homework
        emoji, col = look(h.subject)
        text, state = due(h.due_date, today)
        if s.status != "todo":
            text, state = ("بررسی شد" + (f" · {fa(f'{s.score:g}')}" if s.score is not None else "")
                           if s.status == "checked" else "انجام داد ✓"), "good"
        elif state == "late":
            text = "انجام نشد"
        ht.append(tile("#", h.title, emoji, col, h.subject, f"مهلت {when_date(h.due_date)}", foot=text, state=state,
                       done=s.status != "todo"))
    return render(request, "hub/parent_exams.html", {"qtiles": qt, "htiles": ht, **ctx})


def when_date(d):
    from core.jalali import jdate
    return jdate(d, "long")


@login_required
def parent_timetable(request):
    child, ctx = _ctx(request, "برنامه‌ی هفتگی")
    slots = TimetableSlot.objects.filter(school_class_id=child.school_class_id).select_related("teacher")
    from .views_timetable import teacher_name, week_matrix
    return render(request, "hub/parent_timetable.html", {"grid": week_matrix(slots, teacher_name), **ctx})


@login_required
def parent_finance(request):
    child, ctx = _ctx(request, "شهریه")
    from finance import online
    from finance.models import Installment, student_balance
    bal = student_balance(child)
    due = sum(i.amount for i in Installment.objects.filter(charge__student=child, due_date__lte=timezone.localdate()))
    due_now = max(0, min(bal["balance"], due - bal["paid"])) if due else 0
    g = online.gateway()
    return render(request, "hub/parent_finance.html", {
        "bal": bal, "charges": child.charges.order_by("-id")[:20], "payments": child.payments.order_by("-date")[:30],
        "can_pay": bal["balance"] >= online.MIN_AMOUNT and online.available_for(child), "due_now": due_now,
        "gateway": g, "attempts": child.online_payments.exclude(status="paid").order_by("-id")[:5], **ctx})
