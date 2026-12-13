"""«کلاس آنلاین» on our own BigBlueButton server.

Teacher: schedule → «شروع کلاس» (creates the room and enters as host) → students are notified.
Student: «ورود به کلاس» → straight in when the teacher has started, otherwise a waiting room that enters by itself.
Attendance comes from the video server's participant list (who was there, how many minutes); recordings are listed.
Stability: the video never runs on this site's server; before scheduling, the expected load at that time is checked
against the server capacity and the teacher is warned when the hour is already full.
Without a configured BBB server, an external link (Skyroom, Meet…) still works as before.
"""
import datetime as dt
import hashlib
import hmac

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache

from academics.forms import OnlineClassForm
from academics.models import OnlineClass
from academics.views import my_classes_qs
from core.jalali import to_jalali
from core.permissions import has
from core.tiles import mark_seen, notify
from core.views_auth import audit

from . import bbb
from .models import OnlineAttendance

EARLY = dt.timedelta(minutes=15)          # the room can be opened 15 minutes before the start
LATE = dt.timedelta(minutes=30)           # … and joined until 30 minutes after the planned end


def _jd(d):
    return to_jalali(d).strftime("%Y/%m/%d")


def _students(oc):
    return oc.school_class.students.filter(status="active")


def _is_host(user, oc):
    return user.is_superuser or oc.created_by_id == user.pk or my_classes_qs(user).filter(pk=oc.school_class_id).exists()


def _is_member(user, oc):
    st = getattr(user, "student", None)
    return bool(st and st.status == "active" and st.school_class_id == oc.school_class_id)


def _window(oc, now=None):
    now = now or timezone.now()
    return oc.starts_at - EARLY <= now <= oc.ends_at + LATE


def _callback_sig(oc):
    return hmac.new(settings.SECRET_KEY.encode(), f"end:{oc.pk}".encode(), hashlib.sha256).hexdigest()[:24]


def expected_load(start, end, exclude=None):
    """Students expected online in [start, end) — scheduled classes that overlap (for the capacity check)."""
    qs = OnlineClass.objects.filter(starts_at__lt=end, ended_at__isnull=True).select_related("school_class")
    total = 0
    for o in qs:
        if exclude and o.pk == exclude:
            continue
        if o.ends_at > start:
            total += o.school_class.students.filter(status="active").count() + 1
    return total


def sync(oc, info=None):
    """Update attendance from the video server's participant list. Safe to call often."""
    if not bbb.enabled():
        return None
    try:
        info = info or bbb.meeting_info(oc)
    except bbb.BBBError:
        return None
    if not info:
        return None
    now = timezone.now()
    ids = [int(p["user_id"]) for p in info["people"] if p["user_id"].isdigit()]
    existing = {a.user_id: a for a in OnlineAttendance.objects.filter(online_class=oc, user_id__in=ids)}
    for uid in ids:
        a = existing.get(uid)
        if a:
            gap = (now - a.last_seen).total_seconds() / 60
            a.minutes += int(min(gap, 5))                       # a gap longer than 5 min = was away
            a.last_seen = now
            a.save(update_fields=["minutes", "last_seen"])
        else:
            OnlineAttendance.objects.create(online_class=oc, user_id=uid, first_join=now, last_seen=now, joins=1)
    if not oc.started_at:
        oc.started_at = now
        oc.save(update_fields=["started_at"])
    return info


