"""Permission catalogue, default role permissions and data-scope helpers.

Founder and developer (superuser) always have every permission. Everyone else = permissions of all their roles
+ per-person overrides. The founder edits both in «سطح دسترسی‌ها».
"""
from functools import wraps

from django.core.exceptions import PermissionDenied
from django.db.models import Q

# code: (label, group)
CATALOG = {
    "dashboard.founder": ("داشبورد کلان (آمار همه‌ی شعبه‌ها)", "مدیریت"),
    "monitor.all": ("نظارت کامل (همه‌ی پیام‌ها، درخواست‌ها، کارها، تکالیف و رویدادها)", "مدیریت"),
    "org.view": ("دیدن چارت سازمانی", "مدیریت"),
    "permissions.manage": ("تغییر سطح دسترسی‌ها", "مدیریت"),
    "settings.site": ("تنظیمات سایت (آدرس، لینک‌های ارتباطی)", "مدیریت"),
    "audit.view": ("دیدن رویدادهای سامانه", "مدیریت"),
    "audit.view_branch": ("دیدن رویدادهای معلمان، معاونان، مشاور و دانش‌آموزان شعبه‌ی خود", "مدیریت"),
    "branches.manage": ("مدیریت شعبه‌ها", "مدیریت"),
    "classes.manage": ("مدیریت کلاس‌ها و برنامه‌ی هفتگی", "آموزشی"),
    "students.view_all": ("دیدن همه‌ی دانش‌آموزان", "دانش‌آموزان"),
    "students.view_branch": ("دیدن دانش‌آموزان شعبه‌ی خود", "دانش‌آموزان"),
    "students.view_own": ("دیدن دانش‌آموزان کلاس‌های خود", "دانش‌آموزان"),
    "students.edit": ("افزودن، ویرایش و حذف دانش‌آموز", "دانش‌آموزان"),
    "staff.view_all": ("دیدن همه‌ی پرسنل", "پرسنل"),
    "staff.view_branch": ("دیدن پرسنل شعبه‌ی خود", "پرسنل"),
    "staff.edit": ("افزودن و ویرایش پرسنل", "پرسنل"),
    "homework.manage": ("ثبت تکلیف", "آموزشی"),
    "grades.manage": ("ثبت نمره", "آموزشی"),
    "attendance.manage": ("ثبت حضور و غیاب", "آموزشی"),
    "online.manage": ("تعریف کلاس آنلاین", "آموزشی"),
    "quizzes.manage": ("ساخت آزمون چهارگزینه‌ای", "آموزشی"),
    "notes.write": ("یادداشت و گزارش درباره‌ی دانش‌آموز", "آموزشی"),
    "notes.view_reports": ("دیدن گزارش‌های معلمان درباره‌ی دانش‌آموزان", "آموزشی"),
    "counseling.use": ("پرونده‌ی مشاوره", "آموزشی"),
    "daily_report.write": ("ثبت گزارش روزانه", "گزارش‌ها"),
    "daily_report.view_all": ("دیدن گزارش‌های روزانه‌ی دیگران", "گزارش‌ها"),
    "tasks.assign": ("سپردن کار به دیگران", "ارتباطات"),
    "messages.send": ("ارسال پیام داخل سامانه", "ارتباطات"),
    "messages.send_sms": ("ارسال پیامک", "ارتباطات"),
    "messages.all_branches": ("پیام به همه‌ی شعبه‌ها (نه فقط شعبه‌ی خود)", "ارتباطات"),
    "surveys.manage": ("ساخت نظرسنجی", "ارتباطات"),
    "finance.view_all": ("دیدن وضعیت مالی همه‌ی شعبه‌ها", "مالی"),
    "finance.view_branch": ("دیدن وضعیت مالی شعبه‌ی خود", "مالی"),
    "finance.edit": ("ثبت شهریه، دریافت و هزینه", "مالی"),
    "games.manage": ("تعریف بازی و چالش", "سرگرمی آموزشی"),
    "timetable.view_branch": ("دیدن برنامه‌ی هفتگی همه‌ی کلاس‌های شعبه", "آموزشی"),
    "library.manage": ("مدیریت کتابخانه (کتاب، امانت، بازگشت)", "کتابخانه و آزمایشگاه"),
    "lab.manage": ("مدیریت وسایل آزمایشگاهی و کمک‌آموزشی", "کتابخانه و آزمایشگاه"),
    "assets.manage": ("ثبت و ویرایش اموال و تجهیزات واحد", "مدیریت"),
    "forms.manage": ("ساخت و ویرایش قالب فرم‌ها و دیدن بایگانی فرم‌های واحد", "مدیریت"),
}

