"""Home screen = a phone-like grid of apps, different for every kind of user.

An app is either a link to a page or a folder (opens a full page with its own apps). Every app page shows a back
button at the top (templates/app_base.html). Badges come from unread notifications of the app's kinds.
"""
from django.db.models import Count
from django.urls import reverse

from core.models import Notification, StaffRole
from core.permissions import has


def _roles(user):
    if not hasattr(user, "_role_codes"):
        user._role_codes = set(StaffRole.objects.filter(staff__user=user).values_list("role__code", flat=True))
        user._is_teacher = StaffRole.objects.filter(staff__user=user, role__is_teacher=True).exists()
    return user._role_codes


def is_founder(u):
    return u.is_superuser or "founder" in _roles(u)


def is_teacher(u):
    _roles(u)
    return u._is_teacher


def _can_refer(u):
    from .views_counsel import can_refer
    return can_refer(u)


def is_counselor(u):
    return "counselor" in _roles(u)


MANAGER_ROLES = {"general_manager", "branch_manager", "deputy"}
DEPUTY_ROLES = {"deputy_edu", "deputy_cult"}      # معاون آموزشی / پرورشی: rank of a deputy, apps of their own


def is_manager(u):
    return bool(_roles(u) & MANAGER_ROLES) or is_founder(u)


def uses_tasks(u):
    """«کارهای من» is for managers and office staff; teachers (and students) do not use it."""
    return u.kind == "staff" and (u.is_superuser or is_manager(u) or bool(_roles(u) & DEPUTY_ROLES) or not is_teacher(u))


def _lib_use(u, kind):
    from library.views import can_use
    return can_use(u, kind)


def _form_cat(u, cat):
    """a «forms of one category» entry is shown when the person can fill at least one form of it"""
    from workflow.engine import can_fill
    from workflow.models import FormTemplate
    if not hasattr(u, "_form_cats"):
        u._form_cats = {t.category for t in FormTemplate.objects.filter(is_active=True) if can_fill(u, t)}
    return cat in u._form_cats


BRANCH_HEADS = {"branch_manager", "general_manager", "founder"}


def branch_head(u):
    """مدیر شعبه و بالاتر"""
    return u.is_authenticated and (u.is_superuser or bool(_roles(u) & BRANCH_HEADS))


def archive_user(u):
    """بایگانی مدارک: مدیر شعبه و بالاتر، معاون‌ها و دفتر"""
    return u.is_authenticated and (u.is_superuser or bool(_roles(u) & (BRANCH_HEADS | {"deputy", "deputy_edu", "deputy_cult", "office"})))


def folders_for(u):
    """the managers' folder architecture: founder, GM, branch managers and deputies (same structure, fewer items
    for the lower ranks — every item keeps its own permission rule)"""
    return u.kind == "staff" and (is_manager(u) or bool(_roles(u) & DEPUTY_ROLES))


def punches(u):
    return u.kind == "staff" and not u.is_superuser and "founder" not in _roles(u)


def p(*codes):
    return lambda u: u.is_superuser or any(has(u, c) for c in codes)


def _staff_rule(u):
    return u.kind == "staff"


def _lib_manage_rule(kind):
    def rule(u):
        from library.views import can_manage
        return can_manage(u, kind)
    return rule


