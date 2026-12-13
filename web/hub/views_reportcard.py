"""«نمره‌ها و کارنامه‌ها» — one professional, permanent matrix for teachers, managers, students and parents.

  home       a teacher: one tile per class · managers: the classes of their branches, grouped by branch
  class      category tabs (تکالیف کلاسی · کارنامه‌ی مستمر · نیم‌سال اول · نیم‌سال دوم), subject tabs (a دبیر sees only
             their subjects; an elementary teacher all of them) and the editable grid; «همه‌ی درس‌ها» = the whole
             class × every subject at a glance (the elementary matrix)
  student    the student's report card in the same category order + the aggregated table; printable
"""
import datetime as dt

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode

from academics import gradebook as GB
from academics.models import LOCKED_CATEGORIES, GradeEntry, SchoolClass, Student
from academics.views import my_classes_qs
from core.jalali import fa, parse_jalali
from core.permissions import has
from core.tiles import mark_seen, notify
from core.views_auth import audit

from .mosaic import look, tile


def _staff_ok(user):
    return user.is_superuser or has(user, "grades.manage")


@login_required
def home(request):
    if not _staff_ok(request.user):
        raise PermissionDenied
    mark_seen(request.user, "grades")
    classes = list(my_classes_qs(request.user).filter(is_active=True).select_related("branch", "grade")
                   .annotate(n=Count("students", filter=Q(students__status="active")))
                   .order_by("branch_id", "grade__sort_order", "name"))
    groups = {}
    for c in classes:
        _, col = look(f"{c.grade} {c.name}")
        groups.setdefault(c.branch, []).append(
            tile(reverse("hub:report_class", args=[c.pk]), f"{c.grade.name} · {c.name}", "🏅", col,
                 c.branch.name if len(classes) > 1 else "", f"{fa(c.n)} دانش‌آموز"))
    if len(classes) == 1:
        return redirect("hub:report_class", pk=classes[0].pk)
    return render(request, "hub/rc_home.html", {"groups": list(groups.items()), "many": len(groups) > 1,
                                                "bar_title": "نمره‌ها و کارنامه‌ها"})


def _grid_rows(c, students, subject, category):
    n = GB.columns(c, subject, category)
    es = GradeEntry.objects.filter(school_class=c, subject=subject, category=category).order_by("date", "id")
    by_s = {}
    for e in es:
        by_s.setdefault(e.student_id, []).append(e)
    rows = []
    for s in students:
        mine = by_s.get(s.pk, [])
        if category == "classwork":
            cells = mine
        else:
            col = {e.col: e for e in mine}
            cells = [col.get(i) for i in range(1, n + 1)]
        rows.append({"s": s, "cells": cells, "avg": GB.avg(GB.s20(e) for e in mine)})
    return rows, n


@login_required
def class_view(request, pk):
    if not _staff_ok(request.user):
        raise PermissionDenied
    c = get_object_or_404(my_classes_qs(request.user).select_related("grade__level", "branch"), pk=pk)
    subjects = GB.subjects_for(request.user, c)
    cat = request.GET.get("cat") if request.GET.get("cat") in GB.CAT_CODES else "classwork"
    view_all = request.GET.get("subject") == "*" or (not subjects)
    subject = request.GET.get("subject") if request.GET.get("subject") in subjects else (subjects[0] if subjects else "")
    from academics.years import class_students
    students = list(class_students(c).order_by("last_name", "first_name"))
    boss = GB.is_boss(request.user)
    here = reverse("hub:report_class", args=[c.pk])

    col = int(request.GET.get("col") or request.POST.get("col") or 0) if str(
        request.GET.get("col") or request.POST.get("col") or "").isdigit() else 0
    if request.method == "POST" and view_all and subjects:
        return _save_matrix(request, c, students, subjects, cat, max(col, 1), here)
    if request.method == "POST" and subject and not view_all:
        if request.POST.get("add_col"):
            n = GB.add_column(c, subject, cat)
            audit(request, "grade_column_added", f"{c} · {subject} · {GB.CAT_TITLES[cat]} → {n}")
            messages.success(request, f"ستون {fa(n)} برای همه‌ی دانش‌آموزان اضافه شد.")
            return redirect(here + "?" + urlencode({"cat": cat, "subject": subject}))
        return _save_grid(request, c, students, subject, cat, here)

    ctx = {"c": c, "subjects": subjects, "subject": subject, "cat": cat, "view_all": view_all,
           "cats": [(k, GB.CAT_TITLES[k]) for k in GB.CAT_CODES], "boss": boss, "locked": cat in LOCKED_CATEGORIES,
           "descriptive": GB.DESCRIPTIVE if GB.elementary(c) else [], "elementary": GB.elementary(c), "today": timezone.localdate(),
           "bar_title": f"کارنامه · {c.grade.name} {c.name}", "back_url": reverse("hub:gradebook")}
    if view_all:                              # the whole class × every subject (the elementary matrix)
        es = GradeEntry.objects.filter(school_class=c, category=cat, subject__in=subjects).order_by("date", "id")
        cell = {}
        for e in es:
            cell.setdefault((e.student_id, e.subject), []).append(e)
        ncol = max([GB.columns(c, sub, cat) for sub in subjects] + [1]) if cat != "classwork" else 0
        if cat != "classwork" and not col:
            # the first cell number that still has an empty place in some subject
            filled = {(e.student_id, e.subject, e.col) for e in es if e.col}
            col = next((i for i in range(1, ncol + 1) if any((s.pk, sub, i) not in filled
                                                              for s in students for sub in subjects)), ncol)
        col = min(max(col, 1), ncol + 1) if cat != "classwork" else 0
        matrix = []
        for s in students:
            row = []
            for i, sub in enumerate(subjects):
                items = cell.get((s.pk, sub), [])
                cur = next((e for e in items if e.col == col), None) if col else None
                locked = bool(cat in LOCKED_CATEGORIES and cur is not None and not boss and
                              (cur.score is not None or cur.descriptive))
                row.append({"items": items, "i": i, "cur": cur, "locked": locked, "avg": GB.avg(GB.s20(e) for e in items),
                            "desc": next((e.descriptive for e in reversed(items) if e.descriptive), "")})
            matrix.append({"s": s, "row": row, "avg": GB.avg(x["avg"] for x in row)})
        ctx.update(col=col, col_choices=range(1, ncol + 2) if ncol else [], ncol=ncol)
        ctx.update(matrix=matrix, col_avg=[GB.avg(m["row"][i]["avg"] for m in matrix) for i in range(len(subjects))])
    elif subject:
        rows, n = _grid_rows(c, students, subject, cat)
        if cat != "classwork":
            for r in rows:
                r["cells"] = [{"e": x, "locked": bool(cat in LOCKED_CATEGORIES and x is not None and not boss and
                                                      (x.score is not None or x.descriptive))} for x in r["cells"]]
        ctx.update(rows=rows, ncols=range(1, n + 1), n=n)
    return render(request, "hub/rc_class.html", ctx)


