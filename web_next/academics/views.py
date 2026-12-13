"""Students, classes, timetable, homework, grades, attendance, online classes, notes, counselling + student tiles."""
import csv
import datetime as dt
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core.models import Branch, Grade, User
from core.permissions import has, require, staff_of, user_branch_ids, visible_students
from core.tiles import mark_seen, notify
from core.views_auth import audit

from .forms import (CounselingCaseForm, CounselingSessionForm, HomeworkForm, OnlineClassForm, SchoolClassForm,
                    StudentForm, StudentNoteForm, TimetableSlotForm)
from .models import (ATTACH_KINDS, WEEKDAYS, AttendanceRecord, HomeworkAttachment, AttendanceSession, CounselingCase, GradeEntry, Homework,
                     HomeworkSubmission, OnlineClass, SchoolClass, Student, StudentHistory, StudentNote, TeachingAssignment,
                     TimetableSlot)


MAX_ATTACH = 20 * 1024 * 1024

from .years import class_students  # noqa: E402


# ----------------------------------------------------------------------------- helpers
def my_classes_qs(user, archived=False):
    """Classes the user may manage: all (classes.manage + view_all), branch, or own teaching classes.
    Only active classes unless archived=True (old LIMS terms)."""
    from .years import view_code, viewing_past
    qs = SchoolClass.objects.select_related("branch", "grade")
    if viewing_past():                     # header switched to a past year: that year's classes (read-only)
        qs = qs.filter(academic_year=view_code())
    else:
        qs = qs.filter(is_active=not archived)
    if user.is_superuser or has(user, "students.view_all"):
        return qs
    if has(user, "classes.manage") or has(user, "students.view_branch"):
        return qs.filter(branch_id__in=user_branch_ids(user))
    st = staff_of(user)
    if not st:
        return qs.none()
    return qs.filter(Q(teachers__teacher=st) | Q(homeroom_teacher=st)).distinct()


def _picker_ctx(classes):
    return {"pick_branches": Branch.objects.filter(pk__in=classes.values("branch_id")),
            "pick_grades": Grade.objects.filter(pk__in=classes.values("grade_id"))}


def _grouped(classes):
    """[(branch, [(grade, [classes])])] for drill-down pages."""
    out = {}
    for c in classes.select_related("branch", "grade").order_by("branch_id", "grade__sort_order", "name"):
        out.setdefault(c.branch, {}).setdefault(c.grade, []).append(c)
    return [(b, list(g.items())) for b, g in out.items()]


@login_required
def api_structure(request):
    """Data for chained dropdowns (branch → grade → class)."""
    return JsonResponse({
        "branches": {b.pk: list(b.levels.values_list("pk", flat=True)) for b in Branch.objects.prefetch_related("levels")},
        "grades": dict(Grade.objects.values_list("pk", "level_id")),
        "classes": {c.pk: [c.branch_id, c.grade_id] for c in SchoolClass.objects.filter(is_active=True)},
    })


# ----------------------------------------------------------------------------- students
@login_required
@require("students.view_all", "students.view_branch", "students.view_own")
def students(request):
    qs = visible_students(request.user).select_related("user")
    f = {k: request.GET.get(k, "") for k in ("branch", "grade", "class", "status", "q")}
    if f["branch"]:
        qs = qs.filter(branch_id=f["branch"])
    if f["grade"]:
        qs = qs.filter(grade_id=f["grade"])
    if f["class"]:
        qs = qs.filter(school_class_id=f["class"])
    qs = qs.filter(status=f["status"] or "active")
    if f["q"]:
        q = f["q"].strip()
        from core.search import smart_search
        qs, fuzzy = smart_search(qs, q, ["first_name", "last_name", "person_no", "national_code", "father_name", "father_mobile",
                                         "mother_mobile"])
        if fuzzy:
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    if request.GET.get("export") in ("xlsx", "csv"):
        from core.export import xlsx_response
        return xlsx_response("students", [("دانش‌آموزان", [
            "کد ملی", "نام", "نام خانوادگی", "نام پدر", "جنسیت", "تاریخ تولد", "شعبه", "پایه", "کلاس", "وضعیت",
            "موبایل پدر", "موبایل مادر", "تلفن منزل", "آدرس"],
            [[s.national_code, s.first_name, s.last_name, s.father_name, s.get_gender_display(), s.birth_date, s.branch,
              s.grade, s.school_class.name if s.school_class else "", s.get_status_display(), s.father_mobile,
              s.mother_mobile, s.home_phone, s.address] for s in qs], None)])
    by_grade = qs.values("grade__name").annotate(n=Count("id")).order_by("grade__sort_order")
    return render(request, "academics/students.html", {
        "items": qs[:500], "total": qs.count(), "f": f, "by_grade": by_grade,
        "branches": Branch.objects.all(), "grades": Grade.objects.filter(students__isnull=False).distinct(),
        "classes": SchoolClass.objects.filter(is_active=True).select_related("grade", "branch"),
        "statuses": Student.STATUSES})