DEFAULT_ROLE_PERMS = {
    "founder": list(CATALOG),
    "general_manager": [c for c in CATALOG if c not in ("permissions.manage",)],
    "branch_manager": ["students.view_branch", "students.edit", "staff.view_branch", "classes.manage",
                       "homework.manage", "attendance.manage", "notes.write", "notes.view_reports",
                       "daily_report.write", "daily_report.view_all", "tasks.assign", "messages.send",
                       "online.manage", "games.manage", "quizzes.manage", "surveys.manage", "grades.manage",
                       "audit.view_branch"],
    "counselor": ["students.view_branch", "counseling.use", "notes.write", "daily_report.write", "surveys.manage",
                  "quizzes.manage"],
    "teacher": ["students.view_own", "homework.manage", "grades.manage", "attendance.manage", "online.manage",
                "notes.write", "daily_report.write", "quizzes.manage", "surveys.manage", "messages.send"],
    "accountant": ["finance.view_all", "finance.edit", "students.view_all", "daily_report.write"],
    "auditor": ["finance.view_all", "students.view_all", "daily_report.write"],
    "it": ["settings.site", "audit.view", "daily_report.write"],
    "coach_extra": ["students.view_branch", "notes.write", "daily_report.write", "surveys.manage"],
    "health_coach": ["students.view_branch", "notes.write", "daily_report.write"],
    "purchasing": ["daily_report.write"],
    "service": ["daily_report.write"],
    "office": ["students.view_branch", "daily_report.write"],
    "trainee": ["daily_report.write"],
}


# owner: deputy = manager for now — except editing students (1405-09-18: deputies edit only their own details) and
# the branch's events log (manager only)
DEFAULT_ROLE_PERMS["deputy"] = [c for c in DEFAULT_ROLE_PERMS["branch_manager"] if c not in ("students.edit",
                                                                                            "audit.view_branch")]
DEFAULT_ROLE_PERMS["branch_manager"] += ["timetable.view_branch", "library.manage", "lab.manage", "forms.manage"]
DEFAULT_ROLE_PERMS["deputy"] += ["timetable.view_branch", "library.manage", "lab.manage", "forms.manage"]
# معاون آموزشی / معاون پرورشی: punch, tasks (can assign), messages, circulars, quizzes, online classes, the whole school's
# timetable (view only), own daily report; one manages the teaching aids / lab, the other the library
_DEPUTY_BASE = ["tasks.assign", "messages.send", "surveys.manage", "quizzes.manage", "online.manage",
                "timetable.view_branch", "students.view_branch", "staff.view_branch", "daily_report.write"]
DEFAULT_ROLE_PERMS["deputy_edu"] = _DEPUTY_BASE + ["lab.manage"]
for _r in ("branch_manager", "deputy", "purchasing"):
    DEFAULT_ROLE_PERMS[_r] = DEFAULT_ROLE_PERMS[_r] + ["assets.manage"]
DEFAULT_ROLE_PERMS["deputy_cult"] = _DEPUTY_BASE + ["library.manage"]


INHERIT_EXCLUDED_PREFIXES = ("finance.",)


def subordinate_role_ids(role_ids) -> set:
    """every role under these roles in the org chart (children, grandchildren …), not the roles themselves"""
    from .models import OrgRole
    children = {}
    for pk, parent in OrgRole.objects.values_list("pk", "parent_id"):
        children.setdefault(parent, []).append(pk)
    out, todo = set(), list(role_ids)
    while todo:
        for c in children.get(todo.pop(), []):
            if c not in out:
                out.add(c)
                todo.append(c)
    return out - set(role_ids)


