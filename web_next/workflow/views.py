"""«فرم‌ها و درخواست‌ها»: fill a ready form, approve / return / reject, print (PDF), archive with search and Excel,
and the template builder for managers."""
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from academics.models import Student
from core.jalali import fa, parse_jalali, to_jalali
from core.tiles import mark_seen, notify
from core.views_auth import audit

from . import engine as E
from .models import (APPROVER_ROLES, CATEGORIES, CAT_EMOJI, FIELD_TYPES, FILLERS, SUBJECTS, FormTemplate, Submission,
                     SubmissionFile)

ROLE_LABEL = dict(APPROVER_ROLES)
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".mp3", ".m4a"}
STATUS_COLOR = {"pending": "orange", "returned": "amber", "approved": "green", "rejected": "red", "done": "blue",
                "cancelled": "slate"}


# ---------------------------------------------------------------- hub
@login_required
def home(request):
    mark_seen(request.user, "forms")
    u = request.user
    wait = E.waiting_for(u)
    mine = Submission.objects.filter(filled_by=u)
    cats = [{"title": "فرم جدید", "emoji": "➕", "url": reverse("workflow:pick"), "c1": "#34d399", "c2": "#059669"}]
    if wait or u.kind == "staff":
        cats.append({"title": "منتظر تأیید من", "emoji": "✍️", "url": reverse("workflow:inbox"), "count": len(wait),
                     "c1": "#fb923c", "c2": "#ea580c"})
    cats.append({"title": "فرم‌های من", "emoji": "📤", "url": reverse("workflow:mine"),
                 "count": mine.filter(status="returned").count(), "c1": "#60a5fa", "c2": "#2563eb"})
    if u.kind == "staff":
        cats.append({"title": "بایگانی فرم‌ها", "emoji": "🗄️", "url": reverse("workflow:archive"), "c1": "#a78bfa", "c2": "#6d28d9"})
    if u.kind in ("parent", "student"):
        cats.append({"title": "گزارش‌ها و تشویق‌ها", "emoji": "🌟", "url": reverse("workflow:about_me"),
                     "c1": "#fbbf24", "c2": "#d97706"})
    if E.can_manage(u):
        cats.append({"title": "مدیریت قالب فرم‌ها", "emoji": "🛠️", "url": reverse("workflow:tpl_list"),
                     "c1": "#94a3b8", "c2": "#475569"})
    return render(request, "hub/simple_cats.html", {"cats": cats, "title": "🗂️ فرم‌ها و درخواست‌ها",
                                                    "bar_title": "فرم‌ها و درخواست‌ها"})


@login_required
def pick(request):
    tpls = [t for t in FormTemplate.objects.filter(is_active=True) if E.can_fill(request.user, t)]
    cat = request.GET.get("cat", "")
    if cat in dict(CATEGORIES):
        tpls = [t for t in tpls if t.category == cat]
    q = request.GET.get("q", "").strip()
    if q:
        from core.search import norm, rank
        for t in tpls:
            t.s = norm(f"{t.title} {t.description} {dict(CATEGORIES).get(t.category, '')}")
        tpls = rank(tpls, q, attr="s")[0]
    groups = {}
    for t in tpls:
        groups.setdefault(t.category, []).append(t)
    from hub.mosaic import tile
    sections = [(dict(CATEGORIES)[c], CAT_EMOJI[c], [tile(reverse("workflow:fill", args=[t.code]), t.title, t.icon, "indigo",
                                                          dict(CATEGORIES)[c], (t.description or "")[:80],
                                                          foot="بدون نیاز به تأیید" if not t.approvers else
                                                          "تأیید: " + "، ".join(ROLE_LABEL.get(a, a) for a in t.approvers))
                                                     for t in groups[c]])
                for c, _ in CATEGORIES if c in groups]
    return render(request, "workflow/pick.html", {"sections": sections, "q": q, "cat": cat,
                                                  "cat_title": dict(CATEGORIES).get(cat, ""), "bar_title": "فرم جدید",
                                                  "back_url": reverse("workflow:home")})


# ---------------------------------------------------------------- fill
def _students_for(user):
    if user.kind == "parent":
        return Student.objects.filter(parent_links__user=user).select_related("school_class", "grade")
    if user.kind == "student":
        return Student.objects.filter(user=user)
    if E.is_top(user):
        return Student.objects.filter(status="active").select_related("school_class", "grade", "branch")
    from core.permissions import has, visible_students
    if has(user, "students.view_branch") or has(user, "students.view_all"):
        return visible_students(user).filter(status="active")
    from hub.scope import my_class_ids
    return Student.objects.filter(status="active", school_class_id__in=my_class_ids(user)).select_related("school_class", "grade")