@login_required
@require("students.view_all", "students.view_branch", "students.view_own")
def student_detail(request, pk):
    s = get_object_or_404(visible_students(request.user), pk=pk)
    from .forms import StudentEventForm
    is_event = request.method == "POST" and request.POST.get("form") == "event"
    ev_form = StudentEventForm(request.POST if is_event else None)
    if is_event:
        if ev_form.is_valid():
            e = ev_form.save(commit=False)
            e.student, e.author = s, request.user
            e.academic_year = s.school_class.academic_year if s.school_class_id else e.academic_year
            e.save()
            messages.success(request, "رویداد در پرونده‌ی دانش‌آموز ثبت شد.")
            return redirect("academics:student_detail", pk=pk)
    note_form = StudentNoteForm(request.POST if request.method == "POST" and not is_event else None) \
        if has(request.user, "notes.write") else None
    if note_form and request.method == "POST" and not is_event and note_form.is_valid():
        n = note_form.save(commit=False)
        n.student, n.author = s, request.user
        n.save()
        if n.kind == "report":
            managers = User.objects.filter(Q(is_superuser=True) | Q(staff__roles__role__code__in=["founder", "general_manager"]) |
                                           Q(staff__roles__role__code="branch_manager", staff__roles__branch=s.branch)).distinct()
            notify(list(managers), "reports", f"گزارش درباره‌ی {s.full_name}", n.body[:120], f"/students/{s.pk}/")
        messages.success(request, "ثبت شد.")
        return redirect("academics:student_detail", pk=pk)
    notes = s.teacher_notes.select_related("author")
    if not has(request.user, "notes.view_reports"):
        notes = notes.filter(author=request.user)
    else:
        notes = notes.filter(Q(kind="report") | Q(author=request.user))
    from finance.models import student_balance
    from .views_file import can_edit_file, can_see_medical
    return render(request, "academics/student_detail.html", {
        "s": s, "notes": notes, "note_form": note_form, "ev_form": ev_form,
        "events": s.events.select_related("author")[:5], "n_events": s.events.count(),
        "can_file": can_edit_file(request.user), "medical": can_see_medical(request.user, s),
        "pickups": s.pickups.all(), "documents": s.documents.all() if can_edit_file(request.user) else [],
        "statuses": Student.STATUSES,
        "grades": s.grades.all()[:30], "attendance": s.attendance.select_related("session")[:30],
        "absences": s.attendance.filter(status="absent").count(),
        "balance": student_balance(s) if has(request.user, "finance.view_all") or has(request.user, "finance.view_branch") else None,
        "siblings": Student.objects.filter(family_key=s.family_key).exclude(pk=s.pk) if s.family_key else [],
        "history": s.history.all()[:10],
        "enrollments": s.enrollments.select_related("school_class")[:50]})


@login_required
@require("students.edit")
def student_edit(request, pk=None):
    s = get_object_or_404(visible_students(request.user), pk=pk) if pk else None
    old = (s.branch_id, s.grade_id, s.school_class_id) if s else None
    branches = Branch.objects.all() if has(request.user, "students.view_all") else Branch.objects.filter(
        pk__in=user_branch_ids(request.user))
    form = StudentForm(request.POST or None, instance=s, branches=branches)
    if request.method == "POST":
        if request.POST.get("delete") and s:
            s.status = "inactive"           # never hard-delete: keeps finance and academic history
            s.save(update_fields=["status"])
            StudentHistory.objects.create(student=s, changed_by=request.user, change="غیرفعال شد")
            audit(request, "student_deactivated", s.full_name)
            messages.success(request, f"{s.full_name} غیرفعال شد (سوابق حفظ می‌شود).")
            return redirect("academics:students")
        if form.is_valid():
            with transaction.atomic():
                s = form.save()
                if old and old != (s.branch_id, s.grade_id, s.school_class_id):
                    StudentHistory.objects.create(student=s, changed_by=request.user,
                                                  change=f"انتقال به {s.branch} / {s.grade} / {s.school_class or '—'}")
                ensure_student_user(s)
            audit(request, "student_saved", s.full_name)
            messages.success(request, "اطلاعات دانش‌آموز ذخیره شد.")
            return redirect("academics:student_detail", pk=s.pk)
    return render(request, "academics/student_form.html", {"form": form, "s": s})


def ensure_student_user(s):
    if not s.national_code:
        return None
    u = s.user or User.objects.filter(username=s.national_code).first() or User(username=s.national_code)
    u.username, u.first_name, u.last_name, u.kind, u.birth_date = (s.national_code, s.first_name, s.last_name,
                                                                   "student", s.birth_date)
    if not u.pk:
        u.set_unusable_password()
    u.is_active = s.status == "active"
    u.save()
    if s.user_id != u.pk:
        s.user = u
        s.save(update_fields=["user"])
    return u


# ----------------------------------------------------------------------------- classes
@login_required
@require("classes.manage")
def classes(request):
    archived = request.GET.get("archived") == "1"
    qs = my_classes_qs(request.user, archived=archived).annotate(
        n=Count("students", filter=Q(students__status="active")) if not archived else Count("enrollments"))
    if request.GET.get("branch"):
        qs = qs.filter(branch_id=request.GET["branch"])
    return render(request, "academics/classes.html", {"groups": _grouped(qs), "counts": {c.pk: c.n for c in qs},
                                                      "branches": Branch.objects.filter(
                                                          pk__in=my_classes_qs(request.user).values("branch_id")),
                                                      "sel": request.GET.get("branch", ""), "archived": archived,
                                                      "n_archived": SchoolClass.objects.filter(is_active=False).count()})


