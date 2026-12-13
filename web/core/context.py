from .models import ContactLink, Notification, SiteSettings
from .permissions import user_perms


def _asset_version():
    import os
    from django.conf import settings
    base = os.path.join(settings.BASE_DIR, "static")
    try:
        return str(int(max(os.path.getmtime(os.path.join(base, p)) for p in ("css/app.css", "js/app.js"))))
    except OSError:
        return "1"


def site_context(request):
    ctx = {"site": SiteSettings.get(), "contact_links": ContactLink.objects.filter(is_active=True),
           "asset_v": _asset_version()}
    user = request.user
    if user.is_authenticated:
        perms = user_perms(user)
        ctx["perms"] = perms
        unread = Notification.objects.filter(user=user, read_at__isnull=True)
        ctx["unread_count"] = unread.count()
        ctx["bell_items"] = list(unread[:6]) if ctx["unread_count"] else []
        bd = user.birth_date
        if bd:
            from django.utils import timezone
            from .jalali import to_jalali
            today = to_jalali(timezone.localdate())
            j = to_jalali(bd)
            ctx["is_birthday"] = (j.month, j.day) == (today.month, today.day)
        ctx["nav"] = []
        from django.utils.functional import SimpleLazyObject
        from hub.launcher import menu_sections
        ctx["nav_sections"] = SimpleLazyObject(lambda: menu_sections(user))
        ctx["has_side"] = user.kind == "staff"
        if ctx["has_side"]:
            from academics import years as Y
            ctx["year_cur"], ctx["year_view"] = Y.current_code(), getattr(request, "view_year", None) or Y.current_code()
            ctx["year_past"] = getattr(request, "viewing_past", False)
            ctx["year_codes"] = SimpleLazyObject(Y.all_codes)
            from hub.scope import rank
            ctx["year_boss"] = SimpleLazyObject(lambda: user.is_superuser or rank(user) <= 1)
        if ctx["has_side"]:
            from django.utils.functional import SimpleLazyObject as _L
            ctx["panel_title"] = _L(lambda: _panel_title(user))
            from hub.launcher import punch_button
            ctx["punch_btn"] = _L(lambda: punch_button(user) or "")
        from .titles import user_title
        ctx["user_title"] = user_title(user)
        ctx["is_home"] = request.path in ("/home/", "/")
    from django.utils.functional import lazy
    ctx["auto_back"] = lazy(lambda: parent_url(request), str)()
    return ctx


def parent_url(request):
    """«بازگشت» = one level up, never «the previous page»: a filtered / folder view → the same page without the
    filter; /a/b/c/ → the nearest existing /a/b/ → … → the home page."""
    from django.urls import Resolver404, resolve
    path = request.path
    if request.GET and request.method == "GET":
        return path
    parts = [p for p in path.strip("/").split("/") if p]
    while parts:
        parts.pop()
        cand = "/" + "/".join(parts) + ("/" if parts else "")
        if cand == "/":
            break
        try:
            m = resolve(cand)
            if m.url_name not in ("protected_media",):
                return cand
        except Resolver404:
            continue
    return "/"


def build_nav(user, perms):
    """Nested top menu (secondary navigation); the home tiles are the primary navigation."""
    from django.urls import reverse
    def p(*codes):
        return user.is_superuser or any(c in perms for c in codes)
    groups = []
    if user.kind == "student":
        groups.append(("آموزش من", [("برنامه کلاسی", "academics:my_schedule"), ("نمرات", "academics:my_grades"),
                                     ("تکالیف", "academics:my_homework"), ("کلاس‌های آنلاین", "academics:my_online"),
                                     ("آزمون‌ها", "academics:my_quizzes")]))
        groups.append(("ارتباط", [("درخواست‌ها", "core:requests"), ("پیام‌ها", "core:messages"),
                                  ("نظرسنجی", "core:surveys")]))
    else:
        edu = []
        if p("students.view_all", "students.view_branch", "students.view_own"):
            edu.append(("دانش‌آموزان", "academics:students"))
        if p("classes.manage"):
            edu.append(("کلاس‌ها", "academics:classes"))
        if p("students.view_own"):
            edu.append(("کلاس‌های من", "academics:my_classes"))
        if p("attendance.manage"):
            edu.append(("حضور و غیاب", "academics:attendance_pick"))
        if p("homework.manage"):
            edu.append(("تکالیف", "academics:homework_manage"))
        if p("grades.manage"):
            edu.append(("مدیریت نمره‌ها", "academics:grades_manage"))
        if p("online.manage"):
            edu.append(("کلاس آنلاین", "academics:online_manage"))
        if p("quizzes.manage"):
            edu.append(("آزمون‌ساز", "academics:quiz_manage"))
        if p("counseling.use"):
            edu.append(("مشاوره", "academics:counseling"))
        if edu:
            groups.append(("آموزشی", edu))
        org = []
        if p("staff.view_all", "staff.view_branch"):
            org.append(("پرسنل", "core:staff"))
        if p("branches.manage"):
            org.append(("شعبه‌ها", "core:branches"))
        if p("org.view"):
            org.append(("چارت سازمانی", "core:org_chart"))
        groups.append(("سازمان", org))
        comm = [("کارها", "core:tasks"), ("درخواست‌ها", "core:requests"), ("پیام‌ها", "core:messages"),
                ("نظرسنجی", "core:surveys")]
        if p("daily_report.write", "daily_report.view_all"):
            comm.append(("گزارش روزانه", "core:daily_reports"))
        if p("daily_report.view_all", "notes.view_reports"):
            comm.append(("گزارش‌ها", "core:reports"))
        groups.append(("ارتباطات", comm))
        if p("finance.view_all", "finance.view_branch"):
            groups.append(("مالی", [("داشبورد مالی", "finance:dashboard"), ("شهریه و دانش‌آموزان", "finance:students"),
                                    ("دریافت‌ها", "finance:receipts"), ("چک‌ها", "finance:cheques"),
                                    ("هزینه‌ها", "finance:expenses"), ("طرف حساب‌ها", "finance:parties"),
                                    ("حقوق", "finance:payroll"), ("اسناد حسابداری", "finance:vouchers"),
                                    ("گزارش‌های مالی", "finance:reports"), ("تنظیمات مالی", "finance:settings")]))
        admin = []
        if p("dashboard.founder"):
            admin.append(("داشبورد کلان", "core:dashboard"))
        if p("monitor.all"):
            admin.append(("نظارت", "core:monitor"))
        if p("dashboard.founder"):
            admin.append(("اطلاعات ناقص", "core:missing_info"))
        if p("permissions.manage"):
            admin.append(("سطح دسترسی", "core:permissions"))
        if p("settings.site"):
            admin += [("تنظیمات سایت", "core:site_settings"), ("فرم‌های سایت", "core:site_inbox"),
                      ("صندوق پیامک", "core:sms_outbox")]
        if p("audit.view") or p("audit.view_branch"):
            admin.append(("رویدادها", "core:audit"))
        if admin:
            groups.append(("مدیریت", admin))
    return [(title, [(t, reverse(u)) for t, u in items]) for title, items in groups]


def _panel_title(user):
    from .models import Branch, StaffRole
    codes = set(StaffRole.objects.filter(staff__user=user).values_list("role__code", flat=True))
    if user.is_superuser or codes & {"founder", "general_manager"}:
        return "پنل مدیریت کل پرنیان"
    names = list(Branch.objects.filter(staffrole__staff__user=user).distinct().values_list("name", flat=True))
    return "پنل " + "، ".join(names) if names else "پنل کارکنان"
