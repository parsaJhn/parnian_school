"""Marks a user's unread notifications as read when he opens the page they point to."""
from django.utils import timezone

from .models import Notification


class NotificationSeenMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if request.method == "GET" and user is not None and user.is_authenticated \
                and not request.path.startswith(("/api/", "/static/", "/media/")):
            Notification.objects.filter(user=user, read_at__isnull=True,
                                        url__in=[request.path, request.get_full_path()]).update(read_at=timezone.now())
        return self.get_response(request)


class ForcePasswordChangeMiddleware:
    """After a manager's reset the person must choose a new password before using the site."""
    ALLOWED = ("/account/change-password/", "/account/2fa/", "/logout/", "/static/", "/media/", "/api/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and getattr(user, "must_change_password", False)                 and not request.path.startswith(self.ALLOWED):
            from django.shortcuts import redirect
            return redirect("core:change_password")
        if user is not None and user.is_authenticated and not user.totp_enabled                 and not request.path.startswith(self.ALLOWED):
            from .twofa import required
            if required(user):
                from django.shortcuts import redirect
                return redirect("core:twofa_setup")
        return self.get_response(request)


class SecurityHeadersMiddleware:
    """Extra browser protections on every page (camera allowed only for the QR scanner on our own pages)."""
    POLICY = "camera=(self), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"
    # only our own scripts, styles, fonts and images; the address map is the only foreign frame. Inline scripts are
    # still allowed (the pages use small inline helpers), but no script from any other site can ever run.
    CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
           "img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self' data:; connect-src 'self'; "
           "frame-src 'self' https://www.openstreetmap.org; frame-ancestors 'self'; object-src 'none'; "
           "base-uri 'self'; form-action 'self' https:")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        r = self.get_response(request)
        r.headers.setdefault("Permissions-Policy", self.POLICY)
        r.headers.setdefault("X-Content-Type-Options", "nosniff")
        if "text/html" in r.get("Content-Type", ""):
            r.headers.setdefault("Content-Security-Policy", self.CSP)
        if request.user.is_authenticated if hasattr(request, "user") else False:
            r.headers.setdefault("Cache-Control", "private, no-store")      # personal pages never cached by proxies
        return r