# code: (title, emoji, colour1, colour2, url-name or None for folder, rule, badge kinds, children)
APPS = {
    # ---------------------------------------------------------------- staff
    "checkin": ("ثبت ورود", "✅", "#34d399", "#059669", "hub:punch_in", punches, (), None),
    "checkout": ("ثبت خروج", "👋", "#fb923c", "#ea580c", "hub:punch_out", punches, (), None),
    "tasks": ("درخواست‌ها", "📨", "#f87171", "#dc2626", "hub:requests", lambda u: u.kind == "staff", ("tasks",), None),
    "messages": ("پیام‌های من", "💬", "#60a5fa", "#2563eb", "hub:messages", None, ("messages", "surveys", "requests"), None),
    "circulars": ("بخشنامه‌ها", "📜", "#a78bfa", "#6d28d9", "hub:circulars", None, ("circulars",), None),
    "exams": ("آزمون‌ها و تکالیف", "📝", "#818cf8", "#4338ca", "hub:exams",
              p("quizzes.manage", "homework.manage"), ("quizzes", "homework"), None),
    "gradebook": ("نمره و کارنامه", "🏅", "#fbbf24", "#d97706", "hub:gradebook", p("grades.manage"), ("grades",), None),
    "attendance": ("حضور و غیاب", "🙋", "#2dd4bf", "#0d9488", "academics:attendance_pick", p("attendance.manage", "classes.manage"),
                   ("attendance",), None),
    "counsel_files": ("پرونده‌های مشاوره و شرایط ویژه", "🗂️", "#f9a8d4", "#db2777", "hub:counsel_files",
                      lambda u: is_teacher(u) and not is_counselor(u), (), None),
    "counseling": ("پنل مشاوره", "💗", "#f472b6", "#be185d", "hub:counseling", p("counseling.use"), ("counseling",), None),
    "online": ("کلاس آنلاین", "🎥", "#c084fc", "#7e22ce", "hub:online", p("online.manage"), ("online",), None),
    "timetable": ("برنامه‌ی هفتگی", "🗓️", "#38bdf8", "#0369a1", "hub:timetable",
                  lambda u: is_teacher(u) or is_counselor(u) or (not folders_for(u) and (
                      has(u, "classes.manage") or has(u, "timetable.view_branch"))),
                  ("schedule",), None),
    "daily_report": ("گزارش روزانه", "🗒️", "#fcd34d", "#f59e0b", "core:daily_reports",
                     p("daily_report.write", "daily_report.view_all"), ("daily_report",), None),
    "forms": ("فرم‌ها و درخواست‌ها", "🗂️", "#a5b4fc", "#4338ca", "workflow:home", None, ("forms",), None),
    "assets": ("اموال و تجهیزات", "🪑", "#fcd34d", "#b45309", "assets:index", lambda u: branch_head(u), (), None),
    "archive": ("بایگانی مدارک", "🗄️", "#c4b5fd", "#6d28d9", "docarchive:index", lambda u: archive_user(u), (), None),
    "forms_archive": ("بایگانی فرم‌ها", "🗄️", "#c4b5fd", "#6d28d9", "workflow:archive", lambda u: u.kind == "staff", (), None),
    "behavior": ("تشویق، تذکر و افتخارات", "🌟", "#fde68a", "#d97706", "/forms/new/?cat=discipline",
                 lambda u: _form_cat(u, "discipline"), (), None),
    "lesson_plans": ("طرح درس و دفتر کلاس", "🗒️", "#bbf7d0", "#15803d", "/forms/new/?cat=teaching",
                     lambda u: _form_cat(u, "teaching"), (), None),
    "class_forms": ("گزارش کلاس و دانش‌آموز", "🏫", "#bae6fd", "#0369a1", "/forms/new/?cat=class",
                    lambda u: _form_cat(u, "class"), (), None),
    "counsel_ref": ("ارجاع به مشاور", "🗣️", "#fbcfe8", "#be185d", "hub:counsel_refer",
                    lambda u: not is_counselor(u) and _can_refer(u), (), None),
    "staff_req": ("مرخصی و درخواست‌های اداری", "🏖️", "#fed7aa", "#c2410c", "/forms/new/?cat=staff",
                  lambda u: _form_cat(u, "staff"), (), None),
    "office_forms": ("صورت‌جلسه و نامه‌ها", "📨", "#e2e8f0", "#475569", "/forms/new/?cat=office",
                     lambda u: _form_cat(u, "office"), (), None),
    "events": ("اردو، جشن و مسابقات", "🎪", "#ddd6fe", "#7c3aed", "/forms/new/?cat=events",
               lambda u: _form_cat(u, "events"), (), None),
    "visits": ("بازدید و ارزیابی", "🔍", "#cbd5e1", "#334155", "/forms/new/?cat=visit",
               lambda u: _form_cat(u, "visit"), (), None),
    "lang_forms": ("فرم‌های آموزشگاه زبان", "🌍", "#99f6e4", "#0f766e", "/forms/new/?cat=lang",
                   lambda u: _form_cat(u, "lang"), (), None),
    "mgmt_forms": ("فرم‌های مدیریتی", "🧭", "#c7d2fe", "#3730a3", "/forms/new/?cat=mgmt",
                   lambda u: _form_cat(u, "mgmt"), (), None),
    "parent_forms": ("درخواست‌ها (ملاقات، گواهی، مشاوره…)", "📮", "#fbcfe8", "#be185d", "workflow:pick",
                     lambda u: u.kind == "parent", ("forms",), None),
    "praise": ("گزارش‌ها و تشویق‌ها", "🌟", "#fde68a", "#d97706", "workflow:about_me",
               lambda u: u.kind in ("parent", "student"), (), None),
    "library": ("کتابخانه", "📚", "#fbbf24", "#b45309", "library:home", None, ("library",), None),
    "lab": ("آزمایشگاه و کمک‌آموزشی", "🔬", "#2dd4bf", "#0f766e", "lab:home", lambda u: _lib_use(u, "aid"), ("lab",), None),
    "holidays": ("تعطیلات", "🏖️", "#fcd34d", "#ea580c", "hub:holidays", lambda u: is_manager(u), (), None),
    "monitor": ("نظارت", "👁️", "#6366f1", "#312e81", "hub:monitor", lambda u: is_manager(u), (), None),
    "dashboard": ("داشبورد کلان", "📊", "#60a5fa", "#4f46e5", "core:dashboard", p("dashboard.founder"), (), None),
    "finance": ("امور مالی", "💰", "#4ade80", "#15803d", "finance:dashboard", p("finance.view_all", "finance.view_branch"),
                (), None),
    # ---- the managers' folders (founder / GM / branch manager — each item keeps its own permission rule)
    "people": ("مدیریت پرسنل", "👥", "#fdba74", "#c2410c", None, lambda u: folders_for(u), (),
               ["staff", "punch_report", "daily_reports_all", "password_reset"]),
    "school": ("امور آموزش", "🏫", "#5eead4", "#0f766e", None, lambda u: folders_for(u), (),
               ["branches", "classes", "students", "year_assign", "courses", "attendance_all", "timetable_all", "games_manage",
                "exams", "gradebook", "online", "student_notes", "holidays"]),
    "office": ("امور اداری", "🗄️", "#c4b5fd", "#6d28d9", None, lambda u: folders_for(u), (),
               ["library", "lab", "assets", "archive"]),
    "admin": ("مدیریت سامانه", "⚙️", "#9ca3af", "#374151", None, lambda u: u.kind == "staff", (),
              ["org", "permissions", "settings", "year", "backups", "online_server", "punch_qr", "missing_info", "sms",
               "form_templates"]),
    # folder members (not on the home screen by themselves)
    "classes": ("فهرست کلاس‌ها", "🏫", "#67e8f9", "#0e7490", "academics:classes", p("classes.manage"), (), None),
    "students": ("فهرست دانش‌آموزان", "🎒", "#7dd3fc", "#0284c7", "academics:students",
                 p("students.view_all", "students.view_branch"), (), None),
    "attendance_all": ("لیست حضور و غیاب کلاس‌ها", "🙋", "#2dd4bf", "#0d9488", "academics:attendance_pick",
                       p("classes.manage"), (), None),
    "games_manage": ("بازی‌ها و چالش‌ها", "🎮", "#fb923c", "#e11d48", "games:index", p("games.manage"), (), None),
    "staff": ("فهرست پرسنل", "🧑‍🏫", "#fdba74", "#ea580c", "core:staff", p("staff.view_all", "staff.view_branch"), (), None),
    "punch_report": ("ورود و خروج پرسنل", "🕘", "#a5b4fc", "#4338ca", "hub:punch_report", lambda u: is_manager(u),
                     ("approvals",), None),
    "password_reset": ("بازیابی رمز عبور", "🔑", "#fde68a", "#ca8a04", "hub:password_reset",
                       lambda u: u.is_superuser or is_manager(u), (), None),
    "daily_reports_all": ("فهرست گزارش‌های روزانه", "🗒️", "#fcd34d", "#f59e0b", "core:daily_reports",
                          p("daily_report.view_all"), ("daily_report",), None),
    "student_notes": ("گزارش‌های دانش‌آموزان", "📋", "#fde68a", "#ca8a04", "core:reports", p("notes.view_reports"), (), None),
    "branches": ("فهرست شعبه‌ها", "🏢", "#d1d5db", "#4b5563", "core:branches", p("branches.manage"), (), None),
    "courses": ("فهرست درس‌های پایه‌ها", "📘", "#93c5fd", "#1d4ed8", "academics:courses",
                p("classes.manage", "branches.manage"), (), None),
    "timetable_all": ("برنامه‌ی هفتگی کلاس‌ها", "🗓️", "#38bdf8", "#0369a1", "academics:master_timetable",
                      lambda u: has(u, "classes.manage") or has(u, "timetable.view_branch"), (), None),
    "year": ("سال تحصیلی", "📆", "#fca5a5", "#b91c1c", "academics:years", lambda u: _top(u), (), None),
    "year_assign": ("کلاس‌بندی گروهی", "🧩", "#fdba74", "#c2410c", "academics:year_assign",
                    lambda u: has(u, "students.edit") or has(u, "classes.manage"), (), None),
    "org": ("چارت سازمانی", "🧭", "#a5b4fc", "#3730a3", "core:org_chart", p("org.view"), (), None),
    "permissions": ("سطح دسترسی", "🛡️", "#9ca3af", "#111827", "core:permissions", p("permissions.manage"), (), None),
    "settings": ("تنظیمات سایت", "🛠️", "#cbd5e1", "#475569", "core:site_settings", p("settings.site"), (), None),
    "backups": ("پشتیبان‌گیری و امنیت", "🛡️", "#86efac", "#15803d", "hub:backups", p("dashboard.founder"), (), None),
    "online_server": ("سرور کلاس آنلاین", "🖥️", "#c4b5fd", "#5b21b6", "hub:online_server",
                      p("settings.site", "dashboard.founder"), (), None),
    "punch_qr": ("QR ورود و خروج شعبه‌ها", "🔳", "#a5b4fc", "#1e1b4b", "hub:punch_qr", p("settings.site"), (), None),
    "missing_info": ("اطلاعات ناقص", "🧩", "#fcd34d", "#ea580c", "core:missing_info", p("dashboard.founder"), (), None),
    "site_inbox": ("فرم‌های سایت", "📮", "#d6b98c", "#7f6545", "core:site_inbox", p("settings.site"), ("site_inbox",), None),
    "sms": ("صندوق پیامک", "📨", "#93c5fd", "#1d4ed8", "core:sms_outbox", p("settings.site"), (), None),
    "audit": ("رویدادها", "🕰️", "#9ca3af", "#374151", "core:audit", p("audit.view", "audit.view_branch"), (), None),
    # staff navigation v3 (one door per thing)
    "inbox_wait": ("منتظر اقدام من", "", "", "", "workflow:inbox", _staff_rule, ("forms",), None),
    "my_forms": ("فرم‌های ارسالی من", "", "", "", "workflow:mine", _staff_rule, (), None),
    "library_desk": ("میز کتابخانه", "", "", "", "library:desk", _lib_manage_rule("book"), ("library",), None),
    "lab_desk": ("میز آزمایشگاه", "", "", "", "lab:desk", _lib_manage_rule("aid"), ("lab",), None),
    "form_templates": ("قالب فرم‌ها", "🧾", "#c7d2fe", "#3730a3", "workflow:tpl_list", p("forms.manage"), (), None),
    "students_mine": ("دانش‌آموزان کلاس‌های من", "", "", "", "academics:students",
                      lambda u: has(u, "students.view_own") and not (has(u, "students.view_all") or has(u, "students.view_branch")),
                      (), None),
    # ---------------------------------------------------------------- students
    "my_timetable": ("برنامه‌ی هفتگی", "🗓️", "#38bdf8", "#0369a1", "academics:my_schedule", None, ("schedule",), None),
    "my_attendance": ("حضور و غیاب من", "🙋", "#2dd4bf", "#0d9488", "hub:my_attendance", None, ("attendance",), None),
    "my_exams": ("آزمون‌ها و تکالیف", "📝", "#818cf8", "#4338ca", "hub:my_exams", None, ("quizzes", "homework"), None),
    "my_report": ("نمره‌ها و کارنامه", "🏅", "#fbbf24", "#d97706", "hub:my_report", None, ("grades",), None),
    "my_online": ("کلاس آنلاین", "🎥", "#c084fc", "#7e22ce", "hub:my_online", None, ("online",), None),
    "games": ("بازی و چالش", "🎮", "#fb923c", "#e11d48", "games:index", None, (), None),
    # ---------------------------------------------------------------- parents
    "child_report": ("کارنامه و نمره‌ها", "🏅", "#fbbf24", "#d97706", "hub:parent_report", None, ("grades",), None),
    "child_attendance": ("حضور و غیاب", "🙋", "#2dd4bf", "#0d9488", "hub:parent_attendance", None, ("attendance",), None),
    "child_exams": ("آزمون‌ها و تکالیف", "📝", "#818cf8", "#4338ca", "hub:parent_exams", None, ("quizzes", "homework"), None),
    "child_timetable": ("برنامه‌ی هفتگی", "🗓️", "#38bdf8", "#0369a1", "hub:parent_timetable", None, (), None),
    "child_finance": ("شهریه و پرداخت‌ها", "💳", "#4ade80", "#15803d", "hub:parent_finance", None, (), None),
}

