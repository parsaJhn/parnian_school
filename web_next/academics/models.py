"""Academics: students, classes, timetable, homework, grades, attendance, online classes, notes, counselling."""
from django.conf import settings
from django.db import models
from django.utils import timezone

from core.models import GENDERS, Branch, Grade, Staff
from core.validators import validate_mobile, validate_national_code

ACADEMIC_YEAR = "1405-1406"          # fallback only; the real current year is the AcademicYear marked is_current


def current_year_code():
    """code of the current academic year (used as the default of every «سال تحصیلی» field)"""
    from .years import current_code
    return current_code()
WEEKDAYS = [(0, "شنبه"), (1, "یکشنبه"), (2, "دوشنبه"), (3, "سه‌شنبه"), (4, "چهارشنبه"), (5, "پنجشنبه"), (6, "جمعه")]


# the report card («کارنامه») has four categories, always in this order (teacher, manager and student see the same):
#   تکالیف کلاسی   any number of grades during the year, each with its date
#   کارنامه‌ی مستمر  a row of cells (8 by default; «+ ستون» adds one for the whole class)
#   نیم‌سال اول / دوم one cell (more can be added); once saved only a manager (or higher) may change it
REPORT_CATEGORIES = [("classwork", "تکالیف کلاسی"), ("continuous", "کارنامه‌ی مستمر"), ("term1", "نیم‌سال اول"),
                     ("term2", "نیم‌سال دوم")]
NO_REPORT = "none"
# quizzes / homework: which report card the grade goes to (or none)
TARGET_CATEGORIES = REPORT_CATEGORIES + [(NO_REPORT, "بدون نیاز به ثبت در کارنامه")]
DEFAULT_COLUMNS = {"classwork": 0, "continuous": 8, "term1": 1, "term2": 1}
LOCKED_CATEGORIES = {"term1", "term2"}
OLD_CATEGORIES = {"daily_hw": "classwork", "weekly_hw": "classwork", "midterm": "continuous", "final": "term2"}
GRADE_CATEGORIES = REPORT_CATEGORIES
REPORT_CARDS = [(c, t, [c]) for c, t in REPORT_CATEGORIES]


class AcademicYear(models.Model):
    """«سال تحصیلی». Exactly one is current; the general manager / founder closes it and opens the next one
    (students move up a grade, classes and the weekly timetable start fresh, debts carry over)."""
    code = models.CharField("سال تحصیلی", max_length=12, unique=True)
    starts_on = models.DateField("شروع", null=True, blank=True)
    ends_on = models.DateField("پایان", null=True, blank=True)
    is_current = models.BooleanField("سال جاری", default=False)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="+")
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["-code"]

    def __str__(self):
        return self.code


class SchoolClass(models.Model):
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="classes", verbose_name="شعبه")
    grade = models.ForeignKey(Grade, on_delete=models.PROTECT, related_name="classes", verbose_name="پایه / سطح")
    name = models.CharField("نام کلاس", max_length=60)
    academic_year = models.CharField("سال تحصیلی", max_length=12, default=current_year_code)
    homeroom_teacher = models.ForeignKey(Staff, null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name="homeroom_classes", verbose_name="معلم اصلی")
    capacity = models.PositiveSmallIntegerField("ظرفیت", null=True, blank=True)
    room = models.CharField("مکان / اتاق", max_length=40, blank=True)
    term = models.CharField("ترم / دوره", max_length=40, blank=True)
    external_code = models.CharField("کد در سامانه‌ی قبلی", max_length=20, blank=True, db_index=True)
    teacher_name = models.CharField("نام مدرس (سامانه‌ی قبلی)", max_length=80, blank=True)
    starts_on = models.CharField("شروع", max_length=10, blank=True)
    ends_on = models.CharField("پایان", max_length=10, blank=True)
    is_active = models.BooleanField("فعال", default=True)

    class Meta:
        ordering = ["branch", "grade__sort_order", "name"]
        unique_together = [("branch", "grade", "name", "academic_year")]
        verbose_name = "کلاس"
        verbose_name_plural = "کلاس‌ها"

    def __str__(self):
        return f"{self.grade.name} — {self.name}"


