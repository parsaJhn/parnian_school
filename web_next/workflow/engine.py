"""Rules of the forms engine: who may fill, who approves, who may see, numbering and the electronic confirmation."""
import hashlib
import json

import jdatetime
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from core.models import StaffRole, User
from core.permissions import has, user_branch_ids

from .models import Step, Submission

ORG_ROLES = {"founder", "general_manager", "accountant", "auditor", "it"}
HEADS = {"founder", "general_manager", "branch_manager"}          # the roles that have teachers / counsellors below them


def _roles(user):
    if not hasattr(user, "_wf_roles"):
        user._wf_roles = set(StaffRole.objects.filter(staff__user=user).values_list("role__code", flat=True))
        user._wf_teacher = StaffRole.objects.filter(staff__user=user, role__is_teacher=True).exists()
    return user._wf_roles


def is_top(user):
    """sees every unit (founder, general manager, developer)"""
    return user.is_superuser or bool(_roles(user) & {"founder", "general_manager"})


def filler_codes(user):
    if user.is_superuser:
        return {"teacher", "staff", "manager", "counselor", "accountant", "parent", "student"}
    r = _roles(user)
    codes = set()
    if user.kind == "parent":
        codes.add("parent")
    if user.kind == "student":
        codes.add("student")
    if user.kind == "staff":
        codes.add("staff")
        if user._wf_teacher:
            codes.add("teacher")
        if r & {"founder", "general_manager", "branch_manager", "deputy", "deputy_edu", "deputy_cult"}:
            codes.add("manager")
        if "counselor" in r:
            codes.add("counselor")
        if r & HEADS:                     # a manager can do whatever the people below them do (not the accountant)
            codes |= {"teacher", "counselor"}
        if "accountant" in r:
            codes.add("accountant")
    return codes


def can_fill(user, tpl):
    return tpl.is_active and bool(filler_codes(user) & set(tpl.fillers or []))


def can_manage(user):
    return user.is_superuser or has(user, "forms.manage")


def approvers(role, branch_id):
    """users holding `role` for that unit (organisation-wide roles for every unit)"""
    qs = StaffRole.objects.filter(role__code=role, staff__user__isnull=False, staff__user__is_active=True)
    if role not in ORG_ROLES and branch_id:
        qs = qs.filter(Q(branch_id=branch_id) | Q(branch__isnull=True))
    return list(User.objects.filter(pk__in=qs.values("staff__user_id")))


def can_act(user, sub):
    role = sub.current_role()
    if not role or user.pk == sub.filled_by_id and not user.is_superuser:
        return False
    return user.is_superuser or user in approvers(role, sub.branch_id)


def unit_ids(user):
    return None if is_top(user) else user_branch_ids(user)


def visible(user):
    """Submissions this user may open."""
    qs = Submission.objects.select_related("template", "filled_by", "student", "branch")
    if user.is_superuser:
        return qs
    mine = Q(filled_by=user) | Q(steps__user=user)
    r = _roles(user)
    if user.kind == "parent":
        kids = list(user.children_links.values_list("student_id", flat=True))
        return qs.filter(mine | Q(student_id__in=kids, template__parent_visible=True,
                                  status__in=("approved", "done"))).distinct()
    if user.kind == "student":
        st = getattr(user, "student", None)
        return qs.filter(mine | Q(student=st, template__parent_visible=True, status__in=("approved", "done"))).distinct()
    cond = mine
    # whoever must decide now
    from .models import FormTemplate
    tpls = list(FormTemplate.objects.values_list("pk", "approvers"))
    for role in r:
        ids = [pk for pk, a in tpls if role in (a or [])]
        if not ids:
            continue
        cond |= Q(status="pending", template_id__in=ids) & (
            Q() if role in ORG_ROLES else Q(branch_id__in=user_branch_ids(user)) | Q(branch__isnull=True))
    # managers see the non-confidential forms of their units (the top sees every unit)
    if r & {"founder", "general_manager", "branch_manager", "deputy", "deputy_edu", "deputy_cult"} or has(user, "forms.manage"):
        units = unit_ids(user)
        open_q = Q(template__confidential=False)
        cond |= open_q if units is None else open_q & (Q(branch_id__in=units) | Q(branch__isnull=True))
    # the counsellor sees counselling forms of the unit
    if "counselor" in r or r & HEADS:
        units = unit_ids(user)
        cq = Q(template__category="counsel")
        cond |= cq if units is None else cq & Q(branch_id__in=units)
    # a teacher sees the (non-confidential) forms about the students of own classes
    if _roles(user) and user._wf_teacher:
        from hub.scope import my_class_ids
        cond |= Q(template__confidential=False, student__school_class_id__in=my_class_ids(user))
    return qs.filter(cond).distinct()


