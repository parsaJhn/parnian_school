"""Home-screen "apps" (tiles). Each tile has an optional permission and a badge.

A tile's badge = the user's unread notifications of the tile's kind. A notification is marked read when the user
opens it (bell list), opens the page it points to, or opens the tile's page (mark_seen). Folders show the sum of
their tiles; the bell shows every unread notification.
"""
from django.db.models import Count
from django.urls import reverse
from django.utils import timezone

from .models import Notification
from .permissions import has

# code, title, icon, gradient(from,to), url name, rule
STUDENT_TILES = [
    ("schedule", "برنامه کلاسی من", "calendar", ("#5ac8fa", "#0a84ff"), "academics:my_schedule", None),
    ("grades", "نمرات من", "star", ("#ffd60a", "#ff9f0a"), "academics:my_grades", None),
    ("homework", "تکالیف من", "book", ("#30d158", "#00a86b"), "academics:my_homework", None),
    ("online", "کلاس‌های آنلاین", "video", ("#bf5af2", "#7d3cff"), "academics:my_online", None),
    ("quizzes", "آزمون‌ها", "check", ("#5e5ce6", "#3634a3"), "academics:my_quizzes", None),
    ("surveys", "نظرسنجی", "chat", ("#64d2ff", "#30b0c7"), "core:surveys", None),
    ("requests", "ثبت درخواست", "send", ("#ff6482", "#ff375f"), "core:requests", None),
    ("messages", "پیام‌ها", "mail", ("#64d2ff", "#0a84ff"), "core:messages", None),
    ("games", "بازی و چالش", "game", ("#ff9f0a", "#ff453a"), "games:index", None),
]

STAFF_TILES = [
    ("dashboard", "داشبورد کلان", "chart", ("#0a84ff", "#5e5ce6"), "core:dashboard", ("dashboard.founder",)),
    ("monitor", "نظارت", "eye", ("#1c1c1e", "#5e5ce6"), "core:monitor", ("monitor.all",)),
    ("tasks", "کارهای من", "tasks", ("#ff453a", "#ff2d55"), "core:tasks", None),
    ("requests", "درخواست‌ها", "inbox", ("#ff6482", "#ff375f"), "core:requests", None),
    ("messages", "پیام‌ها", "mail", ("#64d2ff", "#0a84ff"), "core:messages", None),
    ("daily_report", "گزارش روزانه", "report", ("#ffb340", "#ff9500"), "core:daily_reports",
     ("daily_report.write", "daily_report.view_all")),
    ("my_classes", "کلاس‌های من", "class", ("#40c8e0", "#0a84ff"), "academics:my_classes",
     ("students.view_own",)),
    ("attendance", "حضور و غیاب", "check", ("#30d158", "#248a3d"), "academics:attendance_pick",
     ("attendance.manage",)),
    ("homework", "تکالیف", "book", ("#34c759", "#00a86b"), "academics:homework_manage", ("homework.manage",)),
    ("grades", "مدیریت نمره‌ها", "star", ("#ffd60a", "#ff9f0a"), "academics:grades_manage", ("grades.manage",)),
    ("online", "کلاس آنلاین", "video", ("#bf5af2", "#7d3cff"), "academics:online_manage", ("online.manage",)),
    ("quizzes", "آزمون‌ساز", "check", ("#5e5ce6", "#3634a3"), "academics:quiz_manage", ("quizzes.manage",)),
    ("surveys", "نظرسنجی", "chat", ("#64d2ff", "#30b0c7"), "core:surveys", None),
    ("students", "دانش‌آموزان", "students", ("#5ac8fa", "#007aff"), "academics:students",
     ("students.view_all", "students.view_branch", "students.view_own")),
    ("counseling", "مشاوره", "heart", ("#ff6b9a", "#e8467c"), "academics:counseling", ("counseling.use",)),
    ("staff", "پرسنل", "staff", ("#ffa94d", "#ff7a00"), "core:staff", ("staff.view_all", "staff.view_branch")),
    ("classes", "کلاس‌ها", "class", ("#64d2ff", "#5e5ce6"), "academics:classes", ("classes.manage",)),
    ("branches", "شعبه‌ها", "branch", ("#8e8e93", "#48484a"), "core:branches", ("branches.manage",)),
    ("org", "چارت سازمانی", "org", ("#5856d6", "#3634a3"), "core:org_chart", ("org.view",)),
    ("finance", "امور مالی", "wallet", ("#30d158", "#0b8a4a"), "finance:dashboard",
     ("finance.view_all", "finance.view_branch")),
    ("reports", "گزارش‌ها", "report", ("#5e5ce6", "#3634a3"), "core:reports",
     ("daily_report.view_all", "notes.view_reports")),
    ("games", "بازی و چالش", "game", ("#ff9f0a", "#ff453a"), "games:index", ("games.manage",)),
    ("missing_info", "اطلاعات ناقص", "report", ("#ff9f0a", "#ff6b00"), "core:missing_info", ("dashboard.founder",)),
    ("site_inbox", "فرم‌های سایت", "inbox", ("#a2845e", "#7f6545"), "core:site_inbox", ("settings.site",)),
    ("permissions", "سطح دسترسی", "shield", ("#1c1c1e", "#48484a"), "core:permissions", ("permissions.manage",)),
    ("settings", "تنظیمات", "gear", ("#8e8e93", "#636366"), "core:site_settings", ("settings.site",)),
    ("audit", "رویدادها", "clock", ("#636366", "#3a3a3c"), "core:audit", ("audit.view", "audit.view_branch")),
]