HOME = {
    "staff": ["checkin", "checkout", "messages", "circulars", "tasks", "daily_report", "forms",
              "dashboard", "monitor", "finance", "audit", "site_inbox", "punch_report",
              "exams", "gradebook", "attendance", "online", "timetable", "counsel_files", "counsel_ref", "counseling",
              "library", "lab", "holidays", "archive", "assets",
              "people", "school", "office", "admin"],
    "student": ["my_timetable", "my_attendance", "messages", "my_exams", "my_report", "my_online",
                "circulars", "praise", "library", "games"],
    "parent": ["child_report", "child_attendance", "child_exams", "child_timetable", "messages", "circulars",
               "child_finance", "parent_forms", "praise", "library"],
}
# sections of the home screen AND of the top menu bar (one tree, the same for everybody; empty ones disappear).
# An app that sits inside a folder the person can open is shown only there (one door per thing).
MOST_USED = ["dashboard", "monitor", "finance", "audit", "site_inbox", "punch_report"]
SECTIONS = [
    ("پرکاربردترین‌ها", "⭐", MOST_USED),
    ("کارهای روزانه", "☀️", ["checkin", "checkout", "messages", "circulars", "tasks", "daily_report", "forms"]),
    ("کلاس و آموزش", "🎓", ["exams", "gradebook", "attendance", "online", "timetable", "counsel_files", "counsel_ref",
                           "counseling", "holidays"]),
    ("منابع", "📚", ["library", "lab", "archive", "assets"]),
    ("پوشه‌ها", "📁", ["people", "school", "office", "admin"]),
]
GROUP_FROM = 9

