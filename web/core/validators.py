import re

from django.core.exceptions import ValidationError

FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def to_en_digits(value) -> str:
    return str(value or "").translate(FA_DIGITS).strip()


def nc_ok(code: str) -> bool:
    s = to_en_digits(code)
    if not re.fullmatch(r"\d{10}", s) or len(set(s)) == 1:
        return False
    c = int(s[9])
    t = sum(int(s[i]) * (10 - i) for i in range(9)) % 11
    return (t < 2 and c == t) or (t >= 2 and c == 11 - t)


def validate_national_code(value):
    if not nc_ok(value):
        raise ValidationError("کد ملی معتبر نیست (۱۰ رقم با رقم کنترل درست).")


def normalize_mobile(value) -> str:
    s = re.sub(r"\D", "", to_en_digits(value))
    if s.startswith("0098"):
        s = "0" + s[4:]
    elif s.startswith("98") and len(s) == 12:
        s = "0" + s[2:]
    if len(s) == 10 and s.startswith("9"):
        s = "0" + s
    return s


def validate_mobile(value):
    if value and not re.fullmatch(r"09\d{9}", normalize_mobile(value)):
        raise ValidationError("شماره موبایل باید ۱۱ رقم و با ۰۹ شروع شود.")
