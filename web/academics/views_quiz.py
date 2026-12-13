"""Quizzes: «آزمون تستی» (four choices, graded automatically) and «آزمون تشریحی» (written answers, graded by the teacher).

How scores are graded and announced
- Test (mcq): graded automatically when the student hands in.
  release = immediate → the student sees the score at once and it goes into «نمرات من».
  release = manual    → the teacher announces all scores with one click («اعلام نمره‌ها»).
- Essay: the teacher scores every answer (0 … the question's بارم) on the grading page. «اعلام نمره‌ها» announces
  every graded hand-in; hand-ins graded after that are announced as soon as they are saved.
Announcing = GradeEntry (gradebook, linked to the quiz) + a notification to the student. After announcing, the
student can review his answers (tests: his choice and the right one; essays: score and the teacher's comment).
"""
import datetime as dt
import random
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.jalali import JalaliDateField
from core.permissions import has, require
from core.tiles import mark_seen, notify
from core.views_auth import audit

from .forms import ClassPickerMixin
from .models import GradeEntry, Quiz, QuizAnswer, QuizAttempt, QuizChoice, QuizQuestion, SchoolClass
from .views import my_classes_qs

MAX_IMAGE = 5 * 1024 * 1024
RELEASE_CHOICES = [("immediate", "خودکار: هر دانش‌آموز بلافاصله بعد از تحویل، نمره‌اش را می‌بیند"),
                   ("manual", "خودم: بعد از آزمون، با یک کلیک نمره‌ها را اعلام می‌کنم")]


class QuizForm(ClassPickerMixin, forms.ModelForm):
    school_class = forms.ModelChoiceField(SchoolClass.objects.none(), label="کلاس")
    whole_grade = forms.BooleanField(label="برای همه‌ی کلاس‌های این پایه در همین شعبه", required=False)
    open_date = JalaliDateField(label="تاریخ شروع", year_from=1404)
    open_time = forms.TimeField(label="ساعت شروع", widget=forms.TimeInput(attrs={"type": "time"}))
    close_date = JalaliDateField(label="تاریخ پایان", year_from=1404)
    close_time = forms.TimeField(label="ساعت پایان", widget=forms.TimeInput(attrs={"type": "time"}))

    category = forms.ChoiceField(label="این آزمون در کدام کارنامه ثبت شود؟ *",
                                 choices=[("", "انتخاب کنید…")] + list(Quiz._meta.get_field("category").choices))
    field_order = ["school_class", "whole_grade", "category", "title", "subject", "topic", "open_date", "open_time",
                   "close_date", "close_time", "duration_minutes", "max_score", "release", "shuffle"]

    class Meta:
        model = Quiz
        fields = ["category", "title", "subject", "topic", "duration_minutes", "max_score", "release", "shuffle", "allow_files"]
        widgets = {"release": forms.RadioSelect}
        help_texts = {"max_score": "نمره‌ی نهایی به این مقیاس تبدیل می‌شود (معمولاً ۲۰)."}

    def __init__(self, *a, classes=None, kind="mcq", user=None, **kw):
        super().__init__(*a, **kw)
        self.setup_picker(classes)
        from .courses import subject_field
        subject_field(self, user, classes)
        self.fields["release"].choices = RELEASE_CHOICES
        self.fields["max_score"].widget.attrs.update(min=1, max=100)
        if kind == "essay":
            del self.fields["release"]          # essays: always announced by the teacher
        else:
            del self.fields["allow_files"]      # multiple choice: nothing to attach

    def clean_max_score(self):
        v = self.cleaned_data["max_score"]
        if not v or v <= 0 or v > 100:
            raise forms.ValidationError("بین ۱ تا ۱۰۰.")
        return v

    def clean(self):
        c = super().clean()
        if all(c.get(k) for k in ("open_date", "open_time", "close_date", "close_time")):
            c["opens_at"] = timezone.make_aware(dt.datetime.combine(c["open_date"], c["open_time"]))
            c["closes_at"] = timezone.make_aware(dt.datetime.combine(c["close_date"], c["close_time"]))
            if c["closes_at"] <= c["opens_at"]:
                self.add_error("close_time", "پایان باید بعد از شروع باشد.")
        return c