# ---- staff panel: one tree for the sidebar and the home page (every item keeps its own permission rule)
# v3 (architecture 1405-09-12): five «use» menus + one «مدیریت» panel; one door per thing, no emoji for staff.
STAFF_NAV = [
    ("کارتابل", "inbox", ["inbox_wait", "tasks", "messages", "daily_report"]),
    ("مکاتبات", "file", ["forms", "my_forms", "circulars", "forms_archive"]),
    ("آموزش", "class", ["attendance", "exams", "gradebook", "timetable", "online"]),
    ("دانش‌آموزان", "students", ["students", "students_mine", "counseling", "counsel_files", "counsel_ref"]),
    ("منابع", "book", ["library", "lab"]),
]
MANAGE_NAV = [
    ("آموزش", ["classes", "holidays"]),
    ("دانش‌آموزان", ["site_inbox", "missing_info"]),
    ("پرسنل", ["staff", "punch_report", "daily_reports_all", "password_reset"]),
    ("مالی", ["finance"]),
    ("منابع", ["library_desk", "lab_desk", "assets", "games_manage"]),
    ("مکاتبات", ["form_templates"]),
    ("گزارش و نظارت", ["dashboard", "monitor", "audit"]),
    ("سامانه", ["branches", "org", "permissions", "settings", "backups", "online_server", "punch_qr", "sms"]),
]
# line icons (templatetags/ui.py) for the big apps on the home page
APP_ICON = {"library": "book", "lab": "flask", "assets": "box", "finance": "wallet", "forms": "file",
            "forms_archive": "archive", "messages": "chat", "circulars": "mail", "tasks": "tasks", "attendance": "check",
            "exams": "report", "gradebook": "trophy", "timetable": "calendar", "online": "video", "students": "students",
            "counseling": "heart", "counsel_ref": "chat", "dashboard": "chart", "monitor": "eye", "inbox_wait": "inbox", "staff": "staff"}


