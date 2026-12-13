"""Two-step login with an authenticator app (TOTP, RFC 6238): after the password, a 6-digit code from the phone.

Free (no SMS), works offline on the phone, and a stolen password alone is no longer enough. Required for the people
who can see or change the most (founder, general manager, branch managers, deputies, accountants, developer) when
PARNIAN_2FA_ENFORCE=1 (set on the real server; off for the laptop test so testers are not blocked). Demo accounts
are never forced. Eight one-time recovery codes are shown once for a lost phone; a manager can also reset it.
"""
import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
import urllib.parse

from django.conf import settings

STEP = 30
REQUIRED_ROLES = {"founder", "general_manager", "branch_manager", "deputy", "deputy_edu", "deputy_cult", "accountant"}


def enforce():
    return os.environ.get("PARNIAN_2FA_ENFORCE", "0") == "1"


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _code(secret, step):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    h = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    o = h[-1] & 15
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"


def check_code(secret, code, after_step=0, now=None):
    """Returns the matching time step (±1 step drift) or None. Steps <= after_step are rejected (no reuse)."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != 6 or not secret:
        return None
    t = int((now or time.time()) // STEP)
    for s in (t, t - 1, t + 1):
        if s > after_step and hmac.compare_digest(_code(secret, s), code):
            return s
    return None


def uri(user, secret):
    label = urllib.parse.quote(f"Parnian:{user.username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer=Parnian&digits=6&period={STEP}"


def _hash(user, code):
    return hashlib.sha256(f"{user.pk}:{code.strip().lower()}:{settings.SECRET_KEY}".encode()).hexdigest()


def new_recovery_codes(user):
    codes = [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(8)]
    user.totp_recovery = [_hash(user, c) for c in codes]
    return codes


def verify(user, code):
    """Authenticator code or a recovery code (used once). Saves the user on success."""
    s = check_code(user.totp_secret, code, user.totp_last_step)
    if s:
        user.totp_last_step = s
        user.save(update_fields=["totp_last_step"])
        return True
    h = _hash(user, code)
    if h in (user.totp_recovery or []):
        user.totp_recovery = [x for x in user.totp_recovery if x != h]
        user.save(update_fields=["totp_recovery"])
        return True
    return False


def required(user):
    if not enforce() or not user.is_authenticated or getattr(user, "is_demo", False):
        return False
    if user.is_superuser:
        return True
    if user.kind != "staff":
        return False
    from core.models import StaffRole
    return StaffRole.objects.filter(staff__user=user, role__code__in=REQUIRED_ROLES).exists()


def disable(user):
    user.totp_enabled, user.totp_secret, user.totp_recovery, user.totp_last_step = False, "", [], 0
    user.save(update_fields=["totp_enabled", "totp_secret", "totp_recovery", "totp_last_step"])
