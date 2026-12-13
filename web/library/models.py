"""Library (books) and teaching aids / lab equipment: one engine, two apps.

kind = "book" → «کتابخانه» (everyone can browse and borrow; managed by معاون پرورشی and superiors)
kind = "aid"  → «وسایل آزمایشگاهی و کمک‌آموزشی» (teachers and above; managed by معاون آموزشی and superiors)

Loan life: requested → ready (reserved, waiting to be picked up) → out (with a due date) → returned.
A request can also be rejected or cancelled. Overdue = out and due date passed.
"""
import datetime as dt

from django.conf import settings
from django.db import models
from django.utils import timezone

from .search import norm

KINDS = [("book", "کتاب"), ("aid", "وسیله‌ی آموزشی")]

# school grades a book / tool suits («پایه»); stored as comma separated codes
GRADES = [("pre", "پیش‌دبستانی"), ("1", "اول"), ("2", "دوم"), ("3", "سوم"), ("4", "چهارم"), ("5", "پنجم"), ("6", "ششم"),
          ("7", "هفتم"), ("8", "هشتم"), ("9", "نهم"), ("10", "دهم"), ("11", "یازدهم"), ("12", "دوازدهم"),
          ("lang", "زبان"), ("teacher", "معلمان")]
GRADE_LABEL = dict(GRADES)


class Category(models.Model):
    kind = models.CharField(max_length=4, choices=KINDS)
    name = models.CharField("نام دسته", max_length=60)
    emoji = models.CharField(max_length=8, default="📚")
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        unique_together = [("kind", "name")]

    def __str__(self):
        return self.name


class Item(models.Model):
    kind = models.CharField(max_length=4, choices=KINDS)
    title = models.CharField("عنوان", max_length=200)
    author = models.CharField("نویسنده / سازنده", max_length=160, blank=True)
    publisher = models.CharField("ناشر / برند", max_length=120, blank=True)
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="items",
                                 verbose_name="دسته")
    grades = models.CharField("مناسب برای پایه‌ها", max_length=80, blank=True)
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.SET_NULL,
                               verbose_name="شعبه (خالی = همه)")
    code = models.CharField("شماره‌ی ثبت / قفسه", max_length=40, blank=True)
    copies = models.PositiveSmallIntegerField("تعداد نسخه", default=1)
    description = models.TextField("توضیح", blank=True)
    cover = models.ImageField("عکس جلد / وسیله", upload_to="library/%Y/", blank=True)
    search = models.TextField(blank=True, editable=False)
    is_active = models.BooleanField(default=True)
    donated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["title"]

    def __str__(self):
        return self.title

    def grade_list(self):
        return [g for g in (self.grades or "").split(",") if g]

    def grade_labels(self):
        return [GRADE_LABEL.get(g, g) for g in self.grade_list()]

    def save(self, *a, **kw):
        self.search = norm(" ".join([self.title, self.author, self.publisher, self.code, self.description[:300],
                                     self.category.name if self.category_id else "", " ".join(self.grade_labels())]))
        super().save(*a, **kw)


class Loan(models.Model):
    STATUSES = [("requested", "درخواست شده"), ("ready", "آماده‌ی تحویل"), ("out", "امانت"), ("returned", "برگشت داده شد"),
                ("rejected", "رد شد"), ("cancelled", "لغو شد")]
    OPEN = ("requested", "ready", "out")
    kind = models.CharField(max_length=4, choices=KINDS)
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="loans")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="library_loans")
    status = models.CharField(max_length=10, choices=STATUSES, default="requested")
    qty = models.PositiveSmallIntegerField("تعداد", default=1)
    need_from = models.DateField("از تاریخ", null=True, blank=True)
    need_to = models.DateField("تا تاریخ", null=True, blank=True)
    note = models.CharField("توضیح درخواست", max_length=300, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    out_at = models.DateTimeField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    renewals = models.PositiveSmallIntegerField(default=0)
    reminders = models.PositiveSmallIntegerField(default=0)
    last_reminder = models.DateField(null=True, blank=True)
    staff_note = models.CharField("پیگیری", max_length=300, blank=True)

    class Meta:
        ordering = ["-requested_at"]
        indexes = [models.Index(fields=["kind", "status", "due_date"])]

    @property
    def overdue_days(self):
        if self.status != "out" or not self.due_date:
            return 0
        return max(0, (timezone.localdate() - self.due_date).days)

    @property
    def is_open(self):
        return self.status in self.OPEN


class Donation(models.Model):
    STATUSES = [("pending", "در انتظار بررسی"), ("accepted", "پذیرفته شد"), ("declined", "پذیرفته نشد")]
    kind = models.CharField(max_length=4, choices=KINDS, default="book")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    title = models.CharField("نام کتاب / وسیله", max_length=200)
    author = models.CharField("نویسنده", max_length=160, blank=True)
    count = models.PositiveSmallIntegerField("تعداد", default=1)
    note = models.TextField("توضیح", blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="pending")
    reply = models.CharField(max_length=300, blank=True)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    item = models.ForeignKey(Item, null=True, blank=True, on_delete=models.SET_NULL, related_name="donations")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class Config(models.Model):
    kind = models.CharField(max_length=4, choices=KINDS, unique=True)
    loan_days = models.PositiveSmallIntegerField("مهلت امانت (روز)", default=30)
    max_renewals = models.PositiveSmallIntegerField("حداکثر تمدید", default=1)
    max_open = models.PositiveSmallIntegerField("حداکثر امانت هم‌زمان هر نفر", default=3)
    remind_every = models.PositiveSmallIntegerField("یادآوری خودکار هر چند روز", default=3)

    @classmethod
    def of(cls, kind):
        return cls.objects.get_or_create(kind=kind, defaults={"loan_days": 30 if kind == "book" else 7})[0]

    def due_from(self, day=None):
        return (day or timezone.localdate()) + dt.timedelta(days=self.loan_days)
