"""Friendly Persian error pages: every dead end offers «صفحه‌ی اصلی» and «بازگشت» and says what to do next."""
from django.shortcuts import render

PAGES = {
    403: ("🔒", "این بخش برای حساب شما باز نیست",
          "اگر فکر می‌کنید باید به این صفحه دسترسی داشته باشید، به مدیر مدرسه پیام بدهید.", ""),
    404: ("🧭", "این صفحه پیدا نشد",
          "شاید لینک قدیمی است یا این مورد حذف شده. از صفحه‌ی اصلی دوباره وارد شوید.", ""),
    500: ("🛠️", "یک مشکل پیش آمد",
          "کار شما ذخیره نشد. چند لحظه بعد دوباره امتحان کنید. اگر تکرار شد، به مدیر سامانه خبر بدهید.",
          "مشکل خودکار ثبت شد."),
    "csrf": ("⏳", "صفحه کهنه شده بود",
             "مدت زیادی از باز شدن این صفحه گذشته بود یا از حساب خارج شده بودید. صفحه را دوباره باز کنید و ارسال را تکرار کنید.",
             "اگر متن طولانی نوشته بودید، با «بازگشت» معمولاً متن شما هنوز در صفحه هست."),
}


def _page(request, key, status):
    emoji, title, text, hint = PAGES[key]
    return render(request, "_error.html", {"emoji": emoji, "title": title, "text": text, "hint": hint}, status=status)


def forbidden(request, exception=None):
    return _page(request, 403, 403)


def not_found(request, exception=None):
    return _page(request, 404, 404)


def server_error(request):
    return _page(request, 500, 500)


def csrf_failure(request, reason=""):
    return _page(request, "csrf", 403)
