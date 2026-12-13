"""Normalisation and validation helpers for Persian school data."""
import re
import unicodedata
from difflib import SequenceMatcher

import pandas as pd

FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_CHAR_MAP = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه", "أ": "ا", "إ": "ا",
                           "ٱ": "ا", "ؤ": "و", "ـ": "", "‏": "", "‎": ""})


def isnull(v) -> bool:
    return v is None or (isinstance(v, float) and pd.isna(v)) or (isinstance(v, str) and not v.strip())


def clean_text(v) -> str | None:
    """Display-quality text: unified Persian letters, single spaces, ZWNJ kept."""
    if isnull(v):
        return None
    s = unicodedata.normalize("NFC", str(v)).translate(_CHAR_MAP).translate(FA_DIGITS)
    s = re.sub(r"[ً-ْ]", "", s)                      # diacritics
    s = s.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    s = re.sub(r"\s*‌\s*", "‌", s)
    s = re.sub(r"\s+", " ", s).strip(" .،,-_")
    return s or None


def key(v) -> str:
    """Matching key: no spaces/ZWNJ, آ->ا, ئ->ی, حاجی->حاج."""
    s = clean_text(v) or ""
    s = s.replace("آ", "ا").replace("ئ", "ی").replace("ء", "")
    s = re.sub(r"[\s‌()\[\].،,\-_/]", "", s)
    s = s.replace("حاجی", "حاج").replace("حاچ", "حاج")
    return s


def digits(v) -> str:
    if isnull(v):
        return ""
    s = str(v).translate(FA_DIGITS).strip()
    s = re.sub(r"\.0$", "", s)
    return re.sub(r"\D", "", s)


def nc_checksum_ok(s: str) -> bool:
    if len(s) != 10 or not s.isdigit() or len(set(s)) == 1:
        return False
    c = int(s[9])
    t = sum(int(s[i]) * (10 - i) for i in range(9)) % 11
    return (t < 2 and c == t) or (t >= 2 and c == 11 - t)


def norm_nc(v) -> tuple[str | None, str]:
    """Return (10-digit national code or raw digits, status: ok/invalid/missing)."""
    d = digits(v)
    if not d:
        return None, "missing"
    if len(d) in (8, 9):
        d = d.zfill(10)                     # Excel dropped leading zeros
    return d, ("ok" if nc_checksum_ok(d) else "invalid")


def norm_mobile(v) -> tuple[str | None, str | None, str]:
    """Return (first valid mobile 09xxxxxxxxx, second valid mobile, status)."""
    if isnull(v):
        return None, None, "missing"
    raw = str(v).translate(FA_DIGITS)
    found = []
    for tok in re.findall(r"\d[\d\s\-]{8,14}\d", raw):
        d = re.sub(r"\D", "", tok)
        if d.startswith("0098"):
            d = "0" + d[4:]
        elif d.startswith("98") and len(d) == 12:
            d = "0" + d[2:]
        if len(d) == 10 and d.startswith("9"):
            d = "0" + d
        if len(d) == 11 and d.startswith("09"):
            if d not in found:
                found.append(d)
    if not found:
        return None, None, "invalid"
    return found[0], (found[1] if len(found) > 1 else None), "ok"


def norm_phone(v) -> tuple[str | None, str]:
    """Landline in Khomeini Shahr / Isfahan (031). Returns (normalised, status)."""
    d = digits(v)
    if not d:
        return None, "missing"
    if len(d) == 11 and d.startswith("09"):
        return d, "mobile"
    if len(d) == 10 and d.startswith("9"):
        return "0" + d, "mobile"
    if len(d) == 11 and d.startswith("031"):
        return d, "ok"
    if len(d) == 10 and d.startswith("31"):
        return "0" + d, "ok"
    if len(d) == 8:
        return "031" + d, "ok"
    return d, "invalid"


POSTAL_RE = re.compile(r"(?<!\d)(\d{10})(?!\d)")


def extract_postal(addr: str | None) -> str | None:
    if not addr:
        return None
    a = addr.translate(FA_DIGITS)
    a = re.sub(r"(?<=\d)[\s\-](?=\d)", "", a)
    for m in POSTAL_RE.findall(a):
        if not m.startswith("09") and m[0] in "123456789":
            return m
    return None


def jalali_ok(y: int, m: int, d: int) -> bool:
    return 1300 <= y <= 1410 and 1 <= m <= 12 and 1 <= d <= (31 if m <= 6 else 30)


def norm_jalali(v) -> tuple[str | None, str]:
    """Accept Y/M/D or D/M/Y; return 'YYYY/MM/DD'."""
    if isnull(v):
        return None, "missing"
    parts = [int(p) for p in re.findall(r"\d+", str(v).translate(FA_DIGITS))]
    if len(parts) != 3:
        return str(v), "invalid"
    a, b, c = parts
    for y, m, d in ((a, b, c), (c, b, a)):
        if y < 100:
            y += 1300
        if jalali_ok(y, m, d):
            return f"{y:04d}/{m:02d}/{d:02d}", "ok"
    return str(v), "invalid"


def ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


EDU_MAP = [
    (r"دکتر", "دکتری"),
    (r"(فوق|کارشناسی)\s*(لیسانس)?\s*ارشد|فوق\s*لیسانس|ارشد", "کارشناسی ارشد"),
    (r"فوق\s*دیپلم|کاردانی", "کاردانی"),
    (r"لیسانس|کارشناس", "کارشناسی"),
    (r"دیپلم|دیلم|دیبلوم|دیپلوم", "دیپلم"),
    (r"سیکل|راهنمایی", "سیکل"),
    (r"ابتدایی|پنجم|ششم", "ابتدایی"),
]


def norm_education(v) -> str | None:
    s = clean_text(v)
    if not s or s in {"-", "--"}:
        return None
    for pat, label in EDU_MAP:
        if re.search(pat, s):
            return label
    return "سایر"


JOB_FIX = {"ازاد": "آزاد", "خانه دار": "خانه‌دار", "خانه دا": "خانه‌دار", "خاندار": "خانه‌دار",
           "خانهدار": "خانه‌دار", "خانه‌دار": "خانه‌دار"}


def norm_job(v) -> str | None:
    s = clean_text(v)
    if not s:
        return None
    return JOB_FIX.get(s, s)
