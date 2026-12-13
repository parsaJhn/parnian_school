"""Library and teaching-aids / lab apps (same engine, kind = book / aid). See library/models.py."""
import datetime as dt

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core.jalali import fa, parse_jalali, to_jalali
from core.models import StaffRole, User
from core.permissions import has, user_branch_ids, users_with_perm
from core.tiles import mark_seen, notify
from core.views_auth import audit

from .models import GRADE_LABEL, GRADES, Category, Config, Donation, Item, Loan
from .search import rank

META = {
    "book": {"ns": "library", "title": "کتابخانه", "emoji": "📚", "one": "کتاب", "perm": "library.manage",
             "c1": "#fbbf24", "c2": "#b45309", "badge": "library"},
    "aid": {"ns": "lab", "title": "آزمایشگاه و وسایل کمک‌آموزشی", "emoji": "🔬", "one": "وسیله", "perm": "lab.manage",
            "c1": "#2dd4bf", "c2": "#0f766e", "badge": "lab"},
}


# ---------------------------------------------------------------- who may do what
def can_use(user, kind):
    if not user.is_authenticated:
        return False
    if kind == "book":
        return True
    if user.is_superuser or has(user, "lab.manage"):
        return True
    if user.kind != "staff":
        return False                                    # students and parents never see the lab app
    from hub.launcher import is_teacher
    from hub.scope import rank as org_rank
    return is_teacher(user) or org_rank(user) <= 3


def can_manage(user, kind):
    return user.is_authenticated and (user.is_superuser or has(user, META[kind]["perm"]))


def branch_scope(user):
    """None = every branch; otherwise the list of branch ids the user belongs to."""
    if user.is_superuser or has(user, "dashboard.founder") or has(user, "students.view_all"):
        return None
    if user.kind == "student":
        st = getattr(user, "student", None)
        return [st.branch_id] if st and st.branch_id else []
    if user.kind == "parent":
        return list({l.student.branch_id for l in user.children_links.select_related("student")})
    return user_branch_ids(user)


def items_of(user, kind):
    qs = Item.objects.filter(kind=kind, is_active=True).select_related("category", "branch")
    b = branch_scope(user)
    return qs if b is None else qs.filter(Q(branch__isnull=True) | Q(branch_id__in=b))


def loans_of(user, kind):
    qs = Loan.objects.filter(kind=kind).select_related("item", "user")
    b = branch_scope(user)
    return qs if b is None else qs.filter(Q(item__branch__isnull=True) | Q(item__branch_id__in=b))


def _guard(request, kind, manage=False):
    if not can_use(request.user, kind) or (manage and not can_manage(request.user, kind)):
        raise PermissionDenied
    return META[kind]


def _ctx(request, kind, **kw):
    m = META[kind]
    return {"kind": kind, "m": m, "ns": m["ns"], "manager": can_manage(request.user, kind), **kw}


def in_use(item, start=None, end=None, exclude=None):
    qs = item.loans.filter(status__in=("ready", "out"))
    if exclude:
        qs = qs.exclude(pk=exclude)
    if start and end:                                   # equipment: only bookings that overlap the wanted days
        qs = qs.filter(Q(need_from__isnull=True) | Q(need_from__lte=end)).filter(
            Q(need_to__isnull=True, due_date__isnull=True) | Q(need_to__gte=start) | Q(need_to__isnull=True, due_date__gte=start))
    return qs.aggregate(n=Sum("qty"))["n"] or 0


def free(item, start=None, end=None):
    return max(0, item.copies - in_use(item, start, end))


def _managers(kind, item):
    users = users_with_perm(META[kind]["perm"], item.branch_id) if item.branch_id else users_with_perm(META[kind]["perm"])
    founders = set(StaffRole.objects.filter(role__code="founder").values_list("staff__user_id", flat=True))
    return [u for u in users if not u.is_superuser and u.pk not in founders]


def _jd(d):
    return fa(to_jalali(d).strftime("%Y/%m/%d")) if d else ""


