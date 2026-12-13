"""Forgiving search for every search box of the site.

- Arabic / Persian letter forms (ي/ی، ك/ک، ة/ه، أ/ا …), half-spaces, diacritics and Persian/Arabic digits never matter.
- Every word may be typed partly («محم» finds «محمدی»), in any order.
- Imported data (Hana, LIMS) sometimes stores Arabic ي/ك: the database query looks for both forms.
- When nothing matches, close spellings are offered («شاذده» → «شازده»), ranked by similarity.

    qs, fuzzy = smart_search(Student.objects.all(), q, ["first_name", "last_name", "national_code"])
"""
import difflib
import re

from django.db.models import Case, IntegerField, Q, When

_MAP = str.maketrans({"ي": "ی", "ى": "ی", "ئ": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه", "أ": "ا", "إ": "ا", "آ": "ا",
                      "ٱ": "ا", "ؤ": "و", "‌": " ", "‍": "", "ـ": "",
                      "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4", "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
                      "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4", "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9"})
_DIACRITICS = re.compile("[ً-ٰٟۖ-ۭ]")
_PUNCT = re.compile(r"[^\w\s]")
FUZZY_MIN = 0.62


def norm(text):
    t = _DIACRITICS.sub("", str(text or "").translate(_MAP)).lower()
    return re.sub(r"\s+", " ", _PUNCT.sub(" ", t)).strip()


def tokens(q):
    return [w for w in norm(q).split() if w]


def _variants(w):
    """spellings a word may have in the database"""
    out = {w}
    for a, b in (("ی", "ي"), ("ک", "ك"), ("ا", "آ"), ("ه", "ة")):
        out |= {v.replace(a, b) for v in list(out)}
    fa_digits = w.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
    out.add(fa_digits)
    return out


def rank(items, q, attr="search"):
    """Python-side ranking (objects already in memory): every word first, then most words, then close spellings.
    Returns (list, fuzzy_used)."""
    words = tokens(q)
    if not words:
        return list(items), False
    full, part = [], []
    for it in items:
        text = getattr(it, attr)
        compact = text.replace(" ", "")
        hits = sum(1 for w in words if w in text or w in compact)
        if hits == len(words):
            full.append(it)
        elif hits:
            part.append((hits, it))
    if full or part:
        part.sort(key=lambda x: -x[0])
        return full + [it for _, it in part], False
    scored = []
    for it in items:
        vocab = getattr(it, attr).split()
        if not vocab:
            continue
        s = sum(max(difflib.SequenceMatcher(None, w, v).ratio() for v in vocab) for w in words) / len(words)
        if s >= FUZZY_MIN:
            scored.append((s, it))
    scored.sort(key=lambda x: -x[0])
    return [it for _, it in scored], True


def smart_search(qs, q, fields, limit=6000):
    """(queryset, fuzzy) — database search on `fields` (lookups like "student__last_name" allowed); if nothing is found,
    the closest spellings among the first `limit` rows, best first."""
    words = tokens(q)
    if not words:
        return qs, False
    cond = Q()
    for w in words:
        any_field = Q()
        for v in _variants(w):
            for f in fields:
                any_field |= Q(**{f"{f}__icontains": v})
        cond &= any_field
    found = qs.filter(cond).distinct()
    if found.exists():
        return found, False
    if all(w.isdigit() for w in words):                  # codes and numbers: never «close to» someone else's number
        return qs.none(), False
    rows = list(qs.values_list("pk", *fields)[:limit])
    scored = []
    for row in rows:
        vocab = norm(" ".join(str(x) for x in row[1:] if x)).split()
        if not vocab:
            continue
        s = sum(max(difflib.SequenceMatcher(None, w, v).ratio() for v in vocab) for w in words) / len(words)
        if s >= FUZZY_MIN:
            scored.append((s, row[0]))
    if not scored:
        return qs.none(), True
    scored.sort(key=lambda x: -x[0])
    pks = [pk for _, pk in scored[:200]]
    order = Case(*[When(pk=pk, then=i) for i, pk in enumerate(pks)], output_field=IntegerField())
    return qs.filter(pk__in=pks).annotate(_rank=order).order_by("_rank"), True
