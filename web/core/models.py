"""Core: users, organisation (branches, levels, grades, org chart), permissions, communication."""
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

from .validators import validate_mobile, validate_national_code

GENDERS = [("F", "دختر / خانم"), ("M", "پسر / آقا")]


# --------------------------------------------------------------------------- users
class User(AbstractUser):
    """username = national code (10 digits). Superuser = developer (full access)."""
    KIND_STUDENT, KIND_STAFF, KIND_PARENT = "student", "staff", "parent"
    kind = models.CharField("نوع کاربر", max_length=10, choices=[(KIND_STUDENT, "دانش‌آموز"), (KIND_STAFF, "پرسنل"),
                                                                (KIND_PARENT, "والدین")], default=KIND_STAFF)
    mobile = models.CharField("موبایل", max_length=11, blank=True, validators=[validate_mobile])
    birth_date = models.DateField("تاریخ تولد", null=True, blank=True)
    is_demo = models.BooleanField(default=False, help_text="کاربر نمونه برای آزمایش")
    must_change_password = models.BooleanField("باید رمز را عوض کند", default=False)   # after a manager's reset
    # two-step login (TOTP authenticator app) — see core/twofa.py
    totp_secret = models.CharField(max_length=64, blank=True)
    totp_enabled = models.BooleanField("ورود دومرحله‌ای", default=False)
    totp_recovery = models.JSONField(default=list, blank=True)      # sha256 hashes of one-time recovery codes
    totp_last_step = models.BigIntegerField(default=0)              # a code can be used only once

    class Meta:
        verbose_name = "کاربر"
        verbose_name_plural = "کاربران"

    @property
    def display_name(self):
        return (f"{self.first_name} {self.last_name}").strip() or self.username

    @property
    def is_developer(self):
        return self.is_superuser

    @property
    def is_founder(self):
        return self.is_superuser or StaffRole.objects.filter(staff__user=self, role__code="founder").exists()


# --------------------------------------------------------------------------- organisation
class Level(models.Model):
    KIND_SCHOOL, KIND_LANGUAGE = "school", "language"
    name = models.CharField("مقطع", max_length=50, unique=True)
    kind = models.CharField(max_length=10, choices=[(KIND_SCHOOL, "مدرسه"), (KIND_LANGUAGE, "آموزشگاه زبان")])
    teacher_title = models.CharField("عنوان معلم", max_length=20)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order"]
        verbose_name = verbose_name_plural = "مقطع"

    def __str__(self):
        return self.name


