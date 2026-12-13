"""«درخواست‌ها»: anybody on the staff sends a request (with files) to a colleague; «سپرده‌شده به من» on top (open
items, then the archive), «سپرده‌شده توسط من» in the second tab.

«نیازمند اقدام و پیگیری» (followups): everything that waits for the user, shown at the top of the home page (5 tiles
+ «بیشتر») and on its own page: open requests / tasks / referrals, manual punches to approve (managers), forms to
sign, quiz papers to grade (teachers). Items disappear by themselves when they are done.
"""
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core import recipients as R
from core.jalali import jdate, parse_jalali
from core.models import Task, User
from core.tiles import notify
from core.views_auth import audit

from .files import save_files
from .mosaic import fa, tile

OPEN = ("open", "later", "doing")
KIND_EMOJI = {"task": "📋", "request": "📨", "referral": "🧭"}


def _staff(user):
    return user.kind == "staff"


def _task_tile(t, to_me=True):
    who = t.assigned_by if to_me else t.assignee
    color = {"open": "red", "later": "orange", "doing": "blue", "done": "green", "cancelled": "slate"}[t.status]
    label = t.get_kind_display() + (" · فوری" if t.priority == "urgent" else " · مهم" if t.priority == "high" else "")
    foot = (f"مهلت {jdate(t.due_date)}" if t.due_date and t.status in OPEN else t.get_status_display())
    return tile(reverse("hub:task", args=[t.pk]), t.title, KIND_EMOJI.get(t.kind, "📋"), color, label,
                ("از " if to_me else "برای ") + who.display_name, foot=foot, extra=jdate(t.created_at),
                state="good" if t.status == "done" else ("late" if t.due_date and t.due_date < timezone.localdate()
                                                         and t.status in OPEN else "today" if t.status == "open" else "ok"),
                done=t.status == "done", dot=t.status == "open" and to_me, urgent=t.priority == "urgent" and t.status in OPEN)


