"""«کتابخانه‌ی فرم‌های پرنیان»: ready-made forms (templates) that people fill, an approval path, numbering, an electronic
confirmation (who, when, a signature code over the content) and an archive.

A template says: which fields, who may fill it, whether it is about a student or a colleague, who approves it (in
order), whether it is confidential (counselling) and whether the parents see it (praise, warnings, certificates).
"""
import os
import uuid

from django.conf import settings
from django.db import models

CATEGORIES = [("register", "ثبت‌نام"), ("teaching", "آموزشی"), ("class", "کلاسی"), ("discipline", "انضباطی و تشویقی"),
              ("counsel", "مشاوره"), ("parents", "اولیا"), ("staff", "پرسنلی"), ("finance", "مالی"),
              ("visit", "بازدید و ارزیابی"), ("events", "اردو و مراسم"), ("office", "اداری و تجهیزات"),
              ("lang", "آموزشگاه زبان"), ("mgmt", "مدیریتی")]
CAT_EMOJI = {"register": "📝", "teaching": "📚", "class": "🏫", "discipline": "🌟", "counsel": "💗", "parents": "👨‍👩‍👧",
             "staff": "🧑‍💼", "finance": "💰", "visit": "🔍", "events": "🎒", "office": "🗂️",
             "lang": "🌍", "mgmt": "🧭"}
FILLERS = [("teacher", "معلمان"), ("staff", "همه‌ی کارکنان"), ("manager", "مدیران و معاونان"), ("counselor", "مشاور"),
           ("accountant", "حسابدار"), ("parent", "والدین"), ("student", "دانش‌آموزان")]
SUBJECTS = [("none", "—"), ("student", "درباره‌ی یک دانش‌آموز"), ("staff", "درباره‌ی یک همکار")]
APPROVER_ROLES = [("branch_manager", "مدیر واحد"), ("deputy", "معاون"), ("deputy_edu", "معاون آموزشی"),
                  ("deputy_cult", "معاون پرورشی"), ("counselor", "مشاور"), ("accountant", "حسابدار"),
                  ("general_manager", "مدیر کل"), ("founder", "موسس"), ("purchasing", "کارپرداز")]
FIELD_TYPES = [("text", "متن کوتاه"), ("textarea", "متن بلند"), ("number", "عدد"), ("date", "تاریخ"), ("time", "ساعت"),
               ("choice", "یک گزینه"), ("multi", "چند گزینه"), ("check", "تیک (بله/خیر)"), ("rating", "امتیاز ۱ تا ۵"),
               ("file", "فایل یا عکس")]


class FormTemplate(models.Model):
    code = models.SlugField(max_length=60, unique=True)
    title = models.CharField("عنوان فرم", max_length=160)
    category = models.CharField("دسته", max_length=12, choices=CATEGORIES)
    description = models.TextField("توضیح", blank=True)
    emoji = models.CharField(max_length=8, blank=True)
    fields = models.JSONField(default=list)        # [{key, label, type, required, options:[...], help}]
    fillers = models.JSONField(default=list)       # codes from FILLERS
    subject = models.CharField("موضوع فرم", max_length=8, choices=SUBJECTS, default="none")
    approvers = models.JSONField(default=list)     # role codes in order; empty = registered without approval
    notify = models.JSONField(default=list)        # role codes told about every new form (no decision needed)
    confidential = models.BooleanField("محرمانه (فقط پرکننده، تأییدکنندگان و مشاور)", default=False)
    parent_visible = models.BooleanField("برای ولی و دانش‌آموز نمایش داده شود", default=False)
    anonymous_allowed = models.BooleanField("امکان ارسال بی‌نام", default=False)
    is_active = models.BooleanField("فعال", default=True)
    sort_order = models.PositiveSmallIntegerField(default=50)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category", "sort_order", "title"]

    def __str__(self):
        return self.title

    @property
    def icon(self):
        return self.emoji or CAT_EMOJI.get(self.category, "📄")


class Submission(models.Model):
    STATUSES = [("pending", "در انتظار تأیید"), ("returned", "برگشت برای اصلاح"), ("approved", "تأیید شد"),
                ("rejected", "رد شد"), ("done", "ثبت شد"), ("cancelled", "لغو شد")]
    template = models.ForeignKey(FormTemplate, on_delete=models.PROTECT, related_name="submissions")
    number = models.CharField(max_length=20, blank=True, db_index=True)
    year = models.PositiveSmallIntegerField(db_index=True)                 # Jalali year (archive per year)
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.SET_NULL)
    filled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="form_submissions")
    anonymous = models.BooleanField(default=False)
    student = models.ForeignKey("academics.Student", null=True, blank=True, on_delete=models.SET_NULL, related_name="forms")
    staff_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    data = models.JSONField(default=dict)
    search = models.TextField(blank=True, editable=False)
    status = models.CharField(max_length=10, choices=STATUSES, default="pending")
    step = models.PositiveSmallIntegerField(default=0)                      # index into template.approvers
    signature = models.CharField(max_length=16, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]

    @property
    def is_open(self):
        return self.status in ("pending", "returned")

    def current_role(self):
        a = self.template.approvers or []
        return a[self.step] if self.status == "pending" and self.step < len(a) else None


class Step(models.Model):
    DECISIONS = [("approved", "تأیید"), ("rejected", "رد"), ("returned", "برگشت برای اصلاح"), ("submitted", "ارسال"),
                 ("resubmitted", "ارسال دوباره"), ("note", "یادداشت")]
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="steps")
    role = models.CharField(max_length=30, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    decision = models.CharField(max_length=12, choices=DECISIONS)
    comment = models.TextField(blank=True)
    signature = models.CharField(max_length=16, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


def form_file_path(instance, filename):
    """random names: a file link can never be guessed"""
    return f"forms/{uuid.uuid4().hex}{os.path.splitext(filename)[1].lower()[:8]}"


class SubmissionFile(models.Model):
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="files")
    key = models.CharField(max_length=40)
    file = models.FileField(upload_to=form_file_path)
    name = models.CharField(max_length=200)
