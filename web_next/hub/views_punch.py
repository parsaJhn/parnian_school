"""Staff check-in / check-out.

How it works
  * Every branch has a secret. Its printed QR (on the wall at the entrance) holds a signed link /p/<branch>/<sig>/.
  * Scanning: inside the app («ثبت ورود» → «اسکن») the phone camera opens and reads the QR (Android/Chrome);
    on any phone the normal camera app can scan it too — the link opens the site and records the punch.
  * Optional kiosk: a tablet at the door shows a QR that changes every 30 s (/punch/kiosk/<branch>/) — a photo
    of the code taken yesterday does not work today.
  * Manual entry (no phone / no camera): time can be adjusted; it counts only after the manager approves.
  * Safety: check-out without check-in today → warning; a second check-in the same day → two confirmations.
"""
import datetime as dt
import hashlib
import hmac
import time

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.export import wants_xlsx, xlsx_response
from core.jalali import parse_jalali
from core.models import Branch, User
from core.permissions import user_branch_ids
from core.tiles import mark_seen, notify
from core.views_auth import audit, client_ip

from .launcher import is_founder, is_manager, punches as can_punch
from .models import BranchPunchKey, StaffPunch

STEP = 30            # kiosk QR changes every 30 seconds


def _key(branch):
    k, _ = BranchPunchKey.objects.get_or_create(branch=branch)
    return k.secret


def _sig(branch, msg):
    return hmac.new(_key(branch).encode(), msg.encode(), hashlib.sha256).hexdigest()[:20]


def static_url(request, branch):
    return request.build_absolute_uri(reverse("hub:punch_scan", args=[branch.pk, _sig(branch, f"static:{branch.pk}")]))


def today_punches(user):
    start = timezone.make_aware(dt.datetime.combine(timezone.localdate(), dt.time.min))
    qs = StaffPunch.objects.filter(user=user, at__gte=start).exclude(status="rejected").order_by("at")
    out = {"in": None, "out": None, "all": list(qs)}
    for p in qs:
        if p.kind == "in" and out["in"] is None:
            out["in"] = p
        if p.kind == "out":
            out["out"] = p
    return out


def _branch_for(user):
    ids = user_branch_ids(user)
    return Branch.objects.filter(pk=ids[0]).first() if ids else None


def _warning(user, kind):
    """Text of the warning (and how many confirmations it needs) before recording."""
    t = today_punches(user)
    if kind == "out" and not t["in"]:
        return "شما امروز «ورود» ثبت‌شده ندارید. آیا مطمئنید که می‌خواهید «خروج» ثبت کنید؟", 1
    if kind == "in" and t["in"]:
        return (f"شما امروز یک بار در ساعت {timezone.localtime(t['in'].at):%H:%M} ورود ثبت کرده‌اید. "
                "آیا مطمئنید که می‌خواهید دوباره ورود ثبت کنید؟"), 2
    if kind == "out" and t["out"]:
        return (f"شما امروز یک بار در ساعت {timezone.localtime(t['out'].at):%H:%M} خروج ثبت کرده‌اید. "
                "آیا مطمئنید که می‌خواهید دوباره خروج ثبت کنید؟"), 2
    return "", 0


def _record(request, kind, method, branch, at=None, note=""):
    p = StaffPunch.objects.create(user=request.user, branch=branch, kind=kind, at=at or timezone.now(), method=method,
                                  status="pending" if method == "manual" else "approved", note=note[:200],
                                  ip=client_ip(request))
    audit(request, f"punch_{kind}", f"{method} {timezone.localtime(p.at):%H:%M}")
    if p.status == "pending":
        from core.permissions import users_with_perm
        bosses = [u for u in users_with_perm("staff.view_branch", branch.pk if branch else None) if u.pk != request.user.pk]
        notify(bosses, "approvals", f"ثبت دستی {p.get_kind_display()}: {request.user.display_name}",
               f"ساعت {timezone.localtime(p.at):%H:%M}", reverse("hub:punch_approvals"))
    return p