def remind(loan, by=None):
    """A polite message to the borrower about an overdue loan (in «پیام‌های من» + notification)."""
    from hub.views_messages import deliver
    one = META[loan.kind]["one"]
    place = "کتابخانه" if loan.kind == "book" else "مسئول آزمایشگاه"
    body = (f"سلام {loan.user.display_name} عزیز،\n"
            f"مهلت امانت {one} «{loan.item.title}» روز {_jd(loan.due_date)} به پایان رسیده است. "
            f"لطفاً هر وقت برایتان ممکن بود آن را به {place} برگردانید"
            f"{' یا اگر هنوز لازمش دارید، از «امانت‌های من» تمدیدش کنید' if loan.kind == 'book' else ''}.\n"
            f"از همراهی و دقت شما سپاسگزاریم 🌷")
    deliver(by, [loan.user], f"یادآوری بازگرداندن {one}: {loan.item.title}", body, audience=loan.user.display_name)
    loan.reminders += 1
    loan.last_reminder = timezone.localdate()
    loan.save(update_fields=["reminders", "last_reminder"])


# ---------------------------------------------------------------- home
@login_required
def home(request, kind):
    m = _guard(request, kind)
    mark_seen(request.user, m["badge"])
    ns = m["ns"]
    mine = Loan.objects.filter(kind=kind, user=request.user, status__in=Loan.OPEN)
    today = timezone.localdate()
    cats = [{"title": f"جست‌وجو در {m['title'] if kind == 'book' else 'وسایل'}", "emoji": "🔎",
             "url": reverse(f"{ns}:catalog"), "c1": m["c1"], "c2": m["c2"]},
            {"title": "امانت‌های من", "emoji": "🎒", "url": reverse(f"{ns}:mine"),
             "count": mine.filter(status="out", due_date__lt=today).count() or mine.count(), "c1": "#60a5fa", "c2": "#2563eb"}]
    if kind == "book":
        cats.append({"title": "اهدای کتاب", "emoji": "🎁", "url": reverse(f"{ns}:donate"), "c1": "#f472b6", "c2": "#be185d"})
    overdue, desk = [], []
    if can_manage(request.user, kind):
        L = loans_of(request.user, kind)
        overdue = list(L.filter(status="out", due_date__lt=today).order_by("due_date")[:100])
        desk = [{"title": "درخواست‌ها", "emoji": "📥", "url": reverse(f"{ns}:desk") + "?t=requested",
                 "count": L.filter(status="requested").count(), "c1": "#818cf8", "c2": "#4338ca"},
                {"title": "آماده‌ی تحویل", "emoji": "📦", "url": reverse(f"{ns}:desk") + "?t=ready",
                 "count": L.filter(status="ready").count(), "c1": "#a78bfa", "c2": "#6d28d9"},
                {"title": "بیرون از " + ("کتابخانه" if kind == "book" else "انبار"), "emoji": "📤",
                 "url": reverse(f"{ns}:desk") + "?t=out", "count": L.filter(status="out").count(), "c1": "#34d399", "c2": "#059669"},
                {"title": "دیرکردها", "emoji": "⏰", "url": reverse(f"{ns}:desk") + "?t=late", "count": len(overdue),
                 "c1": "#f87171", "c2": "#dc2626"},
                {"title": "امانت دادن", "emoji": "🤝", "url": reverse(f"{ns}:lend"), "c1": "#fbbf24", "c2": "#d97706"},
                {"title": f"افزودن {m['one']}", "emoji": "➕", "url": reverse(f"{ns}:add"), "c1": "#2dd4bf", "c2": "#0d9488"},
                {"title": "دسته‌ها", "emoji": "🗂️", "url": reverse(f"{ns}:categories"), "c1": "#fdba74", "c2": "#ea580c"},
                {"title": "تاریخچه", "emoji": "🕰️", "url": reverse(f"{ns}:desk") + "?t=history", "c1": "#94a3b8", "c2": "#475569"},
                {"title": "تنظیمات", "emoji": "⚙️", "url": reverse(f"{ns}:settings"), "c1": "#cbd5e1", "c2": "#475569"}]
        if kind == "book":
            desk.insert(5, {"title": "کتاب‌های اهدایی", "emoji": "🎁", "url": reverse(f"{ns}:donations"),
                            "count": Donation.objects.filter(kind=kind, status="pending").count(),
                            "c1": "#f472b6", "c2": "#be185d"})
    return render(request, "library/home.html", _ctx(request, kind, cats=cats, desk=desk, overdue=overdue,
                                                     bar_title=m["title"]))