# ----------------------------------------------------------------------------- follow-ups
def followups(user):
    """Every tile that waits for this user, most urgent first. Nothing may be missed:
    1 orders: open tasks / requests / referrals given to me, unread circulars, unread messages from my superiors
    2 approvals: manual punches of my team, forms waiting for my signature
    3 teaching: quiz papers and homework answers to check, today's attendance not yet taken
    4 my own duties: today's daily report, overdue library / lab loans, today's counselling appointments
    5 desks: website forms (registration, login help, suggestions), library / lab requests
    6 follow-up of what I gave: overdue tasks I assigned to others
    Items disappear by themselves when they are done."""
    if not _staff(user):
        return []
    from django.db.models import Count
    from .launcher import is_manager
    from .mosaic import when
    out = []
    now = timezone.now()
    today = timezone.localdate()
    add = lambda pri, at, t: out.append((pri, at or now, t))  # noqa: E731

    # ---- 1. orders from above
    for t in Task.objects.filter(assignee=user, status__in=OPEN).select_related("assigned_by")[:200]:
        add(0 if t.priority == "urgent" else 1, t.created_at, _task_tile(t))
    from .models import CircularRecipient
    for r in (CircularRecipient.objects.filter(user=user, read_at__isnull=True).select_related("circular__sender")
              .order_by("-circular__created_at")[:50]):
        c = r.circular
        add(1, c.created_at, tile(reverse("hub:circular", args=[c.pk]), c.title, "📜", "violet",
                                  f"بخشنامه‌ی {fa(c.number)} · خوانده نشده", f"از {c.sender.display_name}",
                                  foot=when(c.created_at), state="today", dot=True))
    from core.models import MessageRecipient
    from .scope import superiors
    boss_ids = set(superiors(user).values_list("pk", flat=True))
    if boss_ids:
        for r in (MessageRecipient.objects.filter(user=user, read_at__isnull=True, message__sender_id__in=boss_ids)
                  .select_related("message__sender").order_by("-message__created_at")[:30]):
            m = r.message
            add(1, m.created_at, tile(reverse("hub:message", args=[m.pk]), m.subject, "💬", "blue",
                                      "پیام خوانده‌نشده", f"از {m.sender.display_name}", foot=when(m.created_at),
                                      state="today", dot=True))

    # ---- 2. approvals
    if is_manager(user) or user.is_superuser:
        from .models import StaffPunch
        from .views_punch import _team_users
        from .archive import jtext
        for p in StaffPunch.objects.filter(user__in=_team_users(user), status="pending").select_related("user")[:100]:
            add(1, p.at, tile(reverse("hub:punch_report") + "?day=" + jtext(timezone.localtime(p.at).date()),
                              p.user.display_name, "⏱️", "orange", f"ثبت دستی {p.get_kind_display()}",
                              f"ساعت {timezone.localtime(p.at):%H:%M} · {jdate(p.at)}", foot="منتظر تأیید شما",
                              state="today"))
    try:
        from workflow import engine as E
        from .launcher import workflow_on
        for s in (E.waiting_for(user)[:100] if workflow_on() else []):
            add(1, s.created_at, tile(reverse("workflow:detail", args=[s.pk]), s.template.title, "✍️", "violet",
                                      "فرم منتظر اقدام شما", s.filled_by.display_name if not s.anonymous else "",
                                      foot=jdate(s.created_at), state="today"))
    except Exception:                                   # forms are optional; never break the home page
        pass

    # ---- 3. teaching
    from academics.models import AttendanceSession, HomeworkSubmission, QuizAttempt
    waiting = (QuizAttempt.objects.filter(quiz__created_by=user, submitted_at__isnull=False, graded_at__isnull=True,
                                          quiz__kind="essay")
               .values("quiz_id", "quiz__title").annotate(n=Count("pk")).order_by())
    for w in waiting:
        add(1, now, tile(reverse("hub:grading_quiz", args=[w["quiz_id"]]), w["quiz__title"], "📝", "indigo",
                         "برگه‌های منتظر تصحیح", f"{fa(w['n'])} برگه", count=w["n"], state="today"))
    hw = (HomeworkSubmission.objects.filter(homework__created_by=user, status="done", answered_at__isnull=False)
          .values("homework_id", "homework__title").annotate(n=Count("pk")).order_by())
    for w in hw:
        add(2, now, tile(reverse("academics:homework_detail", args=[w["homework_id"]]), w["homework__title"], "📚",
                         "teal", "پاسخ‌های تکلیف منتظر بررسی", f"{fa(w['n'])} پاسخ", count=w["n"], state="today"))
    from .launcher import is_teacher
    if is_teacher(user) and today.weekday() not in (3, 4):          # Thursday / Friday: no classes
        from academics.holidays import is_day_off
        from .scope import my_class_ids
        ids = my_class_ids(user)
        if ids and not is_day_off(today):
            from academics.models import SchoolClass
            done = set(AttendanceSession.objects.filter(school_class_id__in=ids, date=today,
                                                        submitted_at__isnull=False).values_list("school_class_id", flat=True))
            st = getattr(user, "staff", None)
            homeroom = set(SchoolClass.objects.filter(pk__in=ids, homeroom_teacher=st).values_list("pk", flat=True)) \
                if st else set()
            for c in SchoolClass.objects.filter(pk__in=(homeroom or set(ids)) - done).select_related("grade"):
                add(2, now, tile(reverse("academics:attendance_take", args=[c.pk]), f"{c.grade} {c.name}", "🙋",
                                 "orange", "حضور و غیاب امروز ثبت نشده", jdate(today, "long"), state="today"))

    # ---- 4. my own duties
    from core.permissions import has
    from core.models import DailyReport
    if has(user, "daily_report.write") and today.weekday() != 4 and \
            not DailyReport.objects.filter(author=user, date=today).exists():
        add(3, now, tile(reverse("core:daily_reports"), "گزارش روزانه‌ی امروز", "🗒️", "amber", "هنوز ننوشته‌اید",
                         jdate(today, "long"), state="today"))
    from library.models import Loan
    for ln in Loan.objects.filter(user=user, status="out", due_date__lt=today).select_related("item")[:20]:
        ns = "library" if ln.kind == "book" else "lab"
        add(2, now, tile(reverse(f"{ns}:mine"), ln.item.title if hasattr(ln.item, "title") else str(ln.item), "⏰",
                         "red", "مهلت امانت گذشته", f"باید {jdate(ln.due_date)} برمی‌گشت", state="late"))
    from .launcher import is_counselor
    if is_counselor(user):
        from .views_counsel import upcoming
        for se in upcoming(user, hours=12):
            if se.date != today:
                continue
            add(1, se.starts_at, tile(reverse("hub:counsel_student", args=[se.case.student_id]) if se.case_id
                                      else reverse("hub:counsel_week"),
                                      se.case.student.full_name if se.case_id else se.label, "💗", "pink",
                                      "جلسه‌ی مشاوره‌ی امروز", se.label, foot=when(se.starts_at), state="today"))

    # ---- 5. desks
    if user.is_superuser or has(user, "settings.site"):
        from core.models import LoginHelpRequest, RegistrationInquiry, Suggestion
        n_site = (RegistrationInquiry.objects.filter(is_handled=False).count() +
                  LoginHelpRequest.objects.filter(is_handled=False).count() + Suggestion.objects.filter(is_read=False).count())
        if n_site:
            add(2, now, tile(reverse("core:site_inbox"), "فرم‌های سایت", "📮", "amber", "رسیدگی نشده",
                             "ثبت‌نام، مشکل ورود، پیشنهادها", count=n_site, state="today"))
    from library.views import can_manage
    for kind, ns, title in (("book", "library", "درخواست امانت کتاب"), ("aid", "lab", "درخواست وسیله‌ی آزمایشگاه")):
        if can_manage(user, kind):
            n = Loan.objects.filter(kind=kind, status="requested").count()
            if n:
                add(2, now, tile(reverse(f"{ns}:desk"), title, "📚" if kind == "book" else "🔬", "orange",
                                 "منتظر تحویل", f"{fa(n)} درخواست", count=n, state="today"))

    # ---- 6. follow-up of what I gave to others
    for t in (Task.objects.filter(assigned_by=user, status__in=OPEN, due_date__lt=today).exclude(assignee=user)
              .select_related("assignee")[:30]):
        add(3, t.created_at, _task_tile(t, False))

    out.sort(key=lambda x: (x[0], -x[1].timestamp()))
    return [x[2] for x in out]