class Course(models.Model):
    """«فهرست درس‌های پایه‌ها»: one row per course of a grade (or of a whole level, e.g. a language course), with a
    permanent unique code. Every subject drop-down in the site (timetable, homework, quizzes, grades, online classes,
    report cards) offers these names; a teacher sees only the courses in their profile."""
    code = models.CharField("کد درس", max_length=12, unique=True)
    name = models.CharField("نام درس", max_length=60)
    level = models.ForeignKey("core.Level", on_delete=models.PROTECT, related_name="courses", verbose_name="مقطع")
    grade = models.ForeignKey(Grade, null=True, blank=True, on_delete=models.PROTECT, related_name="courses",
                              verbose_name="پایه (خالی = همه‌ی پایه‌های مقطع)")
    weekly_hours = models.PositiveSmallIntegerField("ساعت در هفته", null=True, blank=True)
    sort_order = models.PositiveSmallIntegerField("ترتیب", default=0)
    teachers = models.ManyToManyField(Staff, blank=True, related_name="courses", verbose_name="معلم‌ها / دبیرها")
    is_active = models.BooleanField("فعال", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["level__sort_order", "grade__sort_order", "sort_order", "name"]
        unique_together = [("level", "grade", "name")]
        verbose_name = "درس"
        verbose_name_plural = "درس‌ها"

    def __str__(self):
        return f"{self.name} ({self.code})"


class TeachingAssignment(models.Model):
    """Teacher ↔ class ↔ subject (a teacher can teach in several classes / branches)."""
    teacher = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name="teaching", verbose_name="معلم")
    school_class = models.ForeignKey(SchoolClass, on_delete=models.CASCADE, related_name="teachers",
                                     verbose_name="کلاس")
    subject = models.CharField("درس", max_length=60, blank=True)
    course = models.ForeignKey(Course, null=True, blank=True, on_delete=models.SET_NULL, related_name="assignments",
                               verbose_name="درس (از فهرست)")

    class Meta:
        unique_together = [("teacher", "school_class", "subject")]


class Student(models.Model):
    STATUSES = [("active", "فعال"), ("withdrawn", "انصراف"), ("transferred", "انتقال به مدرسه‌ی دیگر"),
                ("graduated", "فارغ‌التحصیل"), ("inactive", "غیرفعال")]
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="student")
    national_code = models.CharField("کد ملی", max_length=10, unique=True, null=True, blank=True,
                                     validators=[validate_national_code])
    person_no = models.CharField("شماره پرونده (یکتا)", max_length=10, unique=True, null=True, blank=True,
                                 editable=False)
    first_name = models.CharField("نام", max_length=60)
    last_name = models.CharField("نام خانوادگی", max_length=80)
    father_name = models.CharField("نام پدر", max_length=60, blank=True)
    gender = models.CharField("جنسیت", max_length=1, choices=GENDERS, default="F")
    birth_date = models.DateField("تاریخ تولد", null=True, blank=True)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="students", verbose_name="شعبه")
    grade = models.ForeignKey(Grade, on_delete=models.PROTECT, related_name="students", verbose_name="پایه / سطح")
    school_class = models.ForeignKey(SchoolClass, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="students", verbose_name="کلاس")
    status = models.CharField("وضعیت", max_length=12, choices=STATUSES, default="active")
    father_national_code = models.CharField("کد ملی پدر", max_length=10, blank=True)
    father_mobile = models.CharField("موبایل پدر", max_length=11, blank=True, validators=[validate_mobile])
    father_job = models.CharField("شغل پدر", max_length=80, blank=True)
    father_education = models.CharField("تحصیلات پدر", max_length=30, blank=True)
    mother_name = models.CharField("نام مادر", max_length=80, blank=True)
    mother_national_code = models.CharField("کد ملی مادر", max_length=10, blank=True)
    mother_mobile = models.CharField("موبایل مادر", max_length=11, blank=True, validators=[validate_mobile])
    mother_job = models.CharField("شغل مادر", max_length=80, blank=True)
    mother_education = models.CharField("تحصیلات مادر", max_length=30, blank=True)
    home_phone = models.CharField("تلفن منزل", max_length=11, blank=True)
    address = models.TextField("آدرس", blank=True)
    postal_code = models.CharField("کد پستی", max_length=10, blank=True)
    notes = models.TextField("توضیحات", blank=True)
    special_needs = models.TextField("شرایط خاص (پزشکی، خانوادگی، آموزشی)", blank=True)
    # ---- electronic file (پرونده‌ی الکترونیک)
    photo = models.ImageField("عکس", upload_to="students/", blank=True)
    blood_type = models.CharField("گروه خون", max_length=4, blank=True,
                                  choices=[("", "—")] + [(b, b) for b in ("O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-")])
    allergies = models.CharField("حساسیت‌ها (دارو، غذا…)", max_length=300, blank=True)
    medical_notes = models.TextField("بیماری، داروی مصرفی و نکات پزشکی", blank=True)
    emergency_name = models.CharField("نام تماس اضطراری", max_length=80, blank=True)
    emergency_relation = models.CharField("نسبت", max_length=40, blank=True)
    emergency_phone = models.CharField("تلفن اضطراری", max_length=11, blank=True)
    service_driver = models.CharField("راننده‌ی سرویس", max_length=80, blank=True)
    service_phone = models.CharField("تلفن راننده", max_length=11, blank=True)
    service_plate = models.CharField("پلاک", max_length=20, blank=True)
    service_route = models.CharField("مسیر / توضیح سرویس", max_length=200, blank=True)
    family_key = models.CharField(max_length=20, blank=True, db_index=True)
    source = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["last_name", "first_name"]
        verbose_name = "دانش‌آموز"
        verbose_name_plural = "دانش‌آموزان"

    def __str__(self):
        return self.full_name

    def save(self, *a, **kw):
        super().save(*a, **kw)
        if not self.person_no:          # permanent, never reused: 1 + 5-digit id
            self.person_no = f"1{self.pk:05d}"
            type(self).objects.filter(pk=self.pk).update(person_no=self.person_no)

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def special_lines(self):
        """«شرایط ویژه» — built automatically from the edit form: allergies, illness / medication, special needs."""
        out = []
        if self.allergies.strip():
            out.append(("⚠️", "حساسیت", self.allergies.strip()))
        if self.medical_notes.strip():
            out.append(("💊", "بیماری و دارو", self.medical_notes.strip()))
        if self.special_needs.strip():
            out.append(("📌", "شرایط خاص", self.special_needs.strip()))
        return out

    @property
    def has_special(self):
        return bool(self.special_lines)

    def parent_mobiles(self):
        return [m for m in (self.father_mobile, self.mother_mobile) if m]