# ---------------------------------------------------------------- catalog
@login_required
def catalog(request, kind):
    m = _guard(request, kind)
    from hub.filters import FilterBar
    fbar = FilterBar(request, search=False)
    qs = fbar.apply(items_of(request.user, kind), branch="branch", scope=False)
    fbar.hidden = [(k, request.GET[k]) for k in ("c", "g", "q") if request.GET.get(k)]
    cat, grade, q = request.GET.get("c", ""), request.GET.get("g", ""), request.GET.get("q", "").strip()
    if cat.isdigit():
        qs = qs.filter(category_id=int(cat))
    if grade in GRADE_LABEL:
        qs = qs.filter(Q(grades__regex=rf"(^|,){grade}(,|$)") | Q(grades=""))
    items, fuzzy = rank(list(qs[:3000]), q) if q else (list(qs[:300]), False)
    busy = {}
    for r in Loan.objects.filter(item__in=[i.pk for i in items[:300]], status__in=("ready", "out")).values("item_id", "qty"):
        busy[r["item_id"]] = busy.get(r["item_id"], 0) + r["qty"]
    from hub.mosaic import tile
    tiles = []
    for it in items[:300]:
        n = max(0, it.copies - busy.get(it.pk, 0))
        tiles.append(tile(reverse(f"{m['ns']}:item", args=[it.pk]), it.title, it.category.emoji if it.category else m["emoji"],
                          "green" if n else "slate", it.category.name if it.category else m["one"],
                          it.author or "، ".join(it.grade_labels()), foot=f"موجود: {fa(n)}" if n else "همه امانت‌اند",
                          state="good" if n else "ok"))
    return render(request, "library/catalog.html", _ctx(
        request, kind, tiles=tiles, fuzzy=fuzzy, q=q, cat=cat, grade=grade, grades=GRADES,
        categories=Category.objects.filter(kind=kind), total=len(items), fbar=fbar, bar_title=m["title"],
        back_url=reverse(f"{m['ns']}:home")))


class RequestForm(forms.Form):
    need_from = forms.CharField(required=False)
    need_to = forms.CharField(required=False)
    qty = forms.IntegerField(min_value=1, max_value=200, required=False)
    note = forms.CharField(max_length=300, required=False)


@login_required
def item(request, kind, pk):
    m = _guard(request, kind)
    it = get_object_or_404(items_of(request.user, kind), pk=pk)
    manager = can_manage(request.user, kind)
    cfg = Config.of(kind)
    mine = Loan.objects.filter(item=it, user=request.user, status__in=Loan.OPEN).first()
    if request.method == "POST":
        act = request.POST.get("act")
        if act == "request" and not mine:
            f = RequestForm(request.POST)
            f.is_valid()
            d = f.cleaned_data
            start, end = parse_jalali(d.get("need_from")), parse_jalali(d.get("need_to"))
            qty = d.get("qty") or 1
            n_open = Loan.objects.filter(kind=kind, user=request.user, status__in=Loan.OPEN).count()
            if n_open >= cfg.max_open and not manager:
                messages.error(request, f"شما {fa(n_open)} امانت باز دارید؛ حداکثر {fa(cfg.max_open)} تا مجاز است.")
            elif kind == "aid" and (not start or not end or end < start):
                messages.error(request, "تاریخ شروع و پایان نیاز را درست وارد کنید.")
            elif kind == "aid" and start < timezone.localdate():
                messages.error(request, "تاریخ شروع نمی‌تواند گذشته باشد.")
            else:
                ln = Loan.objects.create(kind=kind, item=it, user=request.user, qty=min(qty, it.copies) if kind == "aid" else 1,
                                         need_from=start, need_to=end, note=d.get("note") or "")
                notify(_managers(kind, it), m["badge"], f"درخواست امانت: {it.title}", f"از {request.user.display_name}",
                       reverse(f"{m['ns']}:desk") + "?t=requested")
                left = free(it, start, end)
                messages.success(request, "درخواست ثبت شد؛ وقتی آماده‌ی تحویل شد خبرتان می‌کنیم." if left >= ln.qty else
                                 "درخواست ثبت شد. فعلاً همه‌ی نسخه‌ها امانت هستند؛ به محض برگشت، نوبت شماست.")
            return redirect(f"{m['ns']}:item", pk=it.pk)
        if act == "cancel" and mine and mine.status in ("requested", "ready"):
            mine.status = "cancelled"
            mine.save(update_fields=["status"])
            messages.success(request, "درخواست لغو شد.")
            return redirect(f"{m['ns']}:item", pk=it.pk)
        if manager and act == "delete":
            if it.loans.filter(status="out").exists():
                messages.error(request, f"این {m['one']} هنوز امانت است؛ اول برگشت را ثبت کنید.")
                return redirect(f"{m['ns']}:item", pk=it.pk)
            it.is_active = False
            it.save(update_fields=["is_active"])
            it.loans.filter(status__in=("requested", "ready")).update(status="cancelled")
            audit(request, f"{kind}_item_deleted", it.title)
            messages.success(request, f"«{it.title}» حذف شد.")
            return redirect(f"{m['ns']}:catalog")
    history = it.loans.select_related("user").order_by("-requested_at")[:60] if manager else []
    queue = it.loans.filter(status="requested").select_related("user").order_by("requested_at") if manager else []
    return render(request, "library/item.html", _ctx(
        request, kind, it=it, free_n=free(it), mine=mine, history=history, queue=queue, cfg=cfg,
        bar_title=it.title, back_url=reverse(f"{m['ns']}:catalog")))


