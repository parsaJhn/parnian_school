"""Automatic messages: absence / lateness → student + parents (in-site + SMS); birthdays (students, staff).

SMS go through core.sms.send_sms (queued in «صندوق پیامک»; a real provider is plugged in later).
"""
import jdatetime
from django.urls import reverse
from django.utils import timezone

from core.models import Message, MessageRecipient, SiteSettings, StaffRole, User
from core.sms import send_sms
from core.tiles import notify

from .scope import parents_of_students


def _message(users, subject, body, audience):
    """A system message (sender = سامانه) with read receipts, like every other message."""
    if not users:
        return None
    m = Message.objects.create(sender=None, subject=subject[:160], body=body, audience=audience[:200])
    MessageRecipient.objects.bulk_create([MessageRecipient(message=m, user=u) for u in users])
    notify(users, "messages", subject, body[:120], reverse("hub:message", args=[m.pk]))
    return m


# ----------------------------------------------------------------------------- attendance
def attendance_changed(changed, school_class, date, by=None):
    """changed = [(student, status)] for students newly marked absent / late (not repeated on re-save)."""
    cfg = SiteSettings.get()
    jd = jdatetime.date.fromgregorian(date=date)
    day = f"{jd.year}/{jd.month:02d}/{jd.day:02d}"
    for s, status in changed:
        word = "غایب" if status == "absent" else "با تأخیر حاضر"
        subject = f"{'غیبت' if status == 'absent' else 'تأخیر'} {s.first_name} — {day}"
        body = f"{s.full_name} امروز ({day}) در کلاس {school_class.grade} {school_class.name} {word} بود."
        users = list(parents_of_students([s.pk]))
        if s.user_id:
            notify([s.user], "attendance", subject, body, "/me/attendance/")
        if users:
            notify(users, "attendance", subject, body, reverse("hub:parent_attendance") + f"?child={s.pk}")
        if cfg.sms_absence:
            for mob in s.parent_mobiles():
                send_sms(mob, f"{cfg.school_name}\nولی گرامی، {body}", purpose="absence", sent_by=by)


# ----------------------------------------------------------------------------- birthdays
def _today_birthdays(qs, field="birth_date"):
    today = jdatetime.date.fromgregorian(date=timezone.localdate())
    out = []
    for obj in qs.exclude(**{f"{field}__isnull": True}):
        j = jdatetime.date.fromgregorian(date=getattr(obj, field))
        if j.month == today.month and j.day == today.day:
            out.append(obj)
    return out


def send_birthdays():
    """Run once a day (scheduled task). Idempotent: skips people already greeted today."""
    from academics.models import Student
    from core.models import Staff
    cfg = SiteSettings.get()
    start = timezone.make_aware(timezone.datetime.combine(timezone.localdate(), timezone.datetime.min.time()))
    greeted = set(MessageRecipient.objects.filter(message__sender=None, message__subject__startswith="تولد",
                                                  message__created_at__gte=start).values_list("user_id", flat=True))
    n = 0
    for s in _today_birthdays(Student.objects.filter(status="active").select_related("user")):
        users = [u for u in [s.user] + list(parents_of_students([s.pk])) if u and u.pk not in greeted]
        if not users:
            continue
        _message(users, f"تولد {s.first_name} مبارک! 🎂",
                 f"{s.first_name} عزیز، تولدت مبارک! برایت سالی پر از شادی، سلامتی و موفقیت آرزو می‌کنیم.\n"
                 f"خانواده‌ی {cfg.school_name}", f"تولد {s.full_name}")
        if cfg.sms_birthday:
            for mob in s.parent_mobiles():
                send_sms(mob, f"{cfg.school_name}\nتولد {s.first_name} عزیز مبارک! 🎂 برایش سالی پر از شادی و موفقیت "
                              f"آرزو می‌کنیم.", purpose="birthday")
        n += 1
    for sf in _today_birthdays(Staff.objects.filter(is_active=True, user__isnull=False).select_related("user")):
        if sf.user_id in greeted:
            continue
        _message([sf.user], f"تولدتان مبارک! 🎂",
                 f"{sf.first_name} گرامی، زادروزتان خجسته باد. از همراهی و تلاش شما سپاسگزاریم.\n{cfg.school_name}",
                 f"تولد {sf.first_name} {sf.last_name}")
        if cfg.sms_birthday and sf.mobile:
            send_sms(sf.mobile, f"{cfg.school_name}\n{sf.first_name} گرامی، زادروزتان خجسته باد! 🎂", purpose="birthday")
        n += 1
    return n