class StudentHistory(models.Model):
    """Class / branch moves are kept, never overwritten silently."""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="history")
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    change = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class TimetableSlot(models.Model):
    school_class = models.ForeignKey(SchoolClass, on_delete=models.CASCADE, related_name="slots", verbose_name="کلاس")
    weekday = models.PositiveSmallIntegerField("روز", choices=WEEKDAYS)
    start = models.TimeField("شروع")
    end = models.TimeField("پایان")
    subject = models.CharField("درس", max_length=60)
    teacher = models.ForeignKey(Staff, null=True, blank=True, on_delete=models.SET_NULL, verbose_name="معلم")

    class Meta:
        ordering = ["weekday", "start"]


class Homework(models.Model):
    school_class = models.ForeignKey(SchoolClass, on_delete=models.CASCADE, related_name="homework",
                                     verbose_name="کلاس")
    subject = models.CharField("درس", max_length=60)
    title = models.CharField("عنوان تکلیف", max_length=160)
    description = models.TextField("شرح", blank=True)
    link = models.URLField("لینک (اختیاری)", blank=True)
    due_date = models.DateField("مهلت تحویل")
    category = models.CharField("ثبت در کدام کارنامه؟", max_length=12, choices=TARGET_CATEGORIES, default="classwork")
    max_score = models.DecimalField("نمره از (اختیاری)", max_digits=5, decimal_places=2, null=True, blank=True)
    allow_files = models.BooleanField("دانش‌آموز بتواند عکس یا فایل جواب بفرستد", default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-due_date", "-id"]


def _random_path(folder, filename):
    import os
    import uuid
    ext = os.path.splitext(filename)[1].lower()[:8]
    return f"{folder}/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{ext}"


def quiz_image_path(instance, filename):
    return _random_path("quiz", filename)


def quiz_answer_path(instance, filename):
    return _random_path("quiz_answers", filename)


def _attachment_path(instance, filename):
    import os
    import uuid
    ext = os.path.splitext(filename)[1].lower()[:8]
    return f"homework/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{ext}"


ATTACH_KINDS = {".jpg": "image", ".jpeg": "image", ".png": "image", ".webp": "image", ".gif": "image",
                ".heic": "image", ".heif": "image", ".jfif": "image", ".jpe": "image",
                ".pdf": "pdf", ".mp3": "audio", ".m4a": "audio", ".ogg": "audio", ".wav": "audio", ".aac": "audio",
                ".opus": "audio", ".amr": "audio"}


class HomeworkAttachment(models.Model):
    homework = models.ForeignKey(Homework, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to=_attachment_path)
    kind = models.CharField(max_length=10)          # image / pdf / audio
    original_name = models.CharField(max_length=200)


class HomeworkSubmission(models.Model):
    STATUSES = [("todo", "انجام نشده"), ("done", "انجام شده"), ("checked", "بررسی شد")]
    homework = models.ForeignKey(Homework, on_delete=models.CASCADE, related_name="submissions")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="submissions")
    status = models.CharField(max_length=10, choices=STATUSES, default="todo")
    note = models.TextField(blank=True)
    teacher_feedback = models.CharField(max_length=200, blank=True)
    score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)        # the student's answer (note + files)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("homework", "student")]


