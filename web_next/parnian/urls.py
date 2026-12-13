from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from library.urls import patterns as library_patterns

admin.site.site_header = "پنل فنی (فقط برنامه‌نویس)"


def _admin_login(request, extra_context=None):
    """the technical panel signs in through the normal login page (same lock-out after wrong passwords, same 2FA)"""
    from django.shortcuts import redirect
    from django.urls import reverse
    return redirect(reverse("core:login") + "?next=" + request.get_full_path())


admin.site.login = _admin_login

urlpatterns = [
    path("finance/", include("finance.urls")),
    path("library/", include((library_patterns("book"), "library"), namespace="library")),
    path("lab/", include((library_patterns("aid"), "lab"), namespace="lab")),
    path("forms/", include("workflow.urls")),
    path("assets/", include("assets.urls")),
    path("archive/", include("docarchive.urls")),
    path("", include("hub.urls")),
    path("games/", include("games.urls")),
    path("", include("core.urls")),
    path("", include("academics.urls")),
    path("", include("public.urls")),
]

# the technical panel exists only for the developer: on the live server only when PARNIAN_ADMIN=1
import os as _os
if settings.DEBUG or _os.environ.get("PARNIAN_ADMIN") == "1":
    urlpatterns.insert(0, path("dev-admin/", admin.site.urls))

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
else:
    # uploaded files (homework, attachments, answers) are only served to signed-in users
    from django.urls import re_path
    from core.views import protected_media
    urlpatterns.insert(0, re_path(r"^media/(?P<path>.*)$", protected_media))

handler403 = "core.errors.forbidden"
handler404 = "core.errors.not_found"
handler500 = "core.errors.server_error"
