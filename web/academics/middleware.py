"""Sets the academic year the user is looking at (header switcher) for this request; a past year is read-only."""
from django.contrib import messages
from django.shortcuts import redirect

from . import years

ALLOWED_POST = ("/years/switch/", "/logout/", "/login/", "/punch/", "/notifications/")


class YearMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            years.set_request(request)
            request.view_year = years.view_code()
            request.viewing_past = years.viewing_past()
            if request.viewing_past and request.method == "POST" and not request.path.startswith(ALLOWED_POST):
                messages.error(request, f"سال تحصیلی {request.view_year} فقط برای مشاهده است. برای ثبت یا تغییر، "
                                        f"از بالای صفحه به سال جاری برگردید.")
                return redirect(request.META.get("HTTP_REFERER") or "/")
            return self.get_response(request)
        finally:
            years.clear()
