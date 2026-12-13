"""Staff check-in/out, circulars, attachments, counselling appointments, question bank, parent links."""
import os
import secrets
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from academics.models import Student
from core.models import Branch, Grade, Level, Message, Staff, Task


def _path(folder, filename):
    ext = os.path.splitext(filename)[1].lower()[:8]
    return f"{folder}/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{ext}"


def upload_file(instance, filename):
    return _path("files", filename)


def upload_bank(instance, filename):
    return _path("bank", filename)


ALLOWED_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".webp", ".gif", ".heic", ".heif", ".pdf", ".mp3", ".m4a", ".ogg", ".wav", ".aac", ".opus",
               ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".zip", ".mp4"}
MAX_FILE = 20 * 1024 * 1024


class BranchPunchKey(models.Model):
    """Secret behind each branch's printed QR (and the rotating kiosk QR)."""
    branch = models.OneToOneField(Branch, on_delete=models.CASCADE, related_name="punch_key")
    secret = models.CharField(max_length=64, default=secrets.token_hex)
    rotated_at = models.DateTimeField(auto_now=True)


class StaffPunch(models.Model):
    KINDS = [("in", "ورود"), ("out", "خروج")]
    METHODS = [("qr", "اسکن QR"), ("kiosk", "QR متحرک"), ("manual", "ثبت دستی")]
    STATUSES = [("approved", "تأیید شده"), ("pending", "منتظر تأیید مدیر"), ("rejected", "رد شده")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="punches")
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL)
    kind = models.CharField(max_length=3, choices=KINDS)
    at = models.DateTimeField("زمان")
    method = models.CharField(max_length=7, choices=METHODS)
    status = models.CharField(max_length=9, choices=STATUSES, default="approved")
    note = models.CharField("توضیح", max_length=200, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="punches_decided")
    decided_at = models.DateTimeField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["user", "at"])]


class Attachment(models.Model):
    """Files on tasks, messages and circulars."""
    task = models.ForeignKey(Task, null=True, blank=True, on_delete=models.CASCADE, related_name="files")
    message = models.ForeignKey(Message, null=True, blank=True, on_delete=models.CASCADE, related_name="files")
    circular = models.ForeignKey("Circular", null=True, blank=True, on_delete=models.CASCADE, related_name="files")
    report = models.ForeignKey("core.DailyReport", null=True, blank=True, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to=upload_file)
    name = models.CharField(max_length=200)
    size = models.PositiveIntegerField(default=0)

    @property
    def is_image(self):
        # the stored file decides (an iPhone .HEIC or a .jfif is stored as .jpg after compression)
        return os.path.splitext(self.file.name)[1].lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"}


class Circular(models.Model):
    """بخشنامه: numbered, archived and searchable; recipients see it in their own app with a read receipt."""
    number = models.CharField("شماره", max_length=30)
    title = models.CharField("عنوان", max_length=200)
    body = models.TextField("متن")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="circulars_sent")
    audience = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class CircularRecipient(models.Model):
    circular = models.ForeignKey(Circular, on_delete=models.CASCADE, related_name="recipients")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="circulars")
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("circular", "user")]


class Appointment(models.Model):
    """Counsellor's diary: sessions with students / parents / teachers."""
    STATUSES = [("planned", "برنامه‌ریزی‌شده"), ("done", "انجام شد"), ("cancelled", "لغو شد"), ("no_show", "نیامد")]
    WITH = [("student", "دانش‌آموز"), ("parents", "والدین"), ("both", "دانش‌آموز و والدین"), ("teacher", "معلم"),
            ("other", "سایر")]
    counselor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="appointments")
    student = models.ForeignKey(Student, null=True, blank=True, on_delete=models.CASCADE, related_name="appointments")
    title = models.CharField("موضوع", max_length=160)
    with_whom = models.CharField("با", max_length=8, choices=WITH, default="student")
    starts_at = models.DateTimeField("زمان")
    minutes = models.PositiveSmallIntegerField("مدت (دقیقه)", default=30)
    place = models.CharField("مکان", max_length=80, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="planned")
    note = models.TextField("یادداشت", blank=True)
    session = models.OneToOneField("academics.CounselingSession", null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="appointment")

    class Meta:
        ordering = ["starts_at"]


class BankQuestion(models.Model):
    """Shared question bank: everyone who builds quizzes adds to it; filtered by level, grade, subject, topic."""
    KINDS = [("mcq", "تستی"), ("essay", "تشریحی")]
    LEVELS = [("easy", "آسان"), ("medium", "متوسط"), ("hard", "دشوار")]
    level = models.ForeignKey(Level, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="مقطع")
    grade = models.ForeignKey(Grade, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="پایه")
    subject = models.CharField("درس", max_length=60)
    topic = models.CharField("فصل / مبحث", max_length=120, blank=True)
    kind = models.CharField("نوع", max_length=5, choices=KINDS, default="mcq")
    difficulty = models.CharField("سختی", max_length=6, choices=LEVELS, default="medium")
    text = models.TextField("متن سؤال")
    image = models.ImageField(upload_to=upload_bank, null=True, blank=True)
    choices = models.JSONField(default=list, blank=True)        # [{"text": "...", "correct": true}, ...]
    points = models.DecimalField("بارم", max_digits=5, decimal_places=2, default=1)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    used = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class ParentLink(models.Model):
    """A parent's login (User.kind = parent) and the children it may see."""
    RELATIONS = [("father", "پدر"), ("mother", "مادر")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="children_links")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="parent_links")
    relation = models.CharField(max_length=6, choices=RELATIONS)

    class Meta:
        unique_together = [("user", "student")]


class OnlineAttendance(models.Model):
    """Who was in an online class and for how long (from the video server's participant list)."""
    online_class = models.ForeignKey("academics.OnlineClass", on_delete=models.CASCADE, related_name="presence")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="online_presence")
    first_join = models.DateTimeField()
    last_seen = models.DateTimeField()
    minutes = models.PositiveIntegerField(default=0)
    joins = models.PositiveSmallIntegerField(default=0)

    class Meta:
        unique_together = [("online_class", "user")]