def _dec(v, default=None):
    try:
        return Decimal(str(v).strip().replace("/", ".").replace("٫", "."))
    except (InvalidOperation, ValueError):
        return default


def _parse_questions(request, kind, old_images):
    """mcq:   q-<n>-text, q-<n>-c0..c3, q-<n>-correct (0..3), q-<n>-image, q-<n>-keep (old question id)
       essay: q-<n>-text, q-<n>-points, q-<n>-image, q-<n>-keep"""
    out, errors = [], []
    idx = sorted({int(k.split("-")[1]) for k in request.POST if k.startswith("q-") and k.endswith("-text")})
    for n in idx:
        text = request.POST.get(f"q-{n}-text", "").strip()
        choices = [request.POST.get(f"q-{n}-c{i}", "").strip() for i in range(4)] if kind == "mcq" else []
        if not text and not any(choices):
            continue
        num = len(out) + len(errors) + 1
        item = {"text": text, "choices": choices, "correct": None, "points": Decimal(1),
                "from_bank": bool(request.POST.get(f"q-{n}-bank")), "keep": request.POST.get(f"q-{n}-keep")}
        if not text:
            errors.append(f"سؤال {num}: متن سؤال را بنویسید.")
            continue
        if kind == "mcq":
            correct = request.POST.get(f"q-{n}-correct")
            if sum(1 for c in choices if c) < 2:
                errors.append(f"سؤال {num}: حداقل دو گزینه بنویسید.")
                continue
            if correct not in {"0", "1", "2", "3"} or not choices[int(correct)]:
                errors.append(f"سؤال {num}: گزینه‌ی درست را انتخاب نکرده‌اید.")
                continue
            item["correct"] = int(correct)
        else:
            pts = _dec(request.POST.get(f"q-{n}-points") or 1)
            if pts is None or pts <= 0 or pts > 100:
                errors.append(f"سؤال {num}: بارم باید عددی بین ۰ و ۱۰۰ باشد.")
                continue
            item["points"] = pts
        img = request.FILES.get(f"q-{n}-image")
        if img and (img.size > MAX_IMAGE or not (img.content_type or "").startswith("image/")):
            errors.append(f"سؤال {num}: عکس باید تصویر و کمتر از ۵ مگابایت باشد.")
            continue
        item["image"] = img or old_images.get(request.POST.get(f"q-{n}-keep", ""), None)
        out.append(item)
    if not out and not errors:
        errors.append("حداقل یک سؤال بسازید.")
    return out, errors


# ----------------------------------------------------------------------------- announcing
def _announce_attempt(att, teacher=None, tell=True):
    """Write the attempt's score into the gradebook and tell the student."""
    quiz = att.quiz
    score = att.score20
    if score is None or not att.submitted_at:
        return False
    from .gradebook import place
    GradeEntry.objects.filter(quiz=quiz, student=att.student).exclude(batch=f"quiz-{quiz.pk}").delete()
    place(att.student, att.student.school_class, quiz.subject or "آزمون", quiz.category, score, quiz.max_score,
          quiz.title, teacher or quiz.created_by, f"quiz-{quiz.pk}", quiz=quiz)
    if tell and att.student.user_id:
        notify(att.student.user, "grades", f"نمره‌ی آزمون «{quiz.title}»: {score:g} از {quiz.max_score:g}", "",
               f"/my/quizzes/{quiz.pk}/")
    return True


def _announce(quiz, teacher):
    n = 0
    with transaction.atomic():
        quiz.is_published = True
        quiz.save(update_fields=["is_published"])
        for att in quiz.attempts.filter(submitted_at__isnull=False).select_related("student", "quiz"):
            n += _announce_attempt(att, teacher)
    return n


