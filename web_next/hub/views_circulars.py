"""«بخشنامه‌ها»: founder / general manager / branch managers send numbered circulars (with files) downwards;
recipients see them in their own app with a read receipt; a searchable archive."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core import recipients as R
from core.jalali import fa
from core.tiles import mark_seen, notify
from core.views_auth import audit

from .files import save_files
from .models import Circular, CircularRecipient
from .scope import rank, subordinates


def can_send(user):
    return user.is_authenticated and user.kind == "staff" and rank(user) <= 2


def _next_number():
    year = "1405"
    n = Circular.objects.filter(number__startswith=year).count() + 1
    return f"{year}/{n:03d}"


@login_required
def circulars(request):
    """Managers: «بخشنامه‌های من» + «ایجاد بخشنامه‌ی جدید». Everybody else goes straight to their circulars."""
    mark_seen(request.user, "circulars")
    if not can_send(request.user):
        return redirect("hub:circular_list")
    unread = CircularRecipient.objects.filter(user=request.user, read_at__isnull=True).count()
    cats = [{"title": "بخشنامه‌های من", "sub": "دریافتی و ارسالی · آخرین بخشنامه و بایگانی", "emoji": "📜",
             "url": reverse("hub:circular_list"), "count": unread, "c1": "#a78bfa", "c2": "#6d28d9"},
            {"title": "ایجاد بخشنامه‌ی جدید", "sub": "با فایل پیوست، برای گروه یا افراد", "emoji": "✍️",
             "url": reverse("hub:circular_new"), "c1": "#34d399", "c2": "#059669"}]
    return render(request, "hub/simple_cats.html", {"cats": cats, "title": "بخشنامه‌ها", "bar_title": "بخشنامه‌ها"})


def _visible(user):
    if user.is_superuser or rank(user) == 0:
        return Circular.objects.all()
    return Circular.objects.filter(Q(recipients__user=user) | Q(sender=user)).distinct()


@login_required
def circular_list(request):
    """The newest circular as a big tile (its subject as the title), then the archive (10 / 50 / 100 / one day)."""
    from .archive import archive, today_block
    from .mosaic import fa, tile, when
    u = request.user
    qs = Circular.objects.filter(Q(recipients__user=u) | Q(sender=u)).distinct() if not (u.is_superuser or rank(u) == 0)         else Circular.objects.all()
    qs = qs.select_related("sender").annotate(n=Count("recipients", distinct=True),
                                              r=Count("recipients", filter=Q(recipients__read_at__isnull=False), distinct=True))
    reads = dict(CircularRecipient.objects.filter(user=u).values_list("circular_id", "read_at"))

    def make(c, big=False):
        unread = c.pk in reads and not reads[c.pk]
        mine = c.sender_id == u.pk
        return tile(reverse("hub:circular", args=[c.pk]), c.title, "📜", "violet",
                    f"بخشنامه‌ی {fa(c.number)}" + (" · ارسالی من" if mine else ""),
                    f"از {c.sender.display_name}" if not mine else f"خوانده‌شده: {fa(c.r)} از {fa(c.n)}",
                    foot=when(c.created_at), dot=unread, state="today" if unread else "ok",
                    progress=round(100 * c.r / c.n) if mine and c.n else None)
    qs = qs.order_by("-created_at")
    unread_ids = [k for k, v in reads.items() if not v]
    new = Q(pk__in=unread_ids) | Q(created_at__date=timezone.localdate())
    new_list = list(qs.filter(new)[:100]) or list(qs[:1])           # nothing new → the latest one stays on top
    top = today_block(request, [make(c) for c in new_list], title="تازه‌ها و خوانده‌نشده‌ها",
                      empty="هنوز بخشنامه‌ای نیست.")
    arc = archive(request, qs.exclude(pk__in=[c.pk for c in new_list]), "created_at", make,
                  title="بایگانی بخشنامه‌ها", empty="در این بازه بخشنامه‌ای نیست.")
    return render(request, "hub/circular_list.html", {
        "top": top, "arc": arc, "bar_title": "بخشنامه‌های من",
        "back_url": reverse("hub:circulars") if can_send(u) else "/"})


@login_required
def circular_view(request, pk):
    c = get_object_or_404(_visible(request.user).select_related("sender"), pk=pk)
    owner = c.sender_id == request.user.pk
    if request.method == "POST" and owner:                    # only the sender may change a circular
        title, body = request.POST.get("title", "").strip(), request.POST.get("body", "").strip()
        if title and body:
            c.title, c.body = title[:200], body
            c.save(update_fields=["title", "body"])
            from django.contrib import messages
            messages.success(request, "بخشنامه ویرایش شد.")
        return redirect("hub:circular", pk=pk)
    CircularRecipient.objects.filter(circular=c, user=request.user, read_at__isnull=True).update(read_at=timezone.now())
    recs = None
    if c.sender_id == request.user.pk or request.user.is_superuser:
        recs = c.recipients.select_related("user").order_by("read_at", "user__last_name")
    return render(request, "hub/circular_view.html", {
        "c": c, "files": c.files.all(), "recs": recs, "n_read": sum(1 for r in recs if r.read_at) if recs else 0,
        "owner": owner, "editing": owner and request.GET.get("edit"),
        "bar_title": f"بخشنامه‌ی {c.number}", "back_url": reverse("hub:circular_list")})


@login_required
def circular_new(request):
    if not can_send(request.user):
        raise PermissionDenied
    allowed = subordinates(request.user)
    from core.views import picker_ctx
    error = None
    if request.method == "POST":
        users, keys, ids = R.resolve(request, allowed)
        title, body = request.POST.get("title", "").strip(), request.POST.get("body", "").strip()
        if not users:
            error = "گیرندگان را انتخاب کنید."
        elif not title or not body:
            messages.error(request, "عنوان و متن بخشنامه را بنویسید.")
        else:
            label = R.describe(keys, ids, R.group_options(request.user, allowed, students=True)) or f"{fa(len(users))} نفر"
            with transaction.atomic():
                c = Circular.objects.create(number=request.POST.get("number", "").strip()[:30] or _next_number(),
                                            title=title[:200], body=body, sender=request.user, audience=label[:200])
                CircularRecipient.objects.bulk_create([CircularRecipient(circular=c, user=u) for u in users])
                err = save_files(request, [c], "circular")
            notify(users, "circulars", f"بخشنامه‌ی {c.number}: {c.title}", body[:120],
                   reverse("hub:circular", args=[c.pk]))
            audit(request, "circular_sent", f"{c.number} → {len(users)}")
            if err:
                messages.warning(request, err)
            messages.success(request, f"بخشنامه‌ی {c.number} برای {len(users)} نفر فرستاده شد.")
            return redirect("hub:circular", pk=c.pk)
    ctx = picker_ctx(request.user, allowed, request, students=True, title="گیرندگان بخشنامه", error=error)
    return render(request, "hub/circular_new.html", {"number": _next_number(), "bar_title": "بخشنامه‌ی جدید",
                                                     "back_url": reverse("hub:circulars"), **ctx})
