"""Jalali (Persian calendar) helpers and a mistake-proof date field made of three dropdowns."""
import datetime as dt

import jdatetime
from django import forms
from django.utils import timezone

MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
WEEKDAYS = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"]
FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa(value) -> str:
    if value is None:
        return ""
    return str(value).translate(FA)


def to_jalali(d):
    if d is None:
        return None
    if isinstance(d, dt.datetime):
        d = timezone.localtime(d) if timezone.is_aware(d) else d
        return jdatetime.datetime.fromgregorian(datetime=d)
    return jdatetime.date.fromgregorian(date=d)


def jdate(d, fmt="short") -> str:
    j = to_jalali(d)
    if j is None:
        return ""
    if fmt == "long":
        wd = WEEKDAYS[j.weekday()]
        return fa(f"{wd} {j.day} {MONTHS[j.month - 1]} {j.year}")
    return fa(f"{j.year}/{j.month:02d}/{j.day:02d}")


def today_jalali():
    """Today in the school's time zone (not the computer's)."""
    return jdatetime.date.fromgregorian(date=timezone.localdate())


def parse_jalali(text):
    """'1405/09/05' -> date (gregorian) or None."""
    try:
        y, m, d = [int(p) for p in str(text).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).split("/")]
        return jdatetime.date(y, m, d).togregorian()
    except Exception:
        return None


class JalaliDateWidget(forms.MultiWidget):
    template_name = "widgets/jalali_date.html"

    def __init__(self, year_from=1330, year_to=None, attrs=None):
        year_to = year_to or today_jalali().year + 2
        years = [("", "سال")] + [(y, fa(y)) for y in range(year_to, year_from - 1, -1)]
        months = [("", "ماه")] + [(i + 1, n) for i, n in enumerate(MONTHS)]
        days = [("", "روز")] + [(d, fa(d)) for d in range(1, 32)]
        super().__init__([forms.Select(choices=days), forms.Select(choices=months), forms.Select(choices=years)],
                         attrs)

    def decompress(self, value):
        if not value:
            return [None, None, None]
        if isinstance(value, str):
            try:
                value = dt.date.fromisoformat(value)
            except ValueError:
                return [None, None, None]
        j = to_jalali(value)
        return [j.day, j.month, j.year]


class JalaliDateField(forms.MultiValueField):
    widget = JalaliDateWidget

    def __init__(self, *args, year_from=1330, year_to=None, **kwargs):
        fields = [forms.IntegerField(), forms.IntegerField(), forms.IntegerField()]
        kwargs.setdefault("require_all_fields", False)
        super().__init__(fields, *args, **kwargs)
        self.widget = JalaliDateWidget(year_from=year_from, year_to=year_to)

    def compress(self, data_list):
        if not data_list or not any(data_list):
            return None
        d, m, y = data_list
        if not (d and m and y):
            raise forms.ValidationError("روز، ماه و سال را کامل انتخاب کنید.")
        try:
            return jdatetime.date(int(y), int(m), int(d)).togregorian()
        except ValueError:
            raise forms.ValidationError("این تاریخ در تقویم وجود ندارد.")