# ----------------------------------------------------------------------------- teacher side
def quiz_status(q, now):
    """(label, chip colour) of a quiz annotated with n_ungraded."""
    if q.opens_at > now:
        return "در انتظار شروع", ""
    if q.closes_at >= now:
        return "در حال برگزاری", "blue"
    if q.kind == "essay" and getattr(q, "n_ungraded", 0):
        return f"{q.n_ungraded} برگه منتظر تصحیح", "orange"
    if q.results_visible():
        return "نمره‌ها اعلام شد", "green"
    return "منتظر اعلام نمره", "orange"


def annotated_quizzes(qs):
    return qs.annotate(n_att=Count("attempts", filter=Q(attempts__submitted_at__isnull=False), distinct=True),
                       n_q=Count("questions", distinct=True),
                       n_ungraded=Count("attempts", filter=Q(attempts__submitted_at__isnull=False,
                                                             attempts__graded_at__isnull=True), distinct=True))


@login_required
@require("quizzes.manage")
def quiz_manage(request):
    mark_seen(request.user, "quizzes")
    now = timezone.now()
    qs = annotated_quizzes(Quiz.objects.filter(created_by=request.user).prefetch_related("classes__grade"))
    rows = []
    for q in qs:
        label, color = quiz_status(q, now)
        rows.append({"q": q, "status": label, "color": color})
    return render(request, "academics/quiz_manage.html", {"rows": rows})


@login_required
def quiz_edit(request, pk=None):
    if not pk and not (request.user.is_superuser or has(request.user, "quizzes.manage")):
        raise PermissionDenied
    quiz = _quiz_or_403(request, pk) if pk else None
    if quiz and quiz.attempts.exists():
        messages.error(request, "این آزمون شرکت‌کننده دارد و دیگر قابل ویرایش نیست.")
        return redirect("academics:quiz_results", pk=quiz.pk)
    kind = quiz.kind if quiz else request.GET.get("kind") or request.POST.get("kind")
    if kind not in {"mcq", "essay"}:
        return redirect("hub:exams")
    classes = my_classes_qs(request.user)
    if quiz:                                   # a superior editing a teacher's quiz keeps the quiz's classes
        ids = set(classes.values_list("pk", flat=True)) | set(quiz.classes.values_list("pk", flat=True))
        classes = SchoolClass.objects.filter(pk__in=ids)
    initial = {"max_score": 20}
    if quiz:
        o, c = timezone.localtime(quiz.opens_at), timezone.localtime(quiz.closes_at)
        initial = {"open_date": o.date(), "open_time": o.time(), "close_date": c.date(), "close_time": c.time(),
                   "school_class": quiz.classes.first()}
    else:
        start = timezone.localtime() + dt.timedelta(days=1)
        initial.update(open_date=start.date(), open_time=dt.time(8, 0), close_date=start.date(),
                       close_time=dt.time(20, 0))
    form = QuizForm(request.POST or None, instance=quiz, classes=classes, initial=initial, kind=kind, user=request.user)
    old_images = {str(q.pk): q.image.name for q in quiz.questions.all() if q.image} if quiz else {}
    q_errors = []
    if request.method == "POST":
        questions, q_errors = _parse_questions(request, kind, old_images)
        if form.is_valid() and not q_errors:
            with transaction.atomic():
                quiz = form.save(commit=False)
                quiz.kind = kind
                if kind == "essay":
                    quiz.release = "manual"
                quiz.opens_at, quiz.closes_at = form.cleaned_data["opens_at"], form.cleaned_data["closes_at"]
                if not quiz.created_by_id:
                    quiz.created_by = request.user
                quiz.save()
                cls = form.cleaned_data["school_class"]
                targets = (classes.filter(branch=cls.branch, grade=cls.grade) if form.cleaned_data.get("whole_grade")
                           else classes.filter(pk=cls.pk))
                quiz.classes.set(targets)
                quiz.questions.all().delete()
                for i, q in enumerate(questions):
                    qq = QuizQuestion(quiz=quiz, text=q["text"], order=i, points=q["points"])
                    if isinstance(q["image"], str):
                        qq.image.name = q["image"]
                    elif q["image"]:
                        qq.image = q["image"]
                    qq.save()
                    for j, ch in enumerate(q["choices"]):
                        if ch:
                            QuizChoice.objects.create(question=qq, text=ch, is_correct=(j == q["correct"]))
                    if not q.get("from_bank") and not q.get("keep"):
                        from hub.bank import save_to_bank
                        save_to_bank(qq, quiz, cls, request.user)
            studs = [s.user for c in quiz.classes.all() for s in c.students.filter(status="active", user__isnull=False)]
            if not pk:
                notify(studs, "quizzes", f"آزمون جدید: {quiz.title}",
                       f"{quiz.subject} · {quiz.get_kind_display()}", "/my/quizzes/")
            audit(request, "quiz_saved", f"{quiz.title} · {len(questions)} سؤال")
            messages.success(request, f"آزمون با {len(questions)} سؤال ذخیره شد و برای {len(studs)} دانش‌آموز فرستاده شد.")
            return redirect("hub:quizzes")
    if request.method == "POST":         # keep what the teacher typed after an error
        existing = []
        idx = sorted({int(k.split("-")[1]) for k in request.POST if k.startswith("q-") and k.endswith("-text")})
        for n in idx:
            cor = request.POST.get(f"q-{n}-correct", "")
            existing.append({"text": request.POST.get(f"q-{n}-text", ""),
                             "choices": [request.POST.get(f"q-{n}-c{i}", "") for i in range(4)],
                             "correct": int(cor) if cor.isdigit() else None,
                             "points": request.POST.get(f"q-{n}-points", "1"),
                             "keep": request.POST.get(f"q-{n}-keep", "")})
    elif quiz:
        existing = []
        for q in quiz.questions.prefetch_related("choices"):
            ch = list(q.choices.all())
            existing.append({"text": q.text, "choices": [c.text for c in ch] + [""] * (4 - len(ch)),
                             "correct": next((i for i, c in enumerate(ch) if c.is_correct), None),
                             "points": f"{q.points:g}", "keep": str(q.pk), "image": q.image})
    else:
        existing = []
    if not existing:
        existing = [{"text": "", "choices": ["", "", "", ""], "correct": None, "points": "1", "keep": ""}]
    return render(request, "academics/quiz_edit.html", {"form": form, "quiz": quiz, "q_errors": q_errors,
                                                        "existing": existing, "kind": kind,
                                                        "kind_label": dict(Quiz.KINDS)[kind]})


