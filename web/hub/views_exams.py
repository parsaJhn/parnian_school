"""«آزمون‌ها و تکالیف» (teacher), grading, reminders; «نمره و کارنامه» (teacher / student / parent)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from academics.models import Quiz, QuizAttempt, REPORT_CARDS, SchoolClass, Student
from academics.views import _grouped, my_classes_qs
from academics.views_quiz import annotated_quizzes, quiz_status
from core.permissions import has
from core.tiles import mark_seen, notify

from . import reportcard


def to_grade(user):
    """answers waiting for this teacher: submitted essay attempts of their quizzes not graded yet (open or closed)"""
    from academics.models import QuizAttempt
    return QuizAttempt.objects.filter(quiz__created_by=user, quiz__kind="essay", submitted_at__isnull=False,
                                      graded_at__isnull=True).count()


def _teacher(user):
    if not (user.is_superuser or has(user, "quizzes.manage") or has(user, "homework.manage")):
        raise PermissionDenied


@login_required
def exams(request):
    _teacher(request.user)
    mark_seen(request.user, "quizzes")
    pending = to_grade(request.user)
    u = request.user
    qz, hw = u.is_superuser or has(u, "quizzes.manage"), u.is_superuser or has(u, "homework.manage")
    new = reverse("academics:quiz_new")
    cats = []
    if qz:
        cats += [{"title": "آزمون تستی جدید", "sub": "چهارگزینه‌ای؛ نمره خودکار", "emoji": "➕", "url": new + "?kind=mcq",
                  "c1": "#34d399", "c2": "#059669"},
                 {"title": "آزمون تشریحی جدید", "sub": "پاسخ نوشتاری یا عکس؛ تصحیح با شما", "emoji": "✍️",
                  "url": new + "?kind=essay", "c1": "#2dd4bf", "c2": "#0f766e"},
                 {"title": "تصحیح آزمون‌ها", "sub": (f"{pending} پاسخ منتظر تصحیح" if pending else "همه تصحیح شده"),
                  "emoji": "✔️", "url": reverse("hub:grading"), "count": pending, "c1": "#818cf8", "c2": "#4338ca"},
                 {"title": "همه‌ی آزمون‌ها", "sub": "جاری، آینده و گذشته", "emoji": "📝", "url": reverse("hub:quizzes"),
                  "c1": "#a78bfa", "c2": "#6d28d9"}]
    if hw:
        cats.append({"title": "تکالیف", "sub": "تکلیف جدید، جواب‌ها و نمره", "emoji": "📚",
                     "url": reverse("academics:homework_manage"), "c1": "#fb923c", "c2": "#c2410c"})
    cats.append({"title": "بانک آزمون", "sub": "آزمون‌های آماده؛ دوباره بفرستید", "emoji": "🗃️",
                 "url": reverse("hub:quiz_archive"), "c1": "#fbbf24", "c2": "#d97706"})
    return render(request, "hub/simple_cats.html", {"cats": cats, "title": "📝 آزمون‌ها و تکالیف",
                                                    "bar_title": "آزمون‌ها و تکالیف"})


@login_required
def quizzes(request):
    """New quiz / grading buttons + every quiz in view: running, upcoming and finished, with the branch / grade /
    class filter (managers see their units, a teacher sees own quizzes)."""
    _teacher(request.user)
    from .launcher import is_manager
    from .mosaic import fa, look, tile, when
    from .picker import class_picker
    u = request.user
    now = timezone.now()
    boss = u.is_superuser or is_manager(u)
    classes = my_classes_qs(u)
    picker = class_picker(request, classes)
    from academics.views_quiz import quiz_access
    if boss:                                   # managers: their units' quizzes + their own
        qs = Quiz.objects.filter(Q(classes__in=picker["ids"]) | Q(created_by=u))
    else:                                      # a teacher: every own quiz (narrowed only when a class is picked)
        qs = Quiz.objects.filter(created_by=u)
        if request.GET.get("class"):
            qs = qs.filter(classes__in=picker["ids"])
    qs = qs.distinct().select_related("created_by").prefetch_related("classes__grade")
    from core.jalali import MONTHS, to_jalali
    from django.utils.http import urlencode
    current, past = [], []
    for q in annotated_quizzes(qs.order_by("opens_at"))[:600]:
        label, color = quiz_status(q, now)
        emoji, col = look(q.subject, "📝")
        url = reverse("hub:grading_quiz", args=[q.pk]) if quiz_access(u, q) else ""
        cls = "، ".join(f"{c.grade} {c.name}" for c in q.classes.all())[:60]
        t = tile(url, q.title, emoji, col, f"{q.subject}{' · ' + q.topic if q.topic else ''} · {cls}",
                 f"{fa(q.n_att)} شرکت‌کننده" + ("" if q.created_by_id == u.pk else f" · {q.created_by.display_name}"),
                 foot=label, extra=when(q.closes_at if q.opens_at <= now else q.opens_at),
                 state={"blue": "live", "orange": "today", "green": "good"}.get(color, "ok"))
        if q.closes_at >= now:
            current.append(t)
        else:
            j = to_jalali(timezone.localtime(q.closes_at).date())
            past.append({"q": q, "t": t, "folder": f"{q.subject or 'بدون درس'}||{q.topic or 'بدون مبحث'}",
                         "month": f"{j.year}-{j.month:02d}", "month_label": f"{MONTHS[j.month - 1]} {j.year}"})
    past.sort(key=lambda r: r["q"].closes_at, reverse=True)          # newest first
    base = {k: v for k, v in request.GET.items() if k in ("branch", "grade", "class") and v}
    folder, month = request.GET.get("folder", ""), request.GET.get("month", "")
    folders, months, folder_tiles = [], [], []
    if folder:                                       # inside one folder: its quizzes, filterable by month
        rows = [r for r in past if r["folder"] == folder]
        months = list(dict.fromkeys((r["month"], r["month_label"]) for r in rows))
        if month:
            rows = [r for r in rows if r["month"] == month]
        folder_tiles = [r["t"] for r in rows]
    else:                                            # folders by subject → topic
        groups = {}
        for r in past:
            groups.setdefault(r["folder"], []).append(r)
        for key, rows in groups.items():
            subj, topic = key.split("||")
            emoji, col = look(subj, "📁")
            folders.append(tile("?" + urlencode({**base, "folder": key}), subj, "📁", col, topic,
                                f"{fa(len(rows))} آزمون", extra=f"آخرین: {rows[0]['month_label']}"))
    tiles = current
    cats = [{"title": "آزمون تستی جدید", "emoji": "➕", "url": reverse("academics:quiz_new") + "?kind=mcq",
             "c1": "#34d399", "c2": "#059669"},
            {"title": "آزمون تشریحی جدید", "emoji": "✍️", "url": reverse("academics:quiz_new") + "?kind=essay",
             "c1": "#2dd4bf", "c2": "#0f766e"},
            {"title": "تصحیح آزمون‌ها", "emoji": "✔️", "url": reverse("hub:grading"), "c1": "#818cf8", "c2": "#4338ca",
             "count": to_grade(u), "sub": (f"{to_grade(u)} پاسخ منتظر تصحیح" if to_grade(u) else "")},
            {"title": "بانک آزمون", "emoji": "🗃️", "url": reverse("hub:quiz_archive"), "c1": "#fbbf24", "c2": "#d97706"}]
    keep = request.GET.copy()
    keep.pop("t", None)
    return render(request, "hub/quizzes.html", {"cats": cats, "picker": picker, "tiles": tiles, "folders": folders, "folder": folder,
                                                "folder_name": folder.replace("||", " · "), "folder_tiles": folder_tiles,
                                                "months": months, "month": month, "n_past": len(past),
                                                "base_q": urlencode(base),
                                                "keep": keep.urlencode(), "bar_title": "آزمون‌ها", "back_url": reverse("hub:exams")})


@login_required
def grading(request):
    _teacher(request.user)
    now = timezone.now()
    from .picker import class_picker
    mine = Quiz.objects.filter(created_by=request.user)
    classes = my_classes_qs(request.user).filter(quizzes__in=mine).distinct()
    waiting = {}
    for q in annotated_quizzes(mine).prefetch_related("classes"):
        if q.kind == "essay" and q.n_ungraded:
            for c in q.classes.all():
                waiting[c.pk] = waiting.get(c.pk, 0) + q.n_ungraded
    picker = class_picker(request, classes, waiting)
    if picker["mode"] == "pick":
        return render(request, "hub/grading.html", {"picker": picker, "bar_title": "تصحیح آزمون‌ها",
                                                    "back_url": reverse("hub:quizzes")})
    if not picker.get("single"):
        mine = mine.filter(classes__in=picker["ids"]).distinct()
    qs = annotated_quizzes(mine.prefetch_related("classes__grade")).order_by("-opens_at")
    from .mosaic import fa, look, tile, when
    tiles = []
    for q in qs[:150]:
        label, color = quiz_status(q, now)
        assigned = sum(c.students.filter(status="active").count() for c in q.classes.all())
        emoji, col = look(q.subject, "📝")
        state = {"blue": "live", "orange": "today", "green": "good"}.get(color, "ok")
        tiles.append(tile(reverse("hub:grading_quiz", args=[q.pk]), q.title, emoji, col,
                          f"{'تستی' if q.kind == 'mcq' else 'تشریحی'} · {q.get_category_display()}",
                          "، ".join(f"{c.grade} {c.name}" for c in q.classes.all()) + f" · {when(q.opens_at)}",
                          foot=label, state=state, urgent=color == "orange", done=color == "green",
                          extra=f"{fa(q.n_att)}/{fa(assigned)}",
                          progress=round(100 * q.n_att / assigned) if assigned else 0))
    return render(request, "hub/grading.html", {"tiles": tiles, "picker": picker, "bar_title": "تصحیح آزمون‌ها",
                                                "back_url": reverse("hub:quizzes")})


@login_required
def grading_quiz(request, pk):
    from academics.views_quiz import quiz_access
    quiz = get_object_or_404(Quiz, pk=pk)
    if not quiz_access(request.user, quiz):
        raise PermissionDenied
    students = sorted({s.pk: s for c in quiz.classes.all() for s in c.students.filter(status="active")}.values(),
                      key=lambda s: (s.last_name, s.first_name))
    atts = {a.student_id: a for a in quiz.attempts.select_related("quiz")}
    if request.method == "POST":
        ids = [request.POST["remind"]] if request.POST.get("remind") else []
        targets = [s for s in students if (str(s.pk) in ids or request.POST.get("remind_all"))
                   and not (atts.get(s.pk) and atts[s.pk].submitted_at) and s.user_id]
        n = remind_students(request, quiz, targets)
        messages.success(request, f"پیام یادآوری برای {n} دانش‌آموز جداگانه فرستاده شد." if n else
                         "دانش‌آموزی برای یادآوری نبود.")
        return redirect("hub:grading_quiz", pk=pk)
    done, todo = [], []
    for s in students:
        a = atts.get(s.pk)
        if a and a.submitted_at:
            graded = bool(a.graded_at) or quiz.kind == "mcq"
            done.append({"s": s, "a": a, "graded": graded, "score": a.score20,
                         "status": "تصحیح شد" if a.graded_at else ("تصحیح خودکار" if quiz.kind == "mcq" else "منتظر تصحیح"),
                         "color": "green" if a.graded_at else ("blue" if quiz.kind == "mcq" else "orange")})
        else:
            todo.append({"s": s, "a": a, "status": "در حال انجام" if a else "انجام نداده", "color": "orange" if a else "red"})
    first = next((r for r in done if not r["a"].graded_at), done[0] if done else None)
    return render(request, "hub/grading_quiz.html", {
        "quiz": quiz, "done": done, "todo": todo, "n": len(students), "first": first,
        "n_wait": sum(1 for r in done if not r["a"].graded_at), "bar_title": quiz.title,
        "closed": quiz.closes_at < timezone.now(), "editable": not atts, "back_url": reverse("hub:quizzes")})


def remind_students(request, quiz, students):
    """One separate, friendly message per student (in «پیام‌های من») + the usual notification."""
    from .views_messages import deliver
    n = 0
    when = f" تا {timezone.localtime(quiz.closes_at):%H:%M}" if quiz.closes_at > timezone.now() else ""
    for s in students:
        body = (f"{s.first_name} عزیزم، سلام 🌸" + chr(10) +
                f"آزمون «{quiz.title}»{(' درس ' + quiz.subject) if quiz.subject else ''} برایت فرستاده شده و هنوز "
                f"انجامش نداده‌ای. لطفاً{when} انجامش بده؛ منتظر جوابت هستم." + chr(10) +
                f"موفق باشی 🌱" + chr(10) + request.user.display_name)
        deliver(request.user, [s.user], f"یادآوری آزمون «{quiz.title}»", body, request, audience=s.full_name)
        n += 1
    return n


@login_required
def attempt_review(request, pk, att_pk):
    """MCQ: one question per screen with «بعدی / قبلی» (auto-graded). Essay → grading page."""
    quiz = get_object_or_404(Quiz, pk=pk)
    if quiz.created_by_id != request.user.pk and not request.user.is_superuser:
        raise PermissionDenied
    att = get_object_or_404(QuizAttempt.objects.select_related("student"), pk=att_pk, quiz=quiz)
    if quiz.kind == "essay":
        return redirect("academics:quiz_grade", pk=quiz.pk, att_pk=att.pk)
    answers = {a.question_id: a for a in att.answers.select_related("choice")}
    items = []
    for i, q in enumerate(quiz.questions.prefetch_related("choices"), 1):
        a = answers.get(q.pk)
        chosen = a.choice if a else None
        items.append({"i": i, "q": q, "choices": list(q.choices.all()), "chosen": chosen,
                      "ok": bool(chosen and chosen.is_correct)})
    others = list(quiz.attempts.filter(submitted_at__isnull=False).order_by("student__last_name").values_list("pk", flat=True))
    idx = others.index(att.pk) if att.pk in others else 0
    return render(request, "hub/attempt_review.html", {
        "quiz": quiz, "att": att, "items": items, "right": sum(1 for x in items if x["ok"]),
        "prev_att": others[idx - 1] if idx > 0 else None, "next_att": others[idx + 1] if idx + 1 < len(others) else None,
        "bar_title": f"{att.student.full_name} · {quiz.title}", "back_url": reverse("hub:grading_quiz", args=[quiz.pk])})


# ----------------------------------------------------------------------------- report cards
@login_required
def gradebook(request):
    if not (request.user.is_superuser or has(request.user, "grades.manage")):
        raise PermissionDenied
    mark_seen(request.user, "grades")
    cats = [{"title": "کارنامه‌ی دانش‌آموزان", "sub": "کلاس ← دانش‌آموز ← کارنامه", "emoji": "🏅",
             "url": reverse("hub:report_classes"), "c1": "#fbbf24", "c2": "#d97706"},
            {"title": "ثبت نمره‌ی کلاسی", "sub": "پرسش، فعالیت و ارزشیابی مستمر", "emoji": "✏️",
             "url": reverse("academics:grades_manage"), "c1": "#818cf8", "c2": "#4338ca"}]
    return render(request, "hub/simple_cats.html", {"cats": cats, "title": "🏅 نمره و کارنامه", "bar_title": "نمره و کارنامه"})


@login_required
def report_classes(request):
    if not (request.user.is_superuser or has(request.user, "grades.manage")):
        raise PermissionDenied
    from .picker import class_picker
    picker = class_picker(request, my_classes_qs(request.user), allow_all=False)
    if picker["mode"] == "list" and picker.get("cls"):
        return redirect("hub:report_class", pk=picker["cls"].pk)
    return render(request, "hub/report_classes.html", {"picker": picker, "bar_title": "کارنامه‌ی دانش‌آموزان",
                                                       "back_url": reverse("hub:gradebook")})


@login_required
def report_class(request, pk):
    c = get_object_or_404(my_classes_qs(request.user), pk=pk)
    students = c.students.filter(status="active").order_by("last_name", "first_name")
    rows = []
    for s in students:
        cards = reportcard.build(s)
        rows.append({"s": s, "avg": cards["comprehensive"]["avg"], "n": cards["comprehensive"]["n"]})
    return render(request, "hub/report_class.html", {"c": c, "rows": rows, "bar_title": f"{c.grade} {c.name}",
                                                     "back_url": reverse("hub:report_classes")})


def _report_page(request, student, back_url, title=None, **extra):
    cards = reportcard.build(student)
    tab = request.GET.get("t", "continuous")
    if tab not in cards:
        tab = "continuous"
    return render(request, "hub/report_card.html", {
        "s": student, "cards": cards, "card": cards[tab], "tab": tab, "bar_title": title or student.full_name,
        "back_url": back_url, "tabs": [(c["code"], c["title"].replace("کارنامه‌ی ", "")) for c in cards.values()], **extra})


@login_required
def report_student(request, pk):
    s = get_object_or_404(Student.objects.filter(school_class__in=my_classes_qs(request.user)), pk=pk)
    return _report_page(request, s, reverse("hub:report_class", args=[s.school_class_id]))


@login_required
def my_report(request):
    s = getattr(request.user, "student", None)
    if not s:
        raise PermissionDenied
    mark_seen(request.user, "grades")
    return _report_page(request, s, reverse("core:home"), "نمره‌ها و کارنامه‌ی من")


@login_required
def my_exams(request):
    s = getattr(request.user, "student", None)
    if not s:
        raise PermissionDenied
    now = timezone.now()
    open_q = Quiz.objects.filter(classes=s.school_class_id, opens_at__lte=now, closes_at__gte=now).exclude(
        attempts__student=s, attempts__submitted_at__isnull=False).distinct().count() if s.school_class_id else 0
    todo = s.submissions.filter(status="todo", homework__due_date__gte=timezone.localdate()).count()
    cats = [{"title": "آزمون‌ها", "sub": "آزمون‌های باز و نتیجه‌ها", "emoji": "📝", "url": reverse("academics:my_quizzes"),
             "count": open_q, "c1": "#818cf8", "c2": "#4338ca"},
            {"title": "تکالیف", "sub": "تکالیف امروز و این هفته", "emoji": "📚", "url": reverse("hub:my_homework"),
             "count": todo, "c1": "#34d399", "c2": "#059669"}]
    return render(request, "hub/simple_cats.html", {"cats": cats, "title": "📝 آزمون‌ها و تکالیف",
                                                    "bar_title": "آزمون‌ها و تکالیف"})