class AgeGroup(models.Model):
    name = models.CharField("گروه سنی", max_length=30, unique=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order"]

    def __str__(self):
        return self.name


class Grade(models.Model):
    """School grade (پایه) or language level (گروه سنی × ترم)."""
    level = models.ForeignKey(Level, on_delete=models.PROTECT, related_name="grades", verbose_name="مقطع")
    age_group = models.ForeignKey(AgeGroup, on_delete=models.PROTECT, null=True, blank=True, verbose_name="گروه سنی")
    number = models.PositiveSmallIntegerField("شماره پایه/ترم")
    name = models.CharField("عنوان", max_length=60)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order"]
        unique_together = [("level", "age_group", "number")]
        verbose_name = "پایه"
        verbose_name_plural = "پایه‌ها"

    def __str__(self):
        return self.name


class Branch(models.Model):
    name = models.CharField("نام شعبه", max_length=80, unique=True)
    kind = models.CharField("نوع", max_length=20, choices=[("school", "مدرسه"), ("institute", "آموزشگاه")],
                            default="school")
    gender = models.CharField("جنسیت", max_length=30, blank=True)
    levels = models.ManyToManyField(Level, related_name="branches", verbose_name="مقاطع")
    address = models.TextField("آدرس", blank=True)
    phone = models.CharField("تلفن", max_length=30, blank=True)
    map_url = models.URLField("لینک نقشه (گوگل، نشان یا بلد)", blank=True)
    map_lat = models.DecimalField("عرض جغرافیایی", max_digits=9, decimal_places=6, null=True, blank=True)
    map_lng = models.DecimalField("طول جغرافیایی", max_digits=9, decimal_places=6, null=True, blank=True)
    capacity = models.PositiveIntegerField("ظرفیت دانش‌آموز", null=True, blank=True)
    is_active = models.BooleanField("فعال", default=True)
    notes = models.TextField("توضیحات", blank=True)

    class Meta:
        ordering = ["id"]
        verbose_name = "شعبه"
        verbose_name_plural = "شعبه‌ها"

    def __str__(self):
        return self.name


class OrgRole(models.Model):
    """Node of the org chart. scope=branch roles only manage people of their own branch."""
    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField("عنوان نقش", max_length=60, unique=True)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children",
                               verbose_name="زیرمجموعه‌ی")
    scope = models.CharField("دامنه", max_length=12, choices=[("organization", "سازمانی"), ("branch", "شعبه‌ای")],
                             default="branch")
    unit = models.CharField("واحد", max_length=40, blank=True)
    is_teacher = models.BooleanField("نقش آموزشی", default=False)
    color = models.CharField(max_length=7, default="#0a84ff")
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order"]
        verbose_name = "نقش سازمانی"
        verbose_name_plural = "نقش‌های سازمانی"

    def __str__(self):
        return self.name

    def ancestors(self):
        out, r, seen = [], self.parent, set()
        while r and r.pk not in seen:
            seen.add(r.pk)
            out.append(r)
            r = r.parent
        return out


class RolePermission(models.Model):
    role = models.ForeignKey(OrgRole, on_delete=models.CASCADE, related_name="permissions")
    code = models.CharField(max_length=60)

    class Meta:
        unique_together = [("role", "code")]


