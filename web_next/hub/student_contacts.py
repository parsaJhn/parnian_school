"""Who a student may write to — his own teachers, the deputies and the branch manager
(one person at a time; no group messages for students)."""
from academics.models import TeachingAssignment
from core.models import StaffRole
from core.titles import COACH, role_title


def contacts(student):
    """[(user, label, emoji, group)] in a friendly order: teachers, deputies, manager."""
    out, seen = [], set()

    def add(user, label, emoji, group):
        if user and user.is_active and user.pk not in seen:
            seen.add(user.pk)
            out.append((user, label, emoji, group))

    cls = student.school_class
    if cls:
        if cls.homeroom_teacher_id and cls.homeroom_teacher.user_id:
            t = cls.homeroom_teacher
            sr = t.roles.select_related("role", "branch").first()
            add(t.user, f"{t.first_name} {t.last_name} — {role_title(sr) if sr else 'معلم'} (معلم کلاس)", "👩‍🏫", "معلم‌ها")
        for ta in TeachingAssignment.objects.filter(school_class=cls).select_related("teacher__user"):
            t = ta.teacher
            if not t.user_id:
                continue
            subj = (ta.subject or "").strip()
            if subj in COACH:
                add(t.user, f"{t.first_name} {t.last_name} — {COACH[subj]}", "🏅", "معلم‌ها")
            else:
                sr = t.roles.select_related("role", "branch").first()
                title = role_title(sr) if sr else "معلم"
                add(t.user, f"{t.first_name} {t.last_name} — {title}{(' ' + subj) if subj and subj not in title else ''}",
                    "👩‍🏫", "معلم‌ها")
    roles = (StaffRole.objects.filter(branch_id=student.branch_id, staff__is_active=True, staff__user__isnull=False,
                                      role__code__in=["deputy", "deputy_edu", "deputy_cult", "branch_manager"])
             .select_related("staff__user", "role", "branch"))
    order = {"deputy": 0, "deputy_edu": 0, "deputy_cult": 0, "branch_manager": 1}
    for sr in sorted(roles, key=lambda r: order[r.role.code]):
        s = sr.staff
        if sr.role.code == "branch_manager":
            add(s.user, f"{s.first_name} {s.last_name} — مدیر مدرسه", "🏫", "مدیر")
        else:
            add(s.user, f"{s.first_name} {s.last_name} — {sr.role.name}", "🧑‍💼", "معاون")
    return out