def homework_answer_path(instance, filename):
    return _random_path("homework_answers", filename)


class HomeworkAnswerFile(models.Model):
    """Photos / files a student sends as the answer to a homework (e.g. a photo of the notebook page)."""
    submission = models.ForeignKey(HomeworkSubmission, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to=homework_answer_path)
    name = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_image(self):
        import os
        return os.path.splitext(self.file.name)[1].lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"}


class GradeEntry(models.Model):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="grades")
    school_class = models.ForeignKey(SchoolClass, null=True, on_delete=models.SET_NULL)
    subject = models.CharField("درس", max_length=60)
    title = models.CharField("عنوان (امتحان، پرسش، فعالیت)", max_length=100)
    score = models.DecimalField("نمره", max_digits=5, decimal_places=2, null=True, blank=True)
    max_score = models.DecimalField("از", max_digits=5, decimal_places=2, default=20)
    descriptive = models.CharField("نمره‌ی توصیفی", max_length=40, blank=True)   # elementary: خیلی خوب / خوب / ...
    category = models.CharField("کارنامه", max_length=12, choices=REPORT_CATEGORIES, default="classwork")
    col = models.PositiveSmallIntegerField("ستون", null=True, blank=True)       # مستمر / نیم‌سال: cell number
    date = models.DateField("تاریخ", default=timezone.localdate)
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    batch = models.CharField(max_length=32, blank=True, db_index=True)    # one assessment = one batch (whole class)
    quiz = models.ForeignKey("Quiz", null=True, blank=True, on_delete=models.SET_NULL, related_name="grade_entries")
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *a, **kw):
        if self.category not in ("classwork", "none") and not self.col:   # every مستمر / نیم‌سال grade gets a cell
            taken = set(GradeEntry.objects.filter(student_id=self.student_id, school_class_id=self.school_class_id,
                                                  subject=self.subject, category=self.category)
                        .exclude(pk=self.pk).values_list("col", flat=True))
            self.col = next(i for i in range(1, len(taken) + 2) if i not in taken)
        super().save(*a, **kw)

    class Meta:
        ordering = ["-date", "-id"]


class GradeColumns(models.Model):
    """how many cells a category has in one class + subject (the «+ ستون» button adds one for everybody)"""
    school_class = models.ForeignKey(SchoolClass, on_delete=models.CASCADE, related_name="grade_columns")
    subject = models.CharField(max_length=60)
    category = models.CharField(max_length=12, choices=REPORT_CATEGORIES)
    count = models.PositiveSmallIntegerField(default=8)

    class Meta:
        unique_together = [("school_class", "subject", "category")]


class AttendanceSession(models.Model):
    school_class = models.ForeignKey(SchoolClass, on_delete=models.CASCADE, related_name="attendance")
    date = models.DateField(default=timezone.localdate)
    taken_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    submitted_at = models.DateTimeField(null=True, blank=True)        # first «ثبت»; later saves are edits (logged)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("school_class", "date")]
        ordering = ["-date"]


