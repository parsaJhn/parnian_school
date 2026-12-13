"""Shared question bank + archive of ready quizzes (reuse with «ارسال دوباره»)."""
import datetime as dt
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from academics.models import Quiz, QuizChoice, QuizQuestion, TARGET_CATEGORIES as REPORT_CATEGORIES
from academics.views import my_classes_qs
from core.jalali import parse_jalali
from core.models import Grade, Level
from core.permissions import has
from core.tiles import notify
from core.views_auth import audit

from .models import BankQuestion


def _can(user):
    return user.is_superuser or has(user, "quizzes.manage")


def save_to_bank(qq, quiz, cls, user):
    """Copy a quiz question into the shared bank (skips exact duplicates of the same author)."""
    choices = [{"text": c.text, "correct": c.is_correct} for c in qq.choices.all()]
    if BankQuestion.objects.filter(created_by=user, text=qq.text, subject=quiz.subject or "").exists():
        return
    BankQuestion.objects.create(level=cls.grade.level if cls else None, grade=cls.grade if cls else None,
                                subject=quiz.subject or "", kind=quiz.kind, text=qq.text, choices=choices,
                                points=qq.points, image=qq.image.name if qq.image else None, created_by=user)


def _filtered(request):
    qs = BankQuestion.objects.select_related("grade", "level", "created_by")
    g = request.GET
    if g.get("level"):
        qs = qs.filter(level_id=g["level"])
    if g.get("grade"):
        qs = qs.filter(grade_id=g["grade"])
    if g.get("subject"):
        qs = qs.filter(subject__contains=g["subject"].strip())
    if g.get("topic"):
        qs = qs.filter(topic__contains=g["topic"].strip())
    if g.get("kind") in ("mcq", "essay"):
        qs = qs.filter(kind=g["kind"])
    if g.get("difficulty"):
        qs = qs.filter(difficulty=g["difficulty"])
    if g.get("q"):
        qs = qs.filter(text__contains=g["q"].strip())
    if g.get("mine"):
        qs = qs.filter(created_by=request.user)
    return qs


@login_required
def bank_hub(request):
    if not _can(request.user):
        raise PermissionDenied
    cats = [{"title": "سؤال‌های بانک", "sub": f"{BankQuestion.objects.count()} سؤال از همه‌ی همکاران", "emoji": "🗃️",
             "url": reverse("hub:bank_list"), "c1": "#818cf8", "c2": "#4338ca"},
            {"title": "افزودن سؤال به بانک", "sub": "سؤال تستی یا تشریحی", "emoji": "➕", "url": reverse("hub:bank_add"),
             "c1": "#34d399", "c2": "#059669"},
            {"title": "آزمون‌های آماده", "sub": "آزمون‌های قبلی را دوباره بفرستید", "emoji": "♻️",
             "url": reverse("hub:quiz_archive"), "c1": "#fbbf24", "c2": "#d97706"}]
    return render(request, "hub/simple_cats.html", {"cats": cats, "title": "🗃️ بانک سؤالات", "bar_title": "بانک سؤالات",
                                                    "back_url": reverse("hub:exams")})


@login_required
def bank_list(request):
    if not _can(request.user):
        raise PermissionDenied
    qs = _filtered(request)
    subjects = BankQuestion.objects.values_list("subject", flat=True).distinct().order_by("subject")
    return render(request, "hub/bank_list.html", {
        "items": qs[:200], "n": qs.count(), "levels": Level.objects.all(), "grades": Grade.objects.all(),
        "subjects": [s for s in subjects if s], "bar_title": "سؤال‌های بانک", "back_url": reverse("hub:bank"),
        "difficulties": BankQuestion.LEVELS})


@login_required
def bank_add(request, pk=None):
    if not _can(request.user):
        raise PermissionDenied
    q = get_object_or_404(BankQuestion, pk=pk, created_by=request.user) if pk else None
    if request.method == "POST":
        kind = request.POST.get("kind", "mcq")
        text = request.POST.get("text", "").strip()
        choices = []
        if kind == "mcq":
            correct = request.POST.get("correct")
            for i in range(6):
                t = request.POST.get(f"c{i}", "").strip()
                if t:
                    choices.append({"text": t, "correct": str(i) == correct})
        errors = []
        if not text:
            errors.append("متن سؤال را بنویسید.")
        if not request.POST.get("subject", "").strip():
            errors.append("درس را بنویسید.")
        if kind == "mcq" and (len(choices) < 2 or not any(c["correct"] for c in choices)):
            errors.append("حداقل دو گزینه بنویسید و گزینه‌ی درست را انتخاب کنید.")
        if errors:
            for e in errors:
                messages.error(request, e)
        else:
            obj = q or BankQuestion(created_by=request.user)
            obj.kind, obj.text, obj.choices = kind, text, choices
            obj.subject = request.POST.get("subject", "").strip()[:60]
            obj.topic = request.POST.get("topic", "").strip()[:120]
            obj.difficulty = request.POST.get("difficulty", "medium")
            obj.grade = Grade.objects.filter(pk=request.POST.get("grade") or 0).first()
            obj.level = obj.grade.level if obj.grade else Level.objects.filter(pk=request.POST.get("level") or 0).first()
            try:
                obj.points = Decimal(request.POST.get("points") or 1)
            except Exception:
                obj.points = Decimal(1)
            if request.FILES.get("image"):
                obj.image = request.FILES["image"]
            obj.save()
            messages.success(request, "سؤال در بانک ذخیره شد. ممنون از مشارکت شما 🌱")
            return redirect("hub:bank_add" if request.POST.get("again") else "hub:bank_list")
    return render(request, "hub/bank_add.html", {"q": q, "grades": Grade.objects.select_related("level"),
                                                 "levels": Level.objects.all(), "difficulties": BankQuestion.LEVELS,
                                                 "bar_title": "افزودن سؤال", "back_url": reverse("hub:bank")})


