"""The report-card matrix: who may see / edit which subject and category, cell numbers, and placing a grade that
comes from a quiz or homework in its report card.

Cells:  classwork  = any number of grades (col is empty, ordered by date)
        continuous = cells 1..N (N = GradeColumns.count, 8 by default)
        term1/term2 = cells 1..N (1 by default)
"""
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .models import (DEFAULT_COLUMNS, LOCKED_CATEGORIES, NO_REPORT, OLD_CATEGORIES, REPORT_CATEGORIES, GradeColumns,
                     GradeEntry, TeachingAssignment)

CAT_CODES = [c for c, _ in REPORT_CATEGORIES]
CAT_TITLES = dict(REPORT_CATEGORIES)
DESCRIPTIVE = ["خیلی خوب", "خوب", "قابل قبول", "نیاز به تلاش"]


def norm_cat(code):
    code = OLD_CATEGORIES.get(code, code)
    return code if code in CAT_CODES or code == NO_REPORT else "classwork"


def is_boss(user):
    """manager or higher: may change saved half-year grades"""
    from hub.launcher import is_manager
    return user.is_superuser or is_manager(user)


def elementary(school_class):
    lv = school_class.grade.level
    return lv.name in ("دبستان", "کودکستان")


def class_subjects(school_class):
    """the subjects this class really has: its weekly timetable + its teachers' subjects + subjects that already
    have grades (nothing entered is ever hidden), in the order of the grade's course list. A class with none of
    these yet (a new class, no timetable) shows its grade's course list."""
    from .courses import courses_for_class
    from .models import TimetableSlot
    names = list(courses_for_class(school_class).order_by("sort_order", "name").values_list("name", flat=True))
    real = set(TimetableSlot.objects.filter(school_class=school_class).values_list("subject", flat=True))
    for subj, course in TeachingAssignment.objects.filter(school_class=school_class).values_list("subject", "course__name"):
        real |= {subj, course}
    real |= set(GradeEntry.objects.filter(school_class=school_class).values_list("subject", flat=True))
    real.discard("")
    real.discard(None)
    if not real:
        return names
    return [n for n in names if n in real] + sorted(real - set(names))


def subjects_for(user, school_class):
    """a دبیر sees only their own subject(s) in this class; an elementary (homeroom) teacher and the managers see
    every subject"""
    from hub.launcher import DEPUTY_ROLES, _roles
    allsub = class_subjects(school_class)
    if is_boss(user) or bool(_roles(user) & DEPUTY_ROLES):
        return allsub
    st = getattr(user, "staff", None)
    if not st:
        return []
    if school_class.homeroom_teacher_id == st.pk:
        return allsub
    tas = list(TeachingAssignment.objects.filter(school_class=school_class, teacher=st))
    own = {t.subject for t in tas if t.subject} | {t.course.name for t in tas if t.course_id}
    if tas and not own and elementary(school_class):        # the class teacher of an elementary class
        return allsub
    from .courses import teacher_courses
    own |= set(teacher_courses(user, school_class).values_list("name", flat=True))
    if not own and tas:
        return allsub
    return [s for s in allsub if s in own] + sorted(own - set(allsub))


def columns(school_class, subject, category):
    if category == "classwork":
        return 0
    row = GradeColumns.objects.filter(school_class=school_class, subject=subject, category=category).first()
    n = row.count if row else DEFAULT_COLUMNS[category]
    used = GradeEntry.objects.filter(school_class=school_class, subject=subject, category=category).aggregate(
        m=Max("col"))["m"] or 0
    return max(n, used)


def add_column(school_class, subject, category):
    n = columns(school_class, subject, category) + 1
    GradeColumns.objects.update_or_create(school_class=school_class, subject=subject, category=category,
                                          defaults={"count": n})
    return n


def can_edit(user, entry_or_category, has_value=False):
    """teachers edit classwork and continuous; a saved half-year grade only by a manager or higher"""
    cat = entry_or_category if isinstance(entry_or_category, str) else entry_or_category.category
    if cat in LOCKED_CATEGORIES and has_value:
        return is_boss(user)
    return True


