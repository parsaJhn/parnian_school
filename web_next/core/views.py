"""Core screens: home tiles, notifications, profile, tasks, requests, messages, reports, staff, branches, org chart,
permissions, site settings, inboxes, founder dashboard, audit."""
from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import org
from .forms import (BranchForm, ContactLinkFormSet, DailyReportForm, MessageForm, OrgRoleForm, ReportingRuleForm,
                    SiteSettingsForm, StaffForm, StaffInfoForm, StaffRoleFormSet, TaskForm)
from .jalali import to_jalali
from .models import (AuditLog, Branch, DailyReport, LoginHelpRequest, Message, MessageRecipient, Notification, OrgRole,
                     RegistrationInquiry, ReportingRule, Request, RolePermission, SiteSettings, SmsMessage, Staff,
                     StaffRole, Suggestion, Task, TaskComment, User, UserPermissionOverride)
from .permissions import (CATALOG, has, require, staff_of, user_branch_ids, user_perms, visible_staff,
                          visible_students)
from .sms import send_sms
from .tiles import badge_payload, home_tiles, mark_seen, notify
from .views_auth import audit


# ----------------------------------------------------------------------------- home
@login_required
def home(request):
    from hub.launcher import home_apps
    from hub.views_punch import today_punches
    user = request.user
    from hub.launcher import GROUP_FROM, grouped
    tiles = home_apps(user)
    ctx = {"tiles": tiles, "today": timezone.localdate(), "sections": None}
    if user.kind == "staff":                                  # «نیازمند اقدام و پیگیری»: 5 on the home page + «بیشتر»
        from hub.views_requests import followups
        fu = followups(user)
        ctx["follow"], ctx["follow_n"] = fu[:5], len(fu)
    if user.kind == "staff" and len(tiles) >= GROUP_FROM:
        ctx["sections"] = grouped(user, tiles)          # the mosaic home, in groups
    if user.kind == "staff" and not user.is_superuser:
        ctx["punch_today"] = today_punches(user)
    from hub.launcher import is_counselor
    if user.kind == "staff" and is_counselor(user):
        from hub.views_school import upcoming_appointments
        ctx["appts"] = upcoming_appointments(user)
    from hub.today import student_today
    if user.kind == "student":
        ctx["days"] = [d for d in [student_today(getattr(user, "student", None))] if d]
    if user.kind == "parent":
        from hub.views_parent import children
        ctx["kids"] = children(user)
        ctx["days"] = [d for d in (student_today(k, for_parent=True) for k in ctx["kids"]) if d]
    return render(request, "core/home.html", ctx)


@login_required
def api_badges(request):
    return JsonResponse(badge_payload(request.user))


@login_required
def notifications(request):
    """Bell list. Items stay «new» until opened (or «mark all read»)."""
    if request.method == "POST":
        Notification.objects.filter(user=request.user, read_at__isnull=True).update(read_at=timezone.now())
        return redirect("core:notifications")
    qs = Notification.objects.filter(user=request.user)
    show = request.GET.get("show", "new" if qs.filter(read_at__isnull=True).exists() else "all")
    if show == "new":
        qs = qs.filter(read_at__isnull=True)
    return render(request, "core/notifications.html", {"items": qs[:150], "show": show})


@login_required
def notification_open(request, pk):
    n = get_object_or_404(Notification, pk=pk, user=request.user)
    if not n.read_at:
        n.read_at = timezone.now()
        n.save(update_fields=["read_at"])
    url = n.url if n.url.startswith("/") and not n.url.startswith("//") else ""
    if not url:
        from .tiles import STAFF_TILES, STUDENT_TILES
        from django.urls import reverse
        for code, _t, _i, _g, name, _r in (STUDENT_TILES if request.user.kind == "student" else STAFF_TILES):
            if code == n.kind:
                url = reverse(name)
                break
    return redirect(url or "core:notifications")


@login_required
def profile(request):
    user = request.user
    me = staff_of(user)
    return render(request, "core/profile.html", {"student": getattr(user, "student", None),
                                                 "staff": me, "can_edit_me": bool(me and staff_edit_level(user, me))})


def staff_edit_level(viewer, s):
    """Who may change a staff member's details (owner's rule, 1405-09-18):
    "full"   — general manager / founder (staff.edit): everybody, everything (roles too) → «ویرایش»
    "branch" — a branch manager: the people of their own branch(es), personal / contact details
    "self"   — anyone else: only their own contact details
    None     — no editing. Students never edit anything."""
    if not viewer.is_authenticated or viewer.kind == "student" or s is None:
        return None
    if viewer.is_superuser or has(viewer, "staff.edit"):
        return "full"
    me = staff_of(viewer)
    roles = set(StaffRole.objects.filter(staff__user=viewer).values_list("role__code", flat=True))
    if "branch_manager" in roles:
        theirs = set(s.roles.values_list("role__code", flat=True))
        if (me and me.pk == s.pk) or (s.roles.filter(branch_id__in=user_branch_ids(viewer)).exists()
                                      and not theirs & {"founder", "general_manager"}):
            return "branch"
    if me and me.pk == s.pk:
        return "self"
    return None


@login_required
def staff_info(request, pk):
    s = get_object_or_404(Staff, pk=pk)
    level = staff_edit_level(request.user, s)
    if level is None:
        raise PermissionDenied
    if level == "full" and staff_of(request.user) != s:
        return redirect("core:staff_edit", pk=s.pk)
    level = "branch" if level == "full" else level
    form = StaffInfoForm(request.POST or None, instance=s, level=level)
    mine = staff_of(request.user) == s
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            s = form.save()
            _ensure_user(s)
        audit(request, "staff_info_saved", s.full_name + (" (خودش)" if mine else ""))
        messages.success(request, "اطلاعات ذخیره شد.")
        return redirect("core:profile" if mine else "core:staff_detail", **({} if mine else {"pk": s.pk}))
    back = reverse("core:profile") if mine else reverse("core:staff_detail", args=[s.pk])
    return render(request, "core/staff_info_form.html", {"form": form, "s": s, "mine": mine, "level": level,
                                                         "back_url": back, "bar_title": "ویرایش اطلاعات"})


