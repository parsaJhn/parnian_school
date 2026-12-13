"""«پیام‌های من»: inbox, sent (with read receipts per recipient), new text message or poll (with files)."""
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
from core.models import Message, MessageRecipient, SiteSettings, Survey, SurveyQuestion, SurveyRecipient, SurveyResponse
from core.permissions import has
from core.sms import send_sms
from core.tiles import mark_seen, notify
from core.views_auth import audit

from .files import save_files
from .scope import message_reach


@login_required
def messages_hub(request):
    mark_seen(request.user, "messages")
    unread = MessageRecipient.objects.filter(user=request.user, read_at__isnull=True).count()
    cats = [{"title": "پیام‌های دریافتی", "sub": "پیام‌ها و نظرسنجی‌هایی که برای شما آمده", "emoji": "📥",
             "url": reverse("hub:inbox"), "count": unread, "c1": "#60a5fa", "c2": "#2563eb"},
            {"title": "پیام‌های ارسالی", "sub": "ببینید چه کسی خوانده ✓✓", "emoji": "📤", "url": reverse("hub:sent"),
             "c1": "#34d399", "c2": "#059669"}]
    if message_reach(request.user).exists():
        cats.append({"title": "ارسال پیام جدید", "emoji": "✉️",
                     "sub": "به معلم، مربی، مشاور یا مدیر" if request.user.kind == "student" else "پیام متنی یا نظرسنجی",
                     "url": reverse("hub:compose"), "c1": "#a78bfa", "c2": "#6d28d9"})
    return render(request, "hub/messages_hub.html", {"cats": cats, "bar_title": "پیام‌های من"})


@login_required
def inbox(request):
    """Top: today's messages + every unread one (max 5 + «بیشتر»). Below: the archive with the range calendar."""
    mark_seen(request.user, "messages")
    mark_seen(request.user, "surveys")
    from .archive import archive, today_block
    from .mosaic import look, tile, when

    def make(r):
        m = r.message
        who = m.sender.display_name if m.sender_id else "سامانه"
        _, col = look(who)
        return tile(reverse("hub:message", args=[m.pk]), m.subject,
                    "📊" if m.poll_id else ("🔔" if not m.sender_id else "💬"), col, f"از {who}",
                    "" if m.poll_id else (m.body or "")[:90], foot=when(m.created_at),
                    dot=not r.read_at, state="today" if not r.read_at else "ok")

    base = MessageRecipient.objects.filter(user=request.user).select_related("message__sender", "message__poll")
    now = Q(read_at__isnull=True) | Q(message__created_at__date=timezone.localdate())
    top = today_block(request, [make(r) for r in base.filter(now).order_by("-message__created_at")[:100]],
                      title="امروز و خوانده‌نشده", empty="پیام تازه‌ای ندارید.")
    arc = archive(request, base.exclude(now).order_by("-message__created_at"), "message__created_at", make,
                  title="پیام‌های قبلی", empty="در این بازه پیامی نیست.")
    return render(request, "hub/inbox.html", {"top": top, "arc": arc, "bar_title": "پیام‌های دریافتی",
                                              "back_url": reverse("hub:messages")})


@login_required
def message_open(request, pk):
    rec = get_object_or_404(MessageRecipient.objects.select_related("message__sender", "message__poll"),
                            message_id=pk, user=request.user)
    m = rec.message
    if not rec.read_at:
        rec.read_at = timezone.now()
        rec.save(update_fields=["read_at"])
    poll, voted = None, None
    if m.poll_id:
        poll = m.poll
        q = poll.questions.first()
        voted = SurveyResponse.objects.filter(survey=poll, user=request.user).first()
        if request.method == "POST" and not voted and poll.is_open and q:
            picks = request.POST.getlist("opt")
            picks = [p for p in picks if p in q.options]
            if picks:
                SurveyResponse.objects.create(survey=poll, user=request.user,
                                              answers={str(q.pk): picks if q.kind == "multi" else picks[0]})
                messages.success(request, "رأی شما ثبت شد. ممنون!")
                return redirect("hub:message", pk=pk)
    return render(request, "hub/message_view.html", {
        "m": m, "files": m.files.all(), "poll": poll, "question": poll.questions.first() if poll else None,
        "voted": voted, "bar_title": "پیام", "back_url": reverse("hub:inbox"),
        "can_reply": m.sender_id and message_reach(request.user).filter(pk=m.sender_id).exists()})


def _no_receipt(user):
    """Recipients whose «seen» I may NOT see: everybody ranked above me (student → teacher → deputy → manager →
    GM → founder; a parent ranks below the school too). Peers (teachers, دبیرها, coaches, counsellors = rank 4)
    and people below me show their read status. Applies to single and group messages alike."""
    from core.models import User
    from .scope import _staff_with_rank_above, rank
    r = rank(user)
    if r == 0:
        return set()
    if r >= 5:                                               # students / parents: the whole school is above them
        ids = set(User.objects.filter(Q(kind="staff") | Q(is_superuser=True)).values_list("pk", flat=True))
        if r == 6:
            ids |= set(User.objects.filter(kind="student").values_list("pk", flat=True))
    else:
        ids = _staff_with_rank_above(r - 1)
    ids.discard(user.pk)
    return ids


