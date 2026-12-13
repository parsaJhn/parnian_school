import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Max, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.jalali import parse_jalali, to_jalali
from core.permissions import user_branch_ids

from .models import CATEGORIES, DOC_TYPES, Document, DocumentFile

ALLOWED = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".heic", ".tif", ".tiff", ".doc", ".docx", ".xls", ".xlsx")
MAX_MB, MAX_FILES = 25, 40


def _top(user):
    from workflow.engine import is_top
    return is_top(user)


def _guard(user):
    from hub.launcher import archive_user
    if not archive_user(user):
        raise PermissionDenied


def _visible(user):
    qs = Document.objects.select_related("branch", "student", "student__school_class", "student__grade", "staff__user")
    if _top(user):
        return qs
    from hub.launcher import branch_head
    ids = user_branch_ids(user)
    qs = qs.filter(Q(branch_id__in=ids) | Q(branch__isnull=True, created_by=user))
    if not branch_head(user):                       # confidential: creator, branch heads and the top
        qs = qs.filter(Q(confidential=False) | Q(created_by=user))
    return qs


def _can_edit(user, d):
    from hub.launcher import branch_head
    return _top(user) or d.created_by_id == user.pk or (branch_head(user) and d.branch_id in user_branch_ids(user))


def _students(user):
    from academics.models import Student
    qs = Student.objects.select_related("branch", "grade", "school_class").order_by("last_name", "first_name")
    return qs if _top(user) else qs.filter(branch_id__in=user_branch_ids(user))


def _staff(user):
    from core.models import Staff
    qs = Staff.objects.select_related("user").order_by("user__last_name")
    return qs if _top(user) else qs.filter(roles__branch_id__in=user_branch_ids(user)).distinct()


def _branches(user):
    from core.models import Branch
    qs = Branch.objects.all()
    return qs if _top(user) else qs.filter(pk__in=user_branch_ids(user))


def _picker_data(user):
    """students for the «شعبه ← پایه ← کلاس ← دانش‌آموز» drop-downs"""
    return [{"id": s.pk, "n": s.full_name, "b": s.branch_id, "bn": str(s.branch), "g": s.grade_id, "gn": str(s.grade),
             "c": s.school_class_id or 0, "cn": s.school_class.name if s.school_class_id else "بدون کلاس",
             "x": s.national_code or ""} for s in _students(user)]


def _search_text(d):
    parts = [d.number, d.title, d.ref_number, d.party, d.keywords, d.note, d.location, d.get_category_display(),
             d.get_doc_type_display(), str(d.branch or "")]
    if d.student_id:
        parts += [d.student.full_name, d.student.national_code or ""]
    if d.staff_id:
        parts.append(d.staff.user.display_name)
    return " ".join(p for p in parts if p)


