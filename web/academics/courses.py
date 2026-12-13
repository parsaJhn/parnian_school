"""Course catalog helpers: the standard course list, unique codes, «which courses may this person pick», and keeping
every subject field in the site in step with the catalog.

Codes are permanent: K = کودکستان, E = دبستان, M = متوسطه اول, H = متوسطه دوم, L = آموزشگاه زبان;
then the grade number inside the level and a running number, e.g. E1-03 (دبستان، پایه اول، درس ۳), L-01.
"""
from django.db import transaction
from django.db.models import Q

PREFIX = {"کودکستان": "K", "دبستان": "E", "متوسطه اول": "M", "متوسطه دوم": "H", "آموزشگاه زبان": "L"}

ELEMENTARY = ["فارسی", "نگارش", "ریاضی", "علوم", "قرآن", "هدیه‌های آسمان", "مطالعات اجتماعی", "تفکر و پژوهش",
              "کار و فناوری", "زبان انگلیسی", "هنر", "ورزش", "پرورشی"]
ELEMENTARY_FROM = {"هدیه‌های آسمان": 2, "مطالعات اجتماعی": 3, "تفکر و پژوهش": 6, "کار و فناوری": 6}
MIDDLE = ["ادبیات فارسی", "نگارش", "ریاضی", "علوم", "زیست و شیمی", "زبان انگلیسی", "عربی", "قرآن", "پیام‌های آسمان",
          "معارف", "مطالعات اجتماعی", "فرهنگ و هنر", "کار و فناوری", "تفکر و سبک زندگی", "تربیت بدنی", "آمادگی دفاعی"]
MIDDLE_ONLY = {"آمادگی دفاعی": 9}
KINDERGARTEN = ["آموزش‌های پیش از دبستان", "قصه و شعر", "هنر و کاردستی", "بازی و حرکت", "زبان انگلیسی"]
LANGUAGE = ["زبان انگلیسی", "مکالمه", "گرامر", "Reading & Writing"]
# old free-text names → the catalog name
ALIASES = {"زبان": "زبان انگلیسی", "انگلیسی": "زبان انگلیسی", "زیست وشیمی": "زیست و شیمی",
           "تربیت‌بدنی": "تربیت بدنی", "ادبیات": "ادبیات فارسی", "هدیه": "هدیه‌های آسمان"}
GRADE_NO = {"اول": 1, "دوم": 2, "سوم": 3, "چهارم": 4, "پنجم": 5, "ششم": 6, "هفتم": 7, "هشتم": 8, "نهم": 9,
            "دهم": 10, "یازدهم": 11, "دوازدهم": 12}


def canonical(name):
    name = " ".join((name or "").split())
    return ALIASES.get(name, name)


def grade_no(grade):
    if grade is None:
        return None
    for word, n in GRADE_NO.items():
        if grade.name.endswith(word):
            return n
    return grade.sort_order % 100


def next_code(level, grade):
    from .models import Course
    p = PREFIX.get(level.name, "C")
    head = f"{p}{grade_no(grade)}-" if grade is not None else f"{p}-"
    used = set(Course.objects.filter(code__startswith=head).values_list("code", flat=True))
    i = 1
    while f"{head}{i:02d}" in used:
        i += 1
    return f"{head}{i:02d}"


def standard_names(level, grade):
    if level.name == "دبستان":
        n = grade_no(grade)
        return [c for c in ELEMENTARY if ELEMENTARY_FROM.get(c, 1) <= n]
    if level.name.startswith("متوسطه"):
        n = grade_no(grade)
        return [c for c in MIDDLE if MIDDLE_ONLY.get(c, n) == n]
    if level.name == "کودکستان":
        return KINDERGARTEN
    if level.kind == "language":
        return LANGUAGE
    return []


def courses_for_class(school_class):
    from .models import Course
    g = school_class.grade
    return Course.objects.filter(is_active=True, level_id=g.level_id).filter(Q(grade=g) | Q(grade__isnull=True))