# Folders keep busy home screens (founder, general manager) short: tiles of a folder open in a pop-up.
FOLDERS = [
    ("edu_folder", "امور آموزشی", "class", ("#34c759", "#0a84ff"),
     ["attendance", "homework", "grades", "online", "quizzes", "counseling", "classes", "my_classes", "games"]),
    ("admin_folder", "مدیریت سامانه", "gear", ("#8e8e93", "#3a3a3c"),
     ["branches", "org", "missing_info", "permissions", "settings", "site_inbox", "audit"]),
]
FOLDER_MIN_TILES = 13


def home_tiles(user):
    """Tiles for the home screen; groups into folders when there are many."""
    tiles = tiles_for(user)
    if len(tiles) < FOLDER_MIN_TILES:
        return tiles
    by_code = {t["code"]: t for t in tiles}
    out, used = [], set()
    for code, title, icon, grad, members in FOLDERS:
        kids = [by_code[m] for m in members if m in by_code]
        if len(kids) >= 2:
            used.update(k["code"] for k in kids)
            out.append({"code": code, "title": title, "icon": icon, "c1": grad[0], "c2": grad[1], "url": "",
                        "badge": sum(k["badge"] for k in kids), "children": kids})
    return [t for t in tiles if t["code"] not in used] + out


def tiles_for(user):
    if not user.is_authenticated:
        return []
    is_student = user.kind == "student"
    base = STUDENT_TILES if is_student else STAFF_TILES
    unread = dict(Notification.objects.filter(user=user, read_at__isnull=True).values_list("kind")
                  .annotate(n=Count("id")).values_list("kind", "n"))
    out = []
    for code, title, icon, grad, url, rule in base:
        if rule and not any(has(user, c) for c in rule):
            continue
        if code == "my_classes" and has(user, "classes.manage"):
            continue                        # managers use «کلاس‌ها» (all classes of their branches)
        badge = unread.get(code, 0)
        out.append({"code": code, "title": title, "icon": icon, "c1": grad[0], "c2": grad[1],
                    "url": reverse(url), "badge": badge})
    return out


def badge_payload(user):
    """JSON for /api/badges/: per app (home + folders) and the bell total."""
    from hub.launcher import badges
    total = Notification.objects.filter(user=user, read_at__isnull=True).count()
    return {"tiles": badges(user), "folders": {}, "total": total}


def notify(users, kind, title, body="", url="", exclude=None):
    """Create one notification per user (duplicates and the actor himself are skipped)."""
    if users is None:
        return
    if not isinstance(users, (list, tuple, set)) and not hasattr(users, "__iter__"):
        users = [users]
    seen, rows = set(), []
    for u in users:
        if u is None or u.pk in seen or (exclude is not None and u.pk == exclude.pk):
            continue
        seen.add(u.pk)
        rows.append(Notification(user=u, kind=kind, title=title[:160], body=body[:300], url=url))
    Notification.objects.bulk_create(rows)


def mark_seen(user, kind):
    Notification.objects.filter(user=user, kind=kind, read_at__isnull=True).update(read_at=timezone.now())