class AttendanceRecord(models.Model):
    STATUSES = [("present", "حاضر"), ("absent", "غایب"), ("late", "تأخیر"), ("excused", "غیبت موجه")]
    session = models.ForeignKey(AttendanceSession, on_delete=models.CASCADE, related_name="records")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="attendance")
    status = models.CharField(max_length=10, choices=STATUSES, default="present")
    note = models.CharField("توضیح (مثلاً دلیل غیبت موجه)", max_length=200, blank=True)

    class Meta:
        unique_together = [("session", "student")]


class OnlineClass(models.Model):
    title = models.CharField("عنوان", max_length=160)
    subject = models.CharField("درس", max_length=60, blank=True)
    school_class = models.ForeignKey(SchoolClass, on_delete=models.CASCADE, related_name="online_classes",
                                     verbose_name="کلاس")
    starts_at = models.DateTimeField("زمان شروع")
    duration_minutes = models.PositiveSmallIntegerField("مدت (دقیقه)", default=45)
    link = models.URLField("لینک بیرونی (اختیاری)", blank=True,
                           help_text="فقط اگر کلاس را در سرویس دیگری برگزار می‌کنید؛ وگرنه خالی بگذارید.")
    MODES = [("class", "کلاس درس — دانش‌آموزان با میکروفون خاموش وارد می‌شوند و می‌توانند صحبت کنند"),
             ("webinar", "سخنرانی / جمع بزرگ — دانش‌آموزان فقط شنونده‌اند (سبک‌ترین حالت)")]
    mode = models.CharField("نوع کلاس", max_length=8, choices=MODES, default="class")
    record = models.BooleanField("ضبط کلاس", default=False, help_text="ضبط فضای سرور می‌گیرد؛ فقط اگر لازم است.")
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        ordering = ["starts_at"]

    @property
    def ends_at(self):
        return self.starts_at + timezone.timedelta(minutes=self.duration_minutes)


class StudentNote(models.Model):
    """kind=private: only the author sees it. kind=report: managers (per permissions) see it."""
    KINDS = [("private", "یادداشت شخصی"), ("report", "گزارش به مدیریت")]
    CATEGORIES = [("praise", "تشویق"), ("warning", "تذکر"), ("progress", "پیشرفت درسی"), ("behavior", "رفتاری"),
                  ("other", "سایر")]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="teacher_notes")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField("نوع", max_length=10, choices=KINDS, default="private")
    category = models.CharField("موضوع", max_length=10, choices=CATEGORIES, default="other")
    body = models.TextField("متن")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class StudentEvent(models.Model):
    """«رویدادها» — one simple log of anything worth remembering about a student; kept for ever (all years) and
    shown in the «پرونده‌ی جامع»."""
    KINDS = [("event", "رویداد"), ("praise", "تشویق"), ("warning", "تذکر"), ("academic", "آموزشی"),
             ("health", "سلامت"), ("family", "خانواده"), ("other", "سایر")]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="events")
    date = models.DateField("تاریخ", default=timezone.localdate)
    kind = models.CharField("نوع", max_length=10, choices=KINDS, default="event")
    title = models.CharField("عنوان", max_length=160)
    body = models.TextField("شرح", blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    academic_year = models.CharField("سال تحصیلی", max_length=12, default=current_year_code)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]