# ----------------------------------------------------------------------------- tasks
def _assignable(user):
    if has(user, "staff.view_all") or user.is_superuser:
        qs = Staff.objects.filter(is_active=True, user__isnull=False)
    else:
        me = staff_of(user)
        subs = org.subordinates_of(me) if me else []
        qs = Staff.objects.filter(pk__in=[s.pk for s in subs], user__isnull=False)
    from hub.launcher import uses_tasks                  # teachers do not use «کارهای من»
    users = User.objects.filter(staff__in=qs).exclude(pk=user.pk)
    return users.filter(pk__in=[u.pk for u in users if uses_tasks(u)]).order_by("last_name")


def picker_ctx(user, allowed, request=None, students=False, classes=None, title=None, error=None):
    """Context for templates/_recipients.html."""
    from . import recipients
    # superiors first, then colleagues (never cut off: the founder was hidden behind hundreds of parents),
    # then students / parents
    from hub.scope import superiors
    base = allowed.select_related("staff", "student")
    sup_ids = set(superiors(user).values_list("pk", flat=True)) if user.kind == "staff" else set()
    staff = list(base.filter(kind="staff").order_by("last_name", "first_name"))
    staff.sort(key=lambda u: u.pk not in sup_ids)
    others = list(base.exclude(kind="staff").prefetch_related("children_links__student__school_class__grade")
                  .order_by("kind", "last_name", "first_name")[:3000])
    people = staff + others
    for u in people:
        sf, st = getattr(u, "staff", None), getattr(u, "student", None)
        u.rc_name = u.display_name
        u.rc_sub = (sf.title if sf else "") or (f"{st.grade} {st.school_class.name if st.school_class else ''}" if st else "")
        if u.kind == "parent":                 # a parent: «مادرِ علی رضایی · هفتم الف» (some have only a first name)
            links = list(u.children_links.all())
            if links:
                k = links[0]
                rel = k.get_relation_display()
                kid = k.student
                u.rc_sub = f"{rel} {kid.full_name}" + (f" · {kid.school_class.grade} {kid.school_class.name}"
                                                       if kid.school_class_id else "") +                     (f" و {len(links) - 1} فرزند دیگر" if len(links) > 1 else "")
                if not u.last_name:
                    u.rc_name = f"{u.first_name} ({rel} {kid.full_name})"
    post = request.POST if request is not None and request.method == "POST" else None
    tree = recipients.group_tree(user, allowed, students=students, classes=classes)
    return {"rc_groups": recipients.group_options(user, allowed, students=students, classes=classes), "rc_tree": tree,
            "rc_many": len(tree["branches"]) > 1,
            "rc_people": people, "rc_title": title,
            "rc_keys": post.getlist("grp") if post else [],
            "rc_ids": [int(i) for i in post.getlist("who") if i.isdigit()] if post else [], "rc_error": error}


def _group_rows(qs):
    """«سپرده‌شده توسط من»: one row per group task with progress, single tasks as they are."""
    rows, index = [], {}
    for t in qs:
        if t.group_key:
            r = index.get(t.group_key)
            if r is None:
                r = index[t.group_key] = {"t": t, "n": 0, "done": 0, "group": True}
                rows.append(r)
            r["n"] += 1
            r["done"] += t.status == "done"
        else:
            rows.append({"t": t, "n": 1, "done": int(t.status == "done"), "group": False})
    for r in rows:
        r["pct"] = round(100 * r["done"] / r["n"]) if r["n"] else 0
    return rows


@login_required
def tasks(request):
    import uuid
    from . import recipients
    mark_seen(request.user, "tasks")
    tab = request.GET.get("tab", "mine")
    can_assign = has(request.user, "tasks.assign")
    form, rc, rc_error = None, {}, None
    if can_assign:
        allowed = _assignable(request.user)
        form = TaskForm(request.POST or None)
        if request.method == "POST":
            users, keys, ids = recipients.resolve(request, allowed)
            if not users:
                rc_error = "حداقل یک گروه یا یک نفر را انتخاب کنید."
            if form.is_valid() and users:
                options = recipients.group_options(request.user, allowed)
                gkey = uuid.uuid4().hex if len(users) > 1 else ""
                label = recipients.describe(keys, ids, options) if gkey else ""
                with transaction.atomic():
                    made = []
                    cd = form.cleaned_data
                    for u in users:
                        made.append(Task.objects.create(
                            title=cd["title"], description=cd.get("description", ""), due_date=cd.get("due_date"),
                            priority=cd.get("priority") or "low", assignee=u, assigned_by=request.user,
                            group_key=gkey, group_label=label))
                for t in made:
                    notify(t.assignee, "tasks", f"کار جدید: {t.title}", f"از طرف {request.user.display_name}",
                           f"/tasks/{t.pk}/")
                audit(request, "task_created", f"{made[0].title} → {label or made[0].assignee.display_name}")
                messages.success(request, f"کار برای {len(made)} نفر ثبت و اطلاع داده شد.")
                return redirect("/tasks/?tab=given")
        rc = picker_ctx(request.user, allowed, request, title="انجام‌دهنده(ها)", error=rc_error)
    group = request.GET.get("group")
    if tab == "given":
        qs = Task.objects.filter(assigned_by=request.user)
        if group:
            qs = qs.filter(group_key=group)
    elif tab == "all" and has(request.user, "dashboard.founder"):
        qs = Task.objects.all()
    else:
        tab, qs = "mine", Task.objects.filter(assignee=request.user)
    qs = qs.select_related("assignee", "assigned_by")[:300]
    rows = _group_rows(qs) if tab == "given" and not group else \
        [{"t": t, "n": 1, "done": int(t.status == "done"), "group": False, "pct": 0} for t in qs]
    return render(request, "core/tasks.html", {"rows": rows, "tab": tab, "form": form, "can_assign": can_assign,
                                               "today": timezone.localdate(), "group": group,
                                               "open_dialog": request.method == "POST", **rc})


