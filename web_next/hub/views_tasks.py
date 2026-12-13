"""«کارهای من»: tasks given to me, giving a task (only downwards), tasks I gave (with progress)."""
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core import recipients as R
from core.jalali import fa, parse_jalali
from core.models import Task, TaskComment
from core.tiles import mark_seen, notify
from core.views_auth import audit

from .files import save_files
from .scope import subordinates

ANSWERS = [("later", "بعداً انجام می‌دهم", "🕒", "#fbbf24", "#d97706"),
           ("doing", "در دست پیگیری", "🔄", "#60a5fa", "#2563eb"),
           ("done", "انجام دادم", "✅", "#34d399", "#059669")]


def _picker(request, allowed, error=None):
    from core.views import picker_ctx
    from academics.models import SchoolClass
    from .scope import my_class_ids
    classes = SchoolClass.objects.filter(pk__in=allowed.filter(kind="student").values("student__school_class"))
    return picker_ctx(request.user, allowed, request, students=False, classes=classes.none(), title="برای چه کسی؟", error=error)


def _targets(user):
    """people a task can go to: staff below me who use «کارهای من» (no teachers-only staff, no students)"""
    from .launcher import uses_tasks
    return subordinates(user).filter(pk__in=[u.pk for u in subordinates(user).filter(kind="staff") if uses_tasks(u)])


@login_required
def tasks(request):
    from .launcher import uses_tasks
    if not uses_tasks(request.user):
        raise PermissionDenied
    mark_seen(request.user, "tasks")
    mine = Task.objects.filter(assignee=request.user).exclude(status__in=["done", "cancelled"])
    can_assign = _targets(request.user).exists()
    given = Task.objects.filter(assigned_by=request.user).exclude(status__in=["done", "cancelled"])
    cats = [{"title": "کارهای من", "sub": "کارهایی که به من سپرده شده", "emoji": "📥", "url": reverse("hub:my_tasks"),
             "count": mine.filter(status="open").count(), "c1": "#f87171", "c2": "#dc2626"}]
    if can_assign:
        cats += [{"title": "سپردن کار به دیگری", "sub": "متن، مهلت و فایل", "emoji": "✍️", "url": reverse("hub:task_new"),
                  "c1": "#818cf8", "c2": "#4338ca"},
                 {"title": "کارهایی که سپرده‌ام", "sub": f"{fa(given.values('group_key').distinct().count())} کار باز",
                  "emoji": "📤", "url": reverse("hub:tasks_given"), "c1": "#34d399", "c2": "#059669"}]
    return render(request, "hub/tasks_hub.html", {"cats": cats, "bar_title": "کارهای من",
                                                  "open_n": mine.count()})


@login_required
def my_tasks(request):
    st = request.GET.get("s", "open")
    qs = Task.objects.filter(assignee=request.user).select_related("assigned_by").prefetch_related("files")
    qs = qs.exclude(status__in=["done", "cancelled"]) if st == "open" else qs.filter(status="done") if st == "done" else qs
    from .mosaic import due, fa, tile
    today = timezone.localdate()
    tiles = []
    for t in qs[:200]:
        color = {"open": "red", "later": "orange", "doing": "blue", "done": "green", "cancelled": "slate"}[t.status]
        emoji = {"urgent": "🔥", "high": "⭐"}.get(t.priority, "📋")
        if t.status in ("done", "cancelled"):
            foot, state = t.get_status_display(), "good"
        elif t.due_date:
            foot, state = due(t.due_date, today)
        else:
            foot, state = t.get_status_display(), "ok"
        n = len(t.files.all())
        tiles.append(tile(reverse("hub:task", args=[t.pk]), t.title, emoji, color, f"از {t.assigned_by.display_name}",
                          (t.description or "")[:90] or t.get_status_display(), foot=foot, state=state,
                          done=t.status == "done", dot=t.status == "open", urgent=state in ("today", "late") and t.status != "done",
                          extra=f"📎 {fa(n)}" if n else ""))
    return render(request, "hub/tasks_list.html", {"tiles": tiles, "st": st, "bar_title": "کارهای من",
                                                   "back_url": reverse("hub:tasks")})


