"""Who reports to whom. Default: every ancestor role in the chart (branch roles only inside the same branch);
owner rules (ReportingRule) add or remove lines per role or per person."""
from .models import ReportingRule, Staff, StaffRole


def _holders(role_id, branch_id):
    qs = StaffRole.objects.filter(role_id=role_id).select_related("staff", "role", "branch")
    if branch_id is not None:
        qs = qs.filter(branch_id=branch_id)
    return [sr.staff for sr in qs if sr.staff.is_active]


def managers_of(staff: Staff):
    """List of dicts: {role, staff (or None = vacant), branch, relation, source}."""
    lines, seen = [], set()
    for sr in staff.roles.select_related("role", "branch"):
        for anc in sr.role.ancestors():
            b = sr.branch_id if anc.scope == "branch" else None
            people = _holders(anc.pk, b) or [None]
            for p in people:
                if p and p.pk == staff.pk:
                    continue
                key = (anc.pk, p.pk if p else None)
                if key in seen:
                    continue
                seen.add(key)
                lines.append({"role": anc, "staff": p, "branch": sr.branch if anc.scope == "branch" else None,
                              "relation": "both", "source": "پیش‌فرض"})
    role_ids = set(staff.roles.values_list("role_id", flat=True))
    rules = ReportingRule.objects.select_related("target_role", "target_staff", "branch")
    for r in rules:
        applies = (r.subject_staff_id == staff.pk) or (r.subject_role_id in role_ids)
        if not applies:
            continue
        if r.branch_id and r.branch_id not in set(staff.roles.values_list("branch_id", flat=True)):
            continue
        targets = [r.target_staff] if r.target_staff else _holders(r.target_role_id, r.branch_id) or [None]
        if r.effect == "remove":
            lines = [l for l in lines if not (
                (r.target_staff and l["staff"] and l["staff"].pk == r.target_staff.pk) or
                (r.target_role and l["role"].pk == r.target_role_id))]
        else:
            for t in targets:
                lines.append({"role": r.target_role or (t.primary_role.role if t and t.primary_role else None),
                              "staff": t, "branch": r.branch, "relation": r.relation, "source": "قاعده‌ی مدیریت"})
    return lines


def subordinates_of(staff: Staff):
    """Staff for whom `staff` appears in managers_of (used to limit task assignment)."""
    out = []
    for other in Staff.objects.filter(is_active=True).exclude(pk=staff.pk).prefetch_related("roles__role"):
        if any(l["staff"] and l["staff"].pk == staff.pk for l in managers_of(other)):
            out.append(other)
    return out