@login_required
def task_detail(request, pk):
    t = get_object_or_404(Task.objects.select_related("assignee", "assigned_by"), pk=pk)
    if request.user not in (t.assignee, t.assigned_by) and not has(request.user, "dashboard.founder"):
        raise PermissionDenied
    if request.method == "POST":
        if request.POST.get("status") in dict(Task.STATUSES):
            t.status = request.POST["status"]
            t.done_at = timezone.now() if t.status == "done" else None
            t.save()
            other = t.assigned_by if request.user == t.assignee else t.assignee
            notify(other, "tasks", f"وضعیت «{t.title}»: {t.get_status_display()}", "", f"/tasks/{t.pk}/")
        if request.POST.get("comment"):
            TaskComment.objects.create(task=t, author=request.user, body=request.POST["comment"][:2000])
            other = t.assigned_by if request.user == t.assignee else t.assignee
            notify(other, "tasks", f"پیام جدید در «{t.title}»", request.POST["comment"][:100], f"/tasks/{t.pk}/")
        return redirect("core:task_detail", pk=pk)
    return render(request, "core/task_detail.html", {"t": t, "statuses": Task.STATUSES})


# ----------------------------------------------------------------------------- requests
def request_recipients(user):
    """Student: own teachers + branch manager + branch counsellor. Staff: their managers (+ founder)."""
    out = []
    st = getattr(user, "student", None)
    if user.kind == "student" and st:
        teachers = set()
        if st.school_class_id:
            from academics.models import TeachingAssignment
            for ta in TeachingAssignment.objects.filter(school_class_id=st.school_class_id).select_related("teacher__user"):
                teachers.add((ta.teacher, ta.subject))
            if st.school_class and st.school_class.homeroom_teacher:
                teachers.add((st.school_class.homeroom_teacher, ""))
        for t, subj in teachers:
            if t.user_id:
                out.append((t.user, f"{_title(t)} {t.last_name} — {t.title}{' ' + subj if subj else ''}"))
        from .models import StaffRole
        for sr in StaffRole.objects.filter(branch_id=st.branch_id, role__code__in=["branch_manager", "counselor"]) \
                .select_related("staff__user", "role"):
            if sr.staff.user_id:
                out.append((sr.staff.user, f"{_title(sr.staff)} {sr.staff.last_name} — {sr.role.name}"))
    else:
        sf = staff_of(user)
        if sf:
            for l in org.managers_of(sf):
                if l["staff"] and l["staff"].user_id:
                    out.append((l["staff"].user, f"{l['staff'].full_name} — {l['role']}"))
    seen, uniq = set(), []
    for u, label in out:
        if u.pk not in seen and u.pk != user.pk:
            seen.add(u.pk)
            uniq.append((u, label))
    return uniq


def _title(staff):
    return "آقای" if staff.gender == "M" else "خانم"


@login_required
def requests_view(request):
    mark_seen(request.user, "requests")
    recips = request_recipients(request.user)
    if request.method == "POST" and request.POST.get("recipient"):
        allowed = {str(u.pk): u for u, _ in recips}
        to = allowed.get(request.POST["recipient"])
        body = (request.POST.get("body") or "").strip()
        if not to or not body:
            messages.error(request, "گیرنده و متن درخواست را کامل کنید.")
        else:
            r = Request.objects.create(sender=request.user, recipient=to, body=body[:3000])
            notify(to, "requests", f"درخواست جدید از {request.user.display_name}", body[:120], f"/requests/{r.pk}/")
            messages.success(request, "درخواست شما ارسال شد.")
        return redirect("core:requests")
    received = Request.objects.filter(recipient=request.user).select_related("sender")[:100]
    sent = Request.objects.filter(sender=request.user).select_related("recipient")[:100]
    return render(request, "core/requests.html", {"recipients": recips, "received": received, "sent": sent})


@login_required
def request_detail(request, pk):
    r = get_object_or_404(Request.objects.select_related("sender", "recipient"), pk=pk)
    if request.user not in (r.sender, r.recipient) and not has(request.user, "dashboard.founder"):
        raise PermissionDenied
    if request.user == r.recipient and r.status == "new":
        r.status = "seen"
        r.save(update_fields=["status"])
    if request.method == "POST" and request.user == r.recipient and request.POST.get("reply"):
        r.reply, r.status, r.replied_at = request.POST["reply"][:3000], "answered", timezone.now()
        r.save()
        notify(r.sender, "requests", f"پاسخ درخواست شما از {request.user.display_name}", r.reply[:120],
               f"/requests/{r.pk}/")
        messages.success(request, "پاسخ ارسال شد.")
        return redirect("core:request_detail", pk=pk)
    return render(request, "core/request_detail.html", {"r": r})


# ----------------------------------------------------------------------------- messages
@login_required
def messages_view(request):
    mark_seen(request.user, "messages")
    inbox = MessageRecipient.objects.filter(user=request.user).select_related("message__sender")[:100]
    can_send = has(request.user, "messages.send")
    form = MessageForm(request.POST or None, allow_sms=has(request.user, "messages.send_sms"),
                       user=request.user) if can_send else None
    rc, rc_error = {}, None
    if can_send:
        from . import recipients
        from academics.views import my_classes_qs
        from .views_survey import reachable_users
        allowed = reachable_users(request.user)
        users = []
        if request.method == "POST":
            users, keys, ids = recipients.resolve(request, allowed)
            if not users:
                rc_error = "حداقل یک گروه یا یک نفر را انتخاب کنید."
    if can_send and request.method == "POST" and form.is_valid() and users:
        cd = form.cleaned_data
        options = recipients.group_options(request.user, allowed, students=True, classes=my_classes_qs(request.user))
        if True:
            with transaction.atomic():
                m = Message.objects.create(sender=request.user, subject=cd["subject"], body=cd["body"],
                                           via_sms=bool(cd.get("via_sms")),
                                           audience=recipients.describe(keys, ids, options) or f"{len(users)} نفر")
                MessageRecipient.objects.bulk_create([MessageRecipient(message=m, user=u) for u in users])
                notify(users, "messages", cd["subject"], cd["body"][:120], "/messages/")
            sms_count = 0
            if cd.get("via_sms"):
                for u in users:
                    for mob in _sms_targets(u):
                        send_sms(mob, f"{SiteSettings.get().school_name}\n{cd['subject']}\n{cd['body']}",
                                 purpose="broadcast", sent_by=request.user)
                        sms_count += 1
            audit(request, "message_sent", f"{cd['subject']} → {len(users)} نفر، {sms_count} پیامک")
            messages.success(request, f"پیام برای {len(users)} نفر ارسال شد" + (f" ({sms_count} پیامک)." if sms_count else "."))
            return redirect("core:messages")
    sent = Message.objects.filter(sender=request.user).annotate(n=Count("recipients"))[:50] if can_send else []
    if can_send:
        rc = picker_ctx(request.user, allowed, request, students=True, classes=my_classes_qs(request.user),
                        error=rc_error)
    return render(request, "core/messages.html", {"inbox": inbox, "form": form, "sent": sent,
                                                  "open_dialog": request.method == "POST", **rc})