@login_required
def task_view(request, pk):
    t = get_object_or_404(Task.objects.select_related("assignee", "assigned_by"), pk=pk)
    mine = t.assignee_id == request.user.pk
    if not mine and t.assigned_by_id != request.user.pk and not request.user.is_superuser:
        raise PermissionDenied
    if t.kind == "referral" and t.student_id and request.method == "GET":
        if mine:                                     # the counsellor → the student's file (the referral card is there)
            return redirect("hub:counsel_student", pk=t.student_id)
        return redirect("hub:counsel_refer")         # the referrer → «ارجاع‌های من» (status only)
    if request.method == "POST":
        st = request.POST.get("status")
        if mine and st in dict(Task.STATUSES) and st != "cancelled":
            t.status = st
            t.done_at = timezone.now() if st == "done" else None
            t.save(update_fields=["status", "done_at"])
            notify(t.assigned_by, "tasks", f"{t.assignee.display_name}: «{t.title}» — {t.get_status_display()}", "",
                   reverse("hub:task", args=[t.pk]))
            messages.success(request, f"وضعیت ثبت شد: {t.get_status_display()}")
        if request.POST.get("comment"):
            TaskComment.objects.create(task=t, author=request.user, body=request.POST["comment"][:2000])
            other = t.assigned_by if mine else t.assignee
            notify(other, "tasks", f"پیام در «{t.title}»", request.POST["comment"][:100], reverse("hub:task", args=[t.pk]))
        if not mine and request.POST.get("cancel") and t.assigned_by_id == request.user.pk:
            t.status = "cancelled"
            t.save(update_fields=["status"])
        return redirect("hub:requests" if mine and st else "hub:task", **({} if mine and st else {"pk": t.pk}))
    return render(request, "hub/task_view.html", {
        "t": t, "mine": mine, "answers": ANSWERS, "lock": mine and t.status == "open" and t.kind != "referral",
        "comments": t.comments.select_related("author"), "files": t.files.all(),
        "bar_title": t.get_kind_display(),
        "back_url": reverse("hub:requests") + ("" if mine else "?box=by")})


@login_required
def task_new(request):
    allowed = _targets(request.user)
    if not allowed.exists():
        raise PermissionDenied
    error = None
    if request.method == "POST":
        users, keys, ids = R.resolve(request, allowed)
        title = request.POST.get("title", "").strip()[:160]
        if not users:
            error = "حداقل یک نفر یا یک گروه را انتخاب کنید."
        elif not title:
            messages.error(request, "عنوان کار را بنویسید.")
        else:
            due = parse_jalali(request.POST.get("due"))
            gkey = uuid.uuid4().hex if len(users) > 1 else ""
            label = R.describe(keys, ids, R.group_options(request.user, allowed, students=False)) if gkey else ""
            with transaction.atomic():
                made = [Task.objects.create(title=title, description=request.POST.get("description", "")[:4000],
                                            due_date=due, priority=request.POST.get("priority") or "low",
                                            assignee=u, assigned_by=request.user, group_key=gkey, group_label=label)
                        for u in users]
                bad = save_files(request, made, "task")
            for t in made:
                notify(t.assignee, "tasks", f"کار جدید: {t.title}", f"از طرف {request.user.display_name}",
                       reverse("hub:task", args=[t.pk]))
            audit(request, "task_created", f"{title} → {label or made[0].assignee.display_name}")
            messages.success(request, f"کار برای {len(made)} نفر فرستاده شد.")
            if bad:
                messages.warning(request, "فایل پیوست نشد: " + bad)
            return redirect("hub:tasks_given")
    return render(request, "hub/task_new.html", {"bar_title": "سپردن کار", **_picker(request, allowed, error),
                                                 "back_url": reverse("hub:tasks")})


@login_required
def tasks_given(request):
    from core.views import _group_rows
    group = request.GET.get("group")
    from .filters import FilterBar
    fbar = FilterBar(request, branch=False, search_label="عنوان یا نام همکار",
                     choices=[("st", "وضعیت", Task._meta.get_field("status").choices)])
    qs = fbar.apply(Task.objects.filter(assigned_by=request.user).select_related("assignee"),
                    search=["title", "assignee__first_name", "assignee__last_name", "group_label"], st="status")
    if group:
        qs = qs.filter(group_key=group)
        fbar.hidden = [("group", group)]
    qs = list(qs[:400])
    rows = [{"t": t, "n": 1, "done": int(t.status == "done"), "group": False, "pct": 0} for t in qs] if group \
        else _group_rows(qs)
    from .mosaic import due, fa, tile
    today = timezone.localdate()
    tiles = []
    for r in rows:
        t = r["t"]
        if r["group"]:
            all_done = r["done"] == r["n"]
            tiles.append(tile(f"?group={t.group_key}", t.title, "👥", "green" if all_done else "indigo",
                              f"برای {t.group_label or 'گروه'}", f"{fa(r['done'])} از {fa(r['n'])} نفر انجام داده‌اند",
                              progress=r["pct"], foot=due(t.due_date, today)[0] if t.due_date and not all_done else
                              ("همه انجام دادند ✓" if all_done else ""), state="good" if all_done else
                              (due(t.due_date, today)[1] if t.due_date else "ok"), done=all_done))
        else:
            color = {"open": "red", "later": "orange", "doing": "blue", "done": "green", "cancelled": "slate"}[t.status]
            tiles.append(tile(reverse("hub:task", args=[t.pk]), t.title, "👤", color, f"برای {t.assignee.display_name}",
                              t.get_status_display(), foot=due(t.due_date, today)[0] if t.due_date and t.status != "done"
                              else t.get_status_display(), state="good" if t.status == "done" else
                              (due(t.due_date, today)[1] if t.due_date else "ok"), done=t.status == "done"))
    return render(request, "hub/tasks_given.html", {"tiles": tiles, "group": group, "fbar": fbar, "bar_title": "کارهایی که سپرده‌ام",
                                                    "back_url": reverse("hub:tasks")})
