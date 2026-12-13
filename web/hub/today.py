"""«امروز» on the home page of a student (and of a parent, per child): today's lessons, the exams open right now,
the homework not done yet — each one tap away. Nothing new is stored; it only gathers what already exists."""
import datetime as dt

from django.urls import reverse
from django.utils import timezone

from academics.models import HomeworkSubmission, Quiz, TimetableSlot
from core.jalali import fa, jdate


def _weekday(d):
    return (d.weekday() + 2) % 7                 # python Mon=0 → شنبه=0


def student_today(st, for_parent=False):
    if not st or not st.school_class_id:
        return None
    now = timezone.localtime()
    today = now.date()
    lessons = list(TimetableSlot.objects.filter(school_class_id=st.school_class_id, weekday=_weekday(today))
                   .select_related("teacher").order_by("start"))
    quizzes = []
    for q in (Quiz.objects.filter(classes=st.school_class_id, opens_at__lte=now + dt.timedelta(days=2),
                                  closes_at__gte=now).exclude(attempts__student=st, attempts__submitted_at__isnull=False)
              .distinct().order_by("opens_at")[:6]):
        open_now = q.opens_at <= now
        quizzes.append({"title": q.title, "subject": q.subject, "open": open_now,
                        "when": ("تا " + timezone.localtime(q.closes_at).strftime("%H:%M") +
                                 ("" if timezone.localtime(q.closes_at).date() == today else " " + jdate(q.closes_at)))
                        if open_now else "از " + jdate(q.opens_at) + " ساعت " + timezone.localtime(q.opens_at).strftime("%H:%M"),
                        "url": "" if for_parent else reverse("academics:quiz_take", args=[q.pk])})
    hws = []
    for s in (HomeworkSubmission.objects.filter(student=st, status="todo", homework__due_date__gte=today - dt.timedelta(days=3))
              .select_related("homework").order_by("homework__due_date")[:6]):
        hw = s.homework
        late = hw.due_date < today
        hws.append({"title": hw.title, "subject": hw.subject, "late": late,
                    "when": "گذشته (" + jdate(hw.due_date) + ")" if late else ("امروز" if hw.due_date == today else
                                                                  ("فردا" if hw.due_date == today + dt.timedelta(days=1)
                                                                   else jdate(hw.due_date))),
                    "url": "" if for_parent else reverse("hub:homework_view", args=[hw.pk])})
    return {"lessons": [{"time": fa(s.start.strftime("%H:%M")), "subject": s.subject,
                         "teacher": s.teacher.full_name if s.teacher_id else ""} for s in lessons],
            "quizzes": quizzes, "hws": hws, "name": st.first_name,
            "empty": not (lessons or quizzes or hws)}