class CounselingCase(models.Model):
    PRIORITIES = [("normal", "عادی"), ("watch", "نیاز به پیگیری"), ("urgent", "فوری")]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="counseling_cases")
    counselor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField("موضوع پرونده", max_length=160)
    priority = models.CharField("وضعیت پیگیری", max_length=8, choices=PRIORITIES, default="normal")
    follow_up_on = models.DateField("تاریخ پیگیری بعدی", null=True, blank=True)
    summary = models.TextField("خلاصه‌ی وضعیت", blank=True)
    is_open = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class CounselingSession(models.Model):
    """ONE thing for the counsellor: a session in the student's file. Planned (in the calendar) → held / no-show /
    cancelled. Also a short note or a message sent to others, so the file's timeline tells the whole story."""
    WITH = [("student", "دانش‌آموز"), ("parents", "والدین"), ("both", "دانش‌آموز و والدین"), ("teacher", "معلم"),
            ("other", "سایر")]
    STATUSES = [("planned", "برنامه‌ریزی‌شده"), ("done", "برگزار شد"), ("no_show", "نیامد"), ("cancelled", "لغو شد")]
    KINDS = [("session", "جلسه"), ("note", "یادداشت"), ("message", "پیام")]
    case = models.ForeignKey(CounselingCase, null=True, blank=True, on_delete=models.CASCADE, related_name="sessions")
    counselor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="counsel_sessions")
    kind = models.CharField(max_length=8, choices=KINDS, default="session")
    status = models.CharField("وضعیت", max_length=10, choices=STATUSES, default="done")
    title = models.CharField("موضوع", max_length=160, blank=True)
    date = models.DateField("تاریخ", default=timezone.localdate)
    time = models.TimeField("ساعت", null=True, blank=True)
    minutes = models.PositiveSmallIntegerField("مدت (دقیقه)", default=45)
    place = models.CharField("مکان", max_length=80, blank=True)
    with_whom = models.CharField("با", max_length=10, choices=WITH, default="student")
    notes = models.TextField("شرح", blank=True)
    next_step = models.CharField("اقدام بعدی", max_length=200, blank=True)
    recipients = models.CharField(max_length=300, blank=True)
    # what the counsellor shares from this session: sent as a message AND kept here (the teacher sees it in the
    # student's file; the session notes themselves stay confidential)
    teacher_note = models.TextField("نکته برای معلم", blank=True)
    teacher_to = models.CharField(max_length=300, blank=True)
    parent_note = models.TextField("نکته برای والدین", blank=True)
    parent_to = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-time", "-id"]

    @property
    def student(self):
        return self.case.student if self.case_id else None

    @property
    def starts_at(self):
        """aware datetime (date + time, 00:00 when no time) — for calendars and «today» lists"""
        import datetime as _dt
        return timezone.make_aware(_dt.datetime.combine(self.date, self.time or _dt.time(0, 0)))

    @property
    def label(self):
        if self.title:
            return self.title
        if self.kind == "note":
            return "یادداشت"
        if self.kind == "message":
            return "پیام"
        return f"جلسه با {self.get_with_whom_display()}"


# --------------------------------------------------------------------------- quizzes (4-choice, auto-graded)
class Quiz(models.Model):
    KINDS = [("mcq", "آزمون تستی (چهارگزینه‌ای)"), ("essay", "آزمون تشریحی")]
    RELEASE = [("immediate", "بلافاصله بعد از پایان آزمون هر دانش‌آموز"), ("manual", "هر وقت خودم انتشار دادم")]
    kind = models.CharField("نوع آزمون", max_length=6, choices=KINDS, default="mcq")
    category = models.CharField("ثبت در کدام کارنامه؟", max_length=12, choices=TARGET_CATEGORIES, default="continuous")
    source = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies")
    title = models.CharField("عنوان آزمون", max_length=160)
    subject = models.CharField("درس", max_length=60, blank=True)
    topic = models.CharField("فصل / مبحث", max_length=120, blank=True, help_text="مثلاً: فصل ۳ — کسرها (برای پوشه‌بندی آزمون‌ها)")
    max_score = models.DecimalField("نمره‌ی کل", max_digits=5, decimal_places=2, default=20)
    classes = models.ManyToManyField(SchoolClass, related_name="quizzes", verbose_name="کلاس‌ها")
    opens_at = models.DateTimeField("شروع")
    closes_at = models.DateTimeField("پایان")
    duration_minutes = models.PositiveSmallIntegerField("زمان پاسخ‌گویی (دقیقه)", default=20)
    release = models.CharField("انتشار نمره", max_length=10, choices=RELEASE, default="manual")
    is_published = models.BooleanField(default=False)
    shuffle = models.BooleanField("ترتیب سؤال‌ها تصادفی باشد", default=True)
    allow_files = models.BooleanField("دانش‌آموز بتواند عکس جواب بفرستد", default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="quizzes_made")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-opens_at"]

    def __str__(self):
        return self.title

    def results_visible(self):
        if self.kind == "essay":
            return self.is_published
        return self.release == "immediate" or self.is_published


class QuizQuestion(models.Model):
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="questions")
    text = models.TextField("متن سؤال")
    image = models.ImageField(upload_to=quiz_image_path, blank=True, null=True)
    points = models.DecimalField("بارم", max_digits=5, decimal_places=2, default=1)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]


