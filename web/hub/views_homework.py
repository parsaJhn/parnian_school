"""Students' homework: colourful tiles that stay until the deadline; a full page per homework with the teacher's
files on top (photos shown large, audio playable) and an answer box (text + photos) for homework that
is answered in the site. The teacher sees the answers on the homework page."""
import hashlib
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from academics.models import ATTACH_KINDS, HomeworkAnswerFile, HomeworkSubmission
from core.jalali import fa
from core.tiles import mark_seen, notify

from .files import is_image

PALETTE = [("#60a5fa", "#2563eb"), ("#34d399", "#059669"), ("#f472b6", "#db2777"), ("#fbbf24", "#d97706"),
           ("#a78bfa", "#6d28d9"), ("#fb923c", "#ea580c"), ("#2dd4bf", "#0d9488"), ("#f87171", "#dc2626")]
EMOJI = [("ریاضی", "🔢"), ("حساب", "🔢"), ("فارسی", "📖"), ("خوانداری", "📖"), ("نگارش", "✍️"), ("املا", "✍️"),
         ("علوم", "🔬"), ("زبان", "🌍"), ("انگلیسی", "🌍"), ("قرآن", "📗"), ("عربی", "📙"), ("هدیه", "🌙"),
         ("دینی", "🌙"), ("پیام", "🌙"), ("اجتماعی", "🗺️"), ("مطالعات", "🗺️"), ("هنر", "🎨"), ("نقاشی", "🎨"),
         ("ورزش", "⚽"), ("تربیت بدنی", "⚽"), ("کامپیوتر", "💻"), ("رایانه", "💻"), ("کار و فناوری", "🛠️"),
         ("تفکر", "💡"), ("فیزیک", "🧲"), ("شیمی", "⚗️"), ("زیست", "🌱"), ("هندسه", "📐")]
MAX_ANSWER_FILES = 4


def look(subject):
    sub = subject or ""
    emoji = next((e for k, e in EMOJI if k in sub), "📚")
    i = int(hashlib.md5(sub.encode()).hexdigest(), 16) % len(PALETTE)
    return emoji, PALETTE[i]


def due_text(d, today):
    n = (d - today).days
    if n < 0:
        return "مهلت گذشته", "late"
    if n == 0:
        return "مهلت: امروز", "today"
    if n == 1:
        return "مهلت: فردا", "soon"
    return f"{fa(n)} روز مانده", "ok"


def _me(request):
    st = getattr(request.user, "student", None)
    if not st:
        raise PermissionDenied
    return st


@login_required
def my_homework(request):
    st = _me(request)
    mark_seen(request.user, "homework")
    today = timezone.localdate()
    subs = (HomeworkSubmission.objects.filter(student=st).select_related("homework")
            .prefetch_related("homework__attachments").order_by("homework__due_date", "homework__id"))
    from .mosaic import tile
    tiles, past, late, n_todo = [], [], [], 0
    for s in subs:
        hw = s.homework
        emoji, colors = look(hw.subject)
        text, state = due_text(hw.due_date, today)
        n = len(hw.attachments.all())
        url = reverse("hub:homework_view", args=[hw.pk])
        if hw.due_date >= today:                         # stays as a tile until the deadline
            n_todo += s.status == "todo" and not s.answered_at
            tiles.append(tile(url, hw.title, emoji, colors, hw.subject, hw.get_category_display(), foot="⏳ " + text,
                              state=state, done=s.status != "todo", urgent=s.status == "todo" and state == "today",
                              extra="✉️ جواب فرستادی" if s.answered_at and s.status == "todo" else (f"📎 {fa(n)}" if n else "")))
        else:
            if s.status == "todo" and not s.answered_at:
                late.append({"hw": hw})
            foot = ("بررسی شد" + (f" · {fa(f'{s.score:g}')}" if s.score is not None else "")) if s.status == "checked"                 else ("انجام شد ✓" if s.status == "done" else ("جواب فرستادی" if s.answered_at else "انجام نشد"))
            past.append((hw.due_date, tile(url, hw.title, emoji, colors, hw.subject, foot=foot,
                                           state="good" if s.status != "todo" else "late", done=s.status != "todo")))
    past = [t for _, t in sorted(past, key=lambda x: x[0], reverse=True)]
    return render(request, "hub/my_homework.html", {
        "tiles": tiles, "past": past[:40], "n_todo": n_todo, "late": late[:10], "bar_title": "تکالیف من",
        "back_url": reverse("hub:my_exams")})


@login_required
def homework_view(request, pk):
    st = _me(request)
    s = get_object_or_404(HomeworkSubmission.objects.select_related("homework__created_by", "homework__school_class"),
                          homework_id=pk, student=st)
    hw = s.homework
    today = timezone.localdate()
    locked = s.status == "checked"
    if request.method == "POST" and not locked:
        action = request.POST.get("action")
        if action == "answer":
            note = request.POST.get("note", "").strip()[:4000]
            sent = request.FILES.getlist("files")
            files = sent[: max(0, MAX_ANSWER_FILES - s.files.count())] if hw.allow_files else []
            if sent and not hw.allow_files:
                messages.warning(request, "برای این تکلیف معلم فرستادن فایل را باز نکرده؛ فقط متن فرستاده شد.")
            elif len(sent) > len(files):
                messages.warning(request, f"حداکثر {fa(MAX_ANSWER_FILES)} فایل برای هر تکلیف؛ بقیه فرستاده نشد.")
            bad = []
            for f in files:
                ext = os.path.splitext(f.name)[1].lower()
                if ext not in ATTACH_KINDS and is_image(f):
                    f.name = os.path.splitext(f.name)[0] + ".jpg"
                    ext = ".jpg"
                if ext not in ATTACH_KINDS or f.size > 20 * 1024 * 1024:
                    bad.append(f.name)
                    continue
                HomeworkAnswerFile.objects.create(submission=s, file=f, name=f.name[:200])
            if note or files:                            # the teacher decides «done» / the score, not the student
                s.note = note or s.note
                s.answered_at = timezone.now()
                s.save()
                notify(hw.created_by, "homework", f"جواب تکلیف: {st.full_name}", hw.title,
                       reverse("academics:homework_detail", args=[hw.pk]))
                messages.success(request, "جوابت برای معلم فرستاده شد ✅")
            elif not sent:
                messages.error(request, "اول جوابت را بنویس یا عکسش را انتخاب کن.")
            if bad:
                messages.warning(request, "این فایل‌ها فرستاده نشد (فقط عکس، PDF یا صدا تا ۲۰ مگابایت): " + "، ".join(bad))
        elif action == "remove" and request.POST.get("file"):
            HomeworkAnswerFile.objects.filter(submission=s, pk=request.POST["file"]).delete()
        return redirect("hub:homework_view", pk=pk)
    atts = list(hw.attachments.all())
    emoji, (c1, c2) = look(hw.subject)
    text, state = due_text(hw.due_date, today)
    return render(request, "hub/homework_view.html", {
        "s": s, "hw": hw, "images": [a for a in atts if a.kind == "image"], "audios": [a for a in atts if a.kind == "audio"],
        "docs": [a for a in atts if a.kind not in ("image", "audio")], "answer_files": s.files.all(),
        "can_add_files": hw.allow_files and s.files.count() < MAX_ANSWER_FILES, "locked": locked, "emoji": emoji, "c1": c1, "c2": c2,
        "due": text, "state": state, "bar_title": hw.subject, "back_url": reverse("hub:my_homework")})
