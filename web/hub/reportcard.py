"""Report cards built from every grade in the gradebook (quizzes, homework, class grades) by category.

  کارنامه‌ی مستمر        ← تکلیف روزانه + تکلیف هفتگی + ارزشیابی مستمر کلاسی
  کارنامه‌ی میان‌ترم      ← آزمون میان‌ترم
  کارنامه‌ی پایان ترم اول / دوم ← آزمون پایان ترم اول / دوم
  کارنامه‌ی پایان سال    ← آزمون پایان سال
  کارنامه‌ی جامع        ← میانگین هر درس در هر کارنامه + میانگین کل
Scores are shown out of 20 (score / max × 20); descriptive grades (elementary) are listed as text.
"""
from collections import OrderedDict

from academics.models import REPORT_CARDS


def _score20(g):
    if g.score is None or not g.max_score:
        return None
    return round(float(g.score) / float(g.max_score) * 20, 2)


def _avg(vals):
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def build(student):
    grades = list(student.grades.order_by("subject", "date", "id"))
    cards = OrderedDict()
    for code, title, cats in REPORT_CARDS:
        subjects = OrderedDict()
        for g in grades:
            if g.category in cats:
                subjects.setdefault(g.subject or "سایر", []).append(
                    {"title": g.title, "date": g.date, "s20": _score20(g), "raw": g.score, "max": g.max_score,
                     "desc": g.descriptive, "cat": g.get_category_display()})
        rows = [{"subject": s, "items": items, "avg": _avg(i["s20"] for i in items)} for s, items in subjects.items()]
        cards[code] = {"code": code, "title": title, "rows": rows, "avg": _avg(r["avg"] for r in rows),
                       "n": sum(len(r["items"]) for r in rows)}
    subjects = sorted({r["subject"] for c in cards.values() for r in c["rows"]})
    comp = []
    for s in subjects:
        per = OrderedDict((code, next((r["avg"] for r in c["rows"] if r["subject"] == s), None)) for code, c in cards.items())
        comp.append({"subject": s, "per": per, "avg": _avg(per.values())})
    cards["comprehensive"] = {"code": "comprehensive", "title": "کارنامه‌ی جامع", "comp": comp,
                              "heads": [(code, c["title"].replace("کارنامه‌ی ", "")) for code, c in list(cards.items())],
                              "avg": _avg(r["avg"] for r in comp), "n": len(grades)}
    return cards