def user_perms(user) -> set:
    if not user.is_authenticated:
        return set()
    cached = getattr(user, "_perm_cache", None)
    if cached is not None:
        return cached
    from .models import RolePermission, StaffRole, UserPermissionOverride
    if user.is_superuser:
        perms = set(CATALOG)
    else:
        role_ids = StaffRole.objects.filter(staff__user=user).values_list("role_id", flat=True)
        codes = set(StaffRole.objects.filter(staff__user=user, role__code="founder").values_list("role__code", flat=True))
        if codes:
            perms = set(CATALOG)
        else:
            role_ids = list(role_ids)
            perms = set(RolePermission.objects.filter(role_id__in=role_ids).values_list("code", flat=True))
            # a manager has everything the roles BELOW them in the org chart have (مدیر شعبه → معاون، مشاور، معلم،
            # کتابدار …), except the money: accounting stays with the accountant's line
            below = subordinate_role_ids(role_ids)
            if below:
                perms |= {c for c in RolePermission.objects.filter(role_id__in=below).values_list("code", flat=True)
                          if not c.startswith(INHERIT_EXCLUDED_PREFIXES)}
        for o in UserPermissionOverride.objects.filter(user=user):
            if o.allow:
                perms.add(o.code)
            else:
                perms.discard(o.code)
    user._perm_cache = perms
    return perms


def has(user, code: str) -> bool:
    return code in user_perms(user)


def require(*codes):
    """View decorator: user needs at least one of the codes."""
    def deco(view):
        @wraps(view)
        def inner(request, *a, **kw):
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login
                return redirect_to_login(request.get_full_path())
            if not any(has(request.user, c) for c in codes):
                raise PermissionDenied
            return view(request, *a, **kw)
        return inner
    return deco


def staff_of(user):
    return getattr(user, "staff", None) if user.is_authenticated else None


def user_branch_ids(user) -> list:
    st = staff_of(user)
    if not st:
        return []
    return list({b for b in st.roles.values_list("branch_id", flat=True) if b})


def visible_students(user):
    from academics.models import Student
    qs = Student.objects.select_related("branch", "grade", "school_class")
    if has(user, "students.view_all"):
        return qs
    q = Q(pk__in=[])
    if has(user, "students.view_branch"):
        q |= Q(branch_id__in=user_branch_ids(user))
    if has(user, "students.view_own"):
        st = staff_of(user)
        if st:
            q |= Q(school_class__teachers__teacher=st) | Q(school_class__homeroom_teacher=st)
    return qs.filter(q).distinct()


def visible_staff(user):
    from .models import Staff
    qs = Staff.objects.prefetch_related("roles__role", "roles__branch")
    if has(user, "staff.view_all"):
        return qs
    if has(user, "staff.view_branch"):
        return qs.filter(roles__branch_id__in=user_branch_ids(user)).distinct()
    return qs.none()


def finance_branch_ids(user):
    """None = all branches."""
    if has(user, "finance.view_all"):
        return None
    if has(user, "finance.view_branch"):
        return user_branch_ids(user)
    return []


def users_with_perm(code, branch_id=None):
    """Active users who hold `code` (founder/superuser always); with branch_id, only those of that branch
    unless they see every branch (dashboard.founder)."""
    from .models import RolePermission, StaffRole, User, UserPermissionOverride
    role_ids = set(RolePermission.objects.filter(code=code).values_list("role_id", flat=True))
    srs = StaffRole.objects.filter(staff__user__isnull=False, staff__is_active=True).values_list(
        "staff__user_id", "role_id", "role__code", "branch_id")
    allowed, branches = set(), {}
    for uid, rid, rcode, bid in srs:
        if rcode == "founder" or rid in role_ids:
            allowed.add(uid)
        branches.setdefault(uid, set()).add(bid)
    for o in UserPermissionOverride.objects.filter(code=code):
        (allowed.add if o.allow else allowed.discard)(o.user_id)
    users = list(User.objects.filter(Q(pk__in=allowed) | Q(is_superuser=True), is_active=True).distinct())
    if branch_id is None:
        return users
    return [u for u in users if has(u, "dashboard.founder") or branch_id in branches.get(u.pk, set())]