class ItemForm(forms.ModelForm):
    grade_set = forms.MultipleChoiceField(choices=GRADES, required=False, widget=forms.CheckboxSelectMultiple,
                                          label="مناسب برای پایه‌ها")

    class Meta:
        model = Item
        fields = ["title", "author", "publisher", "category", "branch", "code", "copies", "description", "cover"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *a, kind="book", branches=None, **kw):
        super().__init__(*a, **kw)
        self.fields["category"].queryset = Category.objects.filter(kind=kind)
        from core.models import Branch
        self.fields["branch"].queryset = Branch.objects.all() if branches is None else Branch.objects.filter(pk__in=branches)
        self.fields["branch"].required = branches is not None and len(branches) > 0
        self.fields["branch"].empty_label = "همه‌ی شعبه‌ها"
        if kind == "aid":
            self.fields["author"].label = "سازنده / مدل"
            self.fields["title"].label = "نام وسیله"
            self.fields["copies"].label = "تعداد موجود"
            self.fields["cover"].label = "عکس وسیله"
        self.initial.setdefault("grade_set", self.instance.grade_list() if self.instance.pk else [])

    def save(self, commit=True):
        self.instance.grades = ",".join(self.cleaned_data.get("grade_set") or [])
        return super().save(commit)


@login_required
def item_edit(request, kind, pk=None):
    m = _guard(request, kind, manage=True)
    it = get_object_or_404(items_of(request.user, kind), pk=pk) if pk else Item(kind=kind)
    b = branch_scope(request.user)
    initial = {}
    don = None
    if not pk and request.GET.get("donation", "").isdigit():
        don = Donation.objects.filter(pk=request.GET["donation"], kind=kind).first()
        if don:
            initial = {"title": don.title, "author": don.author, "copies": don.count}
    if not pk and b:
        initial.setdefault("branch", b[0])
    form = ItemForm(request.POST or None, request.FILES or None, instance=it, kind=kind, branches=b, initial=initial)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.kind = kind
        if not obj.pk:
            obj.created_by = request.user
            if don:
                obj.donated_by = don.user
        obj.save()
        form.instance = obj
        if don and don.status == "pending":
            don.status, don.item, don.handled_by = "accepted", obj, request.user
            don.save(update_fields=["status", "item", "handled_by"])
            notify(don.user, m["badge"], "از اهدای شما سپاسگزاریم 🌷", f"«{don.title}» به کتابخانه اضافه شد.",
                   reverse(f"{m['ns']}:item", args=[obj.pk]))
        audit(request, f"{kind}_item_saved", obj.title)
        messages.success(request, f"«{obj.title}» ذخیره شد.")
        return redirect(f"{m['ns']}:item", pk=obj.pk)
    return render(request, "library/item_edit.html", _ctx(
        request, kind, form=form, it=it, bar_title=("ویرایش " if pk else "افزودن ") + m["one"],
        back_url=reverse(f"{m['ns']}:item", args=[pk]) if pk else reverse(f"{m['ns']}:home")))