def _sms_targets(user):
    st = getattr(user, "student", None)
    if st:
        return st.parent_mobiles()
    sf = getattr(user, "staff", None)
    return [sf.mobile] if sf and sf.mobile else ([user.mobile] if user.mobile else [])


@login_required
def message_detail(request, pk):
    rec = get_object_or_404(MessageRecipient.objects.select_related("message__sender"), pk=pk, user=request.user)
    if not rec.read_at:
        rec.read_at = timezone.now()
        rec.save(update_fields=["read_at"])
    return render(request, "core/message_detail.html", {"m": rec.message})


# ----------------------------------------------------------------------------- daily reports & reports
@login_required
@require("daily_report.write", "daily_report.view_all")
def daily_reports(request):
    """Today's box (text + files) on top; my reports as date tiles (read-only for me); colleagues' reports for
    managers. Editing / deleting is for the author's superiors only."""
    from hub.archive import archive
    from hub.files import save_files
    from hub.mosaic import fa, tile
    from core.jalali import jdate
    mark_seen(request.user, "daily_report")
    today = timezone.localdate()
    mine = DailyReport.objects.filter(author=request.user, date=today).first()
    can_write = has(request.user, "daily_report.write")
    form = DailyReportForm(request.POST or None) if can_write and not mine else None
    if form and request.method == "POST" and form.is_valid():
        r = form.save(commit=False)
        r.author, r.date = request.user, today
        ids = user_branch_ids(request.user)
        r.branch_id = ids[0] if ids else None
        r.save()
        err = save_files(request, [r], "report")
        from .permissions import users_with_perm
        notify(users_with_perm("daily_report.view_all", r.branch_id), "daily_report",
               f"گزارش روزانه‌ی {request.user.display_name}", r.body[:120],
               reverse("core:daily_report_view", args=[r.pk]), exclude=request.user)
        messages.success(request, "گزارش امروز ثبت شد.")
        if err:
            messages.warning(request, "بعضی فایل‌ها پیوست نشد: " + err)
        return redirect("core:daily_reports")

    from hub.archive import today_block
    viewer = has(request.user, "daily_report.view_all")
    qs = DailyReport.objects.select_related("author", "branch").annotate(n_files=Count("files"))
    fbar = None
    if viewer:
        from hub.filters import FilterBar
        fbar = FilterBar(request, dates=False, search_label="نام همکار یا متن گزارش")
        if not has(request.user, "dashboard.founder"):
            qs = qs.filter(Q(branch_id__in=user_branch_ids(request.user)) | Q(author=request.user))
        qs = fbar.apply(qs, branch="branch", search=["author__first_name", "author__last_name", "body"], scope=False)
    else:
        qs = qs.filter(author=request.user)

    def make(r):
        me = r.author_id == request.user.pk
        return tile(reverse("core:daily_report_view", args=[r.pk]),
                    "گزارش من" if me else r.author.display_name, "🧑‍💼" if me else "📝",
                    "indigo" if me else "teal", jdate(r.date, "long"),
                    " · ".join(x for x in ((r.branch.name if r.branch and viewer else ""),
                                           (f"📎 {fa(r.n_files)}" if r.n_files else "")) if x))
    top = today_block(request, [make(r) for r in qs.filter(date=today).order_by("-id")],
                      title="گزارش‌های امروز" if viewer else "گزارش امروز",
                      empty="امروز هنوز گزارشی ثبت نشده.")
    arc = archive(request, qs.filter(date__lt=today).order_by("-date", "-id"), "date", make,
                  title="گزارش‌های قبلی", empty="در این بازه گزارشی نیست.")
    return render(request, "core/daily_reports.html", {"form": form, "mine": mine, "arc": arc, "top": top,
                                                       "fbar": fbar, "viewer": viewer, "bar_title": "گزارش روزانه"})


def _report_boss(user, report):
    from hub.scope import superiors
    return user.is_superuser or has(user, "dashboard.founder") or         superiors(report.author).filter(pk=user.pk).exists()


@login_required
def daily_report_view(request, pk):
    r = get_object_or_404(DailyReport.objects.select_related("author", "branch"), pk=pk)
    boss = _report_boss(request.user, r)
    if not (r.author_id == request.user.pk or boss or (has(request.user, "daily_report.view_all") and
                                                       (has(request.user, "dashboard.founder") or
                                                        r.branch_id in user_branch_ids(request.user)))):
        raise PermissionDenied
    if request.method == "POST" and boss:
        if request.POST.get("delete"):
            audit(request, "daily_report_deleted", f"{r.author.display_name} {r.date}")
            r.delete()
            messages.success(request, "گزارش حذف شد.")
            return redirect("core:daily_reports")
        body = request.POST.get("body", "").strip()
        if body:
            r.body = body[:10000]
            r.save(update_fields=["body"])
            audit(request, "daily_report_edited", f"{r.author.display_name} {r.date}")
            messages.success(request, "گزارش ویرایش شد.")
        return redirect("core:daily_report_view", pk=pk)
    return render(request, "core/daily_report_view.html", {"r": r, "files": r.files.all(), "boss": boss,
                                                           "editing": boss and request.GET.get("edit"),
                                                           "bar_title": "گزارش روزانه",
                                                           "back_url": reverse("core:daily_reports")})