@login_required
def sent(request):
    hide = _no_receipt(request.user)
    vis = ~Q(recipients__user_id__in=hide)
    base = Message.objects.filter(sender=request.user).annotate(
        n=Count("recipients", filter=vis), r=Count("recipients", filter=vis & Q(recipients__read_at__isnull=False)))
    from .archive import archive, today_block
    from .mosaic import fa, tile, when

    def make(m):
        return tile(reverse("hub:sent_view", args=[m.pk]), m.subject, "📊" if m.poll_id else "💬",
                    "green" if m.n and m.r == m.n else "blue", f"به {m.audience or '—'}",
                    "" if m.poll_id else (m.body or "")[:90], foot=when(m.created_at),
                    extra=f"✓✓ {fa(m.r)}/{fa(m.n)}" if m.n else "",
                    progress=round(100 * m.r / m.n) if m.n else None)

    today = Q(created_at__date=timezone.localdate())
    top = today_block(request, [make(m) for m in base.filter(today).order_by("-created_at")[:100]],
                      title="ارسال‌های امروز", empty="امروز پیامی نفرستاده‌اید.")
    arc = archive(request, base.exclude(today).order_by("-created_at"), "created_at", make,
                  title="پیام‌های ارسالی قبلی", empty="در این بازه پیامی نفرستاده‌اید.")
    return render(request, "hub/sent.html", {"top": top, "arc": arc, "bar_title": "پیام‌های ارسالی",
                                             "back_url": reverse("hub:messages")})


@login_required
def sent_view(request, pk):
    m = get_object_or_404(Message, pk=pk, sender=request.user)
    hide = _no_receipt(request.user)
    recs = list(m.recipients.select_related("user").order_by("read_at", "user__last_name"))
    for r in recs:
        r.hidden = r.user_id in hide
    results = None
    if m.poll_id:
        q = m.poll.questions.first()
        responses = list(SurveyResponse.objects.filter(survey=m.poll).select_related("user"))
        counts = {}
        voters = {}
        for r in responses:
            v = r.answers.get(str(q.pk))
            for x in (v if isinstance(v, list) else [v]):
                if x:
                    counts[x] = counts.get(x, 0) + 1
                    voters.setdefault(x, []).append(r.user.display_name)
        n = len(responses) or 1
        top = max(counts.values()) if counts else 0
        results = [{"opt": o, "n": counts.get(o, 0), "pct": round(100 * counts.get(o, 0) / n),
                    "top": bool(top and counts.get(o, 0) == top),
                    "who": [] if m.poll.anonymous else voters.get(o, [])} for o in q.options]
        if request.method == "POST" and request.POST.get("close"):
            m.poll.is_closed = not m.poll.is_closed
            m.poll.save(update_fields=["is_closed"])
            return redirect("hub:sent_view", pk=pk)
    return render(request, "hub/sent_view.html", {
        "m": m, "recs": recs, "files": m.files.all(), "results": results, "bar_title": "پیام ارسالی",
        "n_read": sum(1 for r in recs if r.read_at and not r.hidden),
        "n_vis": sum(1 for r in recs if not r.hidden), "back_url": reverse("hub:sent"),
        "voted_n": SurveyResponse.objects.filter(survey=m.poll).count() if m.poll_id else 0})


def deliver(sender, users, subject, body, request=None, poll=None, via_sms=False, audience="", files_from=None):
    """Creates the message + recipients + notifications (+ SMS). Used by compose, counselling notes, etc."""
    with transaction.atomic():
        m = Message.objects.create(sender=sender, subject=subject[:160], body=body, via_sms=via_sms,
                                   audience=audience[:200], poll=poll)
        MessageRecipient.objects.bulk_create([MessageRecipient(message=m, user=u) for u in users])
        m.file_error = save_files(files_from, [m], "message") if files_from is not None else ""
    notify(users, "messages", subject, body[:120], reverse("hub:message", args=[m.pk]))
    if via_sms:
        from core.views import _sms_targets
        site = SiteSettings.get().school_name
        for u in users:
            for mob in _sms_targets(u):
                send_sms(mob, f"{site}\n{subject}\n{body}"[:600], purpose="broadcast", sent_by=sender)
    return m


