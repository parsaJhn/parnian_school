"""Surveys: staff with «ساخت نظرسنجی» (managers, teachers, counsellors…) build them for groups of staff and/or
students; each recipient votes once; the creator (and the founder via «نظارت») sees live results and the history
of his surveys, and can close a survey early."""
from collections import Counter

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .jalali import JalaliDateField
from .models import Survey, SurveyQuestion, SurveyRecipient, SurveyResponse, User
from .permissions import has, require, user_branch_ids
from .tiles import mark_seen, notify
from .views_auth import audit


class SurveyForm(forms.ModelForm):
    closes_on = JalaliDateField(label="مهلت پاسخ (اختیاری)", required=False, year_from=1404)

    class Meta:
        model = Survey
        fields = ["title", "description", "anonymous", "closes_on"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2, "placeholder": "چند کلمه درباره‌ی هدف نظرسنجی"})}


def scoped(user, qs):
    """Limit a User queryset to the sender's own branches unless they may address all branches."""
    if has(user, "messages.all_branches"):
        return qs
    ids = user_branch_ids(user)
    return qs.filter(Q(staff__roles__branch_id__in=ids) | Q(student__branch_id__in=ids)).distinct()


def is_restricted(user):
    """Teachers and other staff without a branch-wide role: only own students + own superiors."""
    return not (user.is_superuser or any(has(user, c) for c in (
        "messages.all_branches", "students.view_all", "students.view_branch", "staff.view_all", "staff.view_branch")))


def reachable_users(user):
    """Who the user may message / survey / assign to.
    - «پیام به همه‌ی شعبه‌ها»: everyone
    - branch-wide roles (manager, deputy, counsellor, office): everyone in their own branches
    - everybody else (teachers, coaches, …): the students of their own classes + their own superiors (org chart)
    """
    base = User.objects.filter(is_active=True).filter(Q(staff__is_active=True) | Q(student__status="active"))
    if not is_restricted(user):
        return scoped(user, base).exclude(pk=user.pk).distinct()
    from academics.views import my_classes_qs
    from . import org
    from .permissions import staff_of
    me = staff_of(user)
    boss_ids = {l["staff"].user_id for l in org.managers_of(me) if l["staff"] and l["staff"].user_id} if me else set()
    return base.filter(Q(student__school_class__in=my_classes_qs(user)) | Q(pk__in=boss_ids)).exclude(
        pk=user.pk).distinct()


def _parse(request):
    """s-<n>-text, s-<n>-kind, s-<n>-opt (repeated inputs)."""
    out, errors = [], []
    idx = sorted({int(k.split("-")[1]) for k in request.POST if k.startswith("s-") and k.endswith("-text")})
    for n in idx:
        text = request.POST.get(f"s-{n}-text", "").strip()[:300]
        kind = request.POST.get(f"s-{n}-kind", "single")
        kind = kind if kind in dict(SurveyQuestion.KINDS) else "single"
        opts = list(dict.fromkeys(o.strip()[:120] for o in request.POST.getlist(f"s-{n}-opt") if o.strip()))
        if not text:
            if opts:
                errors.append(f"سؤال {len(out) + len(errors) + 1}: متن سؤال را بنویسید.")
            continue
        if kind in ("single", "multi") and len(opts) < 2:
            errors.append(f"سؤال «{text[:30]}»: حداقل دو گزینه بنویسید.")
            continue
        out.append((text, kind, opts if kind in ("single", "multi") else []))
    if not out and not errors:
        errors.append("حداقل یک سؤال بنویسید.")
    return out, errors


@login_required
def surveys(request):
    mark_seen(request.user, "surveys")
    can_make = has(request.user, "surveys.manage")
    answered = set(SurveyResponse.objects.filter(user=request.user).values_list("survey_id", flat=True))
    received = list(Survey.objects.filter(recipients__user=request.user).select_related("created_by"))
    todo = [s for s in received if s.pk not in answered and s.is_open]
    mine = list(Survey.objects.filter(created_by=request.user).annotate(
        n_resp=Count("responses", distinct=True), n_rec=Count("recipients", distinct=True))) if can_make else []
    for s in mine:
        s.pct = round(100 * s.n_resp / s.n_rec) if s.n_rec else 0
    tab = request.GET.get("tab") or ("todo" if todo or not can_make else "mine")
    return render(request, "core/surveys.html", {"received": received, "answered": answered, "todo": todo,
                                                 "mine": mine, "can_make": can_make, "tab": tab})