# ============================================================================ teacher
@login_required
def online(request):
    if not (request.user.is_superuser or has(request.user, "online.manage")):
        raise PermissionDenied
    mark_seen(request.user, "online")
    classes = my_classes_qs(request.user)
    show_form = request.GET.get("new") or request.method == "POST"
    from .picker import class_picker
    now = timezone.now()
    upcoming = dict(OnlineClass.objects.filter(school_class__in=classes, starts_at__gte=now - dt.timedelta(hours=1))
                    .values_list("school_class").annotate(n=Count("id")).values_list("school_class", "n"))
    picker = class_picker(request, classes, upcoming)
    form = OnlineClassForm(request.POST or None, classes=classes, user=request.user,
                           initial={"school_class": picker["cls"].pk} if picker.get("cls") else None)
    if request.method == "POST" and form.is_valid():
        oc = form.save(commit=False)
        oc.starts_at = timezone.make_aware(dt.datetime.combine(form.cleaned_data["date"], form.cleaned_data["time"]))
        oc.created_by = request.user
        if not oc.link and not bbb.enabled():
            messages.error(request, "سرور کلاس آنلاین مدرسه هنوز راه‌اندازی نشده؛ فعلاً لینک کلاس (مثلاً اسکای‌روم) را وارد کنید.")
        else:
            oc.save()
            if bbb.enabled() and not oc.link:
                cap = bbb.config()["capacity"]
                load = expected_load(oc.starts_at, oc.ends_at)
                if load > cap:
                    messages.warning(request, f"در این ساعت حدود {load} نفر کلاس آنلاین دارند و ظرفیت سرور {cap} نفر است؛ "
                                              f"اگر ممکن است ساعت را جابه‌جا کنید.")
                elif load > cap * 0.8:
                    messages.info(request, f"این ساعت شلوغ است ({load} از {cap} نفر ظرفیت).")
            when = timezone.localtime(oc.starts_at)
            notify([s.user for s in _students(oc).filter(user__isnull=False)], "online", f"کلاس آنلاین: {oc.title}",
                   f"{_jd(when.date())} ساعت {when:%H:%M}", reverse("hub:my_online"))
            audit(request, "online_class", oc.title)
            messages.success(request, "کلاس آنلاین ساخته شد و به دانش‌آموزان خبر داده شد.")
            return redirect("hub:online_class", pk=oc.pk)
    if picker["mode"] == "pick" and not show_form:
        return render(request, "hub/online.html", {"form": form, "show_form": False, "picker": picker,
                                                   "bbb_on": bbb.enabled(), "bar_title": "کلاس آنلاین"})
    base = OnlineClass.objects.filter(school_class_id__in=picker.get("ids") or [c.pk for c in classes]
                                      ).select_related("school_class__grade")
    soon = list(base.filter(starts_at__gte=now - dt.timedelta(hours=4)).order_by("starts_at"))
    items = [o for o in soon if o.ends_at + LATE >= now and not (o.ended_at and not _window(o, now))]
    shown = {o.pk for o in items}
    past = base.exclude(pk__in=shown).filter(starts_at__lt=now).annotate(n=Count("presence")).order_by("-starts_at")[:30]
    from .mosaic import fa, tile, when
    tiles = [tile(reverse("hub:online_class", args=[o.pk]), o.title, "🎥", "purple",
                  f"{o.school_class.grade} {o.school_class.name}",
                  f"{when(o.starts_at)} · {fa(o.duration_minutes)} دقیقه" + (" · ضبط" if o.record else ""),
                  foot="● در حال برگزاری" if o.started_at and _window(o, now) else "", state="live",
                  urgent=bool(o.started_at) and _window(o, now),
                  countdown=None if (o.started_at and _window(o, now)) else
                  {"start": o.starts_at.isoformat(), "minutes": o.duration_minutes}) for o in items]
    old = [tile(reverse("hub:online_class", args=[o.pk]), o.title, "🎥", "slate",
                f"{o.school_class.grade} {o.school_class.name}", when(o.starts_at), foot=f"👥 {fa(o.n)} حاضر",
                done=True) for o in past]
    return render(request, "hub/online.html", {"form": form, "show_form": show_form, "tiles": tiles, "past": old,
                                               "picker": picker, "bbb_on": bbb.enabled(), "bar_title": "کلاس آنلاین"})


@login_required
def online_class(request, pk):
    oc = get_object_or_404(OnlineClass.objects.select_related("school_class__grade", "created_by"), pk=pk)
    if not _is_host(request.user, oc):
        raise PermissionDenied
    info, error = None, ""
    if bbb.enabled() and not oc.link and _window(oc):
        try:
            info = sync(oc)
        except Exception as e:                                   # noqa: BLE001 — the page must open anyway
            error = str(e)
    present = {a.user_id: a for a in OnlineAttendance.objects.filter(online_class=oc)}
    rows = []
    for s in _students(oc).order_by("last_name", "first_name"):
        a = present.get(s.user_id) if s.user_id else None
        rows.append({"s": s, "a": a, "now": bool(info and str(s.user_id) in {p["user_id"] for p in info["people"]})})
    return render(request, "hub/online_class.html", {
        "oc": oc, "rows": rows, "info": info, "error": error, "n_present": sum(1 for r in rows if r["a"]),
        "can_start": _window(oc), "bbb_on": bbb.enabled() and not oc.link,
        "recs": bbb.recordings(oc) if (bbb.enabled() and oc.record and not oc.link) else [],
        "bar_title": oc.title, "back_url": reverse("hub:online")})