# ---------------------------------------------------------------- my loans
@login_required
def mine(request, kind):
    m = _guard(request, kind)
    cfg = Config.of(kind)
    if request.method == "POST":
        ln = get_object_or_404(Loan, pk=request.POST.get("loan"), user=request.user, kind=kind)
        act = request.POST.get("act")
        if act == "renew" and kind == "book" and ln.status == "out":
            waiting = ln.item.loans.filter(status="requested").exists() and free(ln.item) == 0
            if ln.renewals >= cfg.max_renewals:
                messages.error(request, "تعداد تمدیدهای مجاز تمام شده؛ لطفاً کتاب را برگردانید.")
            elif waiting:
                messages.error(request, "کس دیگری منتظر این کتاب است؛ تمدید ممکن نیست.")
            else:
                ln.due_date = cfg.due_from(max(ln.due_date or timezone.localdate(), timezone.localdate()))
                ln.renewals += 1
                ln.save(update_fields=["due_date", "renewals"])
                messages.success(request, f"تمدید شد تا {_jd(ln.due_date)}.")
        elif act == "cancel" and ln.status in ("requested", "ready"):
            ln.status = "cancelled"
            ln.save(update_fields=["status"])
            messages.success(request, "درخواست لغو شد.")
        return redirect(f"{m['ns']}:mine")
    qs = Loan.objects.filter(kind=kind, user=request.user).select_related("item__category")
    st = request.GET.get("s", "open")
    qs = qs.filter(status__in=Loan.OPEN) if st == "open" else qs.exclude(status__in=Loan.OPEN)
    return render(request, "library/mine.html", _ctx(request, kind, loans=qs[:200], st=st, cfg=cfg,
                                                     today=timezone.localdate(), bar_title="امانت‌های من",
                                                     back_url=reverse(f"{m['ns']}:home")))


# ---------------------------------------------------------------- desk (managers)
TABS = [("requested", "درخواست‌ها"), ("ready", "آماده‌ی تحویل"), ("out", "امانت"), ("late", "دیرکرد"), ("history", "تاریخچه")]


@login_required
def desk(request, kind):
    m = _guard(request, kind, manage=True)
    cfg = Config.of(kind)
    from hub.filters import FilterBar
    fbar = FilterBar(request, search=False)
    L = fbar.apply(loans_of(request.user, kind), branch="item__branch", scope=False)
    today = timezone.localdate()
    if request.method == "POST":
        ln = get_object_or_404(L, pk=request.POST.get("loan"))
        act = request.POST.get("act")
        ns = m["ns"]
        if act == "ready" and ln.status == "requested":
            ln.status, ln.decided_by = "ready", request.user
            ln.save(update_fields=["status", "decided_by"])
            notify(ln.user, m["badge"], f"«{ln.item.title}» آماده‌ی تحویل است", "", reverse(f"{ns}:mine"))
        elif act == "out" and ln.status in ("requested", "ready"):
            ln.status, ln.decided_by, ln.out_at = "out", request.user, timezone.now()
            ln.due_date = parse_jalali(request.POST.get("due")) or (ln.need_to if kind == "aid" and ln.need_to else cfg.due_from())
            ln.save(update_fields=["status", "decided_by", "out_at", "due_date"])
            notify(ln.user, m["badge"], f"«{ln.item.title}» به شما امانت داده شد", f"مهلت: {_jd(ln.due_date)}",
                   reverse(f"{ns}:mine"))
        elif act == "reject" and ln.status in ("requested", "ready"):
            ln.status, ln.decided_by = "rejected", request.user
            ln.staff_note = request.POST.get("reason", "")[:300]
            ln.save(update_fields=["status", "decided_by", "staff_note"])
            notify(ln.user, m["badge"], f"درخواست «{ln.item.title}» پذیرفته نشد", ln.staff_note, reverse(f"{ns}:mine"))
        elif act == "return" and ln.status == "out":
            ln.status, ln.returned_at = "returned", timezone.now()
            ln.save(update_fields=["status", "returned_at"])
            nxt = ln.item.loans.filter(status="requested").order_by("requested_at").first()
            if nxt:
                messages.info(request, f"{nxt.user.display_name} در نوبت همین {m['one']} است.")
        elif act == "remind" and ln.status == "out":
            remind(ln, by=request.user)
        elif act == "note":
            ln.staff_note = request.POST.get("staff_note", "")[:300]
            ln.save(update_fields=["staff_note"])
        elif act == "due" and ln.status == "out":
            d = parse_jalali(request.POST.get("due"))
            if d:
                ln.due_date = d
                ln.save(update_fields=["due_date"])
        if act != "note":
            messages.success(request, "ثبت شد.")
        return redirect(reverse(f"{m['ns']}:desk") + "?t=" + request.POST.get("t", "requested"))
    t = request.GET.get("t", "requested")
    if t == "late":
        qs = L.filter(status="out", due_date__lt=today).order_by("due_date")
    elif t == "history":
        qs = L.exclude(status__in=Loan.OPEN).order_by("-requested_at")
    else:
        t = t if t in dict(TABS) else "requested"
        qs = L.filter(status=t).order_by("due_date" if t == "out" else "requested_at")
    fbar.hidden = [("t", t)] + ([("q", request.GET["q"])] if request.GET.get("q") else [])
    q = request.GET.get("q", "").strip()
    rows = list(qs[:400])
    if q:
        for r in rows:
            r.s = f"{r.item.search} {r.user.first_name} {r.user.last_name} {r.user.username}"
        rows = rank(rows, q, attr="s")[0]
    for r in rows:
        if r.status in ("requested", "ready"):
            r.free = free(r.item, r.need_from, r.need_to) if kind == "aid" else free(r.item)
    counts = {k: (L.filter(status="out", due_date__lt=today) if k == "late" else
                  L.exclude(status__in=Loan.OPEN) if k == "history" else L.filter(status=k)).count() for k, _ in TABS}
    return render(request, "library/desk.html", _ctx(
        request, kind, rows=rows, t=t, tabs=[(k, l, counts[k]) for k, l in TABS], today=today, q=q, cfg=cfg,
        default_due=cfg.due_from(), fbar=fbar, bar_title="میز امانت", back_url=reverse(f"{m['ns']}:home")))


