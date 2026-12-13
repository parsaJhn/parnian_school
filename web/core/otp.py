"""One-time SMS codes: 5 digits, hashed, short-lived, limited attempts, resend throttle."""
import secrets

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone

from .models import OneTimeCode
from .sms import send_sms


class OtpError(Exception):
    pass


def issue(mobile: str, purpose: str, payload: dict, school_name: str) -> str:
    last = OneTimeCode.objects.filter(mobile=mobile, purpose=purpose).order_by("-id").first()
    if last and (timezone.now() - last.created_at).total_seconds() < settings.OTP_RESEND_SECONDS:
        raise OtpError("کد قبلی همین الان ارسال شده؛ یک دقیقه صبر کنید.")
    code = f"{secrets.randbelow(100000):05d}"
    OneTimeCode.objects.create(mobile=mobile, purpose=purpose, code_hash=make_password(code), payload=payload)
    send_sms(mobile, f"{school_name}\nکد تأیید شما: {code}\nاین کد را به کسی ندهید.", purpose="otp")
    return code


def verify(otp_id: int, code: str) -> OneTimeCode:
    otp = OneTimeCode.objects.filter(pk=otp_id, used_at__isnull=True).first()
    if not otp:
        raise OtpError("کد نامعتبر است؛ دوباره درخواست کد بدهید.")
    if otp.expired():
        raise OtpError("زمان کد تمام شده؛ دوباره درخواست کد بدهید.")
    if otp.attempts >= settings.OTP_MAX_ATTEMPTS:
        raise OtpError("تعداد تلاش‌ها زیاد بود؛ دوباره درخواست کد بدهید.")
    otp.attempts += 1
    otp.save(update_fields=["attempts"])
    if not check_password(code.strip(), otp.code_hash):
        raise OtpError("کد اشتباه است.")
    otp.used_at = timezone.now()
    otp.save(update_fields=["used_at"])
    return otp


def mask(mobile: str) -> str:
    return f"{mobile[:4]}***{mobile[-4:]}" if len(mobile) == 11 else mobile
