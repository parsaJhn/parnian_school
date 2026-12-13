"""Login, account activation / password reset via SMS code, password change, login-help form."""
import time

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, password_validation, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import otp, twofa
from .models import AuditLog, LoginHelpRequest, SiteSettings, User
from .validators import normalize_mobile, to_en_digits


def client_ip(request):
    """The visitor's address as seen by OUR proxy. X-Real-IP is set by nginx (cannot be faked); otherwise the LAST
    X-Forwarded-For entry (appended by our proxy) — never the first one, which the visitor can write himself."""
    real = request.META.get("HTTP_X_REAL_IP", "").strip()
    if real:
        return real
    xff = [x.strip() for x in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if x.strip()]
    return xff[-1] if xff else request.META.get("REMOTE_ADDR")


def audit(request, action, detail="", user=None):
    AuditLog.objects.create(user=user or (request.user if request.user.is_authenticated else None), action=action,
                            detail=detail[:300], ip=client_ip(request))


def _throttled(key, limit, seconds):
    n = cache.get(key, 0)
    if n >= limit:
        return True
    cache.set(key, n + 1, seconds)
    return False


class LoginForm(forms.Form):
    username = forms.CharField(label="کد ملی", max_length=20,
                               widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "username",
                                                             "placeholder": "۱۰ رقم"}))
    password = forms.CharField(label="رمز عبور", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


LOGIN_GROUPS = {"student": "دانش‌آموزان", "learner": "زبان‌آموزان", "staff": "پرسنل", "parent": "والدین"}


def account_group(user):
    """Which login page an account belongs to: student / learner / staff / parent."""
    if user.is_superuser or user.kind == "staff":
        return "staff"
    if user.kind == "parent":
        return "parent"
    st = getattr(user, "student", None)
    if st and (st.branch.kind == "institute" or "زبان" in st.branch.name):
        return "learner"
    return "student"


def _fits(user, who):
    group = account_group(user)
    if group == who:
        return True
    # a staff member who is also a parent may use «ورود والدین» (same account, children linked to it)
    return who == "parent" and user.children_links.exists()


def login_view(request):
    who = request.GET.get("as", "student")
    who = who if who in ("student", "learner", "staff", "parent") else "student"
    if request.user.is_authenticated:
        return redirect("core:home")
    form = LoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        username = to_en_digits(form.cleaned_data["username"])
        lock_key = f"loginfail:{username}:{client_ip(request)}"
        ip_key = f"loginfail-ip:{client_ip(request)}"
        if cache.get(ip_key, 0) >= 30:
            messages.error(request, "تعداد ورودهای ناموفق از این اینترنت زیاد بود؛ ۱۵ دقیقه دیگر دوباره امتحان کنید.")
        elif cache.get(lock_key, 0) >= settings.LOGIN_MAX_FAILS:
            messages.error(request, "به دلیل تلاش‌های ناموفق، ورود این حساب ۱۵ دقیقه قفل شد.")
        else:
            user = authenticate(request, username=username, password=form.cleaned_data["password"])
            if user:
                cache.delete(lock_key)
                nxt = request.GET.get("next", "")
                if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()},
                                                       require_https=request.is_secure()):
                    nxt = "core:home"
                if user.totp_enabled:                        # second step: code from the authenticator app
                    request.session["2fa_uid"], request.session["2fa_at"] = user.pk, time.time()
                    request.session["2fa_next"] = nxt or "core:home"
                    return redirect("core:twofa_verify")
                login(request, user)
                audit(request, "login", user.display_name, user)
                return redirect(nxt or "core:home")
            cache.set(lock_key, cache.get(lock_key, 0) + 1, settings.LOGIN_LOCK_SECONDS)
            cache.set(ip_key, cache.get(ip_key, 0) + 1, settings.LOGIN_LOCK_SECONDS)
            messages.error(request, "کد ملی یا رمز عبور درست نیست.")
    return render(request, "auth/login.html", {"form": form, "who": who})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("public:index")


# ----------------------------------------------------------------------------- activation / reset
class VerifyForm(forms.Form):
    national_code = forms.CharField(label="کد ملی", max_length=20,
                                    widget=forms.TextInput(attrs={"inputmode": "numeric", "placeholder": "۱۰ رقم"}))
    mobile = forms.CharField(label="شماره موبایل", max_length=20,
                             widget=forms.TextInput(attrs={"inputmode": "tel", "placeholder": "۰۹۱۲۳۴۵۶۷۸۹"}))


def _match_any(nc, mobile):
    """One login box for everyone: find the account by national code, then check the mobile on its own record
    (staff: own mobile · student / learner: father's or mother's mobile · parent: own mobile on the child's file)."""
    u = User.objects.filter(username=nc).first()
    kinds = [account_group(u)] if u else []
    if u and u.kind == "staff" and u.children_links.exists():
        kinds.append("parent")
    for who in kinds or ["parent"]:                       # no account yet → maybe a parent never activated
        found = _match(who, nc, mobile)
        if found:
            return found
    return None