def _staff_for(user):
    from hub.scope import subordinates
    return subordinates(user).filter(kind="staff").order_by("last_name")


def _branch_for(user, student):
    if student:
        return student.branch_id
    if user.kind == "parent":
        s = Student.objects.filter(parent_links__user=user).first()
        return s.branch_id if s else None
    from core.permissions import user_branch_ids
    b = user_branch_ids(user)
    return b[0] if b else None


def _read(tpl, request, old=None):
    """(data, errors, files) from the POST, checked against the template's fields"""
    data, errors, files = {}, [], []
    for f in tpl.fields:
        k, t, name = f["key"], f.get("type", "text"), f"f_{f['key']}"
        req = f.get("required")
        if t == "multi":
            v = [x for x in request.POST.getlist(name) if x in f.get("options", [])]
        elif t == "check":
            v = bool(request.POST.get(name))
        elif t == "file":
            up = request.FILES.get(name)
            if up:
                ext = os.path.splitext(up.name)[1].lower()
                if ext not in ALLOWED_EXT or up.size > 20 * 1024 * 1024:
                    errors.append(f"«{f['label']}»: فقط عکس، PDF، Word، Excel یا صدا تا ۲۰ مگابایت")
                else:
                    files.append((k, up))
                v = up.name if up else (old or {}).get(k, "")
            else:
                v = (old or {}).get(k, "")
        else:
            v = request.POST.get(name, "").strip()[:5000]
            if v and t == "number":
                from core.validators import to_en_digits
                v2 = to_en_digits(v).replace(",", "").replace("٬", "")
                try:
                    float(v2)
                    v = v2
                except ValueError:
                    errors.append(f"«{f['label']}» باید عدد باشد.")
            if v and t == "date" and not parse_jalali(v):
                errors.append(f"«{f['label']}»: تاریخ را به شکل ۱۴۰۵/۰۹/۱۰ بنویسید.")
            if v and t == "choice" and v not in f.get("options", []):
                v = ""
            if v and t == "rating" and v not in ("1", "2", "3", "4", "5"):
                v = ""
        if req and v in ("", [], None) and not (t == "check"):
            errors.append(f"«{f['label']}» را کامل کنید.")
        data[k] = v
    return data, errors, files


def _tell(sub, request, first=True):
    tpl = sub.template
    url = reverse("workflow:detail", args=[sub.pk])
    who = "یک نفر (بی‌نام)" if sub.anonymous else request.user.display_name
    role = sub.current_role()
    if role:
        notify(E.approvers(role, sub.branch_id), "forms", f"منتظر تأیید شما: {tpl.title}", f"از {who} · {sub.number}", url,
               exclude=request.user)
    if first:
        for r in tpl.notify or []:
            notify(E.approvers(r, sub.branch_id), "forms", f"فرم جدید: {tpl.title}", f"از {who}", url, exclude=request.user)


@login_required
def fill(request, code, pk=None):
    tpl = get_object_or_404(FormTemplate, code=code)
    sub = None
    if pk:
        sub = get_object_or_404(Submission, pk=pk, template=tpl, filled_by=request.user, status="returned")
    elif not E.can_fill(request.user, tpl):
        raise PermissionDenied
    students = _students_for(request.user) if tpl.subject == "student" else None
    staff = _staff_for(request.user) if tpl.subject == "staff" else None
    errors = []
    if request.method == "POST":
        data, errors, files = _read(tpl, request, sub.data if sub else None)
        student = staff_user = None
        if tpl.subject == "student":
            student = students.filter(pk=request.POST.get("student") or 0).first() if not sub else sub.student
            if not student:
                errors.append("دانش‌آموز را انتخاب کنید.")
        if tpl.subject == "staff":
            staff_user = staff.filter(pk=request.POST.get("staff") or 0).first() if not sub else sub.staff_user
            if not staff_user:
                errors.append("همکار را انتخاب کنید.")
        if not errors:
            if sub:
                E.resubmit(sub, request.user, data)
            else:
                sub = E.create(tpl, request.user, data, student, staff_user, _branch_for(request.user, student),
                               anonymous=bool(request.POST.get("anonymous")))
            for k, up in files:
                SubmissionFile.objects.create(submission=sub, key=k, file=up, name=up.name[:200])
            _tell(sub, request, first=not pk)
            audit(request, "form_submitted", f"{tpl.title} · {sub.number}")
            messages.success(request, f"فرم «{tpl.title}» با شماره‌ی {fa(sub.number)} ثبت شد." +
                             (" برای تأیید فرستاده شد." if sub.status == "pending" else ""))
            return redirect("workflow:detail", pk=sub.pk)
    values = (request.POST if request.method == "POST" else None)
    fields = []
    for f in tpl.fields:
        name = f"f_{f['key']}"
        if values is not None:
            v = values.getlist(name) if f.get("type") == "multi" else values.get(name, "")
        else:
            v = (sub.data.get(f["key"]) if sub else None) or ([] if f.get("type") == "multi" else "")
        fields.append({**f, "name": name, "value": v})
    return render(request, "workflow/fill.html", {
        "tpl": tpl, "sub": sub, "fields": fields, "errors": errors, "students": students, "staff": staff,
        "sel_student": request.POST.get("student") or request.GET.get("student") or "",
        "approvers": [ROLE_LABEL.get(a, a) for a in tpl.approvers], "bar_title": tpl.title,
        "back_url": reverse("workflow:pick")})


