"""«پرونده‌ی الکترونیک دانش‌آموز»: photo, medical information, emergency contact, school bus, people allowed to pick the
student up, documents and status changes (transfer, withdrawal, graduation) — every change kept in the history."""
import os

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.jalali import parse_jalali
from core.permissions import has, visible_students
from core.views_auth import audit

from .models import AuthorizedPickup, Student, StudentDocument, StudentHistory

DOC_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".pdf", ".doc", ".docx"}


def can_edit_file(user):
    return user.is_superuser or has(user, "students.edit")


def can_see_medical(user, s):
    """medical details: managers / office (students.edit or branch view), the health coach, and the class teachers"""
    from core.models import StaffRole
    if can_edit_file(user) or has(user, "students.view_branch") or has(user, "students.view_all"):
        return True
    if StaffRole.objects.filter(staff__user=user, role__code="health_coach").exists():
        return True
    from hub.scope import my_class_ids
    return s.school_class_id in my_class_ids(user)


class FileForm(forms.ModelForm):
    class Meta:
        model = Student
        fields = ["photo", "blood_type", "allergies", "medical_notes", "special_needs", "emergency_name",
                  "emergency_relation", "emergency_phone", "service_driver", "service_phone", "service_plate", "service_route"]
        widgets = {"medical_notes": forms.Textarea(attrs={"rows": 2}), "special_needs": forms.Textarea(attrs={"rows": 2})}


class PickupForm(forms.ModelForm):
    class Meta:
        model = AuthorizedPickup
        fields = ["name", "relation", "national_code", "mobile", "photo"]


def _student(request, pk):
    s = get_object_or_404(visible_students(request.user), pk=pk)
    if not can_edit_file(request.user):
        raise PermissionDenied
    return s


@login_required
def file_edit(request, pk):
    s = _student(request, pk)
    form = FileForm(request.POST or None, request.FILES or None, instance=s)
    if request.method == "POST" and form.is_valid():
        form.save()
        StudentHistory.objects.create(student=s, changed_by=request.user, change="پرونده‌ی الکترونیک به‌روز شد")
        messages.success(request, "پرونده ذخیره شد.")
        return redirect("academics:student_detail", pk=pk)
    return render(request, "academics/student_file_edit.html", {"s": s, "form": form, "bar_title": "ویرایش پرونده",
                                                                "back_url": reverse("academics:student_detail", args=[pk])})


@login_required
def pickups(request, pk):
    s = _student(request, pk)
    form = PickupForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        if request.POST.get("delete"):
            p = get_object_or_404(AuthorizedPickup, pk=request.POST["delete"], student=s)
            StudentHistory.objects.create(student=s, changed_by=request.user, change=f"حذف از افراد مجاز تحویل: {p.name}")
            p.delete()
            return redirect("academics:student_pickups", pk=pk)
        if form.is_valid():
            p = form.save(commit=False)
            p.student, p.added_by = s, request.user
            p.save()
            StudentHistory.objects.create(student=s, changed_by=request.user, change=f"افزودن فرد مجاز تحویل: {p.name} ({p.relation})")
            messages.success(request, f"{p.name} اضافه شد.")
            return redirect("academics:student_pickups", pk=pk)
    return render(request, "academics/student_pickups.html", {"s": s, "form": form, "items": s.pickups.all(),
                                                              "bar_title": "افراد مجاز تحویل",
                                                              "back_url": reverse("academics:student_detail", args=[pk])})


@login_required
def documents(request, pk):
    s = _student(request, pk)
    if request.method == "POST":
        if request.POST.get("delete"):
            d = get_object_or_404(StudentDocument, pk=request.POST["delete"], student=s)
            StudentHistory.objects.create(student=s, changed_by=request.user, change=f"حذف مدرک: {d.get_kind_display()}")
            d.delete()
            return redirect("academics:student_documents", pk=pk)
        f = request.FILES.get("file")
        kind = request.POST.get("kind")
        if not f or kind not in dict(StudentDocument.KINDS):
            messages.error(request, "نوع مدرک و فایل را انتخاب کنید.")
        elif os.path.splitext(f.name)[1].lower() not in DOC_EXT or f.size > 20 * 1024 * 1024:
            messages.error(request, "فقط عکس، PDF یا Word تا ۲۰ مگابایت.")
        else:
            d = StudentDocument.objects.create(student=s, kind=kind, title=request.POST.get("title", "")[:160], file=f,
                                               uploaded_by=request.user)
            StudentHistory.objects.create(student=s, changed_by=request.user, change=f"بارگذاری مدرک: {d.get_kind_display()}")
            messages.success(request, "مدرک بارگذاری شد.")
            return redirect("academics:student_documents", pk=pk)
    return render(request, "academics/student_documents.html", {"s": s, "items": s.documents.select_related("uploaded_by"),
                                                                "kinds": StudentDocument.KINDS, "bar_title": "مدارک",
                                                                "back_url": reverse("academics:student_detail", args=[pk])})


@login_required
def change_status(request, pk):
    """transfer / withdrawal / graduation / back to active — with date and reason in the history"""
    s = _student(request, pk)
    if request.method == "POST":
        st = request.POST.get("status")
        reason = request.POST.get("reason", "").strip()[:200]
        day = parse_jalali(request.POST.get("date"))
        if st not in dict(Student.STATUSES) or st == s.status:
            messages.error(request, "وضعیت جدید را انتخاب کنید.")
        elif not reason:
            messages.error(request, "دلیل یا توضیح را بنویسید.")
        else:
            from finance.models import student_balance
            bal = student_balance(s)
            old = s.get_status_display()
            s.status = st
            s.save(update_fields=["status"])
            note = f"تغییر وضعیت: {old} ← {s.get_status_display()}" + (f" از {request.POST.get('date')}" if day else "") + f" — {reason}"
            StudentHistory.objects.create(student=s, changed_by=request.user, change=note[:300])
            audit(request, "student_status", f"{s.full_name}: {note}")
            if s.user_id and st != "active":
                s.user.is_active = False                 # a student who left cannot sign in any more
                s.user.save(update_fields=["is_active"])
            elif s.user_id:
                s.user.is_active = True
                s.user.save(update_fields=["is_active"])
            messages.success(request, f"وضعیت {s.full_name} «{s.get_status_display()}» شد.")
            if bal and bal.get("balance", 0) > 0 and st != "active":
                messages.warning(request, "این دانش‌آموز هنوز بدهی شهریه دارد؛ حسابدار را در جریان بگذارید.")
            return redirect("academics:student_detail", pk=pk)
    return redirect("academics:student_detail", pk=pk)