def _match(who, nc, mobile):
    """Return the User whose record matches (student: father/mother mobile; staff: own mobile)."""
    if who == "parent":
        from hub.parents import match_parent
        return match_parent(nc, mobile)
    if who in ("student", "learner"):
        from academics.models import Student
        st = Student.objects.filter(national_code=nc, status="active").select_related("user").first()
        if st and st.user and mobile in st.parent_mobiles():
            return st.user
    else:
        from .models import Staff
        sf = Staff.objects.filter(national_code=nc, is_active=True).select_related("user").first()
        if sf and sf.user and sf.mobile and mobile == sf.mobile:
            return sf.user
    return None


def verify_view(request):
    """Step 1 of «ثبت‌نام» and «فراموشی رمز» (same secure flow)."""
    who = request.GET.get("as", "student")
    mode = request.GET.get("mode", "register")
    form = VerifyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if _throttled(f"verify:{client_ip(request)}", 10, 3600):
            messages.error(request, "تعداد درخواست‌ها زیاد بود؛ یک ساعت دیگر دوباره تلاش کنید.")
            return redirect(request.get_full_path())
        nc = to_en_digits(form.cleaned_data["national_code"])
        mobile = normalize_mobile(form.cleaned_data["mobile"])
        user = _match_any(nc, mobile)
        if not user:
            messages.error(request, "این اطلاعات با پرونده‌ها مطابقت ندارد. دانش‌آموزان: موبایل پدر یا مادر · "
                                    "پرسنل و والدین: موبایل خودتان (همان که در مدرسه ثبت شده).")
        else:
            try:
                code = otp.issue(mobile, "password", {"user_id": user.pk}, SiteSettings.get().school_name)
            except otp.OtpError as e:
                messages.error(request, str(e))
            else:
                last = otp.OneTimeCode.objects.filter(mobile=mobile, purpose="password").order_by("-id").first()
                request.session["otp_id"] = last.pk
                request.session["otp_mobile"] = otp.mask(mobile)
                if settings.SMS_SHOW_CODES_ON_SCREEN:
                    messages.info(request, f"(حالت آزمایشی — پیامک واقعی ارسال نمی‌شود) کد: {code}")
                audit(request, "otp_sent", f"{who} {nc}", user)
                return redirect("core:verify_code")
    return render(request, "auth/verify.html", {"form": form, "who": who, "mode": mode})


class CodeForm(forms.Form):
    code = forms.CharField(label="کد پیامک‌شده", max_length=6,
                           widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code",
                                                         "class": "code-input"}))


def verify_code_view(request):
    if "otp_id" not in request.session:
        return redirect("public:index")
    form = CodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            rec = otp.verify(request.session["otp_id"], to_en_digits(form.cleaned_data["code"]))
        except otp.OtpError as e:
            messages.error(request, str(e))
        else:
            request.session.pop("otp_id", None)
            request.session["pw_user"] = rec.payload["user_id"]
            return redirect("core:set_password")
    return render(request, "auth/code.html", {"form": form, "mobile": request.session.get("otp_mobile")})


class SetPasswordForm(forms.Form):
    password1 = forms.CharField(label="رمز عبور جدید", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
                                help_text="حداقل ۸ کاراکتر؛ فقط عدد نباشد.")
    password2 = forms.CharField(label="تکرار رمز عبور", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def __init__(self, *a, user=None, **kw):
        self.user = user
        super().__init__(*a, **kw)

    def clean(self):
        p1, p2 = self.cleaned_data.get("password1"), self.cleaned_data.get("password2")
        if p1 and p2 and p1 != p2:
            raise forms.ValidationError("دو رمز یکسان نیستند.")
        if p1:
            password_validation.validate_password(p1, self.user)
        return self.cleaned_data


def set_password_view(request):
    uid = request.session.get("pw_user")
    user = User.objects.filter(pk=uid).first() if uid else None
    if not user:
        return redirect("public:index")
    form = SetPasswordForm(request.POST or None, user=user)
    if request.method == "POST" and form.is_valid():
        user.set_password(form.cleaned_data["password1"])
        user.is_active = True
        user.save()
        request.session.pop("pw_user", None)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        audit(request, "password_set", user.display_name, user)
        messages.success(request, f"رمز عبور ذخیره شد. از این به بعد با کد ملی {user.username} وارد شوید.")
        return redirect("core:home")
    return render(request, "auth/set_password.html", {"form": form, "who_name": user.display_name,
                                                      "username": user.username})


class ChangePasswordForm(SetPasswordForm):
    old = forms.CharField(label="رمز فعلی", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))
    field_order = ["old", "password1", "password2"]

    def clean_old(self):
        if not self.user.check_password(self.cleaned_data["old"]):
            raise forms.ValidationError("رمز فعلی درست نیست.")
        return self.cleaned_data["old"]