# ---------------------------------------------------------------- view, decide, print
def _rows(sub):
    out = []
    files = {f.key: f for f in sub.files.all()}
    for f in sub.template.fields:
        v = sub.data.get(f["key"])
        if f.get("type") == "check":
            v = "بله" if v else "خیر"
        elif f.get("type") == "multi":
            v = "، ".join(v or [])
        elif f.get("type") == "rating" and v:
            v = "★" * int(v) + "☆" * (5 - int(v))
        out.append({"label": f["label"], "value": v, "file": files.get(f["key"]), "long": f.get("type") == "textarea"})
    return out


@login_required
def detail(request, pk):
    sub = get_object_or_404(E.visible(request.user), pk=pk)
    act = E.can_act(request.user, sub)
    if request.method == "POST":
        d = request.POST.get("decision")
        if act and d in ("approved", "rejected", "returned"):
            comment = request.POST.get("comment", "").strip()
            if d in ("rejected", "returned") and not comment:
                messages.error(request, "برای رد یا برگشت، دلیل را بنویسید تا پرکننده بداند چه کند.")
                return redirect("workflow:detail", pk=pk)
            E.decide(sub, request.user, d, comment)
            label = {"approved": "تأیید شد", "rejected": "رد شد", "returned": "برای اصلاح برگشت"}[d]
            notify(sub.filled_by, "forms", f"«{sub.template.title}» {label}", comment[:120],
                   reverse("workflow:detail", args=[sub.pk]))
            if sub.status == "pending":
                _tell(sub, request, first=False)
            audit(request, "form_decision", f"{sub.template.title} · {sub.number} · {label}")
            messages.success(request, f"ثبت شد: {label}.")
            return redirect("workflow:inbox")
        if request.POST.get("cancel") and sub.filled_by_id == request.user.pk and sub.is_open:
            sub.status = "cancelled"
            sub.save(update_fields=["status"])
            messages.success(request, "فرم لغو شد.")
            return redirect("workflow:mine")
    return render(request, "workflow/detail.html", {
        "sub": sub, "rows": _rows(sub), "steps": sub.steps.select_related("user"), "can_act": act,
        "role_label": ROLE_LABEL, "next_role": ROLE_LABEL.get(sub.current_role() or "", ""),
        "show_filler": not sub.anonymous or sub.filled_by_id == request.user.pk,
        "color": STATUS_COLOR.get(sub.status, "blue"), "bar_title": sub.template.title,
        "back_url": reverse("workflow:home")})


@login_required
def print_view(request, pk):
    sub = get_object_or_404(E.visible(request.user), pk=pk)
    from core.models import SiteSettings
    return render(request, "workflow/print.html", {
        "sub": sub, "rows": _rows(sub), "steps": [s for s in sub.steps.select_related("user") if s.decision != "note"],
        "role_label": ROLE_LABEL, "site": SiteSettings.get(),
        "show_filler": not sub.anonymous or sub.filled_by_id == request.user.pk})