@login_required
def index(request):
    _guard(request.user)
    qs = _visible(request.user)
    f = {k: request.GET.get(k, "") for k in ("q", "year", "cat", "type", "branch", "grade", "class", "student", "staff")}
    if f["year"].isdigit():
        qs = qs.filter(year=int(f["year"]))
    if f["cat"]:
        qs = qs.filter(category=f["cat"])
    if f["type"]:
        qs = qs.filter(doc_type=f["type"])
    if f["student"].isdigit():
        qs = qs.filter(student_id=int(f["student"]))
    elif f["class"].isdigit():
        qs = qs.filter(student__school_class_id=int(f["class"]))
    elif f["grade"].isdigit():
        qs = qs.filter(student__grade_id=int(f["grade"]))
    if f["branch"].isdigit():
        qs = qs.filter(Q(branch_id=int(f["branch"])) | Q(student__branch_id=int(f["branch"])))
    if f["staff"].isdigit():
        qs = qs.filter(staff_id=int(f["staff"]))
    if f["q"]:
        from core.search import smart_search
        qs, fuzzy = smart_search(qs, f["q"], ["search", "number"])
        if fuzzy:
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    if request.GET.get("export") == "xlsx":
        from core.export import xlsx_response
        rows = [[d.number, to_jalali(d.doc_date).strftime("%Y/%m/%d"), d.title, d.get_category_display(),
                 d.get_doc_type_display(), str(d.branch or ""), d.student.full_name if d.student_id else "",
                 d.staff.user.display_name if d.staff_id else "", d.ref_number, d.party, d.location] for d in qs[:10000]]
        return xlsx_response("archive", [("بایگانی", ["شماره", "تاریخ", "عنوان", "دسته", "نوع", "شعبه", "دانش‌آموز",
                                                     "همکار", "شماره‌ی روی مدرک", "طرف", "محل اصل"], rows, None)])
    page = Paginator(qs.prefetch_related("files"), 40).get_page(request.GET.get("page"))
    years = sorted(set(Document.objects.values_list("year", flat=True)), reverse=True)
    return render(request, "docarchive/index.html", {
        "page": page, "f": f, "years": years, "cats": CATEGORIES, "types": DOC_TYPES, "branches": _branches(request.user),
        "staff_list": _staff(request.user), "picker": _picker_data(request.user), "n": page.paginator.count,
        "qs_keep": "&".join(f"{k}={v}" for k, v in f.items() if v), "bar_title": "بایگانی مدارک"})


def _next_number(year):
    last = Document.objects.filter(year=year).aggregate(m=Max("number"))["m"]
    n = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{year}-ب-{n:04d}"


@login_required
def edit(request, pk=None):
    _guard(request.user)
    d = get_object_or_404(_visible(request.user), pk=pk) if pk else None
    if d and not _can_edit(request.user, d):
        raise PermissionDenied
    errors, P = [], request.POST
    if request.method == "POST":
        title = P.get("title", "").strip()
        date = parse_jalali(P.get("doc_date", ""))
        cat, typ = P.get("category", ""), P.get("doc_type", "")
        files = request.FILES.getlist("files")
        if not title:
            errors.append("عنوان را بنویسید.")
        if not date:
            errors.append("تاریخ مدرک را انتخاب کنید.")
        if cat not in dict(CATEGORIES) or typ not in dict(DOC_TYPES):
            errors.append("دسته و نوع مدرک را انتخاب کنید.")
        if not d and not files:
            errors.append("دست‌کم یک فایل (اسکن، عکس یا PDF) بارگذاری کنید.")
        if len(files) > MAX_FILES:
            errors.append(f"حداکثر {MAX_FILES} فایل در هر بار.")
        for fl in files:
            if not fl.name.lower().endswith(ALLOWED):
                errors.append(f"نوع فایل «{fl.name}» پذیرفته نیست (PDF، عکس، Word یا Excel).")
            elif fl.size > MAX_MB * 1024 * 1024:
                errors.append(f"فایل «{fl.name}» بیشتر از {MAX_MB} مگابایت است.")
        student = _students(request.user).filter(pk=P.get("student") or 0).first()
        staff = _staff(request.user).filter(pk=P.get("staff") or 0).first()
        branch = _branches(request.user).filter(pk=P.get("branch") or 0).first() or (student.branch if student else None)
        if not branch and not _top(request.user):
            errors.append("شعبه را انتخاب کنید.")
        if not errors:
            new = d is None
            d = d or Document(created_by=request.user)
            d.title, d.category, d.doc_type, d.doc_date = title, cat, typ, date
            d.year = to_jalali(date).year
            for k in ("ref_number", "party", "keywords", "location", "note"):
                setattr(d, k, P.get(k, "").strip())
            d.confidential = P.get("confidential") == "1"
            d.student, d.staff, d.branch = student, staff, branch
            if new or not d.number.startswith(f"{d.year}-"):
                d.number = _next_number(d.year)
            d.search = _search_text(d)
            d.save()
            for fl in files:
                DocumentFile.objects.create(document=d, file=fl, name=fl.name[:200], size=fl.size)
            from core.views_auth import audit
            audit(request, "archive.save", f"{d.number} {d.title}")
            messages.success(request, f"ثبت شد. شماره‌ی بایگانی: {d.number} (این شماره را روی اصل مدرک بنویسید)")
            return redirect("docarchive:detail", d.pk)
    init = P if request.method == "POST" else ({
        "title": d.title, "category": d.category, "doc_type": d.doc_type, "ref_number": d.ref_number, "party": d.party,
        "keywords": d.keywords, "location": d.location, "note": d.note, "confidential": "1" if d.confidential else "",
        "student": str(d.student_id or ""), "staff": str(d.staff_id or ""), "branch": str(d.branch_id or "")} if d else
        {"student": request.GET.get("student", "")})
    jd = P.get("doc_date") if request.method == "POST" else (
        to_jalali(d.doc_date).strftime("%Y/%m/%d") if d else to_jalali(timezone.localdate()).strftime("%Y/%m/%d"))
    return render(request, "docarchive/edit.html", {
        "d": d, "init": init, "jd": jd, "errors": errors, "cats": CATEGORIES, "types": DOC_TYPES,
        "branches": _branches(request.user), "staff_list": _staff(request.user), "picker": _picker_data(request.user),
        "allowed": ", ".join(ALLOWED), "max_mb": MAX_MB, "bar_title": "ویرایش مدرک" if d else "ثبت مدرک در بایگانی",
        "back_url": "/archive/"})