@login_required
def followups_page(request):
    if not _staff(request.user):
        raise PermissionDenied
    return render(request, "hub/followups.html", {"tiles": followups(request.user),
                                                  "bar_title": "نیازمند اقدام و پیگیری", "back_url": "/"})


# ----------------------------------------------------------------------------- requests app
@login_required
def requests_home(request):
    u = request.user
    if not _staff(u):                    # old link of the first version: students / parents → their messages
        return redirect("hub:messages")
    from .archive import archive, today_block
    from .launcher import uses_tasks
    n_to = Task.objects.filter(assignee=u, status__in=OPEN).count()
    n_by = Task.objects.filter(assigned_by=u, status__in=OPEN).count()
    box = request.GET.get("box")
    if box not in ("to", "by"):                       # entry page: two tiles + «درخواست جدید»
        cats = [tile(reverse("hub:requests") + "?box=to", "کارهای سپرده‌شده به من", "📥", "blue", "",
                     f"{fa(n_to)} کار باز" if n_to else "کار بازی ندارید ✓", count=n_to),
                tile(reverse("hub:requests") + "?box=by", "کارهای سپرده‌شده توسط من", "📤", "green", "",
                     f"{fa(n_by)} کار در جریان" if n_by else "همه تعیین تکلیف شده‌اند", count=n_by)]
        return render(request, "hub/requests_home.html", {
            "entry": True, "cats": cats, "can_assign": uses_tasks(u), "bar_title": "درخواست‌ها", "back_url": "/"})
    if box == "to":
        base = Task.objects.filter(assignee=u).select_related("assigned_by", "assignee")
        open_tiles = [_task_tile(t) for t in base.filter(status__in=OPEN).order_by("-priority", "-created_at")[:200]]
        make = lambda t: _task_tile(t, True)  # noqa: E731
        title = "کارهای جاری (منتظر اقدام من)"
    else:
        base = Task.objects.filter(assigned_by=u).select_related("assigned_by", "assignee")
        open_tiles = [_task_tile(t, False) for t in base.filter(status__in=OPEN).order_by("-created_at")[:200]]
        make = lambda t: _task_tile(t, False)  # noqa: E731
        title = "کارهای جاری (هنوز تعیین تکلیف نشده)"
    top = today_block(request, open_tiles, title=title, empty="کار بازی نیست ✓")
    arc = archive(request, base.exclude(status__in=OPEN).order_by("-created_at"), "created_at", make,
                  title="بایگانی کارهای قبلی", empty="در این بازه کاری بسته نشده.")
    return render(request, "hub/requests_home.html", {
        "box": box, "top": top, "arc": arc, "can_assign": uses_tasks(u), "n_to": n_to, "n_by": n_by,
        "bar_title": "کارهای سپرده‌شده به من" if box == "to" else "کارهای سپرده‌شده توسط من",
        "back_url": reverse("hub:requests")})