class UserPermissionOverride(models.Model):
    """Per-person exception to the role permissions (grant or revoke)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="perm_overrides")
    code = models.CharField(max_length=60)
    allow = models.BooleanField(default=True)

    class Meta:
        unique_together = [("user", "code")]


EDUCATION = ["زیر دیپلم", "دیپلم", "کاردانی", "کارشناسی", "کارشناسی ارشد", "دکتری", "سایر"]
MARITAL = ["مجرد", "متاهل"]


class Staff(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="staff")
    national_code = models.CharField("کد ملی", max_length=10, unique=True, validators=[validate_national_code])
    person_no = models.CharField("شماره پرونده (یکتا)", max_length=10, unique=True, null=True, blank=True,
                                 editable=False)
    first_name = models.CharField("نام", max_length=60)
    last_name = models.CharField("نام خانوادگی", max_length=80)
    father_name = models.CharField("نام پدر", max_length=60, blank=True)
    gender = models.CharField("جنسیت", max_length=1, choices=GENDERS, blank=True)
    personnel_no = models.CharField("شماره پرسنلی", max_length=20, blank=True)
    birth_date = models.DateField("تاریخ تولد", null=True, blank=True)
    birth_place = models.CharField("محل تولد", max_length=60, blank=True)
    first_hire_date = models.DateField("تاریخ اولین استخدام", null=True, blank=True)
    last_hire_date = models.DateField("تاریخ آخرین استخدام", null=True, blank=True)
    education = models.CharField("تحصیلات", max_length=30, blank=True, choices=[(e, e) for e in EDUCATION])
    field_of_study = models.CharField("رشته", max_length=80, blank=True)
    marital_status = models.CharField("وضعیت تأهل", max_length=10, blank=True, choices=[(m, m) for m in MARITAL])
    children = models.PositiveSmallIntegerField("تعداد فرزندان", null=True, blank=True)
    experience_years = models.PositiveSmallIntegerField("سابقه (سال)", null=True, blank=True)
    mobile = models.CharField("موبایل", max_length=11, blank=True, validators=[validate_mobile])
    emergency_phone = models.CharField("تلفن اضطراری معتمد", max_length=11, blank=True)
    address = models.TextField("آدرس", blank=True)
    postal_code = models.CharField("کد پستی", max_length=10, blank=True)
    iban = models.CharField("شبا", max_length=26, blank=True)
    bank_name = models.CharField("بانک", max_length=40, blank=True)
    is_active = models.BooleanField("فعال", default=True)
    extra = models.JSONField("فیلدهای اضافه", default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["last_name", "first_name"]
        verbose_name = "پرسنل"
        verbose_name_plural = "پرسنل"

    def __str__(self):
        return self.full_name

    def save(self, *a, **kw):
        super().save(*a, **kw)
        if not self.person_no:          # permanent, never reused: 2 + 5-digit id
            self.person_no = f"2{self.pk:05d}"
            type(self).objects.filter(pk=self.pk).update(person_no=self.person_no)

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    @property
    def primary_role(self):
        roles = list(self.roles.all())
        return roles[0] if roles else None

    @property
    def title(self):
        from .titles import staff_title
        return staff_title(self) or "—"


class StaffRole(models.Model):
    """A person can hold several roles / branches (e.g. teacher in two branches)."""
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name="roles")
    role = models.ForeignKey(OrgRole, on_delete=models.PROTECT, related_name="holders", verbose_name="نقش")
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.PROTECT, verbose_name="شعبه")
    teacher_type = models.CharField("عنوان معلم", max_length=20, blank=True)
    subject = models.CharField("درس / عنوان", max_length=60, blank=True)
    is_primary = models.BooleanField(default=True)

    class Meta:
        ordering = ["-is_primary", "role__sort_order"]


class ReportingRule(models.Model):
    RELATIONS = [("both", "گزارش می‌دهد و کار می‌گیرد"), ("reports_to", "فقط گزارش می‌دهد"),
                 ("takes_orders_from", "فقط کار می‌گیرد")]
    subject_role = models.ForeignKey(OrgRole, null=True, blank=True, on_delete=models.CASCADE, related_name="+",
                                     verbose_name="نقشِ گزارش‌دهنده")
    subject_staff = models.ForeignKey(Staff, null=True, blank=True, on_delete=models.CASCADE, related_name="+",
                                      verbose_name="شخصِ گزارش‌دهنده")
    target_role = models.ForeignKey(OrgRole, null=True, blank=True, on_delete=models.CASCADE, related_name="+",
                                    verbose_name="نقشِ دریافت‌کننده")
    target_staff = models.ForeignKey(Staff, null=True, blank=True, on_delete=models.CASCADE, related_name="+",
                                     verbose_name="شخصِ دریافت‌کننده")
    relation = models.CharField("رابطه", max_length=20, choices=RELATIONS, default="both")
    effect = models.CharField("اثر", max_length=6, choices=[("add", "افزودن"), ("remove", "حذف")], default="add")
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.CASCADE, verbose_name="فقط در شعبه")
    note = models.CharField("توضیح", max_length=200, blank=True)


# --------------------------------------------------------------------------- site settings
class SiteSettings(models.Model):
    school_name = models.CharField("نام مجتمع", max_length=120, default="مجتمع آموزشی پرنیان")
    tagline = models.CharField("شعار", max_length=160, default="سامانه‌ی هوشمند مدرسه")
    address = models.TextField("آدرس", blank=True)
    phone = models.CharField("تلفن", max_length=60, blank=True)
    map_url = models.URLField("لینک نقشه", blank=True)
    map_lat = models.DecimalField("عرض جغرافیایی (نقشه)", max_digits=9, decimal_places=6, null=True, blank=True)
    map_lng = models.DecimalField("طول جغرافیایی (نقشه)", max_digits=9, decimal_places=6, null=True, blank=True)
    email = models.EmailField("ایمیل مجتمع", blank=True)
    workday_end = models.TimeField("پایان ساعت کاری (قفل حضور و غیاب)", default="15:00")
    sms_birthday = models.BooleanField("پیامک تبریک تولد", default=True)
    sms_absence = models.BooleanField("پیامک غیبت و تأخیر به والدین", default=True)
    workday_start = models.TimeField("شروع ساعت کاری", default="07:30")

    class Meta:
        verbose_name = verbose_name_plural = "تنظیمات سایت"

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class ContactLink(models.Model):
    KINDS = [("whatsapp", "واتساپ"), ("eitaa", "ایتا"), ("instagram", "اینستاگرام"), ("telegram", "تلگرام"),
             ("bale", "بله"), ("phone", "تلفن"), ("web", "وب‌سایت"), ("other", "سایر")]
    kind = models.CharField("نوع", max_length=12, choices=KINDS)
    title = models.CharField("عنوان", max_length=60)
    url = models.CharField("لینک", max_length=300)
    sort_order = models.PositiveSmallIntegerField("ترتیب", default=0)
    is_active = models.BooleanField("فعال", default=True)

    class Meta:
        ordering = ["sort_order", "id"]


# --------------------------------------------------------------------------- SMS & OTP
class SmsMessage(models.Model):
    to = models.CharField(max_length=11)
    text = models.TextField()
    purpose = models.CharField(max_length=30, default="message")
    status = models.CharField(max_length=20, default="queued")
    provider_ref = models.CharField(max_length=80, blank=True)
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class OneTimeCode(models.Model):
    mobile = models.CharField(max_length=11)
    purpose = models.CharField(max_length=30)
    code_hash = models.CharField(max_length=128)
    payload = models.JSONField(default=dict)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True, blank=True)

    def expired(self):
        return (timezone.now() - self.created_at).total_seconds() > settings.OTP_TTL_SECONDS


# --------------------------------------------------------------------------- communication
class Notification(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=30)          # tile code the badge belongs to (tasks, homework, ...)
    title = models.CharField(max_length=160)
    body = models.TextField(blank=True)
    url = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["user", "read_at"])]


class Message(models.Model):
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="sent")
    subject = models.CharField("موضوع", max_length=160)
    body = models.TextField("متن")
    via_sms = models.BooleanField("پیامک هم ارسال شود", default=False)
    audience = models.CharField(max_length=200, blank=True)   # human description of the target group
    poll = models.ForeignKey("Survey", null=True, blank=True, on_delete=models.SET_NULL, related_name="messages")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class MessageRecipient(models.Model):
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="recipients")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="inbox")
    read_at = models.DateTimeField(null=True, blank=True)


class Task(models.Model):
    STATUSES = [("open", "جدید"), ("later", "بعداً انجام می‌دهم"), ("doing", "در دست پیگیری"),
                ("done", "انجام دادم"), ("cancelled", "لغو")]
    PRIORITIES = [("low", "عادی"), ("high", "مهم"), ("urgent", "فوری")]
    title = models.CharField("عنوان کار", max_length=160)
    description = models.TextField("شرح", blank=True)
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tasks_given")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tasks")
    due_date = models.DateField("مهلت", null=True, blank=True)
    priority = models.CharField("اولویت", max_length=10, choices=PRIORITIES, default="low")
    status = models.CharField("وضعیت", max_length=10, choices=STATUSES, default="open")
    KINDS = [("task", "کار"), ("request", "درخواست"), ("referral", "ارجاع به مشاور")]
    kind = models.CharField(max_length=10, choices=KINDS, default="task", db_index=True)
    student = models.ForeignKey("academics.Student", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    group_key = models.CharField(max_length=40, blank=True, db_index=True)   # same task given to a group
    group_label = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]


class TaskComment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)


class Request(models.Model):
    STATUSES = [("new", "جدید"), ("seen", "دیده شد"), ("answered", "پاسخ داده شد"), ("closed", "بسته شد")]
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="requests_sent")
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="requests_received")
    body = models.TextField("متن درخواست")
    status = models.CharField(max_length=10, choices=STATUSES, default="new")
    reply = models.TextField("پاسخ", blank=True)
    replied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class DailyReport(models.Model):
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="daily_reports")
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL)
    date = models.DateField("تاریخ", default=timezone.localdate)
    body = models.TextField("شرح روز")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        unique_together = [("author", "date")]



class AuditLog(models.Model):
    """Everything important that happens (founder can watch all events remotely)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=60)
    detail = models.CharField(max_length=300, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


# --------------------------------------------------------------------------- public forms
class Suggestion(models.Model):
    name = models.CharField("نام و نام خانوادگی", max_length=100)
    body = models.TextField("پیشنهاد یا نظر")
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)


