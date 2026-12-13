"""«اموال و تجهیزات»: list by room with search, add / edit / move / delete, Excel export and import.
Managers of a unit (and the purchasing officer) manage their own unit; the founder / general manager see all."""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.models import Branch
from core.permissions import has, user_branch_ids
from core.views_auth import audit

from .models import CONDITIONS, ROOM_KINDS, Asset, AssetLog, Room


def can_manage(user):
    from hub.launcher import branch_head
    return branch_head(user)          # مدیر شعبه و بالاتر


def units(user):
    from workflow.engine import is_top
    return None if is_top(user) else user_branch_ids(user)


def _rooms(user):
    qs = Room.objects.select_related("branch")
    u = units(user)
    return qs if u is None else qs.filter(branch_id__in=u)


def _guard(request):
    if not can_manage(request.user):
        raise PermissionDenied


@login_required
def index(request):
    _guard(request)
    rooms = _rooms(request.user)
    f = {k: request.GET.get(k, "") for k in ("b", "r", "c", "q", "rev")}
    if f["b"].isdigit():
        rooms = rooms.filter(branch_id=int(f["b"]))
    qs = Asset.objects.filter(room__in=rooms).select_related("room__branch")
    if f["r"].isdigit():
        qs = qs.filter(room_id=int(f["r"]))
    if f["c"] in dict(CONDITIONS):
        qs = qs.filter(condition=f["c"])
    if f["rev"]:
        qs = qs.filter(needs_review=True)
    if f["q"]:
        from core.search import smart_search
        qs, fuzzy = smart_search(qs, f["q"], ["name", "tag", "note", "room__name"])
        if fuzzy:
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    if request.GET.get("export") == "xlsx":
        from core.export import xlsx_response
        rows = [[a.room.branch.name, a.room.name, a.tag, a.name, a.qty, a.get_condition_display(), a.note] for a in qs]
        return xlsx_response("assets", [("اموال", ["شعبه", "محل", "شماره‌ی اموال", "وسیله", "تعداد", "وضعیت", "توضیحات"],
                                         rows, None)])
    groups = {}
    for a in qs:
        groups.setdefault(a.room, []).append(a)
    stats = qs.aggregate(n=Sum("qty"), broken=Count("id", filter=Q(condition__in=("broken", "repair"))),
                         rev=Count("id", filter=Q(needs_review=True)))
    branches = Branch.objects.all() if units(request.user) is None else Branch.objects.filter(pk__in=units(request.user))
    return render(request, "assets/index.html", {
        "groups": list(groups.items()), "f": f, "rooms": _rooms(request.user), "branches": branches,
        "conditions": CONDITIONS, "stats": stats, "bar_title": "اموال و تجهیزات"})


class AssetForm(forms.ModelForm):
    class Meta:
        model = Asset
        fields = ["room", "tag", "name", "qty", "condition", "note", "needs_review"]

    def __init__(self, *a, user=None, **kw):
        super().__init__(*a, **kw)
        self.fields["room"].queryset = _rooms(user)


@login_required
def asset_edit(request, pk=None):
    _guard(request)
    a = get_object_or_404(Asset.objects.filter(room__in=_rooms(request.user)), pk=pk) if pk else None
    old = (a.room_id, a.condition, a.qty) if a else None
    initial = {"room": request.GET.get("room")} if not a else {}
    form = AssetForm(request.POST or None, instance=a, user=request.user, initial=initial)
    if request.method == "POST":
        if a and request.POST.get("delete"):
            AssetLog.objects.create(asset=a, user=request.user, text="حذف شد")
            audit(request, "asset_deleted", f"{a.tag} {a.name} · {a.room}")
            a.delete()
            messages.success(request, "حذف شد.")
            return redirect("assets:index")
        if form.is_valid():
            obj = form.save()
            if not old:
                AssetLog.objects.create(asset=obj, user=request.user, text=f"ثبت در {obj.room.name}")
            else:
                if old[0] != obj.room_id:
                    AssetLog.objects.create(asset=obj, user=request.user, text=f"جابه‌جایی به {obj.room}")
                if old[1] != obj.condition:
                    AssetLog.objects.create(asset=obj, user=request.user, text=f"وضعیت: {obj.get_condition_display()}")
                if old[2] != obj.qty:
                    AssetLog.objects.create(asset=obj, user=request.user, text=f"تعداد: {obj.qty}")
            messages.success(request, f"«{obj.name}» ذخیره شد.")
            return redirect(reverse("assets:index") + f"?r={obj.room_id}")
    return render(request, "assets/edit.html", {"form": form, "a": a, "logs": a.logs.select_related("user")[:30] if a else [],
                                                "bar_title": "ویرایش وسیله" if a else "وسیله‌ی جدید",
                                                "back_url": reverse("assets:index")})