@login_required
@require("daily_report.view_all", "notes.view_reports")
def reports(request):
    from academics.models import StudentNote
    from hub.filters import FilterBar
    notes = StudentNote.objects.filter(kind="report").select_related("student", "author", "student__branch")
    if not has(request.user, "students.view_all"):
        notes = notes.filter(student__branch_id__in=user_branch_ids(request.user))
    cats = StudentNote._meta.get_field("category").choices or []
    f = FilterBar(request, grade=True, cls=True, dates=True, default_range=False, search_label="دانش‌آموز، معلم یا متن",
                  choices=[("cat", "نوع", cats)] if cats else [])
    notes = f.apply(notes, branch="student__branch", grade="student__grade", cls="student__school_class",
                    search=["student__first_name", "student__last_name", "author__first_name", "author__last_name", "body"],
                    date="created_at", scope=False, cat="category")
    page = Paginator(notes.order_by("-created_at"), 50).get_page(request.GET.get("page"))
    return render(request, "core/reports.html", {"notes": page, "page": page, "fbar": f})


# ----------------------------------------------------------------------------- staff
@login_required
@require("staff.view_all", "staff.view_branch")
def staff_list(request):
    qs = visible_staff(request.user)
    role = request.GET.get("role")
    branch = request.GET.get("branch")
    q = request.GET.get("q", "").strip()
    if role:
        qs = qs.filter(roles__role__code=role)
    if branch:
        qs = qs.filter(roles__branch_id=branch)
    if q:
        from .search import smart_search
        qs, fuzzy = smart_search(qs, q, ["first_name", "last_name", "person_no", "national_code", "mobile"])
        if fuzzy:
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    from .models import StaffRole
    role_counts = Counter(dict(StaffRole.objects.filter(staff__in=visible_staff(request.user)).values_list("role_id")
                               .annotate(n=Count("staff", distinct=True)).values_list("role_id", "n")))
    qs = qs.select_related("user")
    if request.GET.get("export") == "xlsx":
        from .export import xlsx_response
        rows = []
        for s in qs.distinct().prefetch_related("roles__role", "roles__branch"):
            rows.append([s.national_code, s.first_name, s.last_name, s.father_name, s.title,
                         "، ".join(f"{r.role.name} ({r.branch.name})" if r.branch_id else r.role.name for r in s.roles.all()),
                         s.mobile, s.birth_date, s.education, s.field_of_study, s.first_hire_date, s.experience_years,
                         s.personnel_no, s.iban, s.bank_name, s.address])
        return xlsx_response("staff", [("پرسنل", ["کد ملی", "نام", "نام خانوادگی", "نام پدر", "عنوان", "نقش‌ها", "موبایل",
                                                  "تاریخ تولد", "تحصیلات", "رشته", "تاریخ استخدام", "سابقه", "شماره پرسنلی",
                                                  "شبا", "بانک", "آدرس"], rows, None)])
    roles = [(r, role_counts.get(r.pk, 0)) for r in OrgRole.objects.all()]
    return render(request, "core/staff_list.html", {"items": qs.distinct()[:300], "roles": roles,
                                                    "branches": Branch.objects.all(), "sel_role": role,
                                                    "sel_branch": branch, "q": q})


@login_required
@require("staff.view_all", "staff.view_branch")
def staff_detail(request, pk):
    s = get_object_or_404(visible_staff(request.user), pk=pk)
    from academics.models import TeachingAssignment
    seen = visible_students(request.user)
    subs = org.subordinates_of(s)
    for x in subs:                          # a teacher under this person: their students, class by class
        x.class_students = teacher_students(x, seen)
        x.n_students = sum(len(v) for _c, v in x.class_students)
    return render(request, "core/staff_detail.html", {
        "s": s, "managers": org.managers_of(s), "subs": subs, "edit_level": staff_edit_level(request.user, s),
        "own_students": teacher_students(s, seen),
        "is_teacher": s.roles.filter(role__is_teacher=True).exists(),
        "teaching": TeachingAssignment.objects.filter(teacher=s).select_related("school_class__grade",
                                                                               "school_class__branch")})


@login_required
@require("staff.edit")
def staff_edit(request, pk=None):
    s = get_object_or_404(Staff, pk=pk) if pk else None
    form = StaffForm(request.POST or None, instance=s)
    formset = StaffRoleFormSet(request.POST or None, instance=s or Staff())
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            s = form.save()
            formset.instance = s
            roles = formset.save(commit=False)
            for obj in formset.deleted_objects:
                obj.delete()
            for i, sr in enumerate(roles):
                sr.staff = s
                if sr.role.is_teacher and sr.branch:
                    lvl = sr.branch.levels.first()
                    sr.teacher_type = lvl.teacher_title if lvl else "معلم"
                sr.save()
            _ensure_user(s)
        audit(request, "staff_saved", s.full_name)
        messages.success(request, "اطلاعات پرسنل ذخیره شد.")
        return redirect("core:staff_detail", pk=s.pk)
    return render(request, "core/staff_form.html", {"form": form, "formset": formset, "s": s})


def teacher_students(staff, seen):
    """[(class, [students])] of the classes a teacher teaches or is homeroom of — limited to `seen`"""
    from academics.models import SchoolClass
    classes = SchoolClass.objects.filter(Q(teachers__teacher=staff) | Q(homeroom_teacher=staff), is_active=True) \
        .select_related("grade", "branch").distinct().order_by("grade__sort_order", "name")
    out = []
    for c in classes:
        st = list(seen.filter(school_class=c, status="active").order_by("last_name", "first_name"))
        if st:
            out.append((c, st))
    return out


def _ensure_user(staff):
    """Every staff member has a login account (username = national code); password is set by SMS activation."""
    if staff.user_id:
        u = staff.user
        u.first_name, u.last_name, u.mobile, u.birth_date = staff.first_name, staff.last_name, staff.mobile, staff.birth_date
        u.username = staff.national_code
        u.save()
        return u
    u = User.objects.filter(username=staff.national_code).first() or User(username=staff.national_code)
    u.first_name, u.last_name, u.kind, u.mobile, u.birth_date = (staff.first_name, staff.last_name, "staff",
                                                                 staff.mobile, staff.birth_date)
    if not u.pk:
        u.set_unusable_password()
    u.save()
    staff.user = u
    staff.save(update_fields=["user"])
    return u