@login_required
@require("classes.manage")
def class_edit(request, pk=None):
    c = get_object_or_404(my_classes_qs(request.user), pk=pk) if pk else None      # only classes of my branches
    form = SchoolClassForm(request.POST or None, instance=c)
    if not (request.user.is_superuser or has(request.user, "students.view_all")):
        form.fields["branch"].queryset = Branch.objects.filter(pk__in=user_branch_ids(request.user))
    if request.method == "POST" and form.is_valid():
        c = form.save()
        messages.success(request, "کلاس ذخیره شد.")
        return redirect("academics:class_detail", pk=c.pk)
    return render(request, "core/form_page.html", {"form": form, "title": "ویرایش کلاس" if c else "کلاس جدید",
                                                   "submit": "ذخیره", "back": "academics:classes"})


@login_required
def class_detail(request, pk):
    c = get_object_or_404(my_classes_qs(request.user), pk=pk)
    can_manage = has(request.user, "classes.manage")
    slot_form = TimetableSlotForm(request.POST or None, prefix="slot", school_class=c) if can_manage else None
    if can_manage and request.method == "POST":
        if "slot-weekday" in request.POST and slot_form.is_valid():
            sl = slot_form.save(commit=False)
            sl.school_class = c
            sl.save()
            notify([s.user for s in c.students.filter(user__isnull=False)], "schedule", "برنامه‌ی کلاسی به‌روز شد")
            return redirect("academics:class_detail", pk=pk)
        if request.POST.get("del_slot"):
            TimetableSlot.objects.filter(pk=request.POST["del_slot"], school_class=c).delete()
            return redirect("academics:class_detail", pk=pk)
        if request.POST.get("teacher"):
            from core.models import Staff
            t = Staff.objects.filter(pk=request.POST["teacher"]).first()
            if t:
                from .courses import canonical, courses_for_class
                subj = canonical(request.POST.get("subject", "").strip())
                ta, _ = TeachingAssignment.objects.get_or_create(teacher=t, school_class=c, subject=subj)
                course = courses_for_class(c).filter(name=subj).first() if subj else None
                if course:
                    course.teachers.add(t)
                    if ta.course_id != course.pk:
                        ta.course = course
                        ta.save(update_fields=["course"])
            return redirect("academics:class_detail", pk=pk)
        if request.POST.get("del_ta"):
            TeachingAssignment.objects.filter(pk=request.POST["del_ta"], school_class=c).delete()
            return redirect("academics:class_detail", pk=pk)
    from core.models import Staff
    return render(request, "academics/class_detail.html", {
        "c": c, "students": Student.objects.filter(Q(school_class=c, status="active") | Q(
            enrollments__school_class=c, status="active") if c.is_active else Q(enrollments__school_class=c)).distinct(),
        "slots": c.slots.select_related("teacher"),
        "teachers": c.teachers.select_related("teacher"), "slot_form": slot_form, "can_manage": can_manage,
        "all_teachers": Staff.objects.filter(roles__role__is_teacher=True, is_active=True).distinct(),
        "weekdays": WEEKDAYS})


@login_required
@require("students.view_own")
def my_classes(request):
    return render(request, "academics/my_classes.html", {"items": my_classes_qs(request.user).annotate(
        n=Count("students", filter=Q(students__status="active")))})


# ----------------------------------------------------------------------------- attendance
@login_required
@require("attendance.manage")
def attendance_pick(request):
    """Today on top as a tile (one per class for managers) → the attendance sheet; below, the archive of earlier days
    as date tiles (last 10 / 50 / 100, or one chosen day)."""
    mark_seen(request.user, "attendance")
    from core.jalali import jdate, to_jalali
    from hub.archive import archive, today_block
    from hub.filters import FilterBar
    from hub.mosaic import fa, tile
    today = timezone.localdate()
    mine = my_classes_qs(request.user)
    fbar = FilterBar(request, grade=True, cls=True, search=False, class_scope=mine.values_list("pk", flat=True))
    classes = list(fbar.apply(mine, branch="branch", grade="grade", scope=False)
                   .select_related("grade", "branch").order_by("branch_id", "grade__sort_order", "name"))
    if fbar.c:
        classes = [c for c in classes if c.pk == fbar.c]
    done = {x.school_class_id: x for x in AttendanceSession.objects.filter(school_class__in=classes, date=today)
            .annotate(n_abs=Count("records", filter=Q(records__status="absent")))}
    many = len(classes) > 1
    today_tiles = []
    for c in classes:
        s = done.get(c.pk)
        today_tiles.append(tile(reverse("academics:attendance_take", args=[c.pk]),
                                f"{c.grade} {c.name}" if many else jdate(today, "long"), "🙋", "teal" if s else "orange",
                                jdate(today, "long") if many else f"{c.grade} {c.name}",
                                (f"ثبت شد · غایب: {fa(s.n_abs)}" if s and s.submitted_at else "هنوز ثبت نشده"),
                                state="good" if s and s.submitted_at else "today", done=bool(s and s.submitted_at)))

    def past_tile(x):
        d = to_jalali(x.date).strftime("%Y/%m/%d")
        return tile(reverse("academics:attendance_take", args=[x.school_class_id]) + f"?d={d}", jdate(x.date, "long"),
                    "📅", "indigo", f"{x.school_class.grade} {x.school_class.name}" if many else "حضور و غیاب",
                    f"غایب: {fa(x.n_abs)} · تأخیر: {fa(x.n_late)}")
    qs = (AttendanceSession.objects.filter(school_class__in=classes, date__lt=today).select_related("school_class__grade")
          .annotate(n_abs=Count("records", filter=Q(records__status="absent")),
                    n_late=Count("records", filter=Q(records__status="late"))).order_by("-date", "school_class__name"))
    arc = archive(request, qs, "date", past_tile, title="حضور و غیاب‌های قبلی", empty="در این بازه حضور و غیابی نیست.")
    today_tiles.sort(key=lambda t: t["done"])                 # not yet taken first
    top = today_block(request, today_tiles, title=f"امروز · {jdate(today, 'long')}",
                      empty="کلاسی برای شما تعریف نشده است.")
    return render(request, "academics/attendance_pick.html", {"top": top, "arc": arc, "fbar": fbar,
                                                              "many": many, "bar_title": "حضور و غیاب"})