def _borrowers(user, q):
    """people a manager may lend to: students and staff of the manager's branches (search by name or national code)."""
    b = branch_scope(user)
    qs = User.objects.filter(is_active=True, kind__in=("student", "staff"))
    if b is not None:
        qs = qs.filter(Q(student__branch_id__in=b) | Q(staff__roles__branch_id__in=b)).distinct()
    if not q.strip():
        return qs.none()
    from core.search import smart_search
    return smart_search(qs, q, ["first_name", "last_name", "username"])[0][:30]


@login_required
def lend(request, kind):
    """Lend directly at the desk: pick the person, pick the book/tool, done."""
    m = _guard(request, kind, manage=True)
    cfg = Config.of(kind)
    if request.method == "POST":
        it = get_object_or_404(items_of(request.user, kind), pk=request.POST.get("item"))
        who = get_object_or_404(User, pk=request.POST.get("user"), is_active=True)
        if not _borrowers(request.user, who.username).filter(pk=who.pk).exists():
            raise PermissionDenied
        qty = max(1, min(int(request.POST.get("qty") or 1), it.copies)) if kind == "aid" else 1
        start = parse_jalali(request.POST.get("need_from")) if kind == "aid" else None
        due = parse_jalali(request.POST.get("due")) or cfg.due_from()
        left = free(it, start or timezone.localdate(), due) if kind == "aid" else free(it)
        if left < qty:
            messages.error(request, f"نسخه‌ی آزادی از «{it.title}» نمانده است.")
        else:
            Loan.objects.create(kind=kind, item=it, user=who, qty=qty, status="out", out_at=timezone.now(), due_date=due,
                                decided_by=request.user, need_from=start or timezone.localdate(), need_to=due)
            notify(who, m["badge"], f"«{it.title}» به شما امانت داده شد", f"مهلت: {_jd(due)}", reverse(f"{m['ns']}:mine"))
            messages.success(request, f"«{it.title}» به {who.display_name} امانت داده شد (تا {_jd(due)}).")
            return redirect(f"{m['ns']}:lend")
    uq, iq = request.GET.get("uq", "").strip(), request.GET.get("iq", "").strip()
    people = _borrowers(request.user, uq) if uq else []
    who = None
    if request.GET.get("user", "").isdigit():
        who = User.objects.filter(pk=request.GET["user"], is_active=True).first()
    items = []
    if iq:
        items = rank(list(items_of(request.user, kind)[:3000]), iq)[0][:30]
        for it in items:
            it.free_n = free(it)
    return render(request, "library/lend.html", _ctx(
        request, kind, people=people, who=who, items=items, uq=uq, iq=iq, default_due=cfg.due_from(),
        bar_title="امانت دادن", back_url=reverse(f"{m['ns']}:home")))