@login_required
def request_new(request):
    u = request.user
    if not _staff(u):
        raise PermissionDenied
    from .scope import message_reach
    from .views_tasks import _picker
    allowed = message_reach(u).filter(kind="staff").exclude(pk=u.pk)
    error = None
    if request.method == "POST":
        users, keys, ids = R.resolve(request, allowed)
        title = request.POST.get("title", "").strip()[:160]
        if not users:
            error = "گیرنده‌ی درخواست را انتخاب کنید."
        elif not title:
            messages.error(request, "موضوع درخواست را بنویسید.")
        else:
            gkey = uuid.uuid4().hex if len(users) > 1 else ""
            label = R.describe(keys, ids, R.group_options(u, allowed, students=False)) if gkey else ""
            with transaction.atomic():
                made = [Task.objects.create(kind="request", title=title,
                                            description=request.POST.get("description", "")[:4000],
                                            due_date=parse_jalali(request.POST.get("due")),
                                            priority=request.POST.get("priority") or "low", assignee=x,
                                            assigned_by=u, group_key=gkey, group_label=label) for x in users]
                bad = save_files(request, made, "task")
            for t in made:
                notify(t.assignee, "tasks", f"درخواست جدید: {t.title}", f"از طرف {u.display_name}",
                       reverse("hub:task", args=[t.pk]))
            audit(request, "request_created", f"{title} → {label or made[0].assignee.display_name}")
            messages.success(request, f"درخواست برای {len(made)} نفر فرستاده شد.")
            if bad:
                messages.warning(request, "فایل پیوست نشد: " + bad)
            return redirect(reverse("hub:requests") + "?box=by")
    return render(request, "hub/task_new.html", {
        "bar_title": "ثبت درخواست", "form_title": "ثبت درخواست جدید", "title_label": "موضوع درخواست",
        "form_sub": "گیرنده را انتخاب کنید؛ درخواست در «نیازمند اقدام و پیگیری» او دیده می‌شود.",
        **_picker(request, allowed, error), "back_url": reverse("hub:requests")})


@login_required
def refer_student(request, pk):
    """A teacher / manager → the branch counsellor(s): a referral in the counsellor's desk, with a notification.
    The referrer later sees only the status («ارجاع‌های من»), never the counsellor's notes."""
    from academics.models import Student
    from .views_counsel import _referable, counselors_of
    s = get_object_or_404(Student.objects.select_related("school_class__grade", "branch"), pk=pk)
    back = request.POST.get("next") or reverse("hub:counsel_refer")
    if request.method != "POST" or not _referable(request.user).filter(pk=s.pk).exists():
        raise PermissionDenied
    counselors = [c for c in counselors_of(s.branch_id) if c.pk != request.user.pk]
    if not counselors:
        messages.error(request, "برای این شعبه مشاوری تعریف نشده است.")
        return redirect(back)
    note = request.POST.get("note", "").strip()[:2000]
    if not note:
        messages.error(request, "دلیل ارجاع را در یکی دو جمله بنویسید تا مشاور بداند موضوع چیست.")
        return redirect(back)
    if Task.objects.filter(kind="referral", student=s, assigned_by=request.user,
                           status__in=["open", "later", "doing"]).exists():
        messages.info(request, f"{s.full_name} را قبلاً ارجاع داده‌اید و هنوز در دست بررسی است.")
        return redirect(back)
    urgent = request.POST.get("priority") == "urgent"
    title = f"ارجاع دانش‌آموز: {s.full_name}" + (f" ({s.school_class.grade} {s.school_class.name})" if s.school_class_id else "")
    for c in counselors:
        Task.objects.create(kind="referral", student=s, assignee=c, assigned_by=request.user,
                            priority="urgent" if urgent else "high", title=title, description=note)
        notify(c, "counseling", ("ارجاع فوری به مشاور" if urgent else "ارجاع به مشاور") + f" — {s.full_name}",
               f"از {request.user.display_name}: {note[:120]}", reverse("hub:counsel_student", args=[s.pk]))
    audit(request, "student_referred", s.full_name)
    messages.success(request, f"{s.full_name} به مشاور ارجاع داده شد. وضعیت آن را در «ارجاع‌های من» می‌بینید.")
    return redirect(back)
