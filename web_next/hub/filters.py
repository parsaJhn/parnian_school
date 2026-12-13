"""One filter bar for every list in the staff panel (templates/hub/_fbar.html).

    f = FilterBar(request, branch=True, grade=False, cls=False, search=True, dates=False,
                  choices=[("status", "وضعیت", [("open", "باز"), ("done", "بسته")])])
    qs = f.apply(qs, branch="branch", search=["title", "note"], date="created_at", status="status")
    render(..., {"fbar": f, ...})

* Branch / grade / class options come from the user's own scope: the founder, GM and anyone with an all-branches
  permission see every branch; a branch manager only theirs. A choice the user may not see is ignored.
* With a single branch (or a single option) that drop-down is not shown at all: nothing to choose.
* Everything travels in the address (?branch=…&q=…), so «بازگشت», bookmarks and the Excel export keep the filter.
* Date ranges use the popup calendar (data-jdate); an untouched page opens on yesterday → today
  only where dates=True and default_range=True.
"""
from django.db.models import Q
from django.utils.http import urlencode

from core.jalali import parse_jalali
from core.permissions import has, user_branch_ids


def sees_all_branches(user):
    return (user.is_superuser or has(user, "dashboard.founder") or has(user, "messages.all_branches")
            or has(user, "staff.view_all") or has(user, "students.view_all"))


def scope_branches(user):
    from core.models import Branch
    if sees_all_branches(user):
        return Branch.objects.all().order_by("pk")
    return Branch.objects.filter(pk__in=user_branch_ids(user)).order_by("pk")


def _int(v):
    return int(v) if str(v or "").isdigit() else None


class FilterBar:
    def __init__(self, request, branch=True, grade=False, cls=False, search=True, dates=False, choices=(),
                 search_label="جستجو", default_range=True, class_scope=None):
        from academics.models import Grade, SchoolClass
        g, u = request.GET, request.user
        self.request = request
        self.branches = list(scope_branches(u)) if branch or grade or cls else []
        bids = [b.pk for b in self.branches]
        self.b = _int(g.get("branch")) if _int(g.get("branch")) in bids else None
        self.show_branch = branch and len(self.branches) > 1
        self.grades, self.classes = [], []
        if grade or cls:
            cq = SchoolClass.objects.filter(branch_id__in=[self.b] if self.b else bids).select_related("grade", "branch")
            if class_scope is not None:                     # e.g. a teacher: only their own classes
                cq = cq.filter(pk__in=list(class_scope))
            self.grades = list(Grade.objects.filter(pk__in=cq.values("grade")).order_by("sort_order"))
        self.g = _int(g.get("grade")) if _int(g.get("grade")) in [x.pk for x in self.grades] else None
        if cls:
            cq = cq.filter(grade_id=self.g) if self.g else cq
            self.classes = list(cq.order_by("branch_id", "grade__sort_order", "name"))
        self.c = _int(g.get("class")) if _int(g.get("class")) in [x.pk for x in self.classes] else None
        self.show_grade, self.show_class = grade and len(self.grades) > 1, cls and len(self.classes) > 1
        self.search, self.search_label = search, search_label
        self.q = (g.get("q") or "").strip()[:100]
        self.dates = dates
        self.d1, self.d2 = parse_jalali(g.get("from")), parse_jalali(g.get("to"))
        self.from_text, self.to_text = (g.get("from") or ""), (g.get("to") or "")
        self.default_range = dates and default_range
        self.choices = []
        for name, label, opts in choices:
            opts = [(str(k), v) for k, v in opts]
            val = g.get(name, "")
            self.choices.append({"name": name, "label": label, "opts": opts,
                                 "val": val if val in dict(opts) else ""})
        self.values = {c["name"]: c["val"] for c in self.choices}
        self.hidden = []                     # [(name, value)] other parameters of the page to keep (tabs, …)

    # ------------------------------------------------------------------ narrowing a queryset
    def branch_ids(self):
        """Branches in view: the chosen one, else every branch of the user's scope."""
        return [self.b] if self.b else [b.pk for b in self.branches]

    def apply(self, qs, branch=None, grade=None, cls=None, search=(), date=None, scope=True, **choice_fields):
        if branch:
            if self.b:
                qs = qs.filter(**{f"{branch}_id": self.b})
            elif scope and not sees_all_branches(self.request.user):
                qs = qs.filter(Q(**{f"{branch}_id__in": self.branch_ids()}) | Q(**{f"{branch}__isnull": True}))
        if grade and self.g:
            qs = qs.filter(**{f"{grade}_id": self.g})
        if cls and self.c:
            qs = qs.filter(**{f"{cls}_id": self.c})
        if self.q and search:
            cond = Q()
            for word in self.q.split():
                part = Q()
                for s in search:
                    part |= Q(**{f"{s}__icontains": word})
                cond &= part
            qs = qs.filter(cond)
        if date:
            lookup = date if date.endswith("_date") or date == "date" else f"{date}__date"
            if self.d1:
                qs = qs.filter(**{f"{lookup}__gte": self.d1})
            if self.d2:
                qs = qs.filter(**{f"{lookup}__lte": self.d2})
        for name, field in choice_fields.items():
            val = self.values.get(name)
            if val:
                qs = qs.filter(**{field: val})
        return qs

    # ------------------------------------------------------------------ template helpers
    @property
    def active(self):
        return sum(bool(x) for x in (self.b, self.g, self.c, self.q, self.d1, self.d2, *self.values.values()))

    @property
    def visible(self):
        return (self.show_branch or self.show_grade or self.show_class or self.search or self.dates
                or bool(self.choices))

    def keep(self, drop=("page",)):
        """The current query string (minus `drop`), e.g. for pagination / export links."""
        return urlencode([(k, v) for k, v in self.request.GET.items() if k not in drop and v])