def _attendance_editable(user, session, day):
    """(can_save, reason). Teachers: only today; the first «ثبت» any time today; after it they may correct it until
    they check out or the working day ends. Managers may always correct (every correction is logged and reported)."""
    from hub.launcher import is_manager
    from hub.views_punch import today_punches
    from core.models import SiteSettings
    today = timezone.localdate()
    if day > today:
        return False, "روزهای آینده را نمی‌توان ثبت کرد."
    if is_manager(user) or has(user, "classes.manage"):
        return True, ""
    if day != today:
        return False, "فقط حضور و غیاب امروز قابل ثبت است؛ روزهای قبل فقط دیدنی هستند."
    if not (session and session.submitted_at):
        return True, ""                    # the first «ثبت» of today is always possible (even late in the day)
    if timezone.localtime().time() >= SiteSettings.get().workday_end:
        return False, "حضور و غیاب امروز ثبت شده و چون ساعت کاری تمام شده، دیگر قابل تغییر نیست. برای اصلاح به مدیر بگویید."
    if today_punches(user)["out"]:
        return False, "حضور و غیاب امروز ثبت شده و شما «ثبت خروج» زده‌اید؛ برای اصلاح به مدیر بگویید."
    return True, ""


@login_required
@require("attendance.manage")
def attendance_take(request, pk):
    import datetime as _dt
    from academics.holidays import days_off
    from core.jalali import parse_jalali, to_jalali
    from core.permissions import users_with_perm
    c = get_object_or_404(my_classes_qs(request.user), pk=pk)
    today = timezone.localdate()
    day = parse_jalali(request.GET.get("d") or request.POST.get("d") or "") or today
    if day > today:
        day = today
    session = AttendanceSession.objects.filter(school_class=c, date=day).first()
    can_save, why = _attendance_editable(request.user, session, day)
    studs = list(class_students(c).order_by("last_name", "first_name"))
    jd = to_jalali(day).strftime("%Y/%m/%d")
    if request.method == "POST":
        if not can_save:
            messages.error(request, why)
            return redirect(reverse("academics:attendance_take", args=[c.pk]) + f"?d={jd}")
        first_time = session is None or session.submitted_at is None
        if session is None:
            session = AttendanceSession.objects.create(school_class=c, date=day, taken_by=request.user)
        before = {r.student_id: (r.status, r.note) for r in session.records.all()}
        labels = dict(AttendanceRecord.STATUSES)
        absent_users, changed, diffs = [], [], []
        for s in studs:
            status = request.POST.get(f"s{s.pk}", "present")
            if status not in labels:
                status = "present"
            note = request.POST.get(f"n{s.pk}", "").strip()[:200] if status in ("excused", "late", "absent") else ""
            AttendanceRecord.objects.update_or_create(session=session, student=s, defaults={"status": status, "note": note})
            if status == "absent" and s.user_id:
                absent_users.append(s.user)
            old = before.get(s.pk)
            if status in ("absent", "late") and (old or (None,))[0] != status:
                changed.append((s, status))
            if not first_time and old and old != (status, note):
                diffs.append(f"{s.full_name}: {labels[old[0]]} ← {labels[status]}" + (f" ({note})" if note else ""))
        session.taken_by = request.user
        if first_time:
            session.submitted_at = timezone.now()
        session.save()
        from hub.events import attendance_changed
        if day == today:
            attendance_changed(changed, c, day, request.user)
        if diffs:                                         # a correction after the first «ثبت»: logged + reported upwards
            from .models import AttendanceEdit
            from core.tiles import notify
            text = "؛ ".join(diffs)
            AttendanceEdit.objects.create(session=session, user=request.user, changes=text[:4000])
            audit(request, "attendance_edited", f"{c} {jd}: {text}"[:500])
            bosses = [u for u in users_with_perm("staff.view_branch", c.branch_id) if u.pk != request.user.pk]
            notify(bosses, "attendance", f"✏️ ویرایش حضور و غیاب {c.grade} {c.name}",
                   f"{request.user.display_name} · {jd}: {text}"[:200],
                   reverse("academics:attendance_take", args=[c.pk]) + f"?d={jd}")
            messages.success(request, f"حضور و غیاب ویرایش شد ({len(diffs)} تغییر) و به مدیران گزارش شد.")
        else:
            audit(request, "attendance", f"{c} {jd}: {len(absent_users)} غایب")
            messages.success(request, f"حضور و غیاب {c} ثبت شد.")
        return redirect(reverse("academics:attendance_take", args=[c.pk]) + f"?d={jd}")
    current = {r.student_id: r for r in session.records.all()} if session else {}
    rows = [{"s": s, "r": current.get(s.pk)} for s in studs]
    off = days_off(day, day, c.branch_id).get(day)
    return render(request, "academics/attendance_take.html", {
        "c": c, "rows": rows, "statuses": AttendanceRecord.STATUSES, "date": day, "jd": jd, "can_save": can_save,
        "why": why, "session": session, "off": off, "edits": session.edits.select_related("user")[:10] if session else [],
        "prev": to_jalali(day - _dt.timedelta(days=1)).strftime("%Y/%m/%d"),
        "next": to_jalali(day + _dt.timedelta(days=1)).strftime("%Y/%m/%d") if day < today else "",
        "is_today": day == today, "bar_title": f"حضور و غیاب {c.grade} {c.name}"})