# ----------------------------------------------------------------------------- branches & org
@login_required
@require("branches.manage")
def branches(request):
    from academics.models import SchoolClass, Student
    items = []
    for b in Branch.objects.prefetch_related("levels"):
        staff = Staff.objects.filter(roles__branch=b).distinct()
        items.append({
            "b": b, "students": Student.objects.filter(branch=b, status="active").count(),
            "staff": staff.count(), "classes": SchoolClass.objects.filter(branch=b, is_active=True).count(),
            "managers": [sr for sr in b.staffrole_set.select_related("staff", "role")
                         if sr.role.code in ("branch_manager", "deputy", "deputy_edu", "deputy_cult", "counselor")],
            "teachers": [sr for sr in b.staffrole_set.select_related("staff", "role") if sr.role.is_teacher],
            "class_list": SchoolClass.objects.filter(branch=b, is_active=True).select_related("grade").annotate(n=Count("students")),
        })
    return render(request, "core/branches.html", {"items": items})


@login_required
@require("branches.manage")
def branch_edit(request, pk=None):
    b = get_object_or_404(Branch, pk=pk) if pk else None
    form = BranchForm(request.POST or None, instance=b)
    if request.method == "POST" and form.is_valid():
        b = form.save()
        audit(request, "branch_saved", b.name)
        messages.success(request, "شعبه ذخیره شد.")
        return redirect("core:branches")
    return render(request, "core/form_page.html", {"form": form, "title": "ویرایش شعبه" if b else "شعبه‌ی جدید",
                                                   "submit": "ذخیره", "back": "core:branches"})


@login_required
@require("org.view")
def org_chart(request):
    roles = OrgRole.objects.prefetch_related("holders__staff", "holders__branch")
    tree = {}
    for r in roles:
        tree.setdefault(r.parent_id, []).append(r)
    rules = ReportingRule.objects.select_related("subject_role", "subject_staff", "target_role", "target_staff", "branch")
    can_edit = has(request.user, "permissions.manage")
    role_form = OrgRoleForm(prefix="role") if can_edit else None
    rule_form = ReportingRuleForm(prefix="rule") if can_edit else None
    if can_edit and request.method == "POST":
        if "role-name" in request.POST:
            role_form = OrgRoleForm(request.POST, prefix="role")
            if role_form.is_valid():
                r = role_form.save(commit=False)
                from django.utils.text import slugify
                r.code = slugify(f"role-{OrgRole.objects.count() + 1}-{timezone.now():%H%M%S}")
                r.sort_order = OrgRole.objects.count() + 1
                r.save()
                messages.success(request, f"نقش «{r.name}» اضافه شد. دسترسی‌هایش را در «سطح دسترسی» تعیین کنید.")
                return redirect("core:org_chart")
        elif "rule-relation" in request.POST:
            rule_form = ReportingRuleForm(request.POST, prefix="rule")
            if rule_form.is_valid():
                rule_form.save()
                messages.success(request, "قاعده‌ی گزارش‌دهی ذخیره شد.")
                return redirect("core:org_chart")
        elif request.POST.get("delete_rule"):
            ReportingRule.objects.filter(pk=request.POST["delete_rule"]).delete()
            return redirect("core:org_chart")
    return render(request, "core/org_chart.html", {"tree": tree, "roots": tree.get(None, []), "rules": rules,
                                                   "can_edit": can_edit, "role_form": role_form,
                                                   "rule_form": rule_form})


# ----------------------------------------------------------------------------- permissions
@login_required
@require("permissions.manage")
def permissions_view(request):
    roles = list(OrgRole.objects.all())
    current = {(rp.role_id, rp.code) for rp in RolePermission.objects.all()}
    if request.method == "POST":
        new = {(int(k.split(":")[1]), k.split(":")[2]) for k in request.POST if k.startswith("p:")}
        with transaction.atomic():
            for rid, code in current - new:
                RolePermission.objects.filter(role_id=rid, code=code).delete()
            for rid, code in new - current:
                if code in CATALOG:
                    RolePermission.objects.create(role_id=rid, code=code)
        audit(request, "permissions_changed", f"+{len(new - current)} −{len(current - new)}")
        messages.success(request, "سطح دسترسی‌ها ذخیره شد.")
        return redirect("core:permissions")
    groups = {}
    for code, (label, group) in CATALOG.items():
        groups.setdefault(group, []).append((code, label))
    return render(request, "core/permissions.html", {"roles": roles, "groups": groups,
                                                     "current_keys": {f"{r}:{c}" for r, c in current},
                                                     "overrides": UserPermissionOverride.objects.select_related("user")})


@login_required
@require("permissions.manage")
@require_POST
def permission_override(request):
    username = request.POST.get("username", "").strip()
    code = request.POST.get("code")
    user = User.objects.filter(username=username).first()
    if request.POST.get("delete"):
        UserPermissionOverride.objects.filter(pk=request.POST["delete"]).delete()
    elif user and code in CATALOG:
        UserPermissionOverride.objects.update_or_create(user=user, code=code,
                                                        defaults={"allow": request.POST.get("allow") == "1"})
        audit(request, "permission_override", f"{user.display_name}: {code}")
        messages.success(request, f"استثنا برای {user.display_name} ثبت شد.")
    else:
        messages.error(request, "کد ملی یا دسترسی معتبر نیست.")
    return redirect("core:permissions")


# ----------------------------------------------------------------------------- site settings & inboxes
@login_required
@require("settings.site")
def site_settings(request):
    s = SiteSettings.get()
    form = SiteSettingsForm(request.POST or None, instance=s, prefix="s")
    links = ContactLinkFormSet(request.POST or None, prefix="l")
    if request.method == "POST" and form.is_valid() and links.is_valid():
        form.save()
        links.save()
        audit(request, "site_settings_saved")
        messages.success(request, "تنظیمات سایت ذخیره شد.")
        return redirect("core:site_settings")
    return render(request, "core/site_settings.html", {"form": form, "links": links})


