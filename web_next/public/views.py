from django import forms
from django.contrib import messages
from django.shortcuts import redirect, render

from core.models import Branch, RegistrationInquiry, Suggestion, User
from core.tiles import notify
from core.validators import normalize_mobile
from core.views_auth import _throttled, client_ip


def _notify_site_admins(title, body):
    from core.models import RolePermission
    users = User.objects.filter(is_superuser=True) | User.objects.filter(
        staff__roles__role__in=RolePermission.objects.filter(code="settings.site").values("role"))
    notify(list(users.distinct()), "site_inbox", title, body[:120], "/site-inbox/")


def index(request):
    if request.user.is_authenticated:
        return redirect("core:home")
    return render(request, "public/index.html")


def contact(request):
    return render(request, "public/contact.html")


def _map(lat, lng, url=""):
    if lat is None or lng is None:
        return {"url": url}
    la, lo = float(lat), float(lng)
    return {"lat": f"{la:.6f}", "lng": f"{lo:.6f}", "url": url,
            "bbox": f"{lo - 0.006:.6f}%2C{la - 0.004:.6f}%2C{lo + 0.006:.6f}%2C{la + 0.004:.6f}"}


def address(request):
    from core.models import SiteSettings
    s = SiteSettings.get()
    return render(request, "public/address.html", {
        "main": _map(s.map_lat, s.map_lng, s.map_url),
        "branches": [{"b": b, "map": _map(b.map_lat, b.map_lng, b.map_url)} for b in Branch.objects.filter(is_active=True)]})


class SuggestionForm(forms.ModelForm):
    class Meta:
        model = Suggestion
        fields = ["name", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 5})}


def suggestion(request):
    form = SuggestionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if _throttled(f"sugg:{client_ip(request)}", 5, 3600):
            messages.error(request, "تعداد ارسال‌ها زیاد بود؛ بعداً تلاش کنید.")
        else:
            s = form.save()
            _notify_site_admins("پیشنهاد جدید", f"{s.name}: {s.body}")
            messages.success(request, "از نظر شما متشکریم.")
            return redirect("public:index")
    return render(request, "public/simple_form.html", {"form": form, "title": "ثبت پیشنهاد و نظر", "submit": "ارسال نظر"})


class InquiryForm(forms.ModelForm):
    class Meta:
        model = RegistrationInquiry
        fields = ["student_name", "parent_name", "mobile", "note"]
        widgets = {"note": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["parent_name"].required = True

    def clean_mobile(self):
        return normalize_mobile(self.cleaned_data["mobile"])


class LanguageInquiryForm(forms.ModelForm):
    """آکادمی زبان: only name + phone."""
    class Meta:
        model = RegistrationInquiry
        fields = ["student_name", "mobile"]
        labels = {"student_name": "نام و نام خانوادگی", "mobile": "شماره تماس"}

    def clean_mobile(self):
        return normalize_mobile(self.cleaned_data["mobile"])


REG_KINDS = {"elementary": ("دبستان", "🎒", "blue", "دبستان"), "middle": ("متوسطه‌ی دوره‌ی اول", "📘", "violet", "متوسطه اول"),
             "language": ("آکادمی زبان", "🌍", "teal", "آموزشگاه زبان")}


def register_inquiry(request):
    from core.models import Level
    from hub.mosaic import tile
    kind = request.GET.get("kind")
    if kind not in REG_KINDS:
        tiles = [tile(f"?kind={k}", title, emoji, color) for k, (title, emoji, color, _) in REG_KINDS.items()]
        return render(request, "public/register_pick.html", {"tiles": tiles})
    title, emoji, _, level_name = REG_KINDS[kind]
    Form = LanguageInquiryForm if kind == "language" else InquiryForm
    form = Form(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if _throttled(f"inq:{client_ip(request)}", 5, 3600):
            messages.error(request, "تعداد ارسال‌ها زیاد بود؛ بعداً تلاش کنید.")
        else:
            r = form.save(commit=False)
            r.kind = kind
            r.level = Level.objects.filter(name=level_name).first()
            r.save()
            _notify_site_admins(f"درخواست ثبت‌نام — {title}", f"{r.student_name} — {r.mobile}")
            messages.success(request, "درخواست ثبت‌نام ثبت شد؛ همکاران ما با شما تماس می‌گیرند.")
            return redirect("public:index")
    return render(request, "public/simple_form.html", {"form": form, "title": f"{emoji} ثبت‌نام {title}",
                                                       "submit": "ارسال درخواست"})
