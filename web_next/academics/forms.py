from django import forms

from core.jalali import JalaliDateField
from core.models import Branch, Grade, Staff
from core.validators import normalize_mobile, to_en_digits

from .models import (CounselingCase, CounselingSession, Homework, OnlineClass, SchoolClass, Student, StudentNote,
                     TimetableSlot)

EDU = [("", "—")] + [(e, e) for e in ["زیر دیپلم", "دیپلم", "کاردانی", "کارشناسی", "کارشناسی ارشد", "دکتری", "سایر"]]


class ClassPickerMixin:
    """Adds «شعبه → پایه» dropdowns in front of a class field so the founder can drill down across branches."""
    picker_field = "school_class"

    def setup_picker(self, classes):
        if classes is None:
            return
        f = self.fields[self.picker_field]
        f.queryset = classes.select_related("grade", "branch")
        f.widget.attrs["data-chain"] = "class"
        f.label_from_instance = lambda c: f"{c.grade} — {c.name}"
        branches = Branch.objects.filter(pk__in=classes.values("branch_id"))
        grades = Grade.objects.filter(pk__in=classes.values("grade_id"))
        b = forms.ModelChoiceField(branches, label="شعبه", required=False, empty_label="همه‌ی شعبه‌ها")
        g = forms.ModelChoiceField(grades, label="پایه", required=False, empty_label="همه‌ی پایه‌ها")
        b.widget.attrs["data-chain"], g.widget.attrs["data-chain"] = "branch", "grade"
        if branches.count() == 1:
            b.initial = branches.first().pk
        fields = {"pick_branch": b, "pick_grade": g}
        fields.update(self.fields)
        self.fields = fields


class StudentForm(forms.ModelForm):
    """Branch → grade → class are chained dropdowns (static/js/app.js filters them by data-* attributes)."""
    birth_date = JalaliDateField(label="تاریخ تولد", required=False, year_from=1380)
    father_education = forms.ChoiceField(label="تحصیلات پدر", choices=EDU, required=False)
    mother_education = forms.ChoiceField(label="تحصیلات مادر", choices=EDU, required=False)

    class Meta:
        model = Student
        fields = ["first_name", "last_name", "national_code", "father_name", "gender", "birth_date", "branch", "grade",
                  "school_class", "status", "father_national_code", "father_mobile", "father_job", "father_education",
                  "mother_name", "mother_national_code", "mother_mobile", "mother_job", "mother_education",
                  "home_phone", "address", "postal_code", "notes", "blood_type", "allergies", "medical_notes",
                  "special_needs"]
        widgets = {"address": forms.Textarea(attrs={"rows": 2}), "notes": forms.Textarea(attrs={"rows": 2}),
                   "medical_notes": forms.Textarea(attrs={"rows": 2}), "special_needs": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *a, branches=None, **kw):
        super().__init__(*a, **kw)
        if branches is not None:
            self.fields["branch"].queryset = branches
        self.fields["branch"].widget.attrs["data-chain"] = "branch"
        self.fields["grade"].widget.attrs["data-chain"] = "grade"
        self.fields["school_class"].widget.attrs["data-chain"] = "class"
        self.fields["grade"].queryset = Grade.objects.select_related("level")
        self.fields["school_class"].queryset = SchoolClass.objects.filter(is_active=True).select_related("grade", "branch")

    def clean_national_code(self):
        v = to_en_digits(self.cleaned_data.get("national_code"))
        return v or None

    def clean_father_mobile(self):
        v = self.cleaned_data["father_mobile"]
        return normalize_mobile(v) if v else ""

    def clean_mother_mobile(self):
        v = self.cleaned_data["mother_mobile"]
        return normalize_mobile(v) if v else ""

    def clean(self):
        c = super().clean()
        b, g, k = c.get("branch"), c.get("grade"), c.get("school_class")
        if b and g and not b.levels.filter(pk=g.level_id).exists():
            self.add_error("grade", "این پایه در مقاطع این شعبه نیست.")
        if k and ((b and k.branch_id != b.pk) or (g and k.grade_id != g.pk)):
            self.add_error("school_class", "این کلاس با شعبه و پایه‌ی انتخاب‌شده هم‌خوانی ندارد.")
        if c.get("status") == "active" and not (c.get("father_mobile") or c.get("mother_mobile")):
            self.add_error("father_mobile", "حداقل یک موبایل والدین لازم است (برای ورود و پیامک).")
        # one permanent file per person: same name + father + birth date = the same child
        fn, ln = (c.get("first_name") or "").strip(), (c.get("last_name") or "").strip()
        if fn and ln and c.get("birth_date"):
            dup = Student.objects.filter(first_name=fn, last_name=ln, birth_date=c["birth_date"],
                                         father_name=(c.get("father_name") or "").strip())
            if self.instance.pk:
                dup = dup.exclude(pk=self.instance.pk)
            d = dup.first()
            if d:
                raise forms.ValidationError(f"این دانش‌آموز قبلاً با شماره پرونده‌ی {d.person_no} ثبت شده است؛ "
                                            "به جای ثبت دوباره، همان پرونده را ویرایش کنید.")
        return c