@never_cache
@login_required
def online_start(request, pk):
    oc = get_object_or_404(OnlineClass.objects.select_related("school_class__grade"), pk=pk)
    if not _is_host(request.user, oc):
        raise PermissionDenied
    if oc.link:
        return redirect(oc.link)
    if not _window(oc):
        messages.error(request, "کلاس را از ۱۵ دقیقه قبل از شروع تا ۳۰ دقیقه بعد از پایانش می‌توان باز کرد.")
        return redirect("hub:online_class", pk=pk)
    if oc.ended_at:                         # reopened in its time window (e.g. the teacher's internet dropped)
        oc.ended_at = None
        oc.save(update_fields=["ended_at"])
    try:
        logout = request.build_absolute_uri(reverse("hub:online_class", args=[oc.pk]))
        cb = request.build_absolute_uri(reverse("hub:online_end_cb", args=[oc.pk, _callback_sig(oc)]))
        made = bbb.create(oc, logout, cb, _students(oc).count())
        url = bbb.join_url(oc, request.user, moderator=True, create_time=made["create_time"])
    except bbb.BBBError as e:
        messages.error(request, f"کلاس باز نشد: {e}")
        return redirect("hub:online_class", pk=pk)
    if not oc.started_at:
        oc.started_at = timezone.now()
        oc.save(update_fields=["started_at"])
        notify([s.user for s in _students(oc).filter(user__isnull=False)], "online", f"🔴 کلاس «{oc.title}» شروع شد",
               "برای ورود بزنید", reverse("hub:online_join", args=[oc.pk]))
        audit(request, "online_started", oc.title)
    return redirect(url)


@login_required
def online_end(request, pk):
    oc = get_object_or_404(OnlineClass, pk=pk)
    if request.method != "POST" or not _is_host(request.user, oc):
        raise PermissionDenied
    if bbb.enabled() and not oc.link:
        try:
            sync(oc)
            bbb.end(oc)
        except bbb.BBBError:
            pass
    oc.ended_at = timezone.now()
    oc.save(update_fields=["ended_at"])
    messages.success(request, "کلاس پایان یافت.")
    return redirect("hub:online_class", pk=pk)


def online_end_cb(request, pk, sig):
    """Called by the video server when a meeting ends (meta_endCallbackUrl)."""
    oc = OnlineClass.objects.filter(pk=pk).first()
    if not oc or not hmac.compare_digest(sig, _callback_sig(oc)):
        raise Http404
    if not oc.ended_at:
        oc.ended_at = timezone.now()
        oc.save(update_fields=["ended_at"])
    return HttpResponse("ok")


@login_required
def online_delete(request, pk):
    oc = get_object_or_404(OnlineClass, pk=pk)
    if request.method == "POST" and (oc.created_by_id == request.user.pk or request.user.is_superuser) and not oc.started_at:
        oc.delete()
        messages.success(request, "کلاس آنلاین حذف شد.")
    return redirect("hub:online")