@login_required
@require_POST
def quiz_delete(request, pk):
    quiz = _quiz_or_403(request, pk)
    if quiz.attempts.exists():
        messages.error(request, "این آزمون شرکت‌کننده دارد و حذف نمی‌شود.")
    else:
        audit(request, "quiz_deleted", quiz.title)
        quiz.delete()
        messages.success(request, "آزمون حذف شد.")
    return redirect("hub:quizzes")


def quiz_access(user, quiz):
    """The creator and everyone above the creator (branch heads, deputies of that branch, GM, founder) can open,
    edit, grade and comment on a quiz; monitor.all sees everything."""
    if user.is_superuser or quiz.created_by_id == user.pk or has(user, "monitor.all"):
        return True
    if getattr(user, "kind", "") != "staff":
        return False
    from hub.scope import superiors
    return superiors(quiz.created_by).filter(pk=user.pk).exists()


def _quiz_or_403(request, pk, **kw):
    quiz = get_object_or_404(Quiz, pk=pk, **kw)
    if not quiz_access(request.user, quiz):
        raise PermissionDenied
    return quiz


def _can_see_results(user, quiz):
    return quiz_access(user, quiz)


@login_required
def quiz_results(request, pk):
    quiz = get_object_or_404(Quiz, pk=pk)
    if not _can_see_results(request.user, quiz):
        raise PermissionDenied
    owner = quiz_access(request.user, quiz)
    if request.method == "POST" and owner and request.POST.get("publish"):
        n = _announce(quiz, request.user)
        audit(request, "quiz_published", f"{quiz.title} · {n}")
        messages.success(request, f"نمره‌ی {n} دانش‌آموز اعلام شد و در «نمرات من» آن‌ها ثبت شد.")
        return redirect("academics:quiz_results", pk=pk)
    if request.method == "POST" and owner and request.POST.get("feedback"):      # per-student note
        att = get_object_or_404(QuizAttempt, pk=request.POST.get("att"), quiz=quiz)
        att.teacher_comment = request.POST.get("comment", "").strip()[:300]
        att.save(update_fields=["teacher_comment"])
        if att.teacher_comment and att.student.user_id:
            notify([att.student.user], "quizzes", f"بازخورد آزمون «{quiz.title}»", att.teacher_comment[:120], "/my/quizzes/")
        messages.success(request, f"بازخورد برای {att.student} ثبت شد.")
        return redirect("academics:quiz_results", pk=pk)
    attempts = list(quiz.attempts.select_related("student", "student__school_class", "quiz")
                    .order_by("graded_at", "-correct", "student__last_name"))
    submitted = [a for a in attempts if a.submitted_at]
    students = [s for c in quiz.classes.all() for s in c.students.filter(status="active")]
    done = {a.student_id for a in attempts}
    q_stats = []
    for q in quiz.questions.prefetch_related("choices"):
        ans = QuizAnswer.objects.filter(question=q, attempt__submitted_at__isnull=False)
        if quiz.kind == "mcq":
            total = ans.count()
            right = ans.filter(choice__is_correct=True).count()
            pct = round(100 * right / total) if total else 0
        else:
            scored = [a.score for a in ans if a.score is not None]
            total = len(scored)
            pct = round(100 * float(sum(scored)) / (float(q.points) * total)) if total else 0
        q_stats.append({"q": q, "total": total, "pct": pct})
    if request.GET.get("export") == "xlsx":
        from core.export import xlsx_response
        return xlsx_response(f"quiz_{quiz.pk}", [(quiz.title[:30], ["دانش‌آموز", "کلاس", "درست", "از", "نمره", "تحویل"],
                                                 [[a.student.full_name, a.student.school_class or "", a.correct, a.total,
                                                   float(a.score20) if a.score20 is not None else "", a.submitted_at]
                                                  for a in attempts] + [[s.full_name, s.school_class or "", "", "",
                                                                         "شرکت نکرد", ""]
                                                                        for s in students if s.pk not in done], None)])
    scores = [a.score20 for a in submitted if a.score20 is not None]
    ungraded = [a for a in submitted if quiz.kind == "essay" and not a.graded_at]
    return render(request, "academics/quiz_results.html", {
        "quiz": quiz, "owner": owner, "attempts": attempts, "submitted": submitted, "ungraded": ungraded,
        "missing": [s for s in students if s.pk not in done], "q_stats": q_stats,
        "avg": round(sum(scores) / len(scores), 2) if scores else None,
        "can_publish": owner and not quiz.results_visible() and bool(submitted) and len(ungraded) < len(submitted),
        "closed": quiz.closes_at < timezone.now()})