class SchoolClassForm(forms.ModelForm):
    class Meta:
        model = SchoolClass
        fields = ["branch", "grade", "name", "academic_year", "homeroom_teacher", "capacity", "room", "is_active"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["branch"].widget.attrs["data-chain"] = "branch"
        self.fields["grade"].widget.attrs["data-chain"] = "grade"
        self.fields["homeroom_teacher"].queryset = Staff.objects.filter(roles__role__is_teacher=True).distinct()

    def clean(self):
        c = super().clean()
        b, g = c.get("branch"), c.get("grade")
        if b and g and not b.levels.filter(pk=g.level_id).exists():
            self.add_error("grade", "این پایه در مقاطع این شعبه نیست.")
        return c


class TimetableSlotForm(forms.ModelForm):
    class Meta:
        model = TimetableSlot
        fields = ["weekday", "start", "end", "subject", "teacher"]
        widgets = {"start": forms.TimeInput(attrs={"type": "time"}), "end": forms.TimeInput(attrs={"type": "time"})}

    def __init__(self, *a, school_class=None, **kw):
        super().__init__(*a, **kw)
        if school_class is not None:
            from .courses import subject_field
            subject_field(self, None, SchoolClass.objects.filter(pk=school_class.pk))
            self.fields["teacher"].queryset = (Staff.objects.filter(roles__role__is_teacher=True, is_active=True)
                                               .distinct().order_by("last_name"))


class HomeworkForm(ClassPickerMixin, forms.ModelForm):
    due_date = JalaliDateField(label="مهلت تحویل", year_from=1404)

    class Meta:
        model = Homework
        fields = ["school_class", "category", "subject", "title", "description", "link", "due_date", "max_score", "allow_files"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3}),
                   "link": forms.URLInput(attrs={"placeholder": "https://…", "dir": "ltr"})}

    def __init__(self, *a, classes=None, user=None, **kw):
        super().__init__(*a, **kw)
        self.setup_picker(classes)
        from .courses import subject_field
        subject_field(self, user, classes)


class OnlineClassForm(ClassPickerMixin, forms.ModelForm):
    date = JalaliDateField(label="تاریخ", year_from=1404)
    time = forms.TimeField(label="ساعت شروع", widget=forms.TimeInput(attrs={"type": "time"}))

    class Meta:
        model = OnlineClass
        fields = ["school_class", "subject", "title", "duration_minutes", "mode", "record", "link"]
        widgets = {"mode": forms.RadioSelect}

    def __init__(self, *a, classes=None, user=None, **kw):
        super().__init__(*a, **kw)
        self.setup_picker(classes)
        from .courses import subject_field
        subject_field(self, user, classes, required=False)


class StudentNoteForm(forms.ModelForm):
    class Meta:
        model = StudentNote
        fields = ["kind", "category", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 3}), "kind": forms.RadioSelect}


class CounselingCaseForm(forms.ModelForm):
    class Meta:
        model = CounselingCase
        fields = ["title"]


class CounselingSessionForm(forms.ModelForm):
    date = JalaliDateField(label="تاریخ جلسه", year_from=1400)

    class Meta:
        model = CounselingSession
        fields = ["date", "with_whom", "notes", "next_step"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 4})}


class StudentEventForm(forms.ModelForm):
    """«ثبت رویداد» on the student's profile: anything worth remembering, kept in the «پرونده‌ی جامع» for ever."""
    date = forms.CharField(label="تاریخ", widget=forms.TextInput(attrs={"data-jdate": "", "autocomplete": "off"}))

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from django.utils import timezone
        from core.jalali import to_jalali
        if not self.is_bound:
            self.initial["date"] = to_jalali(timezone.localdate()).strftime("%Y/%m/%d")

    def clean_date(self):
        from core.jalali import parse_jalali
        d = parse_jalali(self.cleaned_data.get("date") or "")
        if not d:
            raise forms.ValidationError("تاریخ را از تقویم انتخاب کنید.")
        return d

    class Meta:
        from .models import StudentEvent
        model = StudentEvent
        fields = ["date", "kind", "title", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 2, "placeholder": "شرح کوتاه (اختیاری)"}),
                   "title": forms.TextInput(attrs={"placeholder": "مثلاً: برنده‌ی مسابقه‌ی کتاب‌خوانی"})}