# ----------------------------------------------------------------------------- the two apps
@login_required
def punch(request, kind):
    if not can_punch(request.user):
        raise PermissionDenied
    request.session["punch_kind"] = kind
    request.session["punch_kind_at"] = time.time()
    branch = _branch_for(request.user)
    warn, steps = _warning(request.user, kind)
    if request.method == "POST":                                    # manual entry
        if steps and int(request.POST.get("confirm") or 0) < steps:
            messages.error(request, "ثبت انجام نشد: هشدار را تأیید نکردید.")
            return redirect(request.path)
        d = parse_jalali(request.POST.get("date")) or timezone.localdate()
        try:
            hh, mm = [int(x) for x in request.POST.get("time", "").split(":")[:2]]
            at = timezone.make_aware(dt.datetime.combine(d, dt.time(hh, mm)))
        except (ValueError, TypeError):
            messages.error(request, "ساعت را درست وارد کنید (مثلاً ۰۷:۴۵).")
            return redirect(request.path)
        if at > timezone.now() + dt.timedelta(minutes=5) or d < timezone.localdate() - dt.timedelta(days=7):
            messages.error(request, "زمان باید امروز یا حداکثر ۷ روز گذشته باشد و نه در آینده.")
            return redirect(request.path)
        _record(request, kind, "manual", branch, at, request.POST.get("note", ""))
        messages.success(request, f"{'ورود' if kind == 'in' else 'خروج'} دستی ثبت شد و پس از تأیید مدیر نهایی می‌شود.")
        return redirect("core:home")
    now = timezone.localtime()
    return render(request, "hub/punch.html", {
        "kind": kind, "label": "ورود" if kind == "in" else "خروج", "warn": warn, "steps": steps,
        "today": today_punches(request.user), "now_time": f"{now:%H:%M}", "branch": branch,
        "history": StaffPunch.objects.filter(user=request.user)[:10], "bar_title": "ثبت ورود" if kind == "in" else "ثبت خروج"})


@login_required
def punch_scan(request, branch_id, sig):
    """Target of the printed / kiosk QR."""
    branch = get_object_or_404(Branch, pk=branch_id)
    method, ok = "qr", hmac.compare_digest(sig, _sig(branch, f"static:{branch.pk}"))
    if not ok and request.GET.get("t"):                              # rotating kiosk code
        step = int(time.time() // STEP)
        try:
            t = int(request.GET["t"])
        except ValueError:
            t = -1
        ok = abs(step - t) <= 2 and hmac.compare_digest(sig, _sig(branch, f"kiosk:{branch.pk}:{t}"))
        method = "kiosk"
    if not ok:
        return render(request, "hub/punch_done.html", {"error": "این کد QR معتبر نیست یا منقضی شده است."}, status=400)
    if not can_punch(request.user):
        raise PermissionDenied
    ids = user_branch_ids(request.user)
    if len(ids) == 1 and branch.pk not in ids:        # one-branch staff: only their own branch's QR counts
        own = Branch.objects.filter(pk=ids[0]).first()
        return render(request, "hub/punch_done.html", {
            "error": f"این QR مربوط به «{branch.name}» است. ورود و خروج شما فقط با QR شعبه‌ی خودتان"
                     f"{' («' + own.name + '»)' if own else ''} ثبت می‌شود."}, status=403)
    kind = request.POST.get("kind") or (request.session.get("punch_kind")
                                        if time.time() - request.session.get("punch_kind_at", 0) < 600 else None)
    if kind not in ("in", "out"):
        kind = "out" if today_punches(request.user)["in"] else "in"
    warn, steps = _warning(request.user, kind)
    if steps and int(request.POST.get("confirm") or 0) < steps:
        return render(request, "hub/punch_confirm.html", {"kind": kind, "label": "ورود" if kind == "in" else "خروج",
                                                          "warn": warn, "steps": steps, "branch": branch})
    p = _record(request, kind, method, branch)
    request.session.pop("punch_kind", None)
    return render(request, "hub/punch_done.html", {"p": p, "branch": branch})


# ----------------------------------------------------------------------------- kiosk & QR codes (admin)
def _qr_svg(data, scale=8):
    import io
    import segno
    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="svg", scale=scale, dark="#1e1b4b", border=2)
    return buf.getvalue()


@login_required
def punch_qr(request):
    if not is_manager(request.user):
        raise PermissionDenied
    if request.method == "POST" and request.POST.get("rotate"):
        b = get_object_or_404(Branch, pk=request.POST["rotate"])
        BranchPunchKey.objects.filter(branch=b).delete()
        messages.success(request, f"کد شعبه‌ی {b} عوض شد؛ QR قبلی دیگر کار نمی‌کند. QR جدید را چاپ کنید.")
        return redirect("hub:punch_qr")
    ids = None if is_founder(request.user) else user_branch_ids(request.user)
    branches = Branch.objects.filter(is_active=True) if ids is None else Branch.objects.filter(pk__in=ids)
    return render(request, "hub/punch_qr.html", {"branches": branches, "bar_title": "QR ورود و خروج"})


@login_required
def punch_qr_svg(request, branch_id):
    if not is_manager(request.user):
        raise PermissionDenied
    b = get_object_or_404(Branch, pk=branch_id)
    return HttpResponse(_qr_svg(static_url(request, b)), content_type="image/svg+xml")