# ----------------------------------------------------------------------------- homework
@login_required
@require("homework.manage")
def homework_manage(request):
    classes = my_classes_qs(request.user)
    from hub.picker import class_picker
    open_counts = dict(Homework.objects.filter(school_class__in=classes, due_date__gte=timezone.localdate())
                       .values_list("school_class").annotate(n=Count("id")).values_list("school_class", "n"))
    picker = class_picker(request, classes, open_counts)
    form = HomeworkForm(request.POST or None, classes=classes, user=request.user,
                        initial={"school_class": picker["cls"].pk} if picker.get("cls") else None)
    files = request.FILES.getlist("files") if request.method == "POST" else []
    from hub.files import is_image
    for f in files:                       # .jfif / odd names: a real photo is accepted (checked by content)
        if os.path.splitext(f.name)[1].lower() not in ATTACH_KINDS and is_image(f):
            f.name = os.path.splitext(f.name)[0] + ".jpg"
    bad = [f.name for f in files if os.path.splitext(f.name)[1].lower() not in ATTACH_KINDS or f.size > MAX_ATTACH]
    if bad:
        form.add_error(None, "این فایل‌ها پذیرفته نشد (فقط عکس، PDF یا صدا تا ۲۰ مگابایت): " + "، ".join(bad))
    if request.method == "POST" and form.is_valid() and not bad:
        hw = form.save(commit=False)
        hw.created_by = request.user
        hw.save()
        for f in files[:10]:
            ext = os.path.splitext(f.name)[1].lower()
            HomeworkAttachment.objects.create(homework=hw, file=f, kind=ATTACH_KINDS[ext], original_name=f.name[:200])
        studs = list(hw.school_class.students.filter(status="active"))
        HomeworkSubmission.objects.bulk_create([HomeworkSubmission(homework=hw, student=s) for s in studs])
        notify([s.user for s in studs if s.user_id], "homework", f"تکلیف جدید: {hw.title}", hw.subject,
               f"/me/homework/{hw.pk}/")
        messages.success(request, f"تکلیف برای {len(studs)} دانش‌آموز ثبت شد.")
        return redirect(reverse("academics:homework_manage") + f"?class={hw.school_class_id}")
    if picker["mode"] == "pick":
        return render(request, "academics/homework_manage.html", {"form": form, "picker": picker})
    own = Q() if request.GET.get("class") else Q(created_by=request.user)       # own homework always listed
    items = Homework.objects.filter(Q(school_class_id__in=picker["ids"]) | own).distinct().select_related("school_class__grade", "school_class__branch").prefetch_related("attachments").annotate(
        done=Count("submissions", filter=Q(submissions__status__in=["done", "checked"])), total=Count("submissions")
    ).order_by("-due_date", "-id")[:80]
    from hub.mosaic import due, fa, look, tile
    today = timezone.localdate()
    active, past = [], []
    for h in items:
        emoji, col = look(h.subject)
        text, state = due(h.due_date, today)
        n = len(h.attachments.all())
        t = tile(reverse("academics:homework_detail", args=[h.pk]), h.title, emoji, col,
                 f"{h.subject} · {h.school_class.grade} {h.school_class.name}", h.get_category_display(),
                 foot=text,
                 state=state, extra=f"✓ {fa(h.done)}/{fa(h.total)}" + (f" · 📎 {fa(n)}" if n else ""),
                 progress=round(100 * h.done / h.total) if h.total else 0, done=bool(h.total) and h.done == h.total)
        (active if h.due_date >= today else past).append(t)
    active.reverse()
    return render(request, "academics/homework_manage.html", {"form": form, "tiles": active, "past": past[:40],
                                                              "picker": picker})