@login_required
def change_password_view(request):
    forced = request.user.must_change_password
    form = ChangePasswordForm(request.POST or None, user=request.user)
    if forced:
        form.fields["old"].label = "رمز موقتی که مدیر به شما داده"
    if request.method == "POST" and form.is_valid():
        request.user.set_password(form.cleaned_data["password1"])
        request.user.must_change_password = False
        request.user.save()
        update_session_auth_hash(request, request.user)
        audit(request, "password_changed")
        messages.success(request, "رمز عبور تغییر کرد.")
        return redirect("core:home" if forced else "core:profile")
    return render(request, "core/form_page.html", {
        "form": form, "title": "انتخاب رمز تازه" if forced else "تغییر رمز عبور", "submit": "ذخیره",
        "intro": "رمز شما بازنشانی شده است. برای ادامه، یک رمز تازه (حداقل ۸ حرف، نه فقط عدد) انتخاب کنید." if forced else ""})


class LoginHelpForm(forms.ModelForm):
    class Meta:
        model = LoginHelpRequest
        fields = ["name", "national_code", "mobile", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 4, "placeholder": "مثلاً: موبایل ثبت‌شده‌ی من عوض شده است"})}


def login_help_view(request):
    form = LoginHelpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if _throttled(f"help:{client_ip(request)}", 5, 3600):
            messages.error(request, "تعداد درخواست‌ها زیاد بود؛ بعداً تلاش کنید.")
        else:
            obj = form.save(commit=False)
            obj.mobile = normalize_mobile(obj.mobile)
            obj.save()
            from .tiles import notify
            from .permissions import CATALOG  # noqa: F401
            managers = User.objects.filter(is_superuser=True)
            notify(list(managers), "site_inbox", "درخواست کمک برای ورود", obj.name)
            messages.success(request, "پیام شما ثبت شد. مدیریت به‌زودی با شما تماس می‌گیرد.")
            return redirect("public:index")
    return render(request, "public/simple_form.html", {"form": form, "title": "تماس با مدیریت برای نام کاربری و رمز",
                                                       "intro": "مشکلتان را بنویسید تا مدیریت پیگیری کند.",
                                                       "submit": "ارسال"})


# ----------------------------------------------------------------------------- two-step login
def twofa_verify_view(request):
    uid, at = request.session.get("2fa_uid"), request.session.get("2fa_at", 0)
    user = User.objects.filter(pk=uid, is_active=True).first() if uid else None
    if not user or time.time() - at > 300:
        request.session.pop("2fa_uid", None)
        messages.error(request, "زمان ورود تمام شد؛ دوباره وارد شوید.")
        return redirect("core:login")
    if request.method == "POST":
        key = f"2fa-fail:{user.pk}"
        if cache.get(key, 0) >= 5:
            messages.error(request, "تعداد تلاش‌های اشتباه زیاد بود؛ ۱۵ دقیقه دیگر دوباره امتحان کنید.")
        elif twofa.verify(user, request.POST.get("code", "")):
            cache.delete(key)
            nxt = request.session.pop("2fa_next", "core:home")
            request.session.pop("2fa_uid", None)
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            audit(request, "login", f"{user.display_name} (دومرحله‌ای)", user)
            return redirect(nxt)
        else:
            cache.set(key, cache.get(key, 0) + 1, 900)
            messages.error(request, "کد درست نیست. کد تازه‌ی برنامه را وارد کنید.")
    return render(request, "auth/twofa_verify.html", {"who_name": user.display_name})


@login_required
def twofa_setup_view(request):
    import segno
    user = request.user
    if request.method == "POST" and request.POST.get("disable"):
        if twofa.required(user):
            messages.error(request, "برای حساب شما ورود دومرحله‌ای الزامی است.")
        elif twofa.verify(user, request.POST.get("code", "")):
            twofa.disable(user)
            audit(request, "2fa_disabled")
            messages.success(request, "ورود دومرحله‌ای خاموش شد.")
        else:
            messages.error(request, "کد درست نیست.")
        return redirect("core:twofa_setup")
    if user.totp_enabled:
        return render(request, "core/twofa_setup.html", {"enabled": True, "required": twofa.required(user)})
    secret = request.session.get("2fa_new") or twofa.new_secret()
    request.session["2fa_new"] = secret
    if request.method == "POST":
        s = twofa.check_code(secret, request.POST.get("code", ""))
        if s:
            user.totp_secret, user.totp_enabled, user.totp_last_step = secret, True, s
            codes = twofa.new_recovery_codes(user)
            user.save(update_fields=["totp_secret", "totp_enabled", "totp_last_step", "totp_recovery"])
            request.session.pop("2fa_new", None)
            audit(request, "2fa_enabled")
            return render(request, "core/twofa_setup.html", {"codes": codes, "done": True})
        messages.error(request, "کد درست نیست؛ کد فعلی برنامه را وارد کنید (هر ۳۰ ثانیه عوض می‌شود).")
    qr = segno.make(twofa.uri(user, secret), error="m").svg_inline(scale=5, border=2)
    pretty = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
    return render(request, "core/twofa_setup.html", {"qr": qr, "secret": pretty, "required": twofa.required(user)})
