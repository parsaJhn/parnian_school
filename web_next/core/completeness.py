"""Which information is missing — per student, per staff member, and for the organisation.

Used by the founder dashboard (completeness rings) and «اطلاعات ناقص» (page + Excel for collecting the data).
`essential` fields block a feature (login by SMS, class lists, payroll); the others are only nice to have.
"""
from collections import Counter, defaultdict

STUDENT_FIELDS = [
    # key, label, essential, why
    ("national_code", "کد ملی دانش‌آموز", True, "نام کاربری ورود"),
    ("parent_mobile", "حداقل یک موبایل والدین", True, "ورود با پیامک، فراموشی رمز، پیام به والدین"),
    ("school_class", "کلاس", True, "برنامه، تکلیف، آزمون، حضور و غیاب"),
    ("birth_date", "تاریخ تولد", False, "تبریک تولد، پرونده"),
    ("father_name", "نام پدر", False, "پرونده"),
    ("father_mobile", "موبایل پدر", False, "تماس"),
    ("father_national_code", "کد ملی پدر", False, "قرارداد و مالی"),
    ("father_job", "شغل پدر", False, "پرونده"),
    ("father_education", "تحصیلات پدر", False, "پرونده"),
    ("mother_name", "نام مادر", False, "پرونده"),
    ("mother_mobile", "موبایل مادر", False, "تماس"),
    ("mother_national_code", "کد ملی مادر", False, "قرارداد و مالی"),
    ("mother_job", "شغل مادر", False, "پرونده"),
    ("mother_education", "تحصیلات مادر", False, "پرونده"),
    ("home_phone", "تلفن منزل", False, "تماس اضطراری"),
    ("address", "آدرس", False, "سرویس، پرونده"),
    ("postal_code", "کد پستی", False, "پرونده"),
]

STAFF_FIELDS = [
    ("mobile", "موبایل", True, "ورود با پیامک، پیام‌ها"),
    ("role", "نقش و شعبه", True, "دسترسی‌ها"),
    ("birth_date", "تاریخ تولد", False, "تبریک تولد، پرونده"),
    ("father_name", "نام پدر", False, "قرارداد"),
    ("gender", "جنسیت", False, "پرونده"),
    ("personnel_no", "شماره پرسنلی", False, "حقوق"),
    ("birth_place", "محل تولد", False, "قرارداد"),
    ("first_hire_date", "تاریخ اولین استخدام", False, "سابقه"),
    ("education", "تحصیلات", False, "پرونده"),
    ("field_of_study", "رشته", False, "پرونده"),
    ("marital_status", "وضعیت تأهل", False, "حقوق و بیمه"),
    ("experience_years", "سابقه (سال)", False, "پرونده"),
    ("emergency_phone", "تلفن اضطراری معتمد", False, "اضطرار"),
    ("address", "آدرس", False, "پرونده"),
    ("postal_code", "کد پستی", False, "پرونده"),
    ("iban", "شماره شبا", False, "پرداخت حقوق"),
    ("bank_name", "بانک", False, "پرداخت حقوق"),
]
TEACHER_FIELDS = [
    ("subject", "درس / تخصص تدریس", True, "برنامه و نمره"),
    ("classes", "کلاس‌هایی که درس می‌دهد", True, "دسترسی به دانش‌آموزان"),
]
MANAGER_CODES = {"general_manager", "branch_manager", "deputy", "deputy_edu", "deputy_cult"}


def _empty(v):
    return v is None or (isinstance(v, str) and not v.strip())


def student_rows(students=None):
    from academics.models import Student
    qs = students if students is not None else Student.objects.filter(status="active")
    rows = []
    for s in qs.select_related("branch", "grade", "school_class"):
        missing = []
        for key, label, ess, _w in STUDENT_FIELDS:
            if key == "parent_mobile":
                bad = not (s.father_mobile or s.mother_mobile)
            elif key == "school_class":
                bad = s.school_class_id is None
            else:
                bad = _empty(getattr(s, key))
            if bad:
                missing.append(key)
        rows.append({"obj": s, "group": "students", "missing": missing,
                     "pct": round(100 * (1 - len(missing) / len(STUDENT_FIELDS))),
                     "essential": [k for k in missing if k in {f[0] for f in STUDENT_FIELDS if f[2]}],
                     "where": f"{s.branch} · {s.grade}{f' · {s.school_class.name}' if s.school_class else ''}"})
    return rows