# ---------------------------------------------------------------- lists
def _tiles(subs, me):
    from hub.mosaic import tile, when
    out = []
    for s in subs:
        who = s.student.full_name if s.student_id else (s.staff_user.display_name if s.staff_user_id else "")
        by = "بی‌نام" if s.anonymous and s.filled_by_id != me.pk else s.filled_by.display_name
        out.append(tile(reverse("workflow:detail", args=[s.pk]), s.template.title, s.template.icon,
                        STATUS_COLOR.get(s.status, "blue"), fa(s.number), who or f"از {by}",
                        foot=s.get_status_display(), extra=when(s.created_at),
                        state={"pending": "today", "returned": "late"}.get(s.status, "ok"), dot=s.status == "returned"))
    return out


@login_required
def inbox(request):
    from hub.filters import FilterBar
    fbar = FilterBar(request, search_label="شماره، نام یا متن")
    pend = fbar.apply(E.visible(request.user).filter(status="pending").select_related("template"),
                      branch="branch", search=["search", "number"], scope=False)
    subs = [x for x in pend if E.can_act(request.user, x)]
    return render(request, "workflow/list.html", {"tiles": _tiles(subs, request.user), "fbar": fbar, "title": "✍️ منتظر تأیید من",
                                                  "empty": "فرمی منتظر تأیید شما نیست ✓", "bar_title": "منتظر تأیید من",
                                                  "back_url": reverse("workflow:home")})


@login_required
def mine(request):
    subs = Submission.objects.filter(filled_by=request.user).select_related("template", "student", "staff_user")[:300]
    return render(request, "workflow/list.html", {"tiles": _tiles(subs, request.user), "title": "📤 فرم‌های من",
                                                  "empty": "هنوز فرمی پر نکرده‌اید.", "bar_title": "فرم‌های من",
                                                  "back_url": reverse("workflow:home")})


@login_required
def about_me(request):
    """parents / students: praise, warnings, certificates… written about the child (only those meant for them)"""
    if request.user.kind not in ("parent", "student"):
        raise PermissionDenied
    subs = E.visible(request.user).exclude(filled_by=request.user).filter(template__parent_visible=True)[:200]
    return render(request, "workflow/list.html", {"tiles": _tiles(subs, request.user), "title": "🌟 گزارش‌ها و تشویق‌ها",
                                                  "empty": "هنوز گزارشی ثبت نشده.", "bar_title": "گزارش‌ها و تشویق‌ها",
                                                  "back_url": reverse("workflow:home")})


@login_required
def archive(request):
    if request.user.kind != "staff":
        raise PermissionDenied
    qs = E.visible(request.user)
    f = {k: request.GET.get(k, "") for k in ("t", "status", "year", "q", "cat")}
    if f["t"].isdigit():
        qs = qs.filter(template_id=int(f["t"]))
    if f["cat"]:
        qs = qs.filter(template__category=f["cat"])
    if f["status"]:
        qs = qs.filter(status=f["status"])
    if f["year"].isdigit():
        qs = qs.filter(year=int(f["year"]))
    if f["q"]:
        from core.search import smart_search
        qs, fuzzy = smart_search(qs, f["q"], ["search", "number"])
        if fuzzy:
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    from hub.filters import FilterBar
    fbar = FilterBar(request, grade=True, cls=True, search=False, dates=True, default_range=False)
    qs = fbar.apply(qs, branch="branch", grade="student__grade", cls="student__school_class", date="created_at", scope=False)
    fbar.hidden = [(k, v) for k, v in f.items() if v]
    if request.GET.get("export") == "xlsx":
        from core.export import xlsx_response
        rows = [[s.number, to_jalali(timezone.localtime(s.created_at).date()).strftime("%Y/%m/%d"), s.template.title,
                 "بی‌نام" if s.anonymous else s.filled_by.display_name, s.student.full_name if s.student_id else "",
                 s.get_status_display(), s.signature,
                 " | ".join(f"{k}: {v}" for k, v in s.data.items() if v not in ("", None, [], False))] for s in qs[:5000]]
        return xlsx_response("forms", [("فرم‌ها", ["شماره", "تاریخ", "فرم", "پرکننده", "دانش‌آموز", "وضعیت", "کد امضا",
                                                   "محتوا"], rows, None)])
    years = sorted(set(Submission.objects.values_list("year", flat=True)), reverse=True)
    return render(request, "workflow/archive.html", {
        "tiles": _tiles(qs[:300], request.user), "f": f, "years": years, "cats": CATEGORIES,
        "statuses": Submission.STATUSES, "templates": FormTemplate.objects.all(), "n": qs.count(), "fbar": fbar,
        "bar_title": "بایگانی فرم‌ها", "back_url": reverse("workflow:home")})


