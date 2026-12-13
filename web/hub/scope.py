"""Who may command / message / see whom — one place for the hierarchy rules.

Ranks (smaller = higher): founder 0 · general manager 1 · branch manager 2 · deputy 3 · other staff 4 · student 5 ·
parent 6. A deputy has the manager's powers inside the branch but ranks below the manager.

  subordinates(u)  people u may give tasks to / send circulars to (downwards only)
  superiors(u)     people above u (for «پیام به مدیران و مسئولان من»)
  message_reach(u) everybody u may write to
  private_ids(u)   users whose interactions u must NOT see in «نظارت»:
                   anything involving the founder is visible only to the founder; anything involving the general
                   manager only to the founder and the general manager.
"""
from django.db.models import Q

from academics.models import SchoolClass, Student, TeachingAssignment
from core.models import StaffRole, User
from core.permissions import user_branch_ids

RANK = {"founder": 0, "general_manager": 1, "branch_manager": 2, "deputy": 3, "deputy_edu": 3, "deputy_cult": 3}


def rank(user):
    if user.is_superuser:
        return 0
    if user.kind == "student":
        return 5
    if user.kind == "parent":
        return 6
    codes = set(StaffRole.objects.filter(staff__user=user).values_list("role__code", flat=True))
    return min([RANK.get(c, 4) for c in codes] or [4])


def _active():
    return User.objects.filter(is_active=True)


def _staff_with_rank_above(r):
    """Users whose best rank is <= r (founder, GM, managers, deputies)."""
    codes = [c for c, v in RANK.items() if v <= r]
    ids = set(StaffRole.objects.filter(role__code__in=codes).values_list("staff__user_id", flat=True))
    ids |= set(User.objects.filter(is_superuser=True).values_list("pk", flat=True))
    return {i for i in ids if i}


def my_class_ids(user):
    st = getattr(user, "staff", None)
    if not st:
        return []
    return list(SchoolClass.objects.filter(Q(teachers__teacher=st) | Q(homeroom_teacher=st), is_active=True)
                .values_list("pk", flat=True).distinct())


def subordinates(user):
    r = rank(user)
    base = _active().filter(Q(kind="staff", staff__is_active=True) | Q(kind="student", student__status="active"))
    if r == 0:
        return base.exclude(pk=user.pk).distinct()
    if r == 1:
        return base.exclude(pk__in=_staff_with_rank_above(1)).exclude(pk=user.pk).distinct()
    if r in (2, 3):
        b = user_branch_ids(user)
        q = base.filter(Q(staff__roles__branch_id__in=b) | Q(student__branch_id__in=b))
        return q.exclude(pk__in=_staff_with_rank_above(r)).exclude(pk=user.pk).distinct()
    if r == 4:
        codes = set(StaffRole.objects.filter(staff__user=user).values_list("role__code", flat=True))
        if "counselor" in codes:
            return base.filter(kind="student", student__branch_id__in=user_branch_ids(user)).distinct()
        return base.filter(kind="student", student__school_class_id__in=my_class_ids(user)).distinct()
    return User.objects.none()


def superiors(user):
    r = rank(user)
    if r == 0:
        return User.objects.none()
    if user.kind == "student":
        st = getattr(user, "student", None)
        if not st:
            return User.objects.none()
        teacher_ids = set(TeachingAssignment.objects.filter(school_class_id=st.school_class_id)
                          .values_list("teacher__user_id", flat=True))
        if st.school_class_id and st.school_class.homeroom_teacher_id:
            teacher_ids.add(st.school_class.homeroom_teacher.user_id)
        ids = teacher_ids | set(StaffRole.objects.filter(branch_id=st.branch_id, role__code__in=[
            "branch_manager", "deputy", "deputy_edu", "deputy_cult", "counselor"]).values_list("staff__user_id", flat=True))
        return _active().filter(pk__in={i for i in ids if i})
    if user.kind == "parent":
        kids = [l.student for l in user.children_links.select_related("student__school_class")]
        ids = set()
        for st in kids:
            ids |= set(TeachingAssignment.objects.filter(school_class_id=st.school_class_id)
                       .values_list("teacher__user_id", flat=True))
            if st.school_class_id and st.school_class.homeroom_teacher_id:
                ids.add(st.school_class.homeroom_teacher.user_id)
            ids |= set(StaffRole.objects.filter(branch_id=st.branch_id, role__code__in=[
                "branch_manager", "deputy", "deputy_edu", "deputy_cult", "counselor"]).values_list("staff__user_id", flat=True))
        return _active().filter(pk__in={i for i in ids if i})
    b = user_branch_ids(user)
    above = []
    for code, v in RANK.items():
        if v < r:
            q = StaffRole.objects.filter(role__code=code)
            if v >= 2:
                q = q.filter(branch_id__in=b)
            above += list(q.values_list("staff__user_id", flat=True))
    return _active().filter(pk__in={i for i in above if i}).exclude(pk=user.pk)


def parents_of_students(student_ids):
    from hub.models import ParentLink
    return _active().filter(kind="parent", children_links__student_id__in=student_ids).distinct()


def reach_students(user):
    """the (active) students whose class / family this staff member may write to — with or without an own account"""
    if user.kind != "staff" and not user.is_superuser:
        return Student.objects.none()
    r = rank(user)
    qs = Student.objects.filter(status="active")
    if r <= 1:
        return qs
    b = user_branch_ids(user)
    if r <= 3:
        return qs.filter(branch_id__in=b)
    codes = set(StaffRole.objects.filter(staff__user=user).values_list("role__code", flat=True))
    if "counselor" in codes:
        return qs.filter(branch_id__in=b)
    return qs.filter(school_class_id__in=my_class_ids(user))


def message_reach(user):
    ids = set(subordinates(user).values_list("pk", flat=True)) | set(superiors(user).values_list("pk", flat=True))
    r = rank(user)
    if r <= 4 and user.kind == "staff":
        # staff may also write to colleagues of their own branch and to the parents of students they reach
        b = user_branch_ids(user)
        if r <= 3:
            ids |= set(_active().filter(kind="staff", staff__roles__branch_id__in=b).values_list("pk", flat=True))
        # teachers can always write to the counsellors of their branch (and counsellors to the teachers)
        mine = set(StaffRole.objects.filter(staff__user=user).values_list("role__code", flat=True))
        ids |= set(StaffRole.objects.filter(branch_id__in=b, role__code="counselor").values_list("staff__user_id", flat=True))
        if "counselor" in mine:
            ids |= set(StaffRole.objects.filter(branch_id__in=b, role__is_teacher=True).values_list("staff__user_id", flat=True))
        stud = set(Student.objects.filter(user_id__in=ids).values_list("pk", flat=True))
        stud |= set(reach_students(user).values_list("pk", flat=True))     # also families of students without an account
        ids |= set(parents_of_students(list(stud)).values_list("pk", flat=True))
    ids.discard(user.pk)
    return _active().filter(pk__in=ids)


def private_ids(viewer):
    """Users whose conversations the viewer must not see in monitoring."""
    r = rank(viewer)
    if r == 0:
        return set()
    hidden = _staff_with_rank_above(0)                     # founder
    if r >= 2:
        hidden |= _staff_with_rank_above(1)                # + general manager(s)
    if r >= 3:
        hidden |= set(StaffRole.objects.filter(role__code="branch_manager").values_list("staff__user_id", flat=True))
    hidden.discard(viewer.pk)
    return hidden