# ---------------------------------------------------------------- donations
@login_required
def donate(request, kind):
    m = _guard(request, kind)
    if request.method == "POST":
        title = request.POST.get("title", "").strip()[:200]
        if not title:
            messages.error(request, "نام کتاب را بنویسید.")
        else:
            d = Donation.objects.create(kind=kind, user=request.user, title=title, author=request.POST.get("author", "")[:160],
                                        count=max(1, min(int(request.POST.get("count") or 1), 500)),
                                        note=request.POST.get("note", "")[:2000])
            b = branch_scope(request.user)
            item_stub = Item(kind=kind, branch_id=b[0] if b else None)
            notify(_managers(kind, item_stub), m["badge"], f"کتاب اهدایی: {d.title}", f"از {request.user.display_name}",
                   reverse(f"{m['ns']}:donations"))
            messages.success(request, "از مهربانی شما سپاسگزاریم 🌷 مسئول کتابخانه به‌زودی هماهنگ می‌کند.")
            return redirect(f"{m['ns']}:donate")
    return render(request, "library/donate.html", _ctx(
        request, kind, items=Donation.objects.filter(kind=kind, user=request.user)[:50], bar_title="اهدای کتاب",
        back_url=reverse(f"{m['ns']}:home")))


@login_required
def donations(request, kind):
    m = _guard(request, kind, manage=True)
    if request.method == "POST":
        d = get_object_or_404(Donation, pk=request.POST.get("d"), kind=kind)
        if request.POST.get("act") == "decline" and d.status == "pending":
            d.status, d.handled_by, d.reply = "declined", request.user, request.POST.get("reply", "")[:300]
            d.save(update_fields=["status", "handled_by", "reply"])
            notify(d.user, m["badge"], "از لطف شما سپاسگزاریم", d.reply or f"«{d.title}» فعلاً به کتابخانه اضافه نمی‌شود.",
                   reverse(f"{m['ns']}:donate"))
        elif request.POST.get("act") == "received" and d.status == "pending":
            return redirect(reverse(f"{m['ns']}:add") + f"?donation={d.pk}")
        return redirect(f"{m['ns']}:donations")
    return render(request, "library/donations.html", _ctx(
        request, kind, items=Donation.objects.filter(kind=kind).select_related("user", "item")[:200],
        bar_title="کتاب‌های اهدایی", back_url=reverse(f"{m['ns']}:home")))


# ---------------------------------------------------------------- categories & settings
@login_required
def categories(request, kind):
    m = _guard(request, kind, manage=True)
    if request.method == "POST":
        if request.POST.get("delete", "").isdigit():
            c = get_object_or_404(Category, pk=request.POST["delete"], kind=kind)
            if c.items.filter(is_active=True).exists():
                messages.error(request, f"«{c.name}» {m['one']} دارد؛ اول آن‌ها را به دسته‌ی دیگری ببرید.")
            else:
                c.delete()
        else:
            name = request.POST.get("name", "").strip()[:60]
            if name:
                pk = request.POST.get("pk")
                if pk and pk.isdigit():
                    Category.objects.filter(pk=pk, kind=kind).update(name=name, emoji=request.POST.get("emoji") or m["emoji"])
                else:
                    Category.objects.get_or_create(kind=kind, name=name, defaults={"emoji": request.POST.get("emoji") or m["emoji"],
                                                                                   "sort_order": 50})
        return redirect(f"{m['ns']}:categories")
    from django.db.models import Count
    cats = Category.objects.filter(kind=kind).annotate(n=Count("items", filter=Q(items__is_active=True)))
    return render(request, "library/categories.html", _ctx(request, kind, cats=cats, bar_title="دسته‌ها",
                                                           back_url=reverse(f"{m['ns']}:home")))


class ConfigForm(forms.ModelForm):
    class Meta:
        model = Config
        fields = ["loan_days", "max_renewals", "max_open", "remind_every"]


@login_required
def settings_view(request, kind):
    m = _guard(request, kind, manage=True)
    form = ConfigForm(request.POST or None, instance=Config.of(kind))
    if request.method == "POST" and form.is_valid():
        form.save()
        audit(request, f"{kind}_settings", str(form.cleaned_data))
        messages.success(request, "تنظیمات ذخیره شد.")
        return redirect(f"{m['ns']}:home")
    return render(request, "library/settings.html", _ctx(request, kind, form=form, bar_title="تنظیمات",
                                                         back_url=reverse(f"{m['ns']}:home")))