def staff_rows():
    from academics.models import TeachingAssignment
    from .models import Staff
    from academics.models import SchoolClass
    teaching = Counter(TeachingAssignment.objects.values_list("teacher_id", flat=True))
    teaching.update(SchoolClass.objects.filter(homeroom_teacher__isnull=False).values_list("homeroom_teacher_id", flat=True))
    rows = []
    for st in Staff.objects.filter(is_active=True).prefetch_related("roles__role", "roles__branch"):
        roles = list(st.roles.all())
        codes = {r.role.code for r in roles}
        is_teacher = any(r.role.is_teacher for r in roles)
        group = "managers" if codes & MANAGER_CODES else ("teachers" if is_teacher else "others")
        if "founder" in codes:
            group = "managers"
        fields = STAFF_FIELDS + (TEACHER_FIELDS if is_teacher else [])
        missing = []
        for key, label, ess, _w in fields:
            if key == "role":
                bad = not roles or all(r.role.scope == "branch" and not r.branch_id for r in roles)
            elif key == "subject":
                bad = not any(r.subject for r in roles if r.role.is_teacher)
            elif key == "classes":
                bad = not teaching.get(st.pk)
            else:
                bad = _empty(getattr(st, key))
            if bad:
                missing.append(key)
        rows.append({"obj": st, "group": group, "missing": missing, "fields": fields,
                     "pct": round(100 * (1 - len(missing) / len(fields))),
                     "essential": [k for k in missing if k in {f[0] for f in fields if f[2]}],
                     "where": "، ".join(f"{r.role.name}{f' ({r.branch.name})' if r.branch_id else ''}" for r in roles) or "—"})
    return rows


def org_gaps():
    """Organisation-level gaps the owner must decide or provide."""
    from academics.models import SchoolClass, Student, TimetableSlot
    from .models import Branch, StaffRole
    gaps = []
    for b in Branch.objects.all():
        if not StaffRole.objects.filter(branch=b, role__code="branch_manager").exists():
            gaps.append(("شعبه", b.name, "مدیر شعبه تعیین نشده"))
        if not b.address:
            gaps.append(("شعبه", b.name, "آدرس شعبه"))
    for c in SchoolClass.objects.filter(is_active=True).select_related("branch", "grade"):
        name = f"{c.branch} · {c.grade} {c.name}"
        if not c.teachers.exists() and not c.homeroom_teacher_id:
            gaps.append(("کلاس", name, "معلم یا مدرس ندارد"))
        if not TimetableSlot.objects.filter(school_class=c).exists():
            gaps.append(("کلاس", name, "برنامه‌ی هفتگی ثبت نشده"))
        if not c.students.filter(status="active").exists():
            gaps.append(("کلاس", name, "دانش‌آموز فعال ندارد"))
    n = Student.objects.filter(status="active", school_class__isnull=True).count()
    if n:
        gaps.append(("دانش‌آموزان", f"{n} نفر", "بدون کلاس"))
    n = Student.objects.filter(status="active", national_code__isnull=True).count()
    if n:
        gaps.append(("دانش‌آموزان", f"{n} نفر", "بدون کد ملی (نمی‌توانند وارد سامانه شوند)"))
    return gaps


def summary(rows, fields):
    """[(label, essential, why, n_missing, pct_missing)] sorted by count."""
    c = Counter(k for r in rows for k in r["missing"])
    out = [(label, ess, why, c.get(key, 0), round(100 * c.get(key, 0) / len(rows)) if rows else 0, key)
           for key, label, ess, why in fields]
    return sorted(out, key=lambda x: (not x[1], -x[3]))


def overall(rows):
    return round(sum(r["pct"] for r in rows) / len(rows)) if rows else 100


def by_branch_completeness(student_rws, staff_rws):
    acc = defaultdict(list)
    for r in student_rws:
        acc[r["obj"].branch_id].append(r["pct"])
    for r in staff_rws:
        for sr in r["obj"].roles.all():
            if sr.branch_id:
                acc[sr.branch_id].append(r["pct"])
    return {b: round(sum(v) / len(v)) for b, v in acc.items() if v}