def teacher_courses(user, school_class=None):
    """the courses in this person's profile (optionally only those of one class's grade)"""
    from .models import Course
    st = getattr(user, "staff", None)
    if not st:
        return Course.objects.none()
    qs = Course.objects.filter(is_active=True, teachers=st)
    if school_class is not None:
        qs = qs.filter(level_id=school_class.grade.level_id).filter(Q(grade=school_class.grade) | Q(grade__isnull=True))
    return qs


def course_names(user, school_class=None, current=""):
    """names for a subject drop-down: a teacher → their own courses (of that class); a manager → all courses of
    the class's grade (or of every grade). The current value always stays available."""
    from .models import Course
    from hub.launcher import is_teacher
    names = []
    if user is not None and is_teacher(user):
        names = list(teacher_courses(user, school_class).values_list("name", flat=True))
    if not names:
        qs = courses_for_class(school_class) if school_class is not None else Course.objects.filter(is_active=True)
        names = list(qs.values_list("name", flat=True))
    out = list(dict.fromkeys(names))
    if current and current not in out:
        out.insert(0, current)
    return out


SUBJECT_MODELS = [("TeachingAssignment", "school_class__grade"), ("TimetableSlot", "school_class__grade"),
                  ("Homework", "school_class__grade"), ("GradeEntry", "school_class__grade"),
                  ("Quiz", None), ("OnlineClass", "school_class__grade")]


def rename_everywhere(course, old_name):
    """a renamed course is renamed in every timetable, homework, grade, quiz and online class of its grade(s)"""
    from django.apps import apps
    if not old_name or old_name == course.name:
        return 0
    n = 0
    for model_name, grade_path in SUBJECT_MODELS:
        M = apps.get_model("academics", model_name)
        if "subject" not in [f.name for f in M._meta.fields]:
            continue
        qs = M.objects.filter(subject=old_name)
        if grade_path:
            qs = qs.filter(**{grade_path + "__level_id": course.level_id})
            if course.grade_id:
                qs = qs.filter(**{grade_path: course.grade_id})
        n += qs.update(subject=course.name)
    return n


@transaction.atomic
def seed(stdout=None):
    """Builds the catalog from the standard curriculum + the subjects already used; links teachers.
    Safe to run again (only adds what is missing)."""
    from core.models import Grade, Level, StaffRole
    from .models import Course, SchoolClass, TeachingAssignment
    made = 0

    def get(level, grade, name, order):
        nonlocal made
        c = Course.objects.filter(level=level, grade=grade, name=name).first()
        if not c:
            c = Course.objects.create(level=level, grade=grade, name=name, sort_order=order,
                                      code=next_code(level, grade))
            made += 1
        return c

    for level in Level.objects.all():
        if level.kind == "language":
            for i, name in enumerate(standard_names(level, None)):
                get(level, None, name, i)
            continue
        for grade in Grade.objects.filter(level=level):
            for i, name in enumerate(standard_names(level, grade)):
                get(level, grade, name, i)
    # subjects already used in classes (old free text) → the same catalog entries
    for model_name, _ in SUBJECT_MODELS:
        from django.apps import apps
        M = apps.get_model("academics", model_name)
        if "subject" not in [f.name for f in M._meta.fields] or "school_class" not in [f.name for f in M._meta.fields]:
            continue
        for row in M.objects.exclude(subject="").select_related("school_class__grade__level").only(
                "pk", "subject", "school_class"):
            if not row.school_class_id:
                continue
            name = canonical(row.subject)
            g = row.school_class.grade
            lang = g.level.kind == "language"
            get(g.level, None if lang else g, name, 50)
            if name != row.subject:
                M.objects.filter(pk=row.pk).update(subject=name)
    from .models import Quiz
    for q in Quiz.objects.exclude(subject=""):
        if canonical(q.subject) != q.subject:
            Quiz.objects.filter(pk=q.pk).update(subject=canonical(q.subject))
    # link teachers: subject teachers by their class subjects, homeroom (elementary) teachers → every course of
    # their class's grade, دبیر with a subject in their role → that course in their branch's levels
    for ta in TeachingAssignment.objects.select_related("school_class__grade__level", "teacher"):
        g = ta.school_class.grade
        qs = courses_for_class(ta.school_class)
        if ta.subject:
            c = qs.filter(name=canonical(ta.subject)).first()
            if c:
                c.teachers.add(ta.teacher)
                if ta.course_id != c.pk:
                    TeachingAssignment.objects.filter(pk=ta.pk).update(course=c)
        elif g.level.name in ("دبستان", "کودکستان") or g.level.kind == "language":
            for c in qs:
                c.teachers.add(ta.teacher)
    for k in SchoolClass.objects.filter(homeroom_teacher__isnull=False).select_related("grade__level"):
        if k.grade.level.name in ("دبستان", "کودکستان") or k.grade.level.kind == "language":
            for c in courses_for_class(k):
                c.teachers.add(k.homeroom_teacher)
    for r in StaffRole.objects.filter(role__code="teacher").exclude(subject="").select_related("staff", "branch"):
        levels = list(r.branch.levels.values_list("pk", flat=True)) if r.branch_id else []
        for c in Course.objects.filter(name=canonical(r.subject), level_id__in=levels):
            c.teachers.add(r.staff)
    if stdout:
        stdout.write(f"courses: {Course.objects.count()} (new {made})\n")
    return made