def _unread(user):
    if not hasattr(user, "_unread_kinds"):
        user._unread_kinds = dict(Notification.objects.filter(user=user, read_at__isnull=True).values("kind")
                                  .annotate(n=Count("id")).values_list("kind", "n"))
    return user._unread_kinds


def workflow_on():
    """«فرم‌ها و درخواست‌ها» is switched off for now (settings.WORKFLOW_ENABLED); its data is kept."""
    from django.conf import settings
    return getattr(settings, "WORKFLOW_ENABLED", False)


def tile(user, code):
    title, emoji, c1, c2, url, rule, kinds, children = APPS[code]
    if url and (url.startswith("workflow:") or url.startswith("/forms/")) and not workflow_on():
        return None
    if rule is not None and not rule(user):
        return None
    unread = _unread(user)
    if children:
        kids = [t for t in (tile(user, c) for c in children) if t]
        if not kids:
            return None
        return {"code": code, "title": title, "emoji": emoji, "c1": c1, "c2": c2,
                "url": reverse("hub:folder", args=[code]), "badge": sum(k["badge"] for k in kids), "folder": True,
                "children": [dict(k, kids=_children(user, k["code"])) for k in kids]}
    badge = sum(unread.get(k, 0) for k in kinds)
    if code in ("exams", "quizzes") and user.kind == "staff":
        from .views_exams import to_grade              # answers waiting to be graded stay on the tile until graded
        badge = max(badge, to_grade(user))
    return {"code": code, "title": title, "emoji": emoji, "c1": c1, "c2": c2, "url": url if url.startswith("/") else reverse(url),
            "badge": badge, "folder": False}