@login_required
@require("homework.manage")
def homework_detail(request, pk):
    hw = get_object_or_404(Homework.objects.filter(Q(school_class__in=my_classes_qs(request.user)) | Q(created_by=request.user)).distinct(), pk=pk)
    from hub.scope import parents_of_students
    if request.method == "POST" and request.POST.get("remind"):
        late = [s for s in hw.submissions.select_related("student__user") if not s.answered_at and s.status == "todo"]
        users = [s.student.user for s in late if s.student.user_id]
        url = f"/me/homework/{hw.pk}/"
        notify(users, "homework", f"یادآوری تکلیف: {hw.title}", f"{hw.subject} · مهلت {to_jalali_str(hw.due_date)}", url)
        if request.POST.get("parents"):
            notify(list(parents_of_students([s.student_id for s in late])), "homework",
                   f"یادآوری تکلیف فرزندتان: {hw.title}", f"{hw.subject} · هنوز جوابی فرستاده نشده", "/family/exams/")
        audit(request, "homework_reminder", f"{hw} → {len(users)}")
        messages.success(request, f"یادآوری برای {len(users)} دانش‌آموز فرستاده شد.")
        return redirect("academics:homework_detail", pk=pk)
    if request.method == "POST":
        told = []
        for sub in hw.submissions.select_related("student"):
            v = request.POST.get(f"s{sub.pk}")
            if v in dict(HomeworkSubmission.STATUSES):
                before = (sub.status, sub.teacher_feedback, sub.score)
                sub.status = v
                sub.teacher_feedback = request.POST.get(f"f{sub.pk}", "")[:200]
                raw = (request.POST.get(f"g{sub.pk}") or "").strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٫/", "0123456789.."))
                try:
                    sub.score = float(raw) if raw else None
                except ValueError:
                    sub.score = None
                if sub.score is not None and hw.max_score and not (0 <= sub.score <= float(hw.max_score)):
                    sub.score = None
                sub.save()
                if (sub.status, sub.teacher_feedback, sub.score) != before and sub.status != "todo":
                    told.append(sub)
                if hw.max_score:                                   # homework score → its report card (or none)
                    from .gradebook import place
                    place(sub.student, hw.school_class, hw.subject, hw.category, sub.score, hw.max_score, hw.title,
                          request.user, f"hw-{hw.pk}")
        for sub in told:                                   # the student sees the teacher's check / note / score
            if sub.student.user_id:
                notify(sub.student.user, "homework", f"معلم تکلیف «{hw.title}» را بررسی کرد",
                       sub.teacher_feedback or sub.get_status_display(), f"/me/homework/{hw.pk}/")
        if told and hw.max_score:
            notify(list(parents_of_students([s.student_id for s in told if s.score is not None])), "grades",
                   f"نمره‌ی تکلیف {hw.subject}: {hw.title}", "", "/family/report/")
        messages.success(request, "وضعیت تکالیف ذخیره شد.")
        return redirect("academics:homework_detail", pk=pk)
    subs = list(hw.submissions.select_related("student").prefetch_related("files"))
    return render(request, "academics/homework_detail.html", {
        "hw": hw, "subs": subs, "statuses": HomeworkSubmission.STATUSES,
        "n_answered": sum(1 for s in subs if s.answered_at), "n_waiting": sum(1 for s in subs if not s.answered_at and s.status == "todo"),
        "bar_title": hw.title, "back_url": reverse("academics:homework_manage")})


def to_jalali_str(d):
    from core.jalali import fa, to_jalali
    return fa(to_jalali(d).strftime("%Y/%m/%d")) if d else ""


# ----------------------------------------------------------------------------- grades («مدیریت نمره‌ها»)
DESCRIPTIVE = ["خیلی خوب", "خوب", "قابل قبول", "نیاز به تلاش"]
from .gradebook import elementary as GB_elementary          # descriptive grades only in elementary / kindergarten


def _batch_rows(c):
    """Assessments of a class: one row per batch (subject, title, date, count, average)."""
    from django.db.models import Avg, Max, Min
    return list(GradeEntry.objects.filter(school_class=c).values("batch").annotate(
        subject=Max("subject"), title=Max("title"), date=Max("date"), max_score=Max("max_score"),
        n=Count("id"), avg=Avg("score"), quiz_id=Max("quiz_id"), teacher_id=Min("teacher_id"))
        .order_by("-date", "-batch"))


def _can_edit_batch(user, entries):
    return all(e.teacher_id == user.pk for e in entries) or has(user, "classes.manage") or user.is_superuser