@login_required
@require("settings.site")
def site_inbox(request):
    mark_seen(request.user, "site_inbox")
    if request.method == "POST":
        kind, pk = request.POST.get("kind"), request.POST.get("pk")
        model = {"s": Suggestion, "r": RegistrationInquiry, "h": LoginHelpRequest}.get(kind)
        if model:
            obj = model.objects.filter(pk=pk).first()
            if obj:
                setattr(obj, "is_read" if kind == "s" else "is_handled", True)
                obj.save()
        return redirect("core:site_inbox")
    return render(request, "core/site_inbox.html", {
        "suggestions": Suggestion.objects.order_by("is_read", "-id")[:100],
        "inquiries": RegistrationInquiry.objects.select_related("level").order_by("is_handled", "-id")[:100],
        "help": LoginHelpRequest.objects.order_by("is_handled", "-id")[:100]})


@login_required
@require("settings.site")
def sms_outbox(request):
    from hub.filters import FilterBar
    fbar = FilterBar(request, branch=False, dates=True, search_label="شماره یا متن",
                     choices=[("st", "وضعیت", [(x, x) for x in SmsMessage.objects.values_list("status", flat=True)
                                                .distinct().order_by("status")])])
    qs = fbar.apply(SmsMessage.objects.all(), search=["to", "text"], date="created_at", st="status")
    page = Paginator(qs, 100).get_page(request.GET.get("page"))
    return render(request, "core/sms_outbox.html", {"items": page, "page": page, "fbar": fbar})


AUDIT_BRANCH_ROLES = ("teacher", "deputy", "deputy_edu", "deputy_cult", "counselor")


def audit_scope(user):
    """None = every event (audit.view); otherwise the users whose events a branch manager sees: the teachers,
    deputies and counsellors of their branches, and the students of their branches (owner's rule, 1405-09-18)."""
    if user.is_superuser or has(user, "audit.view"):
        return None
    b = user_branch_ids(user)
    return User.objects.filter(Q(staff__roles__branch_id__in=b, staff__roles__role__code__in=AUDIT_BRANCH_ROLES)
                               | Q(kind="student", student__branch_id__in=b)).exclude(pk=user.pk).distinct()


@login_required
@require("audit.view", "audit.view_branch")
def audit_view(request):
    from hub.filters import FilterBar
    scope = audit_scope(request.user)
    base = AuditLog.objects.all() if scope is None else AuditLog.objects.filter(user__in=scope)
    acts = list(base.values_list("action", flat=True).distinct().order_by("action")[:200])
    f = FilterBar(request, branch=False, dates=True, search_label="کاربر یا متن",
                  choices=[("action", "نوع رویداد", [(a, a) for a in acts])])
    qs = f.apply(base.select_related("user"), search=["user__first_name", "user__last_name", "user__username",
                                                                  "detail", "action"], date="created_at", action="action")
    if request.GET.get("export") == "xlsx":
        from .export import xlsx_response
        return xlsx_response("audit", [("رویدادها", ["زمان", "کاربر", "رویداد", "جزئیات", "IP"],
                                        [[a.created_at, a.user.display_name if a.user else "", a.action, a.detail,
                                          getattr(a, "ip", "") if scope is None else ""] for a in qs[:20000]],
                                        None)])
    page = Paginator(qs, 100).get_page(request.GET.get("page"))
    return render(request, "core/audit.html", {"page": page, "fbar": f, "branch_scope": scope is not None})



def _pct(a, b):
    return round(100 * a / b) if b else None