@login_required
def punch_kiosk(request, branch_id):
    if not is_manager(request.user):
        raise PermissionDenied
    b = get_object_or_404(Branch, pk=branch_id)
    if request.GET.get("svg"):
        step = int(time.time() // STEP)
        url = request.build_absolute_uri(reverse("hub:punch_scan", args=[b.pk, _sig(b, f"kiosk:{b.pk}:{step}")]))
        return HttpResponse(_qr_svg(f"{url}?t={step}", 12), content_type="image/svg+xml")
    return render(request, "hub/punch_kiosk.html", {"branch": b, "step": STEP})


# ----------------------------------------------------------------------------- managers
def _team_users(user):
    """Staff users a manager is responsible for (own branches; founder/GM: everyone) — never the people above."""
    qs = User.objects.filter(kind="staff", is_active=True, staff__isnull=False)
    if not is_founder(user) and "general_manager" not in user._role_codes:
        qs = qs.filter(staff__roles__branch_id__in=user_branch_ids(user))
    hidden = {"founder"} | ({"general_manager"} if not is_founder(user) else set())
    return qs.exclude(staff__roles__role__code__in=hidden).exclude(pk=user.pk).distinct()


@login_required
def punch_approvals(request):
    if not is_manager(request.user):
        raise PermissionDenied
    mark_seen(request.user, "approvals")
    team = _team_users(request.user)
    if request.method == "POST":
        p = get_object_or_404(StaffPunch, pk=request.POST.get("punch"), user__in=team, status="pending")
        if request.POST.get("time"):
            try:
                hh, mm = [int(x) for x in request.POST["time"].split(":")[:2]]
                p.at = timezone.make_aware(dt.datetime.combine(timezone.localtime(p.at).date(), dt.time(hh, mm)))
            except ValueError:
                pass
        p.status = "approved" if request.POST.get("decision") == "approve" else "rejected"
        p.decided_by, p.decided_at = request.user, timezone.now()
        p.save()
        notify(p.user, "tasks", f"{p.get_kind_display()} دستی شما {p.get_status_display()}",
               f"ساعت {timezone.localtime(p.at):%H:%M}", reverse("hub:punch_in" if p.kind == "in" else "hub:punch_out"))
        audit(request, "punch_decision", f"{p.user.display_name} {p.get_kind_display()} {p.get_status_display()}")
        messages.success(request, f"{p.get_kind_display()} {p.user.display_name} {p.get_status_display()}.")
        nxt = request.POST.get("next", "")
        return redirect(nxt if nxt.startswith("/") else reverse("hub:punch_report"))
    if not request.GET.get("legacy"):            # the separate approvals app is gone: approve in the day list
        d = StaffPunch.objects.filter(user__in=team, status="pending").order_by("at").first()
        if d:
            return redirect(reverse("hub:punch_report") + "?day=" + _jt(timezone.localtime(d.at).date()))
        return redirect("hub:punch_report")
    from .filters import FilterBar
    fbar = FilterBar(request, search_label="نام همکار")
    items = fbar.apply(StaffPunch.objects.filter(user__in=team, status="pending").select_related("user", "branch"),
                       branch="branch", search=["user__first_name", "user__last_name"], scope=False)
    return render(request, "hub/punch_approvals.html", {
        "items": items, "fbar": fbar,
        "recent": StaffPunch.objects.filter(user__in=team, method="manual").exclude(status="pending")
                  .select_related("user", "decided_by")[:20], "bar_title": "تأیید ورود و خروج"})


def _jt(d):
    from hub.archive import jtext
    return jtext(d)


def _fkeep(request):
    from django.utils.http import urlencode
    return urlencode([(k, v) for k, v in request.GET.items() if k in ("branch", "q", "role") and v])


def _punch_team(request):
    """(fbar, team users) — branch, staff type (role) and name filters."""
    from core.models import OrgRole
    from .filters import FilterBar
    base = _team_users(request.user).select_related("staff")
    roles = OrgRole.objects.filter(holders__staff__user__in=base).distinct().order_by("sort_order", "name") \
        if hasattr(OrgRole, "sort_order") else OrgRole.objects.filter(holders__staff__user__in=base).distinct()
    fbar = FilterBar(request, search_label="نام همکار",
                     choices=[("role", "نوع پرسنل", [(str(r.pk), r.name) for r in roles])])
    team = base
    if fbar.b:
        team = team.filter(staff__roles__branch_id=fbar.b)
    team = fbar.apply(team, search=["first_name", "last_name"], role="staff__roles__role_id")
    return fbar, list(team.distinct().order_by("last_name", "first_name"))


def _day_rows(team, day):
    start = timezone.make_aware(dt.datetime.combine(day, dt.time.min))
    end = timezone.make_aware(dt.datetime.combine(day, dt.time.max))
    by = {}
    for p in StaffPunch.objects.filter(user__in=team, at__gte=start, at__lte=end).select_related("branch").order_by("at"):
        by.setdefault(p.user_id, []).append(p)
    rows = []
    for u in team:
        ps = by.get(u.pk, [])
        ok = [p for p in ps if p.status != "rejected"]
        first_in = next((p for p in ok if p.kind == "in"), None)
        last_out = next((p for p in reversed(ok) if p.kind == "out"), None)
        hours = ""
        if first_in and last_out and last_out.at > first_in.at:
            mins = int((last_out.at - first_in.at).total_seconds() // 60)
            hours = f"{mins // 60}:{mins % 60:02d}"
        rows.append({"u": u, "punches": ps, "in": first_in, "out": last_out, "hours": hours,
                     "pending": [p for p in ps if p.status == "pending"]})
    # pending first, then people who punched (latest first), then nobody-yet
    rows.sort(key=lambda r: (not r["pending"], not r["punches"], r["u"].last_name))
    return rows


@login_required
def punch_report(request):
    """«سوابق ورود و خروج پرسنل»: today's tile on top, earlier days below (range calendar, 10/50/100).
    A day opens as a vertical list of every staff member in my scope with their punches; manual punches are
    approved right there (the separate approvals page is gone)."""
    if not is_manager(request.user):
        raise PermissionDenied
    mark_seen(request.user, "approvals")
    from django.db.models import Count
    from django.db.models.functions import TruncDate
    from core.jalali import fa, jdate
    from .archive import archive, today_block
    from .mosaic import tile
    fbar, team = _punch_team(request)
    today = timezone.localdate()
    day = parse_jalali(request.GET.get("day", ""))
    if day:
        rows = _day_rows(team, day)
        if wants_xlsx(request):
            return xlsx_response("punches", [("ورود و خروج", ["تاریخ", "نام", "سمت", "ورود", "خروج", "مدت", "وضعیت"], [
                [day, r["u"].display_name, r["u"].staff.title if hasattr(r["u"], "staff") else "",
                 timezone.localtime(r["in"].at).strftime("%H:%M") if r["in"] else "",
                 timezone.localtime(r["out"].at).strftime("%H:%M") if r["out"] else "", r["hours"],
                 "منتظر تأیید" if r["pending"] else ("ثبت نشده" if not r["punches"] else "")] for r in rows], None)])
        return render(request, "hub/punch_day.html", {
            "rows": rows, "day": day, "fbar": fbar, "is_today": day == today, "here": request.get_full_path(),
            "n_team": len(team), "n_in": sum(1 for r in rows if r["in"]), "n_out": sum(1 for r in rows if r["out"]),
            "n_pending": sum(len(r["pending"]) for r in rows), "n_missing": sum(1 for r in rows if not r["punches"]),
            "bar_title": "ورود و خروج " + jdate(day, "long"),
            "back_url": reverse("hub:punch_report") + (f"?{_fkeep(request)}" if _fkeep(request) else "")})

    keep = _fkeep(request)
    n = len(team)

    def day_url(d):
        return reverse("hub:punch_report") + f"?day={_jt(d)}" + (f"&{keep}" if keep else "")

    def make(x):
        d = x["day_date"]
        return tile(day_url(d), jdate(d, "long"), "🗓️", "orange" if x["pend"] else "indigo",
                    "ورود و خروج", f"{fa(x['people'])} نفر از {fa(n)} ثبت کرده‌اند",
                    foot=f"{fa(x['pend'])} منتظر تأیید" if x["pend"] else "", state="today" if x["pend"] else "ok")

    per_day = (StaffPunch.objects.filter(user__in=team).annotate(day_date=TruncDate("at")).values("day_date")
               .annotate(people=Count("user", distinct=True), pend=Count("pk", filter=Q(status="pending")))
               .order_by("-day_date"))
    t = per_day.filter(day_date=today).first() or {"people": 0, "pend": 0}
    pend_old = per_day.filter(day_date__lt=today, pend__gt=0)
    today_tiles = [tile(day_url(today), "امروز · " + jdate(today, "long"), "🕘", "teal", "ورود و خروج",
                        f"{fa(t['people'])} نفر از {fa(n)} ثبت کرده‌اند", foot=f"{fa(t['pend'])} منتظر تأیید"
                        if t["pend"] else "", state="today" if t["pend"] else "good", count=t["pend"])]
    today_tiles += [make(x) for x in pend_old[:20]]       # older days still waiting for approval stay on top
    top = today_block(request, today_tiles, title="امروز و منتظر تأیید")
    arc = archive(request, per_day.filter(day_date__lt=today), "day_date", make, title="روزهای قبل",
                  empty="در این بازه ثبتی نیست.")
    return render(request, "hub/punch_report.html", {"top": top, "arc": arc, "fbar": fbar, "n_team": n,
                                                     "bar_title": "ورود و خروج پرسنل"})