def parse(v, max_score=20):
    """'18.5' / '۱۸٫۵' → (Decimal, '') ; 'خیلی خوب' → (None, 'خیلی خوب'); '' → (None, ''); bad → ValueError"""
    v = (v or "").strip()
    if not v:
        return None, ""
    if v in DESCRIPTIVE:
        return None, v
    t = v.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٫/،", "0123456789..."))
    try:
        d = Decimal(t)
    except InvalidOperation:
        raise ValueError(v)
    if d < 0 or d > Decimal(str(max_score)):
        raise ValueError(v)
    return d, ""


@transaction.atomic
def place(student, school_class, subject, category, score, max_score, title, teacher, batch, quiz=None, date=None):
    """A quiz / homework grade goes into its report card by itself: classwork = a new grade; continuous / half-year =
    the first empty cell (a new column for the whole class when the row is full). Re-grading updates the same cell.
    category «none» removes it from the report card."""
    category = norm_cat(category)
    old = GradeEntry.objects.filter(student=student, batch=batch).first() if batch else None
    if category == NO_REPORT or score is None:
        if old:
            old.delete()
        return None
    subject = subject or "سایر"
    if old and old.category == category and old.subject == subject:
        old.score, old.max_score, old.title, old.teacher = score, max_score, title, teacher
        if quiz is not None:
            old.quiz = quiz
        old.save()
        return old
    if old:
        old.delete()
    col = None
    if category != "classwork" and school_class is not None:
        taken = set(GradeEntry.objects.filter(student=student, school_class=school_class, subject=subject,
                                              category=category).values_list("col", flat=True))
        n = columns(school_class, subject, category)
        col = next((i for i in range(1, n + 1) if i not in taken), None)
        if col is None:
            col = add_column(school_class, subject, category)
    return GradeEntry.objects.create(student=student, school_class=school_class, subject=subject, category=category,
                                     col=col, score=score, max_score=max_score, title=title, teacher=teacher,
                                     batch=batch, quiz=quiz, date=date or timezone.localdate())


def s20(g):
    if g is None or g.score is None or not g.max_score:
        return None
    return float(g.score) / float(g.max_score) * 20


def avg(vals):
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def student_card(student, school_class=None):
    """{category: [{subject, cells: [entry|None], items: [entries], avg}]} in the fixed category order, plus the
    aggregated table (subject × category averages) — what the student, the parents, teachers and managers see."""
    c = school_class or student.school_class
    entries = list(GradeEntry.objects.filter(student=student).select_related("quiz").order_by("date", "id"))
    if c is not None:
        entries = [e for e in entries if e.school_class_id in (c.pk, None)]
    subjects = class_subjects(c) if c is not None else []
    for e in entries:
        if e.subject not in subjects:
            subjects.append(e.subject)
    cats = []
    for code in CAT_CODES:
        rows = []
        for sub in subjects:
            es = [e for e in entries if e.category == code and e.subject == sub]
            if code == "classwork":
                cells = es
            else:
                n = columns(c, sub, code) if c is not None else max([e.col or 0 for e in es] + [0])
                by = {e.col: e for e in es}
                cells = [by.get(i) for i in range(1, n + 1)]
            rows.append({"subject": sub, "cells": cells, "items": es, "avg": avg(s20(e) for e in es),
                         "desc": next((e.descriptive for e in reversed(es) if e.descriptive), "")})
        cats.append({"code": code, "title": CAT_TITLES[code], "rows": rows,
                     "has": any(r["items"] for r in rows), "avg": avg(r["avg"] for r in rows)})
    summary = [{"subject": sub, "per": [next(r["avg"] for r in k["rows"] if r["subject"] == sub) for k in cats],
                "desc": next((r["desc"] for k in cats for r in k["rows"] if r["subject"] == sub and r["desc"]), "")}
               for sub in subjects]
    for r in summary:
        r["avg"] = avg(r["per"])
    return {"cats": cats, "summary": summary, "avg": avg(r["avg"] for r in summary),
            "heads": [k["title"] for k in cats]}
