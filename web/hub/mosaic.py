"""One tile («موزاییک») for every list in the site — homework, quizzes, online classes, tasks, messages, circulars…

A tile shows only what matters at a glance (emoji + colour, a small label, the title, one line of detail, and a
pill with the deadline / time / status). Tapping it opens the full page. Template: templates/hub/_mosaic.html
"""
import hashlib

from django.utils import timezone

from core.jalali import fa, to_jalali

PALETTE = [("#60a5fa", "#2563eb"), ("#34d399", "#059669"), ("#f472b6", "#db2777"), ("#fbbf24", "#d97706"),
           ("#a78bfa", "#6d28d9"), ("#fb923c", "#ea580c"), ("#2dd4bf", "#0d9488"), ("#f87171", "#dc2626")]
COLORS = {"blue": PALETTE[0], "green": PALETTE[1], "pink": PALETTE[2], "amber": PALETTE[3], "violet": PALETTE[4],
          "orange": PALETTE[5], "teal": PALETTE[6], "red": PALETTE[7], "indigo": ("#818cf8", "#4338ca"),
          "slate": ("#94a3b8", "#475569"), "purple": ("#c084fc", "#7e22ce")}
SUBJECT_EMOJI = [("ریاضی", "🔢"), ("حساب", "🔢"), ("فارسی", "📖"), ("خوانداری", "📖"), ("نگارش", "✍️"), ("املا", "✍️"),
                 ("علوم", "🔬"), ("زبان", "🌍"), ("انگلیسی", "🌍"), ("قرآن", "📗"), ("عربی", "📙"), ("هدیه", "🌙"),
                 ("دینی", "🌙"), ("پیام", "🌙"), ("اجتماعی", "🗺️"), ("مطالعات", "🗺️"), ("هنر", "🎨"), ("نقاشی", "🎨"),
                 ("ورزش", "⚽"), ("تربیت بدنی", "⚽"), ("کامپیوتر", "💻"), ("رایانه", "💻"), ("کار و فناوری", "🛠️"),
                 ("تفکر", "💡"), ("فیزیک", "🧲"), ("شیمی", "⚗️"), ("زیست", "🌱"), ("هندسه", "📐")]
WEEKDAYS = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]


def look(subject, default="📚"):
    """(emoji, (colour1, colour2)) — the same subject always gets the same emoji and colour."""
    sub = subject or ""
    emoji = next((e for k, e in SUBJECT_EMOJI if k in sub), default)
    return emoji, PALETTE[int(hashlib.md5(sub.encode()).hexdigest(), 16) % len(PALETTE)]


def due(d, today=None):
    """Deadline pill: (text, state) — state ∈ ok / soon / today / late."""
    today = today or timezone.localdate()
    n = (d - today).days
    if n < 0:
        return "مهلت گذشته", "late"
    if n == 0:
        return "مهلت: امروز", "today"
    if n == 1:
        return "مهلت: فردا", "soon"
    return f"{fa(n)} روز مانده", "ok"


def when(t):
    """«امروز ۱۰:۳۰» · «فردا ۸:۰۰» · «شنبه ۱۲ آذر ۹:۰۰»."""
    t = timezone.localtime(t)
    today = timezone.localdate()
    hm = fa(f"{t:%H:%M}")
    days = (t.date() - today).days
    if days == 0:
        return f"امروز {hm}"
    if days == 1:
        return f"فردا {hm}"
    if days == -1:
        return f"دیروز {hm}"
    j = to_jalali(t.date())
    months = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
    return f"{WEEKDAYS[t.weekday()]} {fa(j.day)} {months[j.month - 1]} {hm}"


def tile(url, title, emoji="📌", color=None, label="", sub="", foot="", state="ok", done=False, urgent=False,
         count=0, dot=False, extra="", progress=None, countdown=None):
    c1, c2 = COLORS[color] if isinstance(color, str) else (color or COLORS["blue"])
    return {"url": url, "title": title, "emoji": emoji, "c1": c1, "c2": c2, "label": label, "sub": sub, "foot": foot,
            "state": state, "done": done, "urgent": urgent, "count": count, "dot": dot, "extra": extra,
            "progress": progress, "countdown": countdown}
