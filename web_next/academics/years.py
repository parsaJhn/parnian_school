"""Academic years («سال تحصیلی»).

  current_code()       the current year (AcademicYear.is_current), e.g. "1405-1406"
  view_code()          the year the user is LOOKING at (header switcher, kept in the session); past years are
                       read-only — YearMiddleware refuses changes while a past year is shown
  class_students(c)    the students of a class: the live list for a current class, the end-of-year list
                       (ClassEnrollment) for a class of a past year
  preview / rollover   «بستن سال و شروع سال جدید» (general manager / founder):
                         · every school class of the year is archived (kept with its grades, attendance, timetable)
                           and an empty copy is made for the new year (same branch / grade / name, the same teachers
                           if wanted) → the new weekly timetable starts empty
                         · every student of a school grade moves up one grade, without a class (placed later with
                           «کلاس‌بندی گروهی»); the last grade offered by the school → «فارغ‌التحصیل»
                         · the class of the year is remembered for every student (ClassEnrollment) → the report cards,
                           attendance and «پرونده‌ی جامع» of past years stay complete
                         · finance: balances are cumulative, so unpaid debts simply stay on the student's account
                         · the language institute (term based, sort order ≥ 100) is not touched
"""
import threading

from django.db import transaction
from django.utils import timezone

_local = threading.local()
SESSION_KEY = "view_year"
SCHOOL_MAX_SORT = 100          # grades with sort_order >= 100 are the language institute (terms, not years)


def current_code():
    from .models import ACADEMIC_YEAR, AcademicYear
    cached = getattr(_local, "current", None)
    if cached:
        return cached
    code = AcademicYear.objects.filter(is_current=True).values_list("code", flat=True).first() or ACADEMIC_YEAR
    return code


def all_codes():
    from .models import AcademicYear
    codes = list(AcademicYear.objects.values_list("code", flat=True))
    cur = current_code()
    if cur not in codes:
        codes.append(cur)
    return sorted(codes, reverse=True)


def view_code():
    return getattr(_local, "view", None) or current_code()


def viewing_past():
    v = getattr(_local, "view", None)
    return bool(v) and v != current_code()


def set_request(request):
    _local.current = None
    _local.current = current_code()
    v = request.session.get(SESSION_KEY) if hasattr(request, "session") else None
    _local.view = v if v and v != _local.current and v in all_codes() else None


def clear():
    _local.current = None
    _local.view = None


def next_code(code):
    try:
        a, b = [int(x) for x in code.split("-")]
        return f"{a + 1}-{b + 1}"
    except (ValueError, AttributeError):
        return ""


def class_students(c):
    from .models import Student
    if c.is_active or c.academic_year == current_code():
        return c.students.filter(status="active")
    return Student.objects.filter(enrollments__school_class=c).distinct()


# ============================================================================ rollover
def _school_grades():
    from .models import Grade
    return list(Grade.objects.filter(sort_order__lt=SCHOOL_MAX_SORT).select_related("level").order_by("sort_order"))


def promotion_map(code):
    """{grade_id: next Grade | None (= graduate)}: the next grade by order, if the school offers it this year"""
    from .models import SchoolClass
    grades = _school_grades()
    offered = set(SchoolClass.objects.filter(academic_year=code, grade__sort_order__lt=SCHOOL_MAX_SORT)
                  .values_list("grade_id", flat=True))
    out = {}
    for i, g in enumerate(grades):
        nxt = grades[i + 1] if i + 1 < len(grades) else None
        out[g.pk] = nxt if nxt and nxt.pk in offered else None
    return out


def _year_classes(code):
    from .models import SchoolClass
    return SchoolClass.objects.filter(academic_year=code, is_active=True, grade__sort_order__lt=SCHOOL_MAX_SORT
                                      ).select_related("grade", "branch")


