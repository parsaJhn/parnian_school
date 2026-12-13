"""Group + person picker used by «سپردن کار», «پیام جدید» and surveys.

A group key is resolved to users and always intersected with what the sender may reach (`allowed`), so a branch
manager who ticks «همه‌ی معلمان» still only reaches the teachers of his own branches.
Keys: staff:all · teachers:all · managers:all · staff:b<id> · teachers:b<id> · managers:b<id> · role:<id>
      students:all · students:b<id> · students:c<id>
"""
from django.db.models import Q

from .models import Branch, OrgRole, User
from .permissions import has, user_branch_ids

MANAGER_CODES = ("branch_manager", "deputy", "deputy_edu", "deputy_cult")


def _staff_users(**filters):
    return User.objects.filter(is_active=True, staff__is_active=True, **filters).distinct()


def _resolve_key(key):
    kind, _, rest = key.partition(":")
    if key == "sup:me":                         # «مدیران و مسئولان من» (limited to `allowed` by the caller)
        return User.objects.filter(is_active=True, staff__is_active=True)
    if kind in ("staff", "teachers", "managers"):
        base = Q()
        if kind == "teachers":
            base &= Q(staff__roles__role__is_teacher=True)
        elif kind == "managers":
            base &= Q(staff__roles__role__code__in=MANAGER_CODES)
        if rest.startswith("b") and rest[1:].isdigit():
            base &= Q(staff__roles__branch_id=int(rest[1:]))
        elif rest != "all":
            return User.objects.none()
        return User.objects.filter(base, is_active=True, staff__is_active=True).distinct()
    if kind == "role" and rest.isdigit():
        return _staff_users(staff__roles__role_id=int(rest))
    if kind == "students":                      # the students (who have an account) AND their parents
        st = _students_of(rest)
        if st is None:
            return User.objects.none()
        return User.objects.filter(Q(student__in=st) | Q(kind="parent", children_links__student__in=st),
                                   is_active=True).distinct()
    return User.objects.none()


def _students_of(rest):
    from academics.models import Student
    qs = Student.objects.filter(status="active")
    if rest == "all":
        return qs
    if rest.startswith("b") and rest[1:].isdigit():
        return qs.filter(branch_id=int(rest[1:]))
    if rest.startswith("c") and rest[1:].isdigit():
        return qs.filter(school_class_id=int(rest[1:]))
    return None


def group_tree(user, allowed, students=False, classes=None):
    """The picker as the screen shows it:
    {"org": [opt], "roles": [opt], "branches": [{"b", "opts", "all_classes", "grades": [{"name", "classes": [opt]}]}],
     "mine": [(section, [opt])] (teachers: only their own groups)} — opt = (key, label, count); a group shows only
    when it reaches somebody the sender may write to. A students' group counts the students of it (the message also
    goes to their parents)."""
    allowed_ids = set(allowed.values_list("pk", flat=True))
    sees_all = user.is_superuser or has(user, "dashboard.founder") or has(user, "messages.all_branches")         or has(user, "staff.view_all")
    branches = Branch.objects.all() if sees_all else Branch.objects.filter(pk__in=user_branch_ids(user))

    def reach(key):
        return set(_resolve_key(key).values_list("pk", flat=True)) & allowed_ids

    def opt(key, label):
        n = len(reach(key))
        return (key, label, n) if n else None

    def sopt(key, label):                      # students' group: shown with its number of students
        if not reach(key):
            return None
        return (key, label, _students_of(key.partition(":")[2]).count())

    tree = {"org": [], "roles": [], "branches": [], "mine": []}
    from .views_survey import is_restricted
    if is_restricted(user):
        tree["mine"].append(("ارتباط با مدیران", [o for o in [opt("sup:me", "مدیران و مسئولان من")] if o]))
        if students and classes is not None:
            cl = [sopt(f"students:c{c.pk}", f"{c.grade} {c.name}") for c in classes.select_related("grade")]
            tree["mine"].append(("دانش‌آموزان و والدینِ کلاس‌های من", [o for o in cl if o]))
        tree["mine"] = [(t, items) for t, items in tree["mine"] if items]
        return tree

    if sees_all:
        tree["org"] = [o for o in [opt("staff:all", "همه‌ی پرسنل"), opt("teachers:all", "همه‌ی معلمان و مربیان"),
                                   opt("managers:all", "همه‌ی مدیران و معاونان"),
                                   sopt("students:all", "همه‌ی دانش‌آموزان و والدین") if students else None] if o]
    tree["roles"] = [o for o in (opt(f"role:{r.pk}", r.name) for r in OrgRole.objects.order_by("sort_order", "name")) if o]
    cls_by_branch = {}
    if students and classes is not None:
        for c in classes.filter(is_active=True).select_related("grade").order_by("grade__sort_order", "name"):
            cls_by_branch.setdefault(c.branch_id, []).append(c)
    for b in branches:
        opts = [o for o in [opt(f"staff:b{b.pk}", "همه‌ی پرسنل"), opt(f"teachers:b{b.pk}", "همه‌ی معلمان"),
                            opt(f"managers:b{b.pk}", "مدیر و معاونان")] if o]
        grades, all_cls = [], None
        if students:
            all_cls = sopt(f"students:b{b.pk}", "همه‌ی کلاس‌ها")
            by_grade = {}
            for c in cls_by_branch.get(b.pk, []):
                # an empty class (students not placed yet) still shows, greyed out with ۰
                by_grade.setdefault(c.grade, []).append(sopt(f"students:c{c.pk}", c.name) or (f"students:c{c.pk}", c.name, 0))
            grades = [{"name": g.name, "classes": items} for g, items in by_grade.items()]
        if opts or grades or all_cls:
            tree["branches"].append({"b": b, "opts": opts, "all_classes": all_cls, "grades": grades,
                                     "n_classes": sum(len(g["classes"]) for g in grades)})
    return tree


def group_options(user, allowed, students=False, classes=None):
    """[(section, [(key, label, count)])] — the same groups as a flat list (labels for «describe»)."""
    t = group_tree(user, allowed, students=students, classes=classes)
    if t["mine"]:
        return t["mine"]
    sections = [("کل مجموعه", t["org"]), ("بر اساس نقش", t["roles"])]
    for br in t["branches"]:
        items = list(br["opts"]) + ([br["all_classes"]] if br["all_classes"] else [])
        items += [(k, f"{g['name']} {lbl}", n) for g in br["grades"] for k, lbl, n in g["classes"] if n]
        sections.append((br["b"].name, items))
    return [(sec, items) for sec, items in sections if items]


def resolve(request, allowed):
    """Users from POST «grp» (group keys) + «who» (user ids), limited to `allowed`; returns (users, keys, ids)."""
    keys = [k for k in request.POST.getlist("grp") if k]
    ids = [int(i) for i in request.POST.getlist("who") if str(i).isdigit()]
    pks = set(ids)
    for k in keys:
        pks.update(_resolve_key(k).values_list("pk", flat=True))
    users = list(allowed.filter(pk__in=pks).distinct().order_by("last_name", "first_name"))
    return users, keys, ids


def describe(keys, ids, options):
    """Human label: «همه‌ی معلمان دبستان + ۲ نفر»."""
    names = {k: (f"{lbl} ({sec})" if sec not in ("کل مجموعه", "بر اساس نقش", "دانش‌آموزان یک کلاس") else lbl)
             for sec, items in options for k, lbl, _n in items}
    parts = [names.get(k, k) for k in keys]
    if ids:
        parts.append(f"{len(ids)} نفر")
    return "، ".join(parts)[:160]
