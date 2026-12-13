"""Dashboard figures for the staff home page, always limited to what the person may see: the founder / general manager
see every unit (and a row per unit), a unit manager sees the own unit, a teacher sees the own classes."""
from django.db.models import Count, F, Q, Sum
from django.urls import reverse
from django.utils import timezone

from academics.models import AttendanceRecord, AttendanceSession, SchoolClass, Student
from core.jalali import fa
from core.models import Branch, Notification, RegistrationInquiry, StaffRole
from core.permissions import has, user_branch_ids

from .launcher import is_manager, is_teacher


def _units(user):
    from workflow.engine import is_top
    return None if is_top(user) else user_branch_ids(user)


def _money(n):
    return f"{fa(f'{int(n / 10):,}'.replace(',', '٬'))} تومان" if n else "۰"


def unit_figures(branch_ids, user, today):
    studs = Student.objects.filter(status="active")
    classes = SchoolClass.objects.filter(is_active=True)
    roles = StaffRole.objects.filter(staff__is_active=True)
    if branch_ids is not None:
        studs, classes = studs.filter(branch_id__in=branch_ids), classes.filter(branch_id__in=branch_ids)
        roles = roles.filter(branch_id__in=branch_ids)
    n_students = studs.count()
    teachers = roles.filter(role__is_teacher=True).values("staff").distinct().count()
    staff = roles.values("staff").distinct().count()
    cls = classes.annotate(n=Count("students", filter=Q(students__status="active")))
    free = sum(max(0, (c.capacity or 0) - c.n) for c in cls if c.capacity)
    recs = AttendanceRecord.objects.filter(session__date=today)
    if branch_ids is not None:
        recs = recs.filter(session__school_class__branch_id__in=branch_ids)
    total = recs.count()
    present = recs.filter(status__in=("present", "late")).count()
    taken = AttendanceSession.objects.filter(date=today, school_class__in=classes).values("school_class").distinct().count()
    su = user.is_superuser
    can_students = su or has(user, "students.view_all") or has(user, "students.view_branch")
    can_staff = su or has(user, "staff.view_all") or has(user, "staff.view_branch")
    can_classes = su or has(user, "classes.manage")
    out = [   # a figure links to its page only for people who may open that page
        {"label": "دانش‌آموز فعال", "value": fa(n_students), "emoji": "🎒", "url": reverse("academics:students") if can_students else ""},
        {"label": "معلم و دبیر", "value": fa(teachers), "emoji": "🧑‍🏫", "url": reverse("core:staff") if can_staff else ""},
        {"label": "کل کارکنان", "value": fa(staff), "emoji": "👥", "url": reverse("core:staff") if can_staff else ""},
        {"label": "کلاس فعال", "value": fa(len(cls)), "emoji": "🏫", "sub": f"ظرفیت خالی: {fa(free)}" if free else "",
         "url": reverse("academics:classes") if can_classes else ""},
        {"label": "حضور امروز", "value": f"{fa(round(100 * present / total))}٪" if total else "—", "emoji": "🙋",
         "sub": f"{fa(total - present)} غایب · ثبت در {fa(taken)} از {fa(len(cls))} کلاس",
         "url": reverse("hub:monitor") if su or is_manager(user) else "",
         "state": "warn" if total and present / total < 0.9 else ""},
    ]
    if has(user, "finance.view_all") or has(user, "finance.view_branch") or user.is_superuser:
        from finance.models import Payment, TuitionCharge
        ch = TuitionCharge.objects.filter(student__in=studs)
        charged = ch.aggregate(s=Sum(F("amount") - F("discount")))["s"] or 0
        paid = Payment.objects.filter(student__in=studs).aggregate(s=Sum("amount"))["s"] or 0
        month = Payment.objects.filter(student__in=studs, date__gte=today.replace(day=1)).aggregate(s=Sum("amount"))["s"] or 0
        out.append({"label": "دریافتی این ماه", "value": _money(month), "emoji": "💰", "url": reverse("finance:dashboard")})
        out.append({"label": "مانده‌ی شهریه‌ها", "value": _money(max(0, charged - paid)), "emoji": "🧾",
                    "url": reverse("finance:students"), "state": "warn" if charged > paid else ""})
    return out


