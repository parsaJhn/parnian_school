"""بایگانی مدارک: scanned / uploaded documents, findable for years by student, branch, colleague, category, type,
year, number and free text. Every document gets an archive number (۱۴۰۵-ب-۰۰۰۱) to write on the paper original."""
import os
import uuid

from django.conf import settings
from django.db import models

CATEGORIES = [("edu", "آموزشی"), ("cult", "پرورشی و انضباطی"), ("counsel", "مشاوره"), ("parents", "اولیا و ثبت‌نام"),
              ("staff", "پرسنلی"), ("finance", "مالی"), ("office", "اداری و پشتیبانی"), ("mgmt", "مدیریت")]
DOC_TYPES = [("form", "فرم"), ("letter_in", "نامه‌ی وارده"), ("letter_out", "نامه‌ی صادره"), ("minutes", "صورت‌جلسه"),
             ("contract", "قرارداد و تعهدنامه"), ("certificate", "گواهی و مدرک"), ("record", "کارنامه و سوابق تحصیلی"),
             ("id", "مدارک هویتی"), ("other", "سایر")]


class Document(models.Model):
    number = models.CharField("شماره‌ی بایگانی", max_length=20, blank=True, db_index=True)
    title = models.CharField("عنوان", max_length=200)
    category = models.CharField("دسته", max_length=10, choices=CATEGORIES)
    doc_type = models.CharField("نوع مدرک", max_length=12, choices=DOC_TYPES)
    doc_date = models.DateField("تاریخ مدرک")
    year = models.PositiveSmallIntegerField("سال", db_index=True)            # Jalali year of doc_date
    ref_number = models.CharField("شماره‌ی روی مدرک", max_length=60, blank=True)
    party = models.CharField("فرستنده / گیرنده (اداره یا شخص)", max_length=120, blank=True)
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.SET_NULL, verbose_name="شعبه")
    student = models.ForeignKey("academics.Student", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="archive_docs", verbose_name="دانش‌آموز")
    staff = models.ForeignKey("core.Staff", null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="archive_docs", verbose_name="همکار")
    keywords = models.CharField("کلمه‌های کلیدی", max_length=200, blank=True)
    location = models.CharField("محل نگهداری اصل", max_length=120, blank=True)
    confidential = models.BooleanField("محرمانه", default=False)
    note = models.TextField("توضیح", blank=True)
    search = models.TextField(blank=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-doc_date", "-id"]

    def __str__(self):
        return f"{self.number} {self.title}"


def archive_path(instance, filename):
    return f"archive/{uuid.uuid4().hex}{os.path.splitext(filename)[1].lower()[:8]}"


class DocumentFile(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to=archive_path)
    name = models.CharField(max_length=200)
    size = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["id"]

    @property
    def is_image(self):
        return self.name.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))