# ============================================================================ students
@login_required
def my_online(request):
    st = getattr(request.user, "student", None)
    if not st:
        raise PermissionDenied
    mark_seen(request.user, "online")
    now = timezone.now()
    items = OnlineClass.objects.filter(school_class_id=st.school_class_id,
                                       starts_at__gte=now - dt.timedelta(hours=4)).order_by("starts_at")
    items = [o for o in items if o.ends_at + LATE >= now and not (o.ended_at and not _window(o, now))]
    past = OnlineClass.objects.filter(school_class_id=st.school_class_id).filter(
        Q(ended_at__isnull=False) | Q(starts_at__lt=now - dt.timedelta(hours=4))).order_by("-starts_at")[:15]
    mine = dict(OnlineAttendance.objects.filter(user=request.user).values_list("online_class_id", "minutes"))
    from .mosaic import fa, look, tile, when
    tiles, old = [], []
    for o in items:
        emoji, col = look(o.title, "🎥")
        live = bool(o.started_at) and _window(o, now)
        tiles.append(tile(reverse("hub:online_join", args=[o.pk]), o.title, "🎥", col,
                          "کلاس آنلاین" + (" · ضبط می‌شود" if o.record else ""),
                          f"{when(o.starts_at)} · {fa(o.duration_minutes)} دقیقه", urgent=live,
                          foot="🔴 معلم آمده — وارد شو" if live else "", state="live",
                          countdown=None if live else {"start": o.starts_at.isoformat(), "minutes": o.duration_minutes}))
    for o in past:
        recs = bbb.recordings(o) if (o.record and bbb.enabled() and not o.link) else []
        m = mine.get(o.pk)
        old.append(tile(recs[0]["url"] if recs else "#", o.title, "🎬" if recs else "🎥", "slate",
                        "فیلم کلاس — بزن تا پخش شود" if recs else "کلاس برگزارشده", when(o.starts_at),
                        foot="حاضر بودی ✓" if m is not None else "", state="good", done=m is not None))
    return render(request, "hub/my_online.html", {"tiles": tiles, "past": old, "bar_title": "کلاس آنلاین"})


@never_cache
@login_required
def online_join(request, pk):
    oc = get_object_or_404(OnlineClass.objects.select_related("school_class__grade"), pk=pk)
    if _is_host(request.user, oc) and not _is_member(request.user, oc):
        return redirect("hub:online_start", pk=pk)
    if not _is_member(request.user, oc):
        raise PermissionDenied
    if oc.link:
        return redirect(oc.link)
    if oc.ended_at and not _window(oc):
        messages.info(request, "این کلاس تمام شده است.")
        return redirect("hub:my_online")
    if not _window(oc):
        return render(request, "hub/online_wait.html", {"oc": oc, "early": True, "bar_title": oc.title,
                                                        "back_url": reverse("hub:my_online")})
    try:
        info = bbb.meeting_info(oc) if bbb.enabled() else None
    except bbb.BBBError:
        info = None
    if not info:
        return render(request, "hub/online_wait.html", {"oc": oc, "bar_title": oc.title,
                                                        "back_url": reverse("hub:my_online")})
    sync(oc, info)
    a, made = OnlineAttendance.objects.get_or_create(online_class=oc, user=request.user, defaults={
        "first_join": timezone.now(), "last_seen": timezone.now(), "joins": 1})
    if not made:
        OnlineAttendance.objects.filter(pk=a.pk).update(joins=a.joins + 1, last_seen=timezone.now())
    return redirect(bbb.join_url(oc, request.user, moderator=False, create_time=info["create_time"]))


@never_cache
@login_required
def online_status(request, pk):
    """Polled by the waiting room every few seconds."""
    oc = get_object_or_404(OnlineClass, pk=pk)
    if not (_is_member(request.user, oc) or _is_host(request.user, oc)):
        raise PermissionDenied
    running = False
    if bbb.enabled() and not oc.link and _window(oc):
        try:
            running = bbb.is_running(oc)
        except bbb.BBBError:
            running = False
    return JsonResponse({"running": running, "ended": bool(oc.ended_at) and not running})


# ============================================================================ managers: server status
@login_required
def online_server(request):
    if not (request.user.is_superuser or has(request.user, "settings.site") or has(request.user, "dashboard.founder")):
        raise PermissionDenied
    st = bbb.server_status()
    now = timezone.now()
    names = {bbb.meeting_id(o): o for o in OnlineClass.objects.filter(starts_at__gte=now - dt.timedelta(hours=6))}
    for m in st.get("meetings", []):
        m["oc"] = names.get(m["id"])
    # forecast for today: expected students per hour
    today = timezone.localdate()
    hours = []
    for h in range(7, 21):
        start = timezone.make_aware(dt.datetime.combine(today, dt.time(h)))
        n = expected_load(start, start + dt.timedelta(hours=1))
        if n:
            hours.append({"h": h, "n": n})
    cap = bbb.config()["capacity"]
    peak = max([x["n"] for x in hours] or [0])
    return render(request, "hub/online_server.html", {"st": st, "hours": hours, "cap": cap, "peak": peak,
                                                      "bar_title": "سرور کلاس آنلاین"})
