from django import forms

from .jalali import JalaliDateField
from .models import (Branch, ContactLink, DailyReport, Level, OrgRole, ReportingRule, SiteSettings, Staff, StaffRole,
                     Task)
from .validators import normalize_mobile, to_en_digits


class StaffForm(forms.ModelForm):
    birth_date = JalaliDateField(label="تاریخ تولد", required=False, year_from=1320)
    first_hire_date = JalaliDateField(label="تاریخ اولین استخدام", required=False, year_from=1360)
    last_hire_date = JalaliDateField(label="تاریخ آخرین استخدام", required=False, year_from=1360)

    class Meta:
        model = Staff
        fields = ["first_name", "last_name", "father_name", "national_code", "gender", "personnel_no", "birth_date",
                  "birth_place", "first_hire_date", "last_hire_date", "education", "field_of_study", "marital_status",
                  "children", "experience_years", "mobile", "emergency_phone", "address", "postal_code", "iban",
                  "bank_name", "is_active"]
        widgets = {"address": forms.Textarea(attrs={"rows": 2})}

    def clean_national_code(self):
        return to_en_digits(self.cleaned_data["national_code"])

    def clean_mobile(self):
        return normalize_mobile(self.cleaned_data["mobile"]) if self.cleaned_data["mobile"] else ""

    def clean_emergency_phone(self):
        v = self.cleaned_data["emergency_phone"]
        return normalize_mobile(v) if v else ""


SELF_FIELDS = ["mobile", "emergency_phone", "address", "postal_code", "education", "field_of_study", "marital_status",
               "children", "birth_place"]
BRANCH_FIELDS = ["first_name", "last_name", "father_name", "gender", "personnel_no", "birth_date", "birth_place",
                 "first_hire_date", "last_hire_date", "education", "field_of_study", "marital_status", "children",
                 "experience_years", "mobile", "emergency_phone", "address", "postal_code"]


class StaffInfoForm(StaffForm):
    """«ویرایش اطلاعات»: a person's own contact details (level self) or a branch manager editing the people of their
    branch (level branch) — never roles, national code, bank details or active / inactive (those stay with
    «ویرایش» of the general manager / founder)."""

    def __init__(self, *a, level="self", **kw):
        super().__init__(*a, **kw)
        keep = BRANCH_FIELDS if level == "branch" else SELF_FIELDS
        for f in list(self.fields):
            if f not in keep:
                del self.fields[f]
        self.order_fields(keep)


class StaffRoleForm(forms.ModelForm):
    class Meta:
        model = StaffRole
        fields = ["role", "branch", "subject"]

    def clean(self):
        c = super().clean()
        role, branch = c.get("role"), c.get("branch")
        if role and role.scope == "branch" and not branch:
            raise forms.ValidationError(f"برای نقش «{role}» شعبه را انتخاب کنید.")
        return c


StaffRoleFormSet = forms.inlineformset_factory(Staff, StaffRole, form=StaffRoleForm, extra=4, can_delete=True)


class BranchForm(forms.ModelForm):
    levels = forms.ModelMultipleChoiceField(Level.objects.all(), label="مقاطع", widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = Branch
        fields = ["name", "kind", "gender", "levels", "address", "phone", "map_url", "map_lat", "map_lng", "capacity",
                  "is_active", "notes"]
        widgets = {"address": forms.Textarea(attrs={"rows": 2}), "notes": forms.Textarea(attrs={"rows": 3})}


class OrgRoleForm(forms.ModelForm):
    class Meta:
        model = OrgRole
        fields = ["name", "parent", "scope", "unit", "is_teacher", "color"]
        widgets = {"color": forms.TextInput(attrs={"type": "color"})}


class ReportingRuleForm(forms.ModelForm):
    class Meta:
        model = ReportingRule
        fields = ["subject_role", "subject_staff", "relation", "effect", "target_role", "target_staff", "branch", "note"]

    def clean(self):
        c = super().clean()
        if not (c.get("subject_role") or c.get("subject_staff")):
            raise forms.ValidationError("نقش یا شخصِ گزارش‌دهنده را انتخاب کنید.")
        if not (c.get("target_role") or c.get("target_staff")):
            raise forms.ValidationError("نقش یا شخصِ دریافت‌کننده را انتخاب کنید.")
        return c


class TaskForm(forms.ModelForm):
    due_date = JalaliDateField(label="مهلت", required=False, year_from=1404)

    class Meta:
        model = Task
        fields = ["title", "description", "due_date", "priority"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class DailyReportForm(forms.ModelForm):
    class Meta:
        model = DailyReport
        fields = ["body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 7, "placeholder": "امروز چه گذشت؟ کارهای انجام‌شده، مشکلات، "
                                                                           "پیشنهادها…"})}


class SiteSettingsForm(forms.ModelForm):
    class Meta:
        model = SiteSettings
        fields = ["school_name", "tagline", "address", "phone", "email", "map_url", "map_lat", "map_lng", "workday_start",
                  "workday_end", "sms_birthday", "sms_absence"]
        widgets = {"address": forms.Textarea(attrs={"rows": 2})}


ContactLinkFormSet = forms.modelformset_factory(ContactLink, fields=["kind", "title", "url", "sort_order", "is_active"],
                                                extra=1, can_delete=True)


class MessageForm(forms.Form):
    subject = forms.CharField(label="موضوع", max_length=160)
    body = forms.CharField(label="متن پیام", widget=forms.Textarea(attrs={"rows": 5}))
    via_sms = forms.BooleanField(label="به‌صورت پیامک هم ارسال شود", required=False)

    def __init__(self, *a, allow_sms=False, user=None, **kw):
        super().__init__(*a, **kw)
        if not allow_sms:
            del self.fields["via_sms"]