def _apply(request, c, s, subject, cat, tag, raw, existing, by_col, boss, day, title):
    """one typed value → (changed, error). tag: a column number, «e<id>» (a classwork grade) or «new»"""
    try:
        score, desc = GB.parse(raw)
    except ValueError:
        return False, (f"«{raw}» برای {s.full_name} نمره‌ی درستی نیست (۰ تا ۲۰ یا نمره‌ی توصیفی)." if GB.elementary(c)
                       else f"«{raw}» برای {s.full_name} نمره‌ی درستی نیست (عددی از ۰ تا ۲۰).")
    if desc and not GB.elementary(c):            # middle / high school: numbers only
        return False, f"«{raw}» برای {s.full_name}: در متوسطه فقط نمره‌ی عددی (۰ تا ۲۰) ثبت می‌شود."
    if cat == "classwork":
        e = existing.get(int(tag[1:])) if tag.startswith("e") and tag[1:].isdigit() else None
        if e and e.student_id != s.pk:
            return False, ""
        col = None
    else:
        if not tag.isdigit():
            return False, ""
        col = int(tag)
        e = by_col.get((s.pk, col))
    had = e is not None and (e.score is not None or e.descriptive)
    if e is not None and e.score == score and e.descriptive == desc:
        return False, ""
    if cat in LOCKED_CATEGORIES and had and not boss:
        return False, f"نمره‌ی ثبت‌شده‌ی نیم‌سال {s.full_name} را فقط مدیر می‌تواند تغییر دهد."
    if e is not None and e.quiz_id and score is None and not desc:
        return False, ""                       # a quiz grade is removed from the quiz page, not here
    if score is None and not desc:
        if e is not None:
            e.delete()
            return True, ""
        return False, ""
    if e is not None:
        e.score, e.descriptive, e.teacher = score, desc, request.user
        e.save(update_fields=["score", "descriptive", "teacher"])
    else:
        GradeEntry.objects.create(student=s, school_class=c, subject=subject, category=cat, col=col,
                                  score=score, descriptive=desc, max_score=20,
                                  title=title or GB.CAT_TITLES[cat], teacher=request.user, date=day)
    return True, ""


def _finish(request, c, cat, subjects, graded, changed, errors):
    if graded:
        label = subjects[0] if len(subjects) == 1 else "چند درس"
        for s in graded:
            if s.user_id:
                notify(s.user, "grades", f"نمره‌ی {label} ({GB.CAT_TITLES[cat]})", "", reverse("hub:my_report"))
        from .scope import parents_of_students
        notify(list(parents_of_students([s.pk for s in graded])), "grades", f"نمره‌ی {label}: {GB.CAT_TITLES[cat]}",
               "", reverse("hub:parent_report"))
        audit(request, "grades_saved", f"{c} · {'، '.join(subjects)[:120]} · {GB.CAT_TITLES[cat]} · {changed}")
    for e in errors[:6]:
        messages.error(request, e)
    if changed:
        messages.success(request, f"{fa(changed)} نمره ذخیره شد.")
    elif not errors:
        messages.info(request, "تغییری نبود.")