# ----------------------------------------------------------------------------- founder dashboard
@login_required
@require("dashboard.founder")
def dashboard(request):
    """Founder overview: progress rings (whole complex and per branch), alerts that need action, today's pulse."""
    from academics.models import (AttendanceRecord, AttendanceSession, HomeworkSubmission, QuizAttempt, SchoolClass,
                                  Student)
    from finance.models import Expense, Payment, TuitionCharge
    from . import completeness
    today = timezone.localdate()
    month_ago = today - timezone.timedelta(days=30)
    st_rows, sf_rows = completeness.student_rows(), completeness.staff_rows()
    comp_branch = completeness.by_branch_completeness(st_rows, sf_rows)
    weekday_school = today.weekday() not in (4,)          # Friday is off

    def money(qs_c, qs_p):
        """Collection of students who HAVE tuition; pre-payments of students without tuition are not counted."""
        c = qs_c.aggregate(a=Sum("amount"), d=Sum("discount"))
        net = (c["a"] or 0) - (c["d"] or 0)
        paid = qs_p.filter(student__in=qs_c.values("student")).aggregate(a=Sum("amount"))["a"] or 0
        return net, paid

    def attendance(rec_qs):
        tot = rec_qs.count()
        present = rec_qs.filter(status__in=["present", "late"]).count()
        return _pct(present, tot), tot

    def activated(users_qs):
        tot = users_qs.count()
        return _pct(users_qs.exclude(password__startswith="!").count(), tot), tot

    branches = []
    for b in Branch.objects.all():
        students = Student.objects.filter(branch=b, status="active")
        classes = SchoolClass.objects.filter(branch=b, is_active=True)
        net, paid = money(TuitionCharge.objects.filter(student__branch=b), Payment.objects.filter(student__branch=b))
        att, att_n = attendance(AttendanceRecord.objects.filter(session__date=today, session__school_class__branch=b))
        n_cls = classes.count()
        taken = AttendanceSession.objects.filter(date=today, school_class__branch=b).values("school_class").distinct().count()
        users = User.objects.filter(Q(student__in=students) | Q(staff__roles__branch=b, staff__is_active=True)).distinct()
        act, _ = activated(users)
        branches.append({
            "b": b, "students": students.count(), "classes": n_cls,
            "staff": Staff.objects.filter(roles__branch=b, is_active=True).distinct().count(),
            "net": net, "paid": paid, "debt": net - paid,
            "rings": [("وصول شهریه", _pct(paid, net), "#30d158", f"{paid:,} از {net:,} ریال" if net else "شهریه ثبت نشده"),
                      ("حضور امروز", att, "#0a84ff", f"{taken} از {n_cls} کلاس ثبت شد" if n_cls else "کلاسی نیست"),
                      ("فعال‌سازی حساب‌ها", act, "#bf5af2", "دانش‌آموز و پرسنل"),
                      ("کامل بودن اطلاعات", comp_branch.get(b.pk), "#ff9f0a", "پرونده‌ها")]})
    net, paid = money(TuitionCharge.objects.all(), Payment.objects.all())
    att, att_n = attendance(AttendanceRecord.objects.filter(session__date=today))
    n_cls = SchoolClass.objects.filter(is_active=True, students__status="active").distinct().count()
    taken = AttendanceSession.objects.filter(date=today).values("school_class").distinct().count()
    subs = HomeworkSubmission.objects.filter(homework__due_date__gte=month_ago, homework__due_date__lte=today)
    writers = set(RolePermission.objects.filter(code="daily_report.write").values_list("role_id", flat=True))
    n_writers = Staff.objects.filter(is_active=True, user__isnull=False, roles__role_id__in=writers).distinct().count()
    n_reports = DailyReport.objects.filter(date=today).values("author").distinct().count()
    tasks30 = Task.objects.filter(created_at__date__gte=month_ago)
    act, _ = activated(User.objects.filter(Q(student__status="active") | Q(staff__is_active=True)).distinct())
    rings = [
        ("وصول شهریه", _pct(paid, net), "#30d158", f"{paid:,} از {net:,} ریال" if net else "شهریه‌ای ثبت نشده"),
        ("حضور امروز", att, "#0a84ff", f"{att_n} دانش‌آموز ثبت شده" if att_n else "امروز حضور و غیاب نشده"),
        ("ثبت حضور و غیاب", _pct(taken, n_cls) if weekday_school else None, "#5ac8fa", f"{taken} از {n_cls} کلاس" if weekday_school else "امروز تعطیل"),
        ("انجام تکالیف (۳۰ روز)", _pct(subs.exclude(status="todo").count(), subs.count()), "#34c759",
         f"{subs.count()} تکلیف" if subs.exists() else "تکلیفی نبوده"),
        ("گزارش روزانه‌ی امروز", _pct(n_reports, n_writers), "#ff9500", f"{n_reports} از {n_writers} نفر"),
        ("انجام کارها (۳۰ روز)", _pct(tasks30.filter(status="done").count(), tasks30.count()), "#ff375f",
         f"{tasks30.count()} کار"),
        ("فعال‌سازی حساب‌ها", act, "#bf5af2", "رمز ساخته‌اند"),
        ("کامل بودن اطلاعات", completeness.overall(st_rows + sf_rows), "#ff9f0a", "دانش‌آموزان و پرسنل"),
    ]
    alerts = []

    def alert(n, text, url, color="orange"):
        if n:
            alerts.append({"n": n, "text": text, "url": url, "color": color})
    alert(Task.objects.filter(status__in=["open", "doing"], due_date__lt=today).count(), "کار عقب‌افتاده",
          "/tasks/?tab=all", "red")
    alert(Request.objects.filter(status="new", created_at__date__lt=today - timezone.timedelta(days=1)).count(),
          "درخواست بی‌پاسخ (بیش از ۲ روز)", "/monitor/requests/", "red")
    if weekday_school:
        alert(max(n_cls - taken, 0), "کلاس امروز حضور و غیاب نشده", "/monitor/attendance/")
    alert(QuizAttempt.objects.filter(quiz__kind="essay", submitted_at__isnull=False, graded_at__isnull=True).count(),
          "برگه‌ی آزمون منتظر تصحیح", "/monitor/quizzes/")
    alert(Suggestion.objects.filter(is_read=False).count() + RegistrationInquiry.objects.filter(is_handled=False).count()
          + LoginHelpRequest.objects.filter(is_handled=False).count(), "فرم جدید سایت", "/site-inbox/")
    alert(sum(1 for r in st_rows + sf_rows if r["essential"]), "نفر با اطلاعات ضروری ناقص", "/missing-info/")
    month_start = today.replace(day=1)
    jm = to_jalali(today)
    birthdays = [u for u in User.objects.filter(birth_date__isnull=False, is_active=True)
                 if (lambda j: (j.month, j.day) == (jm.month, jm.day))(to_jalali(u.birth_date))]
    ctx = {
        "rings": rings, "branches": branches, "alerts": alerts, "today": today,
        "tot": {"students": Student.objects.filter(status="active").count(),
                "staff": Staff.objects.filter(is_active=True).count(), "debt": net - paid,
                "classes": SchoolClass.objects.filter(is_active=True).count()},
        "expenses_month": Expense.objects.filter(date__gte=month_start).aggregate(a=Sum("amount"))["a"] or 0,
        "payments_month": Payment.objects.filter(date__gte=month_start).aggregate(a=Sum("amount"))["a"] or 0,
        "reports_today": DailyReport.objects.filter(date=today).select_related("author", "branch")[:6],
        "birthdays": birthdays[:20],
    }
    return render(request, "core/dashboard.html", ctx)



@login_required
def protected_media(request, path):
    """Uploaded files only for signed-in users. File names are random (uuid), so a link cannot be guessed.
    On the real server nginx sends the file (X-Accel-Redirect) after this check — fast and without loading Python."""
    import mimetypes
    import posixpath
    from django.conf import settings
    from django.http import FileResponse, Http404, HttpResponse
    path = posixpath.normpath(path).lstrip("/")
    if path.startswith("..") or "\\" in path:
        raise Http404
    inline = path.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".pdf", ".mp3", ".m4a", ".ogg", ".wav",
                                    ".aac", ".opus", ".mp4"))
    if settings.SERVE_MEDIA_WITH_NGINX:
        r = HttpResponse()
        r["X-Accel-Redirect"] = "/protected-media/" + path
        r["Content-Type"] = mimetypes.guess_type(path)[0] or "application/octet-stream"
    else:
        from pathlib import Path
        f = Path(settings.MEDIA_ROOT) / path
        if not f.is_file():
            raise Http404
        r = FileResponse(open(f, "rb"), content_type=mimetypes.guess_type(path)[0] or "application/octet-stream")
    if not inline:
        r["Content-Disposition"] = "attachment"
    r["Cache-Control"] = "private, max-age=3600"
    return r