@login_required
def detail(request, pk):
    _guard(request.user)
    d = get_object_or_404(_visible(request.user).prefetch_related("files"), pk=pk)
    return render(request, "docarchive/detail.html", {"d": d, "can_edit": _can_edit(request.user, d),
                                                      "bar_title": d.number, "back_url": "/archive/"})


@login_required
def file_view(request, pk):
    _guard(request.user)
    f = get_object_or_404(DocumentFile.objects.select_related("document"), pk=pk)
    if not _visible(request.user).filter(pk=f.document_id).exists():
        raise Http404
    from django.conf import settings
    import mimetypes
    ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    if settings.SERVE_MEDIA_WITH_NGINX:
        r = HttpResponse()
        r["X-Accel-Redirect"] = "/protected-media/" + f.file.name
        r["Content-Type"] = ctype
    else:
        try:
            r = FileResponse(f.file.open("rb"), content_type=ctype)
        except FileNotFoundError:
            raise Http404
    inline = f.name.lower().endswith((".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif"))
    from urllib.parse import quote
    r["Content-Disposition"] = f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(f.name)}"
    r["Cache-Control"] = "private, max-age=600"
    return r


@login_required
def file_delete(request, pk):
    _guard(request.user)
    f = get_object_or_404(DocumentFile.objects.select_related("document"), pk=pk)
    d = f.document
    if request.method != "POST" or not _visible(request.user).filter(pk=d.pk).exists() or not _can_edit(request.user, d):
        raise PermissionDenied
    if d.files.count() <= 1:
        messages.error(request, "مدرک باید دست‌کم یک فایل داشته باشد.")
    else:
        f.file.delete(save=False)
        f.delete()
        messages.success(request, "فایل حذف شد.")
    return redirect("docarchive:detail", d.pk)


@login_required
def delete(request, pk):
    _guard(request.user)
    d = get_object_or_404(_visible(request.user), pk=pk)
    if request.method != "POST" or not (_top(request.user) or d.created_by_id == request.user.pk):
        raise PermissionDenied
    from core.views_auth import audit
    audit(request, "archive.delete", f"{d.number} {d.title}")
    for f in d.files.all():
        f.file.delete(save=False)
    d.delete()
    messages.success(request, "مدرک از بایگانی حذف شد.")
    return redirect("docarchive:index")