def compose_student(request, st):
    """Students: one recipient from a short list (own teachers, coaches, counsellor, manager) — no groups, no polls."""
    from .student_contacts import contacts
    people = contacts(st)
    by_id = {u.pk: u for u, *_ in people}
    if request.method == "POST":
        to = by_id.get(int(request.POST.get("to") or 0))
        body = request.POST.get("body", "").strip()
        if not to:
            messages.error(request, "گیرنده را از فهرست انتخاب کن.")
        elif not body:
            messages.error(request, "متن پیام را بنویس.")
        else:
            subject = request.POST.get("subject", "").strip()[:120] or f"پیام از {st.full_name}"
            m = deliver(request.user, [to], subject, body, request, audience=to.display_name, files_from=request)
            audit(request, "message_sent", f"{subject} → {to.display_name}")
            messages.success(request, f"پیامت برای {to.display_name} فرستاده شد ✅")
            if getattr(m, "file_error", ""):
                messages.warning(request, "فایل پیوست نشد: " + m.file_error)
            return redirect("hub:sent_view", pk=m.pk)
    groups = {}
    for u, label, emoji, g in people:
        groups.setdefault(g, []).append((u, label, emoji))
    to = request.GET.get("to")
    return render(request, "hub/compose_student.html", {
        "groups": list(groups.items()), "selected": int(to) if to and to.isdigit() else None,
        "bar_title": "پیام جدید", "back_url": reverse("hub:messages")})


@login_required
def compose(request):
    st = getattr(request.user, "student", None)
    if request.user.kind == "student" and st:
        return compose_student(request, st)
    kind = request.GET.get("kind") or request.POST.get("kind")
    allowed = message_reach(request.user)
    if not allowed.exists():
        raise PermissionDenied
    if kind not in ("text", "poll"):
        cats = [{"title": "پیام متنی", "sub": "متن و فایل پیوست", "emoji": "💬", "url": "?kind=text",
                 "c1": "#60a5fa", "c2": "#2563eb"},
                {"title": "نظرسنجی", "sub": "یک سؤال با هر تعداد گزینه", "emoji": "📊", "url": "?kind=poll",
                 "c1": "#f472b6", "c2": "#be185d"}]
        return render(request, "hub/compose_pick.html", {"cats": cats, "bar_title": "پیام جدید",
                                                         "back_url": reverse("hub:messages")})
    from core.views import picker_ctx
    from academics.models import SchoolClass
    from .scope import rank, reach_students
    from core.permissions import user_branch_ids
    classes = SchoolClass.objects.filter(is_active=True, pk__in=reach_students(request.user).values("school_class"))
    r = rank(request.user)
    if r <= 1:                                   # managers see every class of their branches, even an empty one
        classes = SchoolClass.objects.filter(is_active=True)
    elif r <= 3:
        classes = SchoolClass.objects.filter(is_active=True, branch_id__in=user_branch_ids(request.user))
    error = None
    if request.method == "POST":
        users, keys, ids = R.resolve(request, allowed)
        subject = request.POST.get("subject", "").strip()
        body = request.POST.get("body", "").strip()
        opts = [o.strip()[:120] for o in request.POST.getlist("opt") if o.strip()]
        opts = list(dict.fromkeys(opts))
        if not users:
            error = "گیرنده را انتخاب کنید (گروهی یا تک‌تک افراد)."
        elif not subject:
            messages.error(request, "عنوان را بنویسید." if kind == "text" else "سؤال نظرسنجی را بنویسید.")
        elif kind == "poll" and len(opts) < 2:
            messages.error(request, "حداقل دو گزینه بنویسید.")
        else:
            label = R.describe(keys, ids, R.group_options(request.user, allowed, students=True, classes=classes)) \
                or f"{fa(len(users))} نفر"
            poll = None
            if kind == "poll":
                poll = Survey.objects.create(title=subject, description=body, audience=label, created_by=request.user,
                                             anonymous=bool(request.POST.get("anonymous")))
                SurveyQuestion.objects.create(survey=poll, text=subject, kind="multi" if request.POST.get("multi") else "single",
                                              options=opts, order=0)
                SurveyRecipient.objects.bulk_create([SurveyRecipient(survey=poll, user=u) for u in users])
            sms = bool(request.POST.get("via_sms")) and has(request.user, "messages.send_sms")
            m = deliver(request.user, users, subject, body or ("نظرسنجی: " + subject), request, poll, sms, label,
                        files_from=request)
            audit(request, "message_sent", f"{subject} → {len(users)}")
            if getattr(m, "file_error", ""):
                messages.warning(request, "پیام رفت، ولی فایل پیوست نشد: " + m.file_error)
            messages.success(request, f"{'نظرسنجی' if poll else 'پیام'} برای {len(users)} نفر فرستاده شد.")
            return redirect("hub:sent_view", pk=m.pk)
    to = request.GET.get("to")
    ctx = picker_ctx(request.user, allowed, request, students=True, classes=classes, title="گیرندگان", error=error)
    if to and to.isdigit() and request.method != "POST":
        ctx["rc_ids"] = [int(to)]
        ctx["rc_people"].sort(key=lambda u: u.pk != int(to))      # reply: the sender on top, others can be added
    return render(request, "hub/compose.html", {"kind": kind, "bar_title": "پیام جدید",
                                                "pre_subject": request.POST.get("subject") or request.GET.get("subject", ""),
                                                "can_sms": has(request.user, "messages.send_sms"),
                                                "back_url": reverse("hub:compose"), **ctx})