class RegistrationInquiry(models.Model):
    KINDS = [("elementary", "دبستان"), ("middle", "متوسطه‌ی دوره‌ی اول"), ("language", "آکادمی زبان")]
    kind = models.CharField("بخش", max_length=12, choices=KINDS, blank=True)
    student_name = models.CharField("نام دانش‌آموز", max_length=100)
    parent_name = models.CharField("نام ولی", max_length=100, blank=True)
    mobile = models.CharField("موبایل ولی", max_length=11, validators=[validate_mobile])
    level = models.ForeignKey(Level, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="مقطع")
    note = models.TextField("توضیحات", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_handled = models.BooleanField(default=False)


class LoginHelpRequest(models.Model):
    name = models.CharField("نام و نام خانوادگی", max_length=100)
    national_code = models.CharField("کد ملی", max_length=10, blank=True)
    mobile = models.CharField("موبایل", max_length=11, validators=[validate_mobile])
    body = models.TextField("مشکل")
    created_at = models.DateTimeField(auto_now_add=True)
    is_handled = models.BooleanField(default=False)


# --------------------------------------------------------------------------- surveys
class Survey(models.Model):
    AUDIENCES = [("all_staff", "همه‌ی پرسنل"), ("branch_staff", "پرسنل یک شعبه"), ("all_students", "همه‌ی دانش‌آموزان/والدین"),
                 ("branch_students", "دانش‌آموزان یک شعبه"), ("class_students", "دانش‌آموزان یک کلاس")]
    title = models.CharField("عنوان نظرسنجی", max_length=160)
    description = models.TextField("توضیح", blank=True)
    audience = models.CharField("مخاطبان", max_length=160, blank=True)     # label of the chosen groups
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="شعبه")
    school_class = models.ForeignKey("academics.SchoolClass", null=True, blank=True, on_delete=models.SET_NULL,
                                     verbose_name="کلاس")
    anonymous = models.BooleanField("بی‌نام (نام پاسخ‌دهنده دیده نشود)", default=False)
    closes_on = models.DateField("مهلت پاسخ", null=True, blank=True)
    is_closed = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="surveys_made")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    @property
    def audience_text(self):
        return dict(self.AUDIENCES).get(self.audience, self.audience)

    @property
    def is_open(self):
        from django.utils import timezone
        return not self.is_closed and not (self.closes_on and self.closes_on < timezone.localdate())


class SurveyQuestion(models.Model):
    KINDS = [("single", "یک گزینه"), ("multi", "چند گزینه"), ("text", "پاسخ متنی"), ("scale", "امتیاز ۱ تا ۵")]
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name="questions")
    text = models.CharField("سؤال", max_length=300)
    kind = models.CharField(max_length=10, choices=KINDS, default="single")
    options = models.JSONField(default=list, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]


class SurveyResponse(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name="responses")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    answers = models.JSONField(default=dict)          # {question_id: value or [values]}
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("survey", "user")]


class SurveyRecipient(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name="recipients")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="surveys")