# ---------------------------------------------------------------- template builder (managers)
@login_required
def tpl_list(request):
    if not E.can_manage(request.user):
        raise PermissionDenied
    if request.method == "POST" and request.POST.get("toggle"):
        t = get_object_or_404(FormTemplate, pk=request.POST["toggle"])
        t.is_active = not t.is_active
        t.save(update_fields=["is_active"])
        return redirect("workflow:tpl_list")
    if request.method == "POST" and request.POST.get("copy"):
        t = get_object_or_404(FormTemplate, pk=request.POST["copy"])
        n = FormTemplate.objects.filter(code__startswith=t.code).count()
        t.pk, t.code, t.title, t.is_active = None, f"{t.code}-{n + 1}", f"{t.title} (نسخه‌ی {fa(n + 1)})", False
        t.save()
        return redirect("workflow:tpl_edit", pk=t.pk)
    groups = {}
    for t in FormTemplate.objects.all():
        groups.setdefault(dict(CATEGORIES)[t.category], []).append(t)
    return render(request, "workflow/tpl_list.html", {"groups": list(groups.items()), "role_label": ROLE_LABEL,
                                                      "bar_title": "قالب فرم‌ها", "back_url": reverse("workflow:home")})


@login_required
def tpl_edit(request, pk=None):
    if not E.can_manage(request.user):
        raise PermissionDenied
    t = get_object_or_404(FormTemplate, pk=pk) if pk else FormTemplate(category="office", fillers=["staff"])
    errors = []
    if request.method == "POST":
        import json
        import re
        t.title = request.POST.get("title", "").strip()[:160]
        t.category = request.POST.get("category") if request.POST.get("category") in dict(CATEGORIES) else "office"
        t.description = request.POST.get("description", "")[:2000]
        t.emoji = request.POST.get("emoji", "")[:8]
        t.subject = request.POST.get("subject") if request.POST.get("subject") in dict(SUBJECTS) else "none"
        t.fillers = [x for x in request.POST.getlist("fillers") if x in dict(FILLERS)]
        t.approvers = [x for x in request.POST.get("approvers", "").split(",") if x in dict(APPROVER_ROLES)]
        t.notify = [x for x in request.POST.getlist("notify") if x in dict(APPROVER_ROLES)]
        t.confidential = bool(request.POST.get("confidential"))
        t.parent_visible = bool(request.POST.get("parent_visible"))
        t.anonymous_allowed = bool(request.POST.get("anonymous_allowed"))
        try:
            raw = json.loads(request.POST.get("fields_json") or "[]")
        except ValueError:
            raw = []
        fields, keys = [], set()
        for i, f in enumerate(raw):
            label = str(f.get("label", "")).strip()[:160]
            if not label:
                continue
            key = re.sub(r"[^a-z0-9_]", "", str(f.get("key") or "")) or f"f{i + 1}"
            while key in keys:
                key += "x"
            keys.add(key)
            typ = f.get("type") if f.get("type") in dict(FIELD_TYPES) else "text"
            opts = [o.strip()[:120] for o in (f.get("options") or []) if str(o).strip()][:40]
            if typ in ("choice", "multi") and len(opts) < 2:
                errors.append(f"«{label}»: حداقل دو گزینه بنویسید.")
            fields.append({"key": key, "label": label, "type": typ, "required": bool(f.get("required")), "options": opts})
        t.fields = fields
        if not t.title:
            errors.append("عنوان فرم را بنویسید.")
        if not t.fillers:
            errors.append("مشخص کنید چه کسانی این فرم را پر می‌کنند.")
        if not fields:
            errors.append("حداقل یک فیلد اضافه کنید.")
        if not errors:
            if not t.code:
                import uuid
                t.code = f"custom-{uuid.uuid4().hex[:8]}"
                t.created_by = request.user
            t.save()
            audit(request, "form_template_saved", t.title)
            messages.success(request, f"قالب «{t.title}» ذخیره شد.")
            return redirect("workflow:tpl_list")
    import json
    return render(request, "workflow/tpl_edit.html", {
        "t": t, "errors": errors, "cats": CATEGORIES, "fillers": FILLERS, "subjects": SUBJECTS, "roles": APPROVER_ROLES,
        "types": FIELD_TYPES, "fields_json": json.dumps(t.fields, ensure_ascii=False),
        "bar_title": "ویرایش قالب" if t.pk else "قالب جدید", "back_url": reverse("workflow:tpl_list")})