@login_required
def bank_json(request):
    """For the quiz builder: «افزودن از بانک سؤال»."""
    if not _can(request.user):
        raise PermissionDenied
    qs = _filtered(request)[:60]
    return JsonResponse({"items": [{"id": q.pk, "kind": q.kind, "text": q.text, "choices": q.choices,
                                    "points": float(q.points), "subject": q.subject, "topic": q.topic,
                                    "grade": str(q.grade or ""), "difficulty": q.get_difficulty_display()} for q in qs]})


@login_required
def bank_used(request, pk):
    BankQuestion.objects.filter(pk=pk).update(used=models_F("used") + 1)
    return JsonResponse({"ok": True})


def models_F(name):
    from django.db.models import F
    return F(name)


# ----------------------------------------------------------------------------- ready quizzes (reuse)
@login_required
def quiz_archive(request):
    if not _can(request.user):
        raise PermissionDenied
    qs = Quiz.objects.filter(source__isnull=True).select_related("created_by").annotate(
        n_q=Count("questions"), n_copies=Count("copies")).prefetch_related("classes__grade")
    if request.GET.get("q"):
        from core.search import smart_search
        qs, fuzzy = smart_search(qs, request.GET["q"], ["title", "subject", "created_by__last_name"])
        if fuzzy:
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    if request.GET.get("mine"):
        qs = qs.filter(created_by=request.user)
    from .mosaic import fa, look, tile
    tiles = []
    for q in qs[:200]:
        emoji, col = look(q.subject, "📝")
        tiles.append(tile(reverse("hub:quiz_resend", args=[q.pk]), q.title, emoji, col,
                          f"{'تستی' if q.kind == 'mcq' else 'تشریحی'} · {q.subject}",
                          f"{fa(q.n_q)} سؤال · {q.created_by.display_name}", foot="♻️ ارسال به…",
                          extra=f"{fa(q.n_copies)} بار" if q.n_copies else ""))
    return render(request, "hub/quiz_archive.html", {"tiles": tiles, "bar_title": "بانک آزمون",
                                                     "back_url": reverse("hub:exams")})


@login_required
def quiz_resend(request, pk):
    """«ارسال به»: copy a ready quiz (with its questions) to other classes and dates."""
    if not _can(request.user):
        raise PermissionDenied
    src = get_object_or_404(Quiz, pk=pk)
    classes = my_classes_qs(request.user)
    if request.method == "POST":
        picked = classes.filter(pk__in=request.POST.getlist("classes"))
        d1, d2 = parse_jalali(request.POST.get("open_date")), parse_jalali(request.POST.get("close_date"))
        try:
            t1 = dt.time(*[int(x) for x in request.POST.get("open_time", "08:00").split(":")[:2]])
            t2 = dt.time(*[int(x) for x in request.POST.get("close_time", "20:00").split(":")[:2]])
        except ValueError:
            t1 = t2 = None
        if not picked or not d1 or not d2 or t1 is None:
            messages.error(request, "کلاس‌ها و زمان شروع و پایان را کامل انتخاب کنید.")
        else:
            with transaction.atomic():
                q = Quiz.objects.create(kind=src.kind, category=request.POST.get("category") or src.category,
                                        source=src, title=src.title, subject=src.subject, max_score=src.max_score,
                                        opens_at=timezone.make_aware(dt.datetime.combine(d1, t1)),
                                        closes_at=timezone.make_aware(dt.datetime.combine(d2, t2)),
                                        duration_minutes=src.duration_minutes, release=src.release,
                                        shuffle=src.shuffle, created_by=request.user)
                q.classes.set(picked)
                for qq in src.questions.prefetch_related("choices"):
                    new = QuizQuestion.objects.create(quiz=q, text=qq.text, order=qq.order, points=qq.points,
                                                      image=qq.image.name if qq.image else None)
                    QuizChoice.objects.bulk_create([QuizChoice(question=new, text=c.text, is_correct=c.is_correct)
                                                    for c in qq.choices.all()])
            studs = [s.user for c in picked for s in c.students.filter(status="active", user__isnull=False)]
            notify(studs, "quizzes", f"آزمون جدید: {q.title}", q.subject, "/my/quizzes/")
            audit(request, "quiz_resent", f"{q.title} → {picked.count()} کلاس")
            messages.success(request, f"آزمون برای {len(studs)} دانش‌آموز فرستاده شد.")
            return redirect("hub:grading")
    return render(request, "hub/quiz_resend.html", {"src": src, "classes": classes, "categories": REPORT_CATEGORIES,
                                                    "questions": src.questions.prefetch_related("choices"),
                                                    "bar_title": "ارسال دوباره‌ی آزمون",
                                                    "back_url": reverse("hub:quiz_archive")})