def waiting_for(user):
    """forms waiting for this user's decision"""
    out = []
    for s in visible(user).filter(status="pending").select_related("template"):
        if can_act(user, s):
            out.append(s)
    return out


def jyear(d=None):
    return jdatetime.date.fromgregorian(date=d or timezone.localdate()).year


def sign(sub, user, extra=""):
    raw = json.dumps(sub.data, ensure_ascii=False, sort_keys=True) + f"|{sub.pk}|{user.pk}|{timezone.now().isoformat()}|{extra}"
    return hashlib.sha256(raw.encode()).hexdigest()[:12].upper()


def build_search(sub):
    parts = [sub.template.title, sub.number]
    if sub.student_id:
        parts.append(sub.student.full_name)
    if sub.staff_user_id:
        parts.append(sub.staff_user.display_name)
    if not sub.anonymous:
        parts.append(sub.filled_by.display_name)
    parts += [str(v) for v in sub.data.values() if v not in (None, "", [], False)]
    from core.search import norm
    return norm(" ".join(parts))[:4000]


@transaction.atomic
def create(tpl, user, data, student=None, staff_user=None, branch_id=None, anonymous=False):
    y = jyear()
    sub = Submission(template=tpl, year=y, filled_by=user, data=data, student=student, staff_user=staff_user,
                     branch_id=branch_id, anonymous=anonymous and tpl.anonymous_allowed,
                     status="pending" if tpl.approvers else "done")
    if sub.status == "done":
        sub.closed_at = timezone.now()
    last = Submission.objects.select_for_update().filter(year=y).aggregate(n=Max("number"))["n"]
    seq = int(last.split("-")[1]) + 1 if last and "-" in last else 1
    sub.number = f"{y}-{seq:05d}"
    sub.save()
    sub.signature = sign(sub, user)
    sub.search = build_search(sub)
    sub.save(update_fields=["signature", "search"])
    Step.objects.create(submission=sub, user=user, decision="submitted", signature=sub.signature)
    return sub


def decide(sub, user, decision, comment=""):
    """approved → next approver (or closed); rejected → closed; returned → back to the person who filled it"""
    role = sub.current_role()
    sig = sign(sub, user, decision)
    Step.objects.create(submission=sub, role=role or "", user=user, decision=decision, comment=comment[:2000], signature=sig)
    if decision == "approved":
        sub.step += 1
        if sub.step >= len(sub.template.approvers):
            sub.status, sub.closed_at = "approved", timezone.now()
    elif decision == "rejected":
        sub.status, sub.closed_at = "rejected", timezone.now()
    elif decision == "returned":
        sub.status = "returned"
    sub.save(update_fields=["step", "status", "closed_at", "updated_at"])
    return sub


def resubmit(sub, user, data):
    sub.data, sub.status, sub.step = data, "pending", 0
    sub.search = build_search(sub)
    sub.save(update_fields=["data", "status", "step", "search", "updated_at"])
    Step.objects.create(submission=sub, user=user, decision="resubmitted", signature=sign(sub, user, "re"))
    return sub