def home_apps(user):
    if not user.is_authenticated:
        return []
    out = []
    for code in HOME.get(user.kind, HOME["staff"]):
        t = tile(user, code)
        if t:
            out.append(t)
    # one door per thing: an app inside a folder the person can open is not repeated outside it — except the
    # «پرکاربردترین‌ها» shortcuts, which managers asked to keep on the home page as well
    in_folder = {k["code"] for t in out if t["folder"] for k in t["children"]} - set(MOST_USED)
    urls = {k["url"] for t in out if t["folder"] for k in t["children"]}
    return [t for t in out if t["folder"] or t["code"] in MOST_USED or (t["code"] not in in_folder
                                                                       and t["url"] not in urls)]


def grouped(user, tiles=None):
    """[{title, emoji, tiles}] in SECTIONS order; apps outside every section come first («برنامه‌های من»)."""
    tiles = home_apps(user) if tiles is None else tiles
    by = {t["code"]: t for t in tiles}
    out, used = [], set()
    for title, emoji, codes in SECTIONS:
        ts = [by[c] for c in codes if c in by]
        used |= {t["code"] for t in ts}
        if len(ts) == 1 and len(codes) <= 2:                # «کتابخانه و آزمایشگاه» with only one of them
            title, emoji = ts[0]["title"], ts[0]["emoji"]
        if ts:
            out.append({"title": title, "emoji": emoji, "tiles": ts})
    rest = [t for t in tiles if t["code"] not in used]
    if rest:
        out.insert(0, {"title": "برنامه‌های من", "emoji": "⭐", "tiles": rest})
    return out


def _staff(u):
    return u.kind == "staff"


def _lib_manage(kind):
    def rule(u):
        from library.views import can_manage
        return can_manage(u, kind)
    return rule