@login_required
def quiz_grade(request, pk, att_pk):
    """One student's paper: every question with the answer, a score per question, «قبلی / بعدی» at the top;
    «ثبت» saves the total into the gradebook (the quiz's report-card category) and opens the next paper."""
    quiz = _quiz_or_403(request, pk)
    order = list(quiz.attempts.filter(submitted_at__isnull=False).select_related("student")
                 .order_by("student__last_name", "student__first_name"))
    att = next((a for a in order if a.pk == int(att_pk)), None)
    if att is None:
        raise Http404
    i = order.index(att)
    prev_att, next_att = (order[i - 1] if i else None), (order[i + 1] if i + 1 < len(order) else None)
    questions = list(quiz.questions.prefetch_related("choices"))
    answers = {a.question_id: a for a in att.answers.select_related("choice")}
    errors = []
    if request.method == "POST":
        total, rows = Decimal(0), []
        for n, q in enumerate(questions, 1):
            v = _dec(request.POST.get(f"s{q.pk}", ""))
            if v is None or v < 0 or v > q.points:
                errors.append(f"سؤال {n}: نمره باید بین ۰ و {q.points:g} باشد.")
                continue
            rows.append((q, v))
            total += v
        if not errors:
            with transaction.atomic():
                for q, v in rows:
                    QuizAnswer.objects.update_or_create(attempt=att, question=q, defaults={"score": v})
                att.score, att.graded_at = total, timezone.now()
                att.teacher_comment = request.POST.get("comment", "")[:300]
                att.save(update_fields=["score", "graded_at", "teacher_comment"])
                _announce_attempt(att, quiz.created_by, tell=quiz.is_published)
            audit(request, "quiz_graded", f"{quiz.title} · {att.student.full_name} · {att.score20:g}")
            messages.success(request, f"برگه‌ی {att.student.full_name} ثبت شد: {att.score20:g} از {quiz.max_score:g} "
                                      f"(در کارنامه‌ی «{quiz.get_category_display()}»).")
            if next_att:
                return redirect("academics:quiz_grade", pk=quiz.pk, att_pk=next_att.pk)
            messages.info(request, "این آخرین برگه بود ✓")
            return redirect("hub:grading_quiz", pk=quiz.pk)
    items = []
    for q in questions:
        a = answers.get(q.pk)
        choices = list(q.choices.all())
        right = bool(a and a.choice_id and a.choice and a.choice.is_correct)
        if request.method == "POST":
            val = request.POST.get(f"s{q.pk}", "")
        elif a and a.score is not None:
            val = f"{a.score:g}"
        elif quiz.kind == "mcq":
            val = f"{q.points:g}" if right else "0"
        else:
            val = ""
        items.append({"q": q, "a": a, "val": val, "choices": choices, "right": right,
                      "picked": a.choice_id if a else None})
    return render(request, "academics/quiz_grade.html", {
        "quiz": quiz, "att": att, "items": items, "errors": errors, "pos": i + 1, "count": len(order),
        "prev_att": prev_att, "next_att": next_att, "total_points": sum((q.points for q in questions), Decimal(0)),
        "bar_title": f"برگه‌ی {att.student.full_name}", "back_url": reverse("hub:grading_quiz", args=[quiz.pk])})