def preview(code=None):
    from finance.models import student_balance
    from .models import Student, TimetableSlot
    code = code or current_code()
    pm = promotion_map(code)
    classes = list(_year_classes(code))
    studs = list(Student.objects.filter(status="active", grade__sort_order__lt=SCHOOL_MAX_SORT).select_related("grade"))
    rows = {}
    for s in studs:
        nxt = pm.get(s.grade_id)
        key = (s.grade.sort_order, s.grade_id)
        r = rows.setdefault(key, {"grade": s.grade, "next": nxt, "n": 0})
        r["n"] += 1
    debtors, debt = 0, 0
    for s in studs:
        b = student_balance(s)["balance"]
        if b > 0:
            debtors += 1
            debt += b
    return {"code": code, "new_code": next_code(code), "classes": classes, "n_classes": len(classes),
            "grades": [rows[k] for k in sorted(rows)], "n_students": len(studs),
            "n_graduate": sum(r["n"] for r in rows.values() if r["next"] is None),
            "n_slots": TimetableSlot.objects.filter(school_class__in=classes).count(),
            "debtors": debtors, "debt": debt}


@transaction.atomic
def rollover(user, new_code, copy_teachers=True):
    from .models import (AcademicYear, ClassEnrollment, SchoolClass, Student, StudentHistory, TeachingAssignment)
    old_code = current_code()
    if not new_code or new_code == old_code or AcademicYear.objects.filter(code=new_code).exists():
        raise ValueError("سال جدید معتبر نیست یا قبلاً ساخته شده است.")
    pm = promotion_map(old_code)
    classes = list(_year_classes(old_code))
    # 1) remember every student's class of the year
    for s in Student.objects.filter(status="active", school_class__in=classes).select_related("school_class__grade",
                                                                                              "school_class__homeroom_teacher"):
        c = s.school_class
        ClassEnrollment.objects.create(student=s, school_class=c, class_title=f"{c.grade} {c.name}"[:80],
                                       teacher_name=str(c.homeroom_teacher or "")[:80], term=old_code,
                                       status="پایان سال تحصیلی")
    # 2) empty copies of the classes for the new year (+ teachers), old ones archived
    for c in classes:
        n, _ = SchoolClass.objects.get_or_create(
            branch=c.branch, grade=c.grade, name=c.name, academic_year=new_code,
            defaults={"homeroom_teacher": c.homeroom_teacher if copy_teachers else None, "capacity": c.capacity,
                      "room": c.room, "is_active": True})
        if copy_teachers:
            for ta in TeachingAssignment.objects.filter(school_class=c):
                TeachingAssignment.objects.get_or_create(teacher=ta.teacher, school_class=n, subject=ta.subject,
                                                         defaults={"course": ta.course})
    SchoolClass.objects.filter(pk__in=[c.pk for c in classes]).update(is_active=False)
    # 3) promote
    promoted = graduated = 0
    for s in Student.objects.filter(status="active", grade__sort_order__lt=SCHOOL_MAX_SORT).select_related("grade"):
        nxt = pm.get(s.grade_id)
        old = f"{s.grade}"
        if nxt is None:
            s.status, s.school_class = "graduated", None
            s.save(update_fields=["status", "school_class"])
            StudentHistory.objects.create(student=s, changed_by=user,
                                          change=f"پایان سال {old_code}: فارغ‌التحصیل از {old}")
            graduated += 1
        else:
            s.grade, s.school_class = nxt, None
            s.save(update_fields=["grade", "school_class"])
            StudentHistory.objects.create(student=s, changed_by=user,
                                          change=f"پایان سال {old_code}: ارتقا از {old} به {nxt} (کلاس در انتظار)")
            promoted += 1
    # 4) years
    now = timezone.now()
    AcademicYear.objects.filter(code=old_code).update(is_current=False, closed_at=now, closed_by=user)
    if not AcademicYear.objects.filter(code=old_code).exists():
        AcademicYear.objects.create(code=old_code, is_current=False, closed_at=now, closed_by=user)
    AcademicYear.objects.filter(is_current=True).update(is_current=False)
    AcademicYear.objects.create(code=new_code, is_current=True, starts_on=timezone.localdate())
    clear()
    return {"classes": len(classes), "promoted": promoted, "graduated": graduated, "old": old_code, "new": new_code}