# ----------------------------------------------------------------------------- the subject drop-down of every form
def _grade_map(user, classes):
    """{name: {grade ids}} the person may pick, for the classes of the form (a teacher: own courses only)."""
    from core.models import Grade
    from hub.launcher import is_teacher
    from .models import Course
    grade_ids = set(classes.values_list("grade_id", flat=True)) if classes is not None else set()
    qs = Course.objects.filter(is_active=True)
    if grade_ids:
        levels = set(Grade.objects.filter(pk__in=grade_ids).values_list("level_id", flat=True))
        qs = qs.filter(Q(grade_id__in=grade_ids) | Q(grade__isnull=True, level_id__in=levels))
    if user is not None and is_teacher(user) and getattr(user, "staff", None):
        own = qs.filter(teachers=user.staff)
        if own.exists():                 # a teacher sees only their own courses (if their profile lists any)
            qs = own
    out = {}
    level_grades = {}
    for c in qs.select_related("level"):
        if c.grade_id:
            out.setdefault(c.name, set()).add(c.grade_id)
        else:
            if c.level_id not in level_grades:
                level_grades[c.level_id] = set(Grade.objects.filter(level_id=c.level_id).values_list("pk", flat=True))
            out.setdefault(c.name, set()).update(level_grades[c.level_id])
    return out


def subject_field(form, user, classes, field="subject", required=True):
    """turns form[field] (free text) into a drop-down of catalog courses; options carry the grades they belong to
    (static/js/app.js shows only the courses of the chosen class's grade)."""
    from django import forms

    gm = _grade_map(user, classes)
    if not gm:                                   # no catalog yet for these grades: keep the free text field
        return form.fields[field]
    current = (form.initial.get(field) or (form.instance and getattr(form.instance, field, "")) or "") \
        if hasattr(form, "instance") else form.initial.get(field, "")
    names = sorted(gm, key=lambda n: (n not in ELEMENTARY + MIDDLE, (ELEMENTARY + MIDDLE).index(n)
                                      if n in ELEMENTARY + MIDDLE else 0, n))
    if current and current not in gm:
        names.insert(0, current)

    class CourseSelect(forms.Select):
        def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
            o = super().create_option(name, value, label, selected, index, subindex, attrs)
            if value:
                o["attrs"]["data-g"] = " ".join(str(g) for g in sorted(gm.get(value, []))) or "*"
            return o

    old = form.fields[field]
    form.fields[field] = forms.ChoiceField(label=old.label or "درس", required=required,
                                           choices=[("", "انتخاب درس…")] + [(n, n) for n in names],
                                           widget=CourseSelect(attrs={"data-course": "1"}),
                                           help_text="درس‌ها از «فهرست درس‌های پایه‌ها» می‌آیند.")
    return form.fields[field]