def _save_grid(request, c, students, subject, cat, here):
    """every input is named v-<student>-<col|entry id|new>; empty = delete; half-year cells with a saved value are
    changed only by a manager (checked here as well, not only in the page)."""
    boss = GB.is_boss(request.user)
    errors, changed, graded = [], 0, set()
    day = parse_jalali(request.POST.get("date", "")) or timezone.localdate()
    title = (request.POST.get("title") or "").strip()[:100]
    existing = {e.pk: e for e in GradeEntry.objects.filter(school_class=c, subject=subject, category=cat)}
    by_col = {(e.student_id, e.col): e for e in existing.values() if e.col}
    with transaction.atomic():
        for s in students:
            for k in [k for k in request.POST if k.startswith(f"v-{s.pk}-")]:
                ok, err = _apply(request, c, s, subject, cat, k.split("-", 2)[2], request.POST.get(k, ""),
                                 existing, by_col, boss, day, title)
                if err:
                    errors.append(err)
                if ok:
                    changed += 1
                    graded.add(s)
    _finish(request, c, cat, [subject], graded, changed, errors)
    return redirect(here + "?" + urlencode({"cat": cat, "subject": subject}))


def _save_matrix(request, c, students, subjects, cat, col, here):
    """«همه‌ی درس‌ها»: inputs m-<subject index>-<student> → that subject's cell number `col` (a new grade for
    classwork)"""
    boss = GB.is_boss(request.user)
    errors, changed, graded, touched = [], 0, set(), set()
    day = parse_jalali(request.POST.get("date", "")) or timezone.localdate()
    with transaction.atomic():
        for i, subject in enumerate(subjects):
            keys = [k for k in request.POST if k.startswith(f"m-{i}-")]
            if not keys:
                continue
            existing = {e.pk: e for e in GradeEntry.objects.filter(school_class=c, subject=subject, category=cat)}
            by_col = {(e.student_id, e.col): e for e in existing.values() if e.col}
            for s in students:
                k = f"m-{i}-{s.pk}"
                if k not in request.POST:
                    continue
                raw = request.POST.get(k, "")
                if cat == "classwork" and not raw.strip():
                    continue
                ok, err = _apply(request, c, s, subject, cat, "new" if cat == "classwork" else str(col), raw,
                                 existing, by_col, boss, day, "")
                if err:
                    errors.append(err)
                if ok:
                    changed += 1
                    graded.add(s)
                    touched.add(subject)
            if cat != "classwork" and col > GB.columns(c, subject, cat):
                from academics.models import GradeColumns
                GradeColumns.objects.update_or_create(school_class=c, subject=subject, category=cat,
                                                      defaults={"count": col})
    _finish(request, c, cat, sorted(touched) or subjects[:1], graded, changed, errors)
    return redirect(here + "?" + urlencode({"cat": cat, "subject": "*", "col": col}))


def _card_ctx(student, school_class=None):
    card = GB.student_card(student, school_class)
    c = school_class or student.school_class
    teacher = c.homeroom_teacher.full_name if c and c.homeroom_teacher_id else ""
    if c and not teacher:
        from academics.models import TeachingAssignment
        t = TeachingAssignment.objects.filter(school_class=c).select_related("teacher").first()
        teacher = t.teacher.full_name if t else ""
    return {"s": student, "card": card, "c": c, "teacher": teacher, "today": timezone.localdate(),
            "middle": bool(c and not GB.elementary(c)), "year": c.academic_year if c else ""}


def _student_page(request, student, back_url, title=None, **extra):
    ctx = _card_ctx(student)
    tab = request.GET.get("t") if request.GET.get("t") in GB.CAT_CODES + ["all"] else "classwork"
    ctx.update(tab=tab, bar_title=title or student.full_name, back_url=back_url,
               tabs=[(k, GB.CAT_TITLES[k]) for k in GB.CAT_CODES] + [("all", "کارنامه‌ی جامع")], **extra)
    if request.GET.get("print"):
        ctx["kind"] = dict(ctx["tabs"]).get(tab, "کارنامه")
        return render(request, "hub/rc_print.html", ctx)
    return render(request, "hub/rc_student.html", ctx)


@login_required
def student_view(request, pk):
    if not _staff_ok(request.user):
        raise PermissionDenied
    s = get_object_or_404(Student.objects.filter(school_class__in=my_classes_qs(request.user)), pk=pk)
    return _student_page(request, s, reverse("hub:report_class", args=[s.school_class_id]),
                         can_staff=True)


@login_required
def my_report(request):
    s = getattr(request.user, "student", None)
    if not s:
        raise PermissionDenied
    mark_seen(request.user, "grades")
    return _student_page(request, s, reverse("core:home"), "کارنامه‌ی من")
