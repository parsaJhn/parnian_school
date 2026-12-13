"""Parent accounts: one login per parent (username = the parent's national code), linked to all their children.

An account exists for the father when the school has his national code AND mobile, likewise for the mother.
The parent activates it with «ثبت‌نام» (national code + mobile → SMS code → own password).
"""
from django.db import transaction

from academics.models import Student
from core.models import User
from core.validators import normalize_mobile

from .models import ParentLink


def _valid_nc(nc):
    return bool(nc) and len(nc) == 10 and nc.isdigit()


def _sides(s):
    if _valid_nc(s.father_national_code) and s.father_mobile:
        yield "father", s.father_national_code, s.father_mobile, s.father_name or "", s.last_name
    if _valid_nc(s.mother_national_code) and s.mother_mobile:
        name = (s.mother_name or "").strip()
        first, _, last = name.partition(" ")
        yield "mother", s.mother_national_code, s.mother_mobile, first or name, last or ""


@transaction.atomic
def ensure_parents(student):
    """Create / refresh the parent users of one student. Returns the parent users."""
    out = []
    for relation, nc, mobile, first, last in _sides(student):
        u = User.objects.filter(username=nc).first()
        if u and u.kind != "parent":
            # the parent is also staff (or a student record uses this code) — keep one login, add the link only
            pass
        elif not u:
            u = User(username=nc, kind="parent", first_name=first[:150], last_name=last[:150], mobile=mobile)
            u.set_unusable_password()
            u.save()
        elif u.kind == "parent":
            changed = False
            if mobile and u.mobile != mobile:
                u.mobile, changed = mobile, True
            if first and not u.first_name:
                u.first_name, changed = first[:150], True
            if changed:
                u.save()
        ParentLink.objects.get_or_create(user=u, student=student, defaults={"relation": relation})
        out.append(u)
    return out


def match_parent(nc, mobile):
    """«ثبت‌نام والدین»: the national code and mobile must belong to the same parent of an active student."""
    mobile = normalize_mobile(mobile)
    studs = Student.objects.filter(status="active").filter(
        **{"father_national_code": nc}) | Student.objects.filter(status="active", mother_national_code=nc)
    user = None
    for s in studs.distinct():
        ok = (s.father_national_code == nc and normalize_mobile(s.father_mobile) == mobile) or \
             (s.mother_national_code == nc and normalize_mobile(s.mother_mobile) == mobile)
        if ok:
            for u in ensure_parents(s):
                if u.username == nc:
                    user = u
    return user
