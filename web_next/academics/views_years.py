"""«سال تحصیلی»: the year switcher in the header, closing the year / opening the next one (general manager and
founder) and «کلاس‌بندی گروهی» — placing the promoted students into the new classes in a few clicks."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.urls import reverse

from core.permissions import has, user_branch_ids
from core.views_auth import audit

from . import years as Y
from .models import AcademicYear, ClassEnrollment, SchoolClass, Student, StudentHistory


def _boss(user):
    from hub.scope import rank
    return user.is_superuser or rank(user) <= 1


def _can_assign(user):
    return user.is_superuser or has(user, "students.edit") or has(user, "classes.manage")


@login_required
def year_switch(request):
    y = request.POST.get("y") or request.GET.get("y") or ""
    if y and y != Y.current_code() and y in Y.all_codes():
        request.session[Y.SESSION_KEY] = y
        messages.info(request, f"سال تحصیلی {y} (فقط مشاهده). برای برگشت، سال جاری را از بالای صفحه انتخاب کنید.")
    else:
        request.session.pop(Y.SESSION_KEY, None)
    nxt = request.POST.get("next") or request.GET.get("next") or "/"
    return redirect(nxt if nxt.startswith("/") else "/")


@login_required
def years(request):
    if not _boss(request.user):
        raise PermissionDenied
    cur = Y.current_code()
    if request.method == "POST" and request.POST.get("do") == "rollover":
        new = (request.POST.get("new_code") or "").strip()
        if new != Y.next_code(cur) or request.POST.get("confirm", "").strip() != new:
            messages.error(request, f"برای تأیید، سال جدید ({Y.next_code(cur)}) را دقیقاً در کادر تأیید بنویسید.")
            return redirect("academics:years")
        try:
            r = Y.rollover(request.user, new, copy_teachers=bool(request.POST.get("copy_teachers")))
        except ValueError as e:
            messages.error(request, str(e))
            return redirect("academics:years")
        audit(request, "year_rollover", f"{r['old']} → {r['new']}")
        messages.success(request, f"سال {r['old']} بسته شد و سال {r['new']} شروع شد: {r['promoted']} دانش‌آموز یک پایه "
                                  f"بالاتر رفتند، {r['graduated']} نفر فارغ‌التحصیل شدند، {r['classes']} کلاس برای سال "
                                  f"جدید ساخته شد. حالا دانش‌آموزان را در کلاس‌ها بچینید.")
        return redirect("academics:year_assign")
    rows = []
    for y in Y.all_codes():
        obj = AcademicYear.objects.filter(code=y).first()
        rows.append({"code": y, "obj": obj, "current": y == cur,
                     "classes": SchoolClass.objects.filter(academic_year=y).count()})
    return render(request, "academics/years.html", {
        "rows": rows, "cur": cur, "pv": Y.preview(cur), "unplaced": _unplaced().count(),
        "bar_title": "سال تحصیلی"})


def _unplaced(user=None):
    qs = Student.objects.filter(status="active", school_class__isnull=True,
                                grade__sort_order__lt=Y.SCHOOL_MAX_SORT).select_related("grade", "branch")
    if user is not None and not (user.is_superuser or has(user, "students.view_all")):
        qs = qs.filter(branch_id__in=user_branch_ids(user))
    return qs


@login_required
def year_assign(request):
    """«کلاس‌بندی گروهی»: students without a class, grouped by their class of last year → one click per group,
    or tick students one by one."""
    if not _can_assign(request.user):
        raise PermissionDenied
    cur = Y.current_code()
    studs = _unplaced(request.user)
    classes = SchoolClass.objects.filter(is_active=True, academic_year=cur).select_related("grade", "branch")
    if not (request.user.is_superuser or has(request.user, "students.view_all")):
        classes = classes.filter(branch_id__in=user_branch_ids(request.user))
    classes = list(classes.annotate(n=Count("students", filter=Q(students__status="active")))
                   .order_by("branch__name", "grade__sort_order", "name"))
    if request.method == "POST":
        target = next((c for c in classes if str(c.pk) == request.POST.get("to")), None)
        ids = request.POST.getlist("s")
        if not target or not ids:
            messages.error(request, "دانش‌آموز(ها) و کلاس مقصد را انتخاب کنید.")
        else:
            moved = 0
            for s in studs.filter(pk__in=ids):
                s.school_class, s.grade, s.branch = target, target.grade, target.branch
                s.save(update_fields=["school_class", "grade", "branch"])
                StudentHistory.objects.create(student=s, changed_by=request.user,
                                              change=f"کلاس‌بندی سال {cur}: {target.grade} {target.name}")
                moved += 1
            messages.success(request, f"{moved} دانش‌آموز در کلاس {target.grade} {target.name} قرار گرفتند.")
        return redirect(request.get_full_path())
    # group by last year's class (or by grade when there is none)
    last = {}
    for e in (ClassEnrollment.objects.filter(student__in=studs).exclude(term=cur)
              .select_related("school_class__grade").order_by("student_id", "-id")):
        last.setdefault(e.student_id, e)
    groups = {}
    for s in studs.order_by("grade__sort_order", "last_name"):
        e = last.get(s.pk)
        key = (s.branch_id, s.grade_id, e.class_title if e else "")
        g = groups.setdefault(key, {"branch": s.branch, "grade": s.grade, "from": e.class_title if e else "",
                                    "students": []})
        g["students"].append(s)
    out = []
    for g in groups.values():
        g["targets"] = [c for c in classes if c.grade_id == g["grade"].pk and c.branch_id == g["branch"].pk] or \
                       [c for c in classes if c.grade_id == g["grade"].pk]
        out.append(g)
    return render(request, "academics/year_assign.html", {
        "groups": out, "cur": cur, "classes": classes, "total": studs.count(),
        "bar_title": "کلاس‌بندی گروهی", "back_url": reverse("academics:years") if _boss(request.user) else "/"})