class QuizChoice(models.Model):
    question = models.ForeignKey(QuizQuestion, on_delete=models.CASCADE, related_name="choices")
    text = models.CharField(max_length=300)
    is_correct = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]


class QuizAttempt(models.Model):
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="attempts")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="quiz_attempts")
    started_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    correct = models.PositiveSmallIntegerField(default=0)
    total = models.PositiveSmallIntegerField(default=0)
    score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)   # essay: teacher's total
    graded_at = models.DateTimeField(null=True, blank=True)
    teacher_comment = models.CharField(max_length=300, blank=True)

    class Meta:
        unique_together = [("quiz", "student")]

    @property
    def score20(self):
        """Final score on the quiz scale (max_score, normally 20)."""
        from decimal import Decimal
        if self.quiz.kind == "essay":
            if self.score is None:
                return None
            pts = sum((q.points for q in self.quiz.questions.all()), Decimal(0)) or Decimal(1)
            return round(self.quiz.max_score * self.score / pts, 2)
        if self.graded_at and self.score is not None:          # MCQ re-scored by the teacher question by question
            pts = sum((q.points for q in self.quiz.questions.all()), Decimal(0)) or Decimal(1)
            return round(self.quiz.max_score * self.score / pts, 2)
        return round(float(self.quiz.max_score) * self.correct / self.total, 2) if self.total else 0


class QuizAnswer(models.Model):
    attempt = models.ForeignKey(QuizAttempt, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(QuizQuestion, on_delete=models.CASCADE)
    choice = models.ForeignKey(QuizChoice, null=True, on_delete=models.SET_NULL)
    text_answer = models.TextField(blank=True)
    image = models.ImageField(upload_to=quiz_answer_path, blank=True, null=True)
    score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    class Meta:
        unique_together = [("attempt", "question")]


class ClassEnrollment(models.Model):
    """Registration history (LIMS «ثبت نام کلاس» and future enrolments)."""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="enrollments")
    school_class = models.ForeignKey(SchoolClass, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="enrollments")
    class_title = models.CharField(max_length=80)
    teacher_name = models.CharField(max_length=80, blank=True)
    term = models.CharField(max_length=40, blank=True)
    status = models.CharField(max_length=40, blank=True)
    financial_status = models.CharField(max_length=60, blank=True)
    source = models.CharField(max_length=20, default="LIMS")

    class Meta:
        ordering = ["-id"]


class AttendanceEdit(models.Model):
    """Every change after the first submission is kept and reported upwards (supervision + events)."""
    session = models.ForeignKey(AttendanceSession, on_delete=models.CASCADE, related_name="edits")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    changes = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class Holiday(models.Model):
    """Days without school (official holidays, closures for air pollution, snow…); Fridays are always off."""
    KINDS = [("official", "تعطیل رسمی"), ("closure", "تعطیلی (آلودگی هوا، برف و…)"), ("school", "تعطیلی مدرسه")]
    date = models.DateField("تاریخ", db_index=True)
    title = models.CharField("عنوان", max_length=120)
    kind = models.CharField("نوع", max_length=10, choices=KINDS, default="official")
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.CASCADE, verbose_name="شعبه (خالی = همه)")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["date"]


def student_doc_path(instance, filename):
    return _random_path("student_docs", filename)


class AuthorizedPickup(models.Model):
    """people allowed to take the student home"""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="pickups")
    name = models.CharField("نام و نام خانوادگی", max_length=100)
    relation = models.CharField("نسبت", max_length=40)
    national_code = models.CharField("کد ملی", max_length=10, blank=True)
    mobile = models.CharField("موبایل", max_length=11, blank=True)
    photo = models.ImageField("عکس", upload_to="pickups/", blank=True)
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class StudentDocument(models.Model):
    KINDS = [("birth", "شناسنامه"), ("photo", "عکس پرسنلی"), ("report", "کارنامه‌ی سال قبل"), ("contract", "قرارداد ثبت‌نام"),
             ("consent", "رضایت‌نامه"), ("medical", "مدرک پزشکی"), ("transfer", "مدارک انتقال"), ("other", "سایر")]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="documents")
    kind = models.CharField("نوع مدرک", max_length=10, choices=KINDS)
    title = models.CharField("عنوان", max_length=160, blank=True)
    file = models.FileField(upload_to=student_doc_path)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["kind", "-id"]