@login_required
@require("surveys.manage")
def survey_new(request):
    from . import recipients
    from academics.views import my_classes_qs
    from .views import picker_ctx
    allowed = reachable_users(request.user)
    classes = my_classes_qs(request.user)
    form = SurveyForm(request.POST or None)
    q_errors, rc_error, draft = [], None, []
    if request.method == "POST":
        questions, q_errors = _parse(request)
        users, keys, ids = recipients.resolve(request, allowed)
        if not users:
            rc_error = "مخاطبان را انتخاب کنید (گروهی یا تک‌تک افراد)."
        if form.is_valid() and not q_errors and users:
            options = recipients.group_options(request.user, allowed, students=True, classes=classes)
            with transaction.atomic():
                s = form.save(commit=False)
                s.created_by = request.user
                s.audience = recipients.describe(keys, ids, options) or f"{len(users)} نفر"
                s.save()
                for i, (text, kind, opts) in enumerate(questions):
                    SurveyQuestion.objects.create(survey=s, text=text, kind=kind, options=opts, order=i)
                SurveyRecipient.objects.bulk_create([SurveyRecipient(survey=s, user=u) for u in users])
            notify(users, "surveys", f"نظرسنجی: {s.title}", s.description[:100], f"/surveys/{s.pk}/")
            audit(request, "survey_created", f"{s.title} → {len(users)} نفر")
            messages.success(request, f"نظرسنجی برای {len(users)} نفر فرستاده شد. نتایج را در «ساخته‌شده توسط من» ببینید.")
            return redirect("/surveys/?tab=mine")
        idx = sorted({int(k.split("-")[1]) for k in request.POST if k.startswith("s-") and k.endswith("-text")})
        draft = [{"text": request.POST.get(f"s-{n}-text", ""), "kind": request.POST.get(f"s-{n}-kind", "single"),
                  "opts": [o for o in request.POST.getlist(f"s-{n}-opt")] or ["", ""]} for n in idx]
    return render(request, "core/survey_new.html", {
        "form": form, "q_errors": q_errors, "kinds": SurveyQuestion.KINDS,
        "draft": draft or [{"text": "", "kind": "single", "opts": ["", ""]}],
        **picker_ctx(request.user, allowed, request, students=True, classes=classes, title="مخاطبان",
                     error=rc_error)})


@login_required
def survey_answer(request, pk):
    s = get_object_or_404(Survey, pk=pk, recipients__user=request.user)
    if SurveyResponse.objects.filter(survey=s, user=request.user).exists():
        messages.info(request, "شما قبلاً به این نظرسنجی پاسخ داده‌اید. ممنون!")
        return redirect("core:surveys")
    if not s.is_open:
        messages.error(request, "این نظرسنجی بسته شده است.")
        return redirect("core:surveys")
    qs = list(s.questions.all())
    error = None
    if request.method == "POST":
        ans = {}
        for q in qs:
            if q.kind == "multi":
                ans[str(q.pk)] = [v for v in request.POST.getlist(f"q{q.pk}") if v in q.options]
            else:
                v = request.POST.get(f"q{q.pk}", "").strip()[:2000]
                if q.kind == "single" and v not in q.options:
                    v = ""
                if q.kind == "scale" and v not in {"1", "2", "3", "4", "5"}:
                    v = ""
                ans[str(q.pk)] = v
        if not any(ans.values()):
            error = "حداقل به یک سؤال پاسخ دهید."
        else:
            SurveyResponse.objects.get_or_create(survey=s, user=request.user, defaults={"answers": ans})
            messages.success(request, "پاسخ شما ثبت شد. ممنون!")
            return redirect("core:surveys")
    return render(request, "core/survey_answer.html", {"s": s, "questions": qs, "error": error})


@login_required
@require_POST
def survey_close(request, pk):
    s = get_object_or_404(Survey, pk=pk, created_by=request.user)
    s.is_closed = not s.is_closed
    s.save(update_fields=["is_closed"])
    messages.success(request, "نظرسنجی بسته شد." if s.is_closed else "نظرسنجی دوباره باز شد.")
    return redirect("core:survey_results", pk=pk)


@login_required
def survey_results(request, pk):
    s = get_object_or_404(Survey, pk=pk)
    if s.created_by_id != request.user.pk and not has(request.user, "monitor.all"):
        raise PermissionDenied
    responses = list(s.responses.select_related("user"))
    stats = []
    for q in s.questions.all():
        vals = [r.answers.get(str(q.pk)) for r in responses]
        row = {"q": q, "n": sum(1 for v in vals if v)}
        if q.kind in ("single", "multi"):
            c = Counter()
            for v in vals:
                for x in (v if isinstance(v, list) else [v]):
                    if x:
                        c[x] += 1
            top = max(c.values()) if c else 0
            row["bars"] = [(o, c.get(o, 0), round(100 * c.get(o, 0) / row["n"]) if row["n"] else 0,
                            bool(top and c.get(o, 0) == top)) for o in q.options]
        elif q.kind == "scale":
            nums = [int(v) for v in vals if v]
            row["avg"] = round(sum(nums) / len(nums), 2) if nums else None
            row["bars"] = [(str(i), nums.count(i), round(100 * nums.count(i) / len(nums)) if nums else 0, False)
                           for i in range(1, 6)]
        else:
            row["texts"] = [(None if s.anonymous else r.user.display_name, r.answers.get(str(q.pk)))
                            for r in responses if r.answers.get(str(q.pk))]
        stats.append(row)
    if request.GET.get("export") == "xlsx":
        from .export import xlsx_response
        qs_ = list(s.questions.all())
        rows = []
        for r in responses:
            vals = []
            for q in qs_:
                v = r.answers.get(str(q.pk))
                vals.append("، ".join(v) if isinstance(v, list) else (v or ""))
            rows.append([("" if s.anonymous else r.user.display_name), r.created_at] + vals)
        return xlsx_response(f"survey_{s.pk}", [(s.title[:30], ["پاسخ‌دهنده", "زمان"] + [q.text for q in qs_], rows, None)])
    n_rec = s.recipients.count()
    pending = [] if s.anonymous else list(User.objects.filter(surveys__survey=s).exclude(
        pk__in=[r.user_id for r in responses]).order_by("last_name")[:200])
    return render(request, "core/survey_results.html", {
        "s": s, "stats": stats, "n": len(responses), "n_rec": n_rec,
        "pct": round(100 * len(responses) / n_rec) if n_rec else 0, "pending": pending,
        "owner": s.created_by_id == request.user.pk})