class RoomForm(forms.ModelForm):
    class Meta:
        model = Room
        fields = ["branch", "name", "kind", "sort_order"]

    def __init__(self, *a, user=None, **kw):
        super().__init__(*a, **kw)
        u = units(user)
        if u is not None:
            self.fields["branch"].queryset = Branch.objects.filter(pk__in=u)


@login_required
def rooms(request):
    _guard(request)
    form = RoomForm(request.POST or None, user=request.user)
    if request.method == "POST":
        if request.POST.get("pk", "").isdigit():
            r = get_object_or_404(_rooms(request.user), pk=request.POST["pk"])
            if request.POST.get("delete"):
                if r.assets.exists():
                    messages.error(request, "این محل وسیله دارد؛ اول وسایل را جابه‌جا کنید.")
                else:
                    r.delete()
                return redirect("assets:rooms")
            f2 = RoomForm(request.POST, instance=r, user=request.user)
            if f2.is_valid():
                f2.save()
                messages.success(request, "ذخیره شد.")
            return redirect("assets:rooms")
        if form.is_valid():
            form.save()
            messages.success(request, "محل جدید اضافه شد.")
            return redirect("assets:rooms")
    items = _rooms(request.user).annotate(n=Count("assets"))
    branches = Branch.objects.all() if units(request.user) is None else Branch.objects.filter(pk__in=units(request.user))
    return render(request, "assets/rooms.html", {"form": form, "items": items, "kinds": ROOM_KINDS, "branches": branches,
                                                 "bar_title": "محل‌ها (اتاق‌ها)", "back_url": reverse("assets:index")})


@login_required
def import_view(request):
    """Excel with the columns: شعبه، محل، شماره‌ی اموال، وسیله، تعداد، وضعیت، توضیحات (same as the export)."""
    _guard(request)
    if request.method == "POST" and request.FILES.get("file"):
        import openpyxl
        try:
            wb = openpyxl.load_workbook(request.FILES["file"], read_only=True, data_only=True)
        except Exception:                                  # noqa: BLE001
            messages.error(request, "فایل اکسل خوانده نشد.")
            return redirect("assets:import")
        rows = list(wb.active.iter_rows(values_only=True))
        cond = {v: k for k, v in CONDITIONS}
        allowed = {b.name: b for b in (Branch.objects.all() if units(request.user) is None
                                       else Branch.objects.filter(pk__in=units(request.user)))}
        n, bad = 0, []
        for i, r in enumerate(rows[1:], start=2):
            r = list(r) + [None] * 7
            bname, room, tag, name, qty, c, note = [str(x).strip() if x is not None else "" for x in r[:7]]
            if not name:
                continue
            b = allowed.get(bname)
            if not b or not room:
                bad.append(f"سطر {i}: شعبه یا محل نامعتبر")
                continue
            rm, _ = Room.objects.get_or_create(branch=b, name=room)
            try:
                q = int(float(qty or 1))
            except ValueError:
                q = 1
            obj = Asset.objects.filter(room__branch=b, tag=tag).first() if tag else None
            if obj:
                obj.room, obj.name, obj.qty, obj.condition, obj.note = rm, name, q, cond.get(c, obj.condition), note
                obj.save()
            else:
                obj = Asset.objects.create(room=rm, tag=tag, name=name, qty=q, condition=cond.get(c, "good"), note=note)
            AssetLog.objects.create(asset=obj, user=request.user, text="ورود از اکسل")
            n += 1
        audit(request, "assets_import", f"{n} ردیف")
        messages.success(request, f"{n} ردیف ثبت شد.")
        if bad:
            messages.warning(request, "؛ ".join(bad[:15]))
        return redirect("assets:index")
    return render(request, "assets/import.html", {"bar_title": "ورود از اکسل", "back_url": reverse("assets:index")})
