"""«فهرست درس‌های پایه‌ها» (course catalog), the master timetable and academic years."""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.models import Grade, Level, Staff
from core.permissions import has
from core.views_auth import audit

from .courses import next_code, rename_everywhere
from .models import Course


def _can_edit(user):
    return user.is_superuser or has(user, "classes.manage") or has(user, "branches.manage")


class CourseForm(forms.ModelForm):
    class Meta:
        model = Course
        fields = ["name", "level", "grade", "weekly_hours", "sort_order", "teachers", "is_active"]
        widgets = {"teachers": forms.CheckboxSelectMultiple}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["grade"].queryset = Grade.objects.select_related("level")
        self.fields["teachers"].queryset = (Staff.objects.filter(roles__role__is_teacher=True, is_active=True)
                                            .distinct().order_by("last_name", "first_name"))
        self.fields["teachers"].label_from_instance = lambda s: f"{s.full_name} · {s.title}"
        self.fields["teachers"].required = False

    def clean(self):
        c = super().clean()
        lv, g = c.get("level"), c.get("grade")
        if lv and g and g.level_id != lv.pk:
            self.add_error("grade", "این پایه در این مقطع نیست.")
        if lv and c.get("name") and Course.objects.filter(level=lv, grade=g, name=c["name"]).exclude(
                pk=self.instance.pk).exists():
            self.add_error("name", "این درس در همین پایه قبلاً تعریف شده.")
        return c


@login_required
def courses(request):
    """levels → grades → courses, as tiles; each course shows its code and its teachers."""
    if not (_can_edit(request.user) or has(request.user, "timetable.view_branch")):
        raise PermissionDenied
    from hub.mosaic import fa, tile
    levels = list(Level.objects.annotate(n=Count("courses", filter=Q(courses__is_active=True))).filter(n__gt=0))
    lv = next((x for x in levels if str(x.pk) == request.GET.get("level")), None)
    ctx = {"can_edit": _can_edit(request.user), "bar_title": "فهرست درس‌های پایه‌ها"}
    colors = ["amber", "blue", "violet", "teal", "pink", "green"]
    q = request.GET.get("q", "").strip()
    if q:
        ctx.update({"items": Course.objects.filter(Q(name__icontains=q) | Q(code__icontains=q))
                    .prefetch_related("teachers").select_related("grade", "level"), "q": q, "searching": True,
                    "back_url": reverse("academics:courses")})
        return render(request, "academics/courses.html", ctx)
    if not lv:
        emoji = {"کودکستان": "🧸", "دبستان": "🎒", "متوسطه اول": "📐", "متوسطه دوم": "🧪"}
        ctx["tiles"] = [tile(f"?level={x.pk}", x.name, emoji.get(x.name, "🌍"), colors[i % len(colors)], "مقطع",
                             f"{fa(x.n)} درس") for i, x in enumerate(levels)]
        ctx["total"] = Course.objects.filter(is_active=True).count()
        return render(request, "academics/courses.html", ctx)
    grades = list(Grade.objects.filter(level=lv).annotate(n=Count("courses", filter=Q(courses__is_active=True)))
                  .filter(n__gt=0))
    g = next((x for x in grades if str(x.pk) == request.GET.get("grade")), None) or (grades[0] if grades else None)
    qs = Course.objects.filter(level=lv).prefetch_related("teachers").select_related("grade")
    qs = qs.filter(Q(grade=g) | Q(grade__isnull=True)) if g else qs.filter(grade__isnull=True)
    ctx.update({"level": lv, "grades": grades, "grade": g, "items": qs.order_by("-is_active", "sort_order", "name"),
                "back_url": reverse("academics:courses")})
    return render(request, "academics/courses.html", ctx)


@login_required
def course_edit(request, pk=None):
    if not _can_edit(request.user):
        raise PermissionDenied
    c = get_object_or_404(Course, pk=pk) if pk else None
    old_name = c.name if c else ""
    initial = {} if c else {k: request.GET.get(k) for k in ("level", "grade") if request.GET.get(k)}
    form = CourseForm(request.POST or None, instance=c, initial=initial)
    if request.method == "POST" and request.POST.get("delete") and c:
        lv = c.level_id
        if c.assignments.exists():
            c.is_active = False
            c.save(update_fields=["is_active"])
            messages.info(request, "این درس در کلاس‌ها استفاده شده؛ به‌جای حذف، غیرفعال شد (سوابق می‌ماند).")
        else:
            audit(request, "course_deleted", f"{c.code} {c.name}")
            c.delete()
            messages.success(request, "درس حذف شد.")
        return redirect(reverse("academics:courses") + f"?level={lv}")
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if not obj.code:
            obj.code = next_code(obj.level, obj.grade)
        obj.save()
        form.save_m2m()
        n = rename_everywhere(obj, old_name) if c else 0
        audit(request, "course_saved", f"{obj.code} {obj.name}")
        messages.success(request, f"درس «{obj.name}» با کد {obj.code} ذخیره شد." +
                         (f" نام آن در {n} برنامه، تکلیف، آزمون و نمره هم به‌روز شد." if n else ""))
        return redirect(reverse("academics:courses") + f"?level={obj.level_id}" +
                        (f"&grade={obj.grade_id}" if obj.grade_id else ""))
    return render(request, "academics/course_form.html", {
        "form": form, "c": c, "bar_title": "ویرایش درس" if c else "درس جدید",
        "back_url": reverse("academics:courses") + (f"?level={c.level_id}" if c else "")})


@login_required
def staff_courses(request, pk):
    """the course list in a teacher's profile (drives their drop-downs, report cards and the master timetable)"""
    if not _can_edit(request.user):
        raise PermissionDenied
    st = get_object_or_404(Staff, pk=pk)
    if request.method == "POST":
        ids = [int(x) for x in request.POST.getlist("course") if x.isdigit()]
        st.courses.set(Course.objects.filter(pk__in=ids))
        audit(request, "staff_courses", f"{st.full_name}: {len(ids)}")
        messages.success(request, f"درس‌های {st.full_name} ذخیره شد ({len(ids)} درس).")
        return redirect("core:staff_detail", pk=pk)
    mine = set(st.courses.values_list("pk", flat=True))
    levels = []
    for lv in Level.objects.all():
        rows = []
        for g in [None] + list(Grade.objects.filter(level=lv)):
            cs = list(Course.objects.filter(level=lv, grade=g, is_active=True).order_by("sort_order", "name"))
            if cs:
                rows.append({"grade": g, "courses": cs})
        if rows:
            levels.append({"level": lv, "rows": rows, "n": sum(1 for r in rows for x in r["courses"] if x.pk in mine)})
    return render(request, "academics/staff_courses.html", {
        "st": st, "levels": levels, "mine": mine, "bar_title": f"درس‌های {st.full_name}",
        "back_url": reverse("core:staff_detail", args=[pk])})


@login_required
def master_timetable(request):
    from hub.views_timetable import master
    return master(request)