CHILDREN = {
    "messages": [("پیام‌های دریافتی", "📥", "hub:inbox", None), ("پیام‌های ارسالی", "📤", "hub:sent", None),
                 ("پیام جدید", "✍️", "hub:compose", None)],
    "exams": [("آزمون‌ها", "📝", "hub:quizzes", p("quizzes.manage")), ("تکالیف", "📚", "academics:homework_manage",
                                                                    p("homework.manage")),
              ("تصحیح آزمون‌ها", "✔️", "hub:grading", p("quizzes.manage")),
              ("بانک آزمون", "🗃️", "hub:quiz_archive", p("quizzes.manage"))],
    "library": [("جست‌وجوی کتاب", "🔎", "library:catalog", None), ("امانت‌های من", "🎒", "library:mine", None),
                ("میز امانت", "🗝️", "library:desk", _lib_manage_rule("book")),
                ("افزودن کتاب", "➕", "library:add", _lib_manage_rule("book"))],
    "lab": [("جست‌وجوی وسایل", "🔎", "lab:catalog", None), ("امانت‌های من", "🎒", "lab:mine", None),
            ("میز امانت", "🗝️", "lab:desk", _lib_manage_rule("aid")), ("افزودن وسیله", "➕", "lab:add", _lib_manage_rule("aid"))],
}


def _children(user, code):
    out = []
    for title, emoji, url, rule in CHILDREN.get(code, []):
        if rule is None or rule(user):
            out.append({"title": title, "emoji": emoji, "url": reverse(url), "badge": 0})
    return out if len(out) > 1 else []


def _section(user, codes, seen):
    ts = []
    for c in codes:
        if c in seen:
            continue
        t = tile(user, c)
        if t:
            ts.append(dict(t, kids=_children(user, c), icon=APP_ICON.get(c, "")))
            seen.add(c)
    return ts


def staff_nav(user):
    """[{title, icon, tiles}] — the five «use» menus, then «مدیریت» ({groups: [{title, tiles}]}) when the person
    manages anything; only what this person may use; empty menus disappear"""
    if not hasattr(user, "_staff_nav"):
        out, seen = [], set()
        for title, icon, codes in STAFF_NAV:
            ts = _section(user, codes, seen)
            if ts:
                out.append({"title": title, "icon": icon, "emoji": "", "tiles": ts,
                            "badge": sum(t["badge"] for t in ts), "key": f"c{len(out) + 1}"})
        groups = []
        for title, codes in MANAGE_NAV:
            ts = _section(user, codes, seen)
            if ts:
                groups.append({"title": title, "tiles": ts})
        if groups:
            tiles = [t for g in groups for t in g["tiles"]]
            out.append({"title": "مدیریت", "icon": "gear", "emoji": "", "tiles": tiles, "groups": groups, "manage": True,
                        "badge": sum(t["badge"] for t in tiles), "key": f"c{len(out) + 1}"})
        user._staff_nav = out
    return user._staff_nav


def menu_sections(user):
    """the top menu: the same groups as the mosaic home (folders open as sub-menus)"""
    tiles = home_apps(user)
    if user.kind == "staff":
        secs = grouped(user, tiles)
        for sec in secs:
            sec["tiles"] = [dict(t, kids=t.get("children") or _children(user, t["code"])) for t in sec["tiles"]]
        return secs
    return [{"title": "", "emoji": "", "tiles": tiles}]


def badges(user):
    """Badge per tile (home + folders) for /api/badges/."""
    out = {}
    for t in home_apps(user):
        out[t["code"]] = t["badge"]
        for k in t.get("children") or []:
            out[k["code"]] = k["badge"]
    return out


def punch_button(user):
    """the one «ورود / خروج» button of the top bar (staff who punch): what to do next today, or None when done"""
    if user.kind != "staff" or not punches(user):
        return None
    from .views_punch import today_punches
    t = today_punches(user)
    if not t["in"]:
        return {"label": "ثبت ورود", "url": reverse("hub:punch_in"), "cls": "in"}
    if not t["out"]:
        return {"label": "ثبت خروج", "url": reverse("hub:punch_out"), "cls": "out"}
    return None


def _top(u):
    from .scope import rank
    return u.is_superuser or rank(u) <= 1