# ----------------------------------------------------------------------------- student side
def _student(request):
    st = getattr(request.user, "student", None)
    if not st:
        raise PermissionDenied
    return st


@login_required
def my_quizzes(request):
    st = _student(request)
    mark_seen(request.user, "quizzes")
    now = timezone.now()
    quizzes = (Quiz.objects.filter(classes=st.school_class_id).distinct().prefetch_related("questions")
               if st.school_class_id else Quiz.objects.none())
    atts = {a.quiz_id: a for a in QuizAttempt.objects.filter(student=st).select_related("quiz")}
    rows = [{"q": q, "att": atts.get(q.pk), "open": q.opens_at <= now <= q.closes_at, "upcoming": q.opens_at > now}
            for q in quizzes]
    rows.sort(key=lambda r: (not r["open"], not r["upcoming"], -r["q"].opens_at.timestamp()))
    from hub.mosaic import fa, look, tile, when
    active, past = [], []
    for r in rows:
        q, att = r["q"], r["att"]
        emoji, color = look(q.subject, "📝")
        label = f"{'تستی' if q.kind == 'mcq' else 'تشریحی'} · {q.subject}" if q.subject else q.get_kind_display()
        url = reverse("academics:quiz_take", args=[q.pk])
        sub = f"{when(q.opens_at)} · {fa(q.duration_minutes)} دقیقه"
        if att and att.submitted_at:
            score = att.score20 if q.results_visible() else None
            past.append(tile(url, q.title, emoji, color, label, sub, done=True, state="good",
                             foot=(f"نمره {fa(f'{score:g}')} از {fa(f'{q.max_score:g}')}" if score is not None
                                   else "تحویل دادی ✓")))
        elif r["open"]:
            active.append(tile(url, q.title, emoji, color, label, "ادامه بده، هنوز تمام نشده" if att else sub,
                               foot=f"باز است تا {fa(timezone.localtime(q.closes_at).strftime('%H:%M'))}", state="today",
                               urgent=True))
        elif r["upcoming"]:
            active.append(tile(url, q.title, emoji, color, label, sub, countdown={
                "start": q.opens_at.isoformat(), "minutes": int((q.closes_at - q.opens_at).total_seconds() // 60)}))
        else:
            past.append(tile(url, q.title, emoji, color, label, sub, foot="شرکت نکردی", state="late", done=True))
    return render(request, "academics/my_quizzes.html", {"active": active, "past": past[:40], "now": now,
                                                         "bar_title": "آزمون‌های من",
                                                         "back_url": reverse("hub:my_exams")})


def _review(att):
    answers = {a.question_id: a for a in att.answers.select_related("choice")}
    return [{"q": q, "a": answers.get(q.pk), "choices": list(q.choices.all())}
            for q in att.quiz.questions.prefetch_related("choices")]


@login_required
def quiz_take(request, pk):
    st = _student(request)
    quiz = get_object_or_404(Quiz.objects.filter(classes=st.school_class_id).distinct(), pk=pk)
    now = timezone.now()
    att = QuizAttempt.objects.filter(quiz=quiz, student=st).first()
    if att and att.submitted_at:
        return render(request, "academics/quiz_done.html", {
            "quiz": quiz, "att": att, "review": _review(att) if quiz.results_visible() else None})
    if not (quiz.opens_at <= now <= quiz.closes_at):
        messages.error(request, "این آزمون الان باز نیست.")
        return redirect("academics:my_quizzes")
    if not att:
        att = QuizAttempt.objects.create(quiz=quiz, student=st, total=quiz.questions.count())
    deadline = min(quiz.closes_at, att.started_at + dt.timedelta(minutes=quiz.duration_minutes))
    questions = list(quiz.questions.prefetch_related("choices"))
    if request.method == "POST":
        late = now > deadline + dt.timedelta(minutes=1)
        correct = 0
        with transaction.atomic():
            for q in questions:
                if quiz.kind == "mcq":
                    cid = request.POST.get(f"q{q.pk}")
                    ch = next((c for c in q.choices.all() if str(c.pk) == cid), None) if not late else None
                    QuizAnswer.objects.update_or_create(attempt=att, question=q, defaults={"choice": ch})
                    correct += bool(ch and ch.is_correct)
                else:
                    text = "" if late else request.POST.get(f"t{q.pk}", "").strip()[:5000]
                    img = None if (late or not quiz.allow_files) else request.FILES.get(f"i{q.pk}")
                    if img and (img.size > MAX_IMAGE or not (img.content_type or "").startswith("image/")):
                        img = None
                    ans, _ = QuizAnswer.objects.update_or_create(attempt=att, question=q,
                                                                 defaults={"text_answer": text})
                    if img:
                        ans.image = img
                        ans.save(update_fields=["image"])
            att.correct, att.total, att.submitted_at = correct, len(questions), now
            att.save()
        if quiz.kind == "mcq" and quiz.release == "immediate":
            _announce_attempt(att)
        msg = "را برای تصحیح فرستاد" if quiz.kind == "essay" else "را تحویل داد"
        notify(quiz.created_by, "quizzes", f"{st.full_name} آزمون «{quiz.title}» {msg}", "",
               f"/quizzes/{quiz.pk}/results/")
        return render(request, "academics/quiz_done.html", {
            "quiz": quiz, "att": att, "late": late, "review": _review(att) if quiz.results_visible() else None})
    if quiz.shuffle:
        random.Random(att.pk).shuffle(questions)
    return render(request, "academics/quiz_take.html", {"quiz": quiz, "questions": questions, "deadline": deadline})