def figures(user):
    today = timezone.localdate()
    units = _units(user)
    figs = unit_figures(units, user, today)
    if units is None:
        n_inq = RegistrationInquiry.objects.filter(created_at__date__gte=today.replace(day=1)).count()
        figs.append({"label": "درخواست ثبت‌نام این ماه", "value": fa(n_inq), "emoji": "📝",
                     "url": reverse("core:site_inbox") if user.is_superuser or has(user, "settings.site") else ""})
    return figs


def per_unit(user):
    """founder: one row per unit for comparison (دبستان، دبیرستان، زبان)"""
    if _units(user) is not None:
        return []
    today = timezone.localdate()
    rows = []
    for b in Branch.objects.all():
        f = {x["label"]: x for x in unit_figures([b.pk], user, today)}
        rows.append({"b": b, "students": f["دانش‌آموز فعال"]["value"], "teachers": f["معلم و دبیر"]["value"],
                     "classes": f["کلاس فعال"]["value"], "attendance": f["حضور امروز"]["value"],
                     "debt": f.get("مانده‌ی شهریه‌ها", {}).get("value", "")})
    return rows


def waiting(user):
    """things waiting for this person, each with a link"""
    out = []
    from workflow.engine import waiting_for
    from .launcher import workflow_on
    n = len(waiting_for(user)) if workflow_on() else 0
    if n:
        out.append(("✍️", f"{fa(n)} فرم منتظر تأیید شما", reverse("workflow:inbox")))
    from core.models import Task
    t = Task.objects.filter(assignee=user, status="open").count()
    if t:
        out.append(("📋", f"{fa(t)} کار جدید به شما سپرده شده", reverse("hub:my_tasks")))
    from core.models import MessageRecipient
    m = MessageRecipient.objects.filter(user=user, read_at__isnull=True).count()
    if m:
        out.append(("💬", f"{fa(m)} پیام نخوانده", reverse("hub:inbox")))
    if is_manager(user):
        from .models import StaffPunch
        p = StaffPunch.objects.filter(status="pending").count() if _units(user) is None else StaffPunch.objects.filter(
            status="pending", branch_id__in=user_branch_ids(user)).count()
        if p:
            out.append(("⏱️", f"{fa(p)} ورود/خروج دستی منتظر تأیید", reverse("hub:punch_report")))
    if is_teacher(user):
        from academics.models import AttendanceSession as S
        from hub.scope import my_class_ids
        ids = my_class_ids(user)
        done = set(S.objects.filter(date=timezone.localdate(), school_class_id__in=ids).values_list("school_class_id", flat=True))
        left = [i for i in ids if i not in done]
        from academics.holidays import is_day_off
        if left and not is_day_off(timezone.localdate()):
            out.append(("🙋", f"حضور و غیاب امروز {fa(len(left))} کلاس هنوز ثبت نشده", reverse("academics:attendance_pick")))
        from academics.views_quiz import annotated_quizzes
        from academics.models import Quiz
        g = sum(1 for q in annotated_quizzes(Quiz.objects.filter(created_by=user, closes_at__lt=timezone.now()))
                if q.kind == "essay" and q.n_ungraded)
        if g:
            out.append(("✔️", f"{fa(g)} آزمون منتظر تصحیح", reverse("hub:grading")))
    if has(user, "library.manage"):
        from library.models import Loan
        late = Loan.objects.filter(kind="book", status="out", due_date__lt=timezone.localdate()).count()
        if late:
            out.append(("📚", f"{fa(late)} کتاب با دیرکرد", reverse("library:desk") + "?t=late"))
    return out
