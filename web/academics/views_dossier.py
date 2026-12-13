"""«پرونده‌ی جامع دانش‌آموز» — everything about one student on one page, every year (also the years before):
special conditions, the event log, report cards per class / year, attendance per year, counselling (for the counsellor
and managers), reports to management, old forms and the class / branch history. Printable."""
from collections import Counter

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from core.permissions import has, visible_students

from . import gradebook as GB
from .models import ACADEMIC_YEAR, AttendanceRecord, GradeEntry, SchoolClass
from .views_file import can_see_medical


def _year_of(c):
    return c.academic_year if c else ""


@login_required
def student_dossier(request, pk):
    s = get_object_or_404(visible_students(request.user).select_related("school_class__grade", "branch", "grade"),
                          pk=pk)
    u = request.user
    year = request.GET.get("y", "")
    events = list(s.events.select_related("author"))
    class_ids = set(GradeEntry.objects.filter(student=s).values_list("school_class_id", flat=True))
    class_ids |= set(AttendanceRecord.objects.filter(student=s).values_list("session__school_class_id", flat=True))
    if s.school_class_id:
        class_ids.add(s.school_class_id)
    classes = list(SchoolClass.objects.filter(pk__in=[i for i in class_ids if i]).select_related("grade__level", "branch")
                   .order_by("-academic_year", "grade__sort_order"))
    years = sorted({e.academic_year for e in events} | {c.academic_year for c in classes} | {ACADEMIC_YEAR},
                   reverse=True)
    if year and year not in years:
        year = ""

    def in_year(y):
        return not year or y == year

    # report cards: one per class (= per year)
    cards = []
    for c in classes:
        if not in_year(c.academic_year):
            continue
        card = GB.student_card(s, c)
        if any(k["has"] for k in card["cats"]) or c.pk == s.school_class_id:
            cards.append({"c": c, "card": card})
    # attendance per class / year
    att = []
    recs = AttendanceRecord.objects.filter(student=s).select_related("session__school_class")
    by = {}
    for r in recs:
        by.setdefault(r.session.school_class, Counter())[r.status] += 1
    for c, cnt in by.items():
        if in_year(c.academic_year):
            att.append({"c": c, "present": cnt.get("present", 0), "absent": cnt.get("absent", 0),
                        "late": cnt.get("late", 0), "excused": cnt.get("excused", 0), "total": sum(cnt.values())})
    # counselling: only the counsellor, managers with the permission, superuser
    counsel = None
    if u.is_superuser or has(u, "counseling.use"):
        counsel = [{"case": c, "sessions": list(c.sessions.all())}
                   for c in s.counseling_cases.select_related("counselor").order_by("-id")]
    notes = s.teacher_notes.select_related("author")
    notes = notes.filter(Q(kind="report") | Q(author=u)) if has(u, "notes.view_reports") else notes.filter(author=u)
    from workflow import engine as WF
    from hub.launcher import workflow_on
    forms_about = WF.visible(u).filter(student=s).exclude(status="cancelled").select_related(
        "template", "filled_by")[:60] if workflow_on() else []
    return render(request, "academics/student_dossier.html", {
        "s": s, "years": years, "year": year, "medical": can_see_medical(u, s),
        "events": [e for e in events if in_year(e.academic_year)], "cards": cards, "att": att,
        "counsel": counsel, "notes": notes[:60], "forms_about": forms_about,
        "history": s.history.select_related("changed_by")[:60], "enrollments": s.enrollments.all()[:80],
        "bar_title": "پرونده‌ی جامع", "back_url": reverse("academics:student_detail", args=[s.pk])})