@login_required
@require("grades.manage")
def grades_manage(request):
    """Old «ثبت نمره‌ی کلاسی» page: the report-card matrix replaced it (one door per thing)."""
    if request.GET.get("class", "").isdigit() and not request.GET.get("export"):
        return redirect("hub:report_class", pk=int(request.GET["class"]))
    if not request.GET.get("export"):
        return redirect("hub:gradebook")
    from .views_quiz import annotated_quizzes, quiz_status
    classes = my_classes_qs(request.user)
    from hub.picker import class_picker
    picker = class_picker(request, classes, allow_all=False)
    c = picker.get("cls") if picker["mode"] == "list" else None
    now = timezone.now()
    from .models import Quiz
    pending = []
    for q in annotated_quizzes(Quiz.objects.filter(created_by=request.user, closes_at__lt=now)):
        label, color = quiz_status(q, now)
        if color == "orange" and q.n_att:
            pending.append({"q": q, "status": label})
    ctx = {"classes": classes, "c": c, **_picker_ctx(classes), "pending": pending, "picker": picker}
    if c:
        batches = _batch_rows(c)
        students = list(class_students(c).order_by("last_name", "first_name"))
        cols = batches[:10]
        cells = {(g.student_id, g.batch): g for g in GradeEntry.objects.filter(school_class=c, batch__in=[b["batch"] for b in cols])}
        matrix = []
        for s in students:
            row = [cells.get((s.pk, b["batch"])) for b in cols]
            pct = [float(g.score) / float(g.max_score) * 20 for g in row if g and g.score is not None and g.max_score]
            matrix.append({"s": s, "cells": row, "avg": round(sum(pct) / len(pct), 2) if pct else None})
        ctx.update(batches=batches, cols=cols, matrix=matrix)
        if request.GET.get("export") == "xlsx":
            from core.export import xlsx_response
            allc = batches
            cells_all = {(g.student_id, g.batch): g for g in GradeEntry.objects.filter(school_class=c)}
            rows = []
            for s in students:
                vals = []
                for b in allc:
                    g = cells_all.get((s.pk, b["batch"]))
                    vals.append("" if not g else (float(g.score) if g.score is not None else g.descriptive))
                rows.append([s.full_name, s.national_code] + vals)
            return xlsx_response(f"gradebook_{c.pk}", [(f"{c.grade} {c.name}", ["دانش‌آموز", "کد ملی"] +
                                                        [f"{b['subject']} — {b['title']}" for b in allc], rows, None)])
    return render(request, "academics/grades_manage.html", ctx)


@login_required
@require("grades.manage")
def grade_entry(request):
    """New assessment for a whole class, or edit one (?batch=…). Empty cell = no score (deletes an old one)."""
    import uuid
    classes = my_classes_qs(request.user)
    c = get_object_or_404(classes, pk=request.GET.get("class") or request.POST.get("class"))
    batch = request.GET.get("batch") or request.POST.get("batch") or ""
    old = {g.student_id: g for g in GradeEntry.objects.filter(school_class=c, batch=batch)} if batch else {}
    if batch and not old:
        raise PermissionDenied
    if old:
        first = next(iter(old.values()))
        if first.quiz_id:
            messages.info(request, "نمره‌های آزمون از صفحه‌ی همان آزمون مدیریت می‌شوند.")
            return redirect("academics:quiz_results", pk=first.quiz_id)
        if not _can_edit_batch(request.user, old.values()):
            raise PermissionDenied
    students = list(class_students(c).order_by("last_name", "first_name"))
    head = next(iter(old.values()), None)
    form = {"subject": head.subject if head else "", "title": head.title if head else "",
            "max_score": f"{head.max_score:g}" if head else "20", "category": head.category if head else ""}
    errors = []
    if request.method == "POST":
        form = {k: request.POST.get(k, "").strip() for k in ("subject", "title", "max_score", "category")}
        try:
            max_score = float(form["max_score"].replace("/", ".") or 20)
            assert 0 < max_score <= 100
        except (ValueError, AssertionError):
            errors.append("«نمره از» باید عددی بین ۱ تا ۱۰۰ باشد.")
            max_score = 20
        if not form["subject"] or not form["title"]:
            errors.append("درس و عنوان را وارد کنید.")
        values = {}
        for s in students:
            v = (request.POST.get(f"g{s.pk}") or "").strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٫/", "0123456789.."))
            d = (request.POST.get(f"d{s.pk}") or "").strip()
            score = None
            if v:
                try:
                    score = float(v)
                    if score < 0 or score > max_score:
                        raise ValueError
                except ValueError:
                    errors.append(f"نمره‌ی {s.full_name} باید بین ۰ و {max_score:g} باشد.")
                    continue
            values[s.pk] = (score, d if d in DESCRIPTIVE and GB_elementary(c) else "")
        if not errors:
            batch = batch or uuid.uuid4().hex
            new_n = changed = 0
            graded = []
            with transaction.atomic():
                for s in students:
                    score, d = values.get(s.pk, (None, ""))
                    g = old.get(s.pk)
                    if score is None and not d:
                        if g:
                            g.delete()
                        continue
                    if g:
                        same = (g.score is not None and score is not None and float(g.score) == score or
                                g.score is None and score is None) and g.descriptive == d
                        g.subject, g.title, g.max_score, g.score, g.descriptive = (form["subject"], form["title"],
                                                                                  max_score, score, d)
                        g.category = form.get("category") or g.category
                        g.save()
                        if not same:
                            changed += 1
                            if s.user_id:
                                notify(s.user, "grades", f"نمره‌ی {form['subject']} — {form['title']} اصلاح شد", "",
                                       "/me/report/")
                            graded.append(s.pk)
                    else:
                        GradeEntry.objects.create(student=s, school_class=c, category=form.get("category") or "continuous",
                                                  subject=form["subject"],
                                                  title=form["title"], score=score, max_score=max_score,
                                                  descriptive=d, teacher=request.user, batch=batch)
                        new_n += 1
                        if s.user_id:
                            notify(s.user, "grades", f"نمره‌ی جدید: {form['subject']} — {form['title']}", "",
                                   "/me/report/")
                        graded.append(s.pk)
            if graded:
                from hub.scope import parents_of_students
                notify(list(parents_of_students(graded)), "grades", f"نمره‌ی {form['subject']}: {form['title']}", "",
                       "/family/report/")
            audit(request, "grades_saved", f"{c} · {form['subject']} · {form['title']}")
            messages.success(request, f"ذخیره شد: {new_n} نمره‌ی جدید{f'، {changed} اصلاح' if changed else ''}.")
            return redirect(f"/grades/?class={c.pk}")
    rows = []
    for s in students:
        g = old.get(s.pk)
        rows.append({"s": s, "val": request.POST.get(f"g{s.pk}", "") if request.method == "POST" else
                     (f"{g.score:g}" if g and g.score is not None else ""),
                     "desc": request.POST.get(f"d{s.pk}", "") if request.method == "POST" else (g.descriptive if g else "")})
    from academics.models import GRADE_CATEGORIES
    return render(request, "academics/grade_entry.html", {"c": c, "batch": batch, "form": form, "rows": rows,
                                                          "categories": GRADE_CATEGORIES,
                                                          "errors": errors, "descriptive": DESCRIPTIVE if GB_elementary(c) else []})


