"""One filter bar for everybody with more than one class (managers, deputies, the founder, teachers of several
classes): «شعبه / پایه / کلاس» drop-downs at the top of the page, always starting from «همه» — the list is shown at once
and every choice only narrows it. Someone with a single class sees no bar at all.

    p = class_picker(request, classes, counts={class_id: n}, allow_all=True)
    p["mode"] == "list": p["ids"] = class ids to show, p["cls"] = the chosen class (None = several)
    p["mode"] == "pick": (pages that need ONE class, allow_all=False) p["tiles"] = the classes to choose from
    p["bar"]: the drop-downs (templates/hub/_picker.html)
Choices travel in the address (?branch=…&grade=…&class=…) so «بازگشت» and links work as expected.
"""
from django.utils.http import urlencode

from .mosaic import fa, look, tile

LEVEL_EMOJI = {"دبستان": "🎒", "متوسطه": "📘", "زبان": "🌍", "آموزشگاه": "🌍", "پیش": "🧸"}


def _branch_emoji(name):
    return next((e for k, e in LEVEL_EMOJI.items() if k in name), "🏫")


def _int(v):
    return int(v) if str(v or "").isdigit() else None


def class_picker(request, classes, counts=None, allow_all=True):
    counts = counts or {}
    classes = list(classes.select_related("branch", "grade").order_by("branch_id", "grade__sort_order", "name"))
    if len(classes) <= 1:
        cls = classes[0] if classes else None
        return {"mode": "list", "cls": cls, "ids": [c.pk for c in classes], "crumbs": [], "single": True, "bar": None}
    g = request.GET
    bid, gid, cid = _int(g.get("branch")), _int(g.get("grade")), _int(g.get("class"))
    branches = {c.branch_id: c.branch for c in classes}
    bid = bid if bid in branches else None
    in_b = [c for c in classes if not bid or c.branch_id == bid]
    grades = {c.grade_id: c.grade for c in in_b}
    gid = gid if gid in grades else None
    in_g = [c for c in in_b if not gid or c.grade_id == gid]
    chosen = next((c for c in in_g if c.pk == cid), None)
    if chosen:
        bid, gid = chosen.branch_id, chosen.grade_id
    bar = {"branches": list(branches.values()) if len(branches) > 1 else [],
           "grades": sorted(grades.values(), key=lambda x: x.sort_order) if len(grades) > 1 else [],
           "classes": in_g, "b": bid, "g": gid, "c": chosen.pk if chosen else None, "allow_all": allow_all, "n": len(in_g)}
    if chosen:
        return {"mode": "list", "cls": chosen, "ids": [chosen.pk], "single": False, "crumbs": [], "bar": bar}
    if allow_all:
        return {"mode": "list", "cls": None, "ids": [c.pk for c in in_g], "single": False, "crumbs": [], "bar": bar}
    tiles = []
    for c in in_g:
        _, col = look(c.name)
        n = c.students.filter(status="active").count()
        tiles.append(tile("?" + urlencode({"class": c.pk}), f"{c.grade} {c.name}", _branch_emoji(c.branch.name), col,
                          c.branch.name if len(branches) > 1 else str(c.grade), f"{fa(n)} دانش‌آموز",
                          count=counts.get(c.pk, 0)))
    return {"mode": "pick", "tiles": tiles, "crumbs": [], "step": "کلاس", "bar": bar}
