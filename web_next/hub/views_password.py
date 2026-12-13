"""«بازنشانی رمز»: a manager gives someone a one-time temporary password.

Passwords are stored only as one-way hashes (PBKDF2), so nobody — not even with the whole database — can read a
password. Instead an authorised manager sets a random temporary password, sees it once (to read out or print), and
the person must choose a new password at the next sign-in. Who may reset whom follows the hierarchy
(hub.scope.subordinates + the parents of those students); every reset is written to the audit log.
"""
import secrets

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache

from core.models import User
from core.tiles import notify
from core.views_auth import audit

from .launcher import is_manager
from .scope import parents_of_students, subordinates

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"           # no 0/o, 1/l/i — easy to read out


def can_reset(user):
    return user.is_superuser or is_manager(user)


def reachable(user):
    if user.is_superuser:
        return User.objects.filter(is_active=True).exclude(pk=user.pk)
    subs = subordinates(user)
    stud_ids = list(subs.filter(kind="student").values_list("student__pk", flat=True))
    ids = set(subs.values_list("pk", flat=True)) | set(parents_of_students(stud_ids).values_list("pk", flat=True))
    return User.objects.filter(pk__in=ids)


def temp_password():
    return "".join(secrets.choice(ALPHABET) for _ in range(8))


@never_cache
@login_required
def password_reset(request):
    if not can_reset(request.user):
        raise PermissionDenied
    allowed = reachable(request.user)
    done = None
    if request.method == "POST":
        target = get_object_or_404(allowed, pk=request.POST.get("user"))
        pw = temp_password()
        target.set_password(pw)                         # stored hashed; the plain text exists only in this response
        target.must_change_password = True
        target.is_active = True
        target.save(update_fields=["password", "must_change_password", "is_active"])
        if request.POST.get("reset_2fa") and target.totp_enabled:
            from core.twofa import disable
            disable(target)                                  # lost phone: the person sets it up again at next login
        audit(request, "password_reset", f"رمز موقت برای {target.display_name} ({target.username})")
        notify(target, "messages", "رمز عبور شما بازنشانی شد",
               f"توسط {request.user.display_name}. در ورود بعدی باید رمز تازه انتخاب کنید.", "/account/change-password/")
        done = {"u": target, "pw": pw}
    q = request.GET.get("q", "").strip()
    items = []
    if q:
        from core.validators import to_en_digits
        qd = to_en_digits(q)
        from core.search import smart_search
        found, fuzzy = smart_search(allowed, q, ["username", "first_name", "last_name", "mobile"])
        items = list(found[:30])
        if fuzzy and items:
            messages.info(request, "دقیقاً همین پیدا نشد؛ نزدیک‌ترین نتیجه‌ها:")
    return render(request, "hub/password_reset.html", {"q": q, "items": items, "done": done,
                                                       "bar_title": "بازنشانی رمز"})