@login_required
@require("grades.manage")
def grade_batch_delete(request):
    if request.method != "POST":
        raise PermissionDenied
    classes = my_classes_qs(request.user)
    c = get_object_or_404(classes, pk=request.POST.get("class"))
    entries = list(GradeEntry.objects.filter(school_class=c, batch=request.POST.get("batch", "-"), quiz__isnull=True))
    if entries and _can_edit_batch(request.user, entries):
        audit(request, "grades_deleted", f"{c} · {entries[0].subject} · {entries[0].title}")
        GradeEntry.objects.filter(pk__in=[e.pk for e in entries]).delete()
        messages.success(request, "نمره‌های این ارزشیابی حذف شد.")
    return redirect(f"/grades/?class={c.pk}")



# ----------------------------------------------------------------------------- online classes
@login_required
def online_manage(request):
    return redirect("hub:online")


# ----------------------------------------------------------------------------- counselling
@login_required
@require("counseling.use")
def counseling(request):
    cases = CounselingCase.objects.select_related("student", "counselor").annotate(n=Count("sessions"))
    if not has(request.user, "students.view_all"):
        cases = cases.filter(student__branch_id__in=user_branch_ids(request.user))
    return render(request, "academics/counseling.html", {"cases": cases[:200]})


@login_required
@require("counseling.use")
def counseling_case(request, student_pk=None, pk=None):
    if pk:
        case = get_object_or_404(CounselingCase.objects.select_related("student"), pk=pk)
        if case.student not in visible_students(request.user):
            raise PermissionDenied
    else:
        student = get_object_or_404(visible_students(request.user), pk=student_pk)
        case = None
        form = CounselingCaseForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            case = form.save(commit=False)
            case.student, case.counselor = student, request.user
            case.save()
            return redirect("academics:counseling_case", pk=case.pk)
        return render(request, "core/form_page.html", {"form": form, "title": f"پرونده‌ی مشاوره — {student}",
                                                       "submit": "باز کردن پرونده"})
    form = CounselingSessionForm(request.POST or None)
    if request.method == "POST":
        if request.POST.get("close"):
            case.is_open = not case.is_open
            case.save()
            return redirect("academics:counseling_case", pk=pk)
        if form.is_valid():
            s = form.save(commit=False)
            s.case = case
            s.save()
            messages.success(request, "جلسه ثبت شد.")
            return redirect("academics:counseling_case", pk=pk)
    return render(request, "academics/counseling_case.html", {"case": case, "form": form,
                                                              "sessions": case.sessions.all()})


# ----------------------------------------------------------------------------- student tiles
def _me(request):
    st = getattr(request.user, "student", None)
    if not st:
        raise PermissionDenied
    return st


@login_required
def my_schedule(request):
    st = _me(request)
    mark_seen(request.user, "schedule")
    slots = TimetableSlot.objects.filter(school_class_id=st.school_class_id).select_related("teacher")
    from hub.views_timetable import teacher_name, week_matrix
    return render(request, "academics/my_schedule.html", {"st": st, "grid": week_matrix(slots, teacher_name),
                                                          "bar_title": "برنامه‌ی هفتگی"})


@login_required
def my_grades(request):
    st = _me(request)
    mark_seen(request.user, "grades")
    by_subject = {}
    for g in st.grades.all():
        by_subject.setdefault(g.subject, []).append(g)
    return render(request, "academics/my_grades.html", {"st": st, "by_subject": by_subject})


@login_required
def my_homework(request):
    return redirect("hub:my_homework")        # moved: colourful tiles + a full page per homework (hub)


@login_required
def my_online(request):
    return redirect("hub:my_online")          # moved to the «کلاس آنلاین» app (hub)


@login_required
def counseling_moved(request, pk=None, student_pk=None):
    """old addresses of the first counselling pages → the counsellor's desk / the student's file"""
    if student_pk:
        return redirect("hub:counsel_student", pk=student_pk)
    if pk:
        c = get_object_or_404(CounselingCase, pk=pk)
        return redirect("hub:counsel_student", pk=c.student_id)
    return redirect("hub:counseling")
