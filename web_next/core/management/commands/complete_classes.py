"""Create the missing classes:
  * متوسطه اول: one class «الف» per grade (7, 8, 9), all students of that grade in it, every دبیر of the branch
    assigned to the three classes with their subject (owner can split/rename later);
  * آموزشگاه زبان: the current-term (پاییز ۱۴۰۵) LIMS classes with their teachers and learners.
Sources: data/raw/lims/<date>/05_classes_all_terms.xlsx, 06_class_registrations_report.xlsx (newest first; the
first 67 rows are exactly the current term, as shown by LIMS' own term filter), 01_users_all.xlsx, 03_contacts_all.xlsx.
Safe to re-run.
"""
import re
from pathlib import Path

import pandas as pd
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from academics.models import SchoolClass, Student, TeachingAssignment
from core.models import AgeGroup, Branch, Grade, Staff
from core.validators import nc_ok, normalize_mobile

LIMS = Path(settings.BASE_DIR).parent / "data" / "raw" / "lims" / "2026-11-26"
CURRENT_TERM = "ترم پاییز 1405"
CURRENT_ROWS = 67


def key(s):
    s = str(s or "").replace("ي", "ی").replace("ك", "ک").replace("‌", "")
    return re.sub(r"\s+", "", s)


class Command(BaseCommand):
    help = "Create middle-school and current language-institute classes."

    @transaction.atomic
    def handle(self, *a, **kw):
        self.middle()
        if LIMS.exists():
            self.language()
        else:
            self.stdout.write(self.style.WARNING(f"LIMS export not found: {LIMS}"))

    def middle(self):
        b = Branch.objects.get(name="متوسطه اول - هفده شهریور")
        teachers = Staff.objects.filter(roles__branch=b, roles__role__is_teacher=True).distinct()
        made = 0
        for g in Grade.objects.filter(level__name="متوسطه اول"):
            c, created = SchoolClass.objects.get_or_create(branch=b, grade=g, name="الف")
            made += created
            Student.objects.filter(branch=b, grade=g, school_class__isnull=True).update(school_class=c)
            for t in teachers:
                subj = next((r.subject for r in t.roles.all() if r.branch_id == b.pk), "")
                TeachingAssignment.objects.get_or_create(teacher=t, school_class=c, subject=subj or "")
        self.stdout.write(f"middle school: {made} new classes, teachers linked: {teachers.count()}")

    def language(self):
        b = Branch.objects.get(name="آموزشگاه زبان - مرکزی")
        kids = AgeGroup.objects.get(name="کودک")
        classes = pd.read_excel(LIMS / "05_classes_all_terms.xlsx", header=None, dtype=str)
        cur = classes[classes[8].fillna("").str.contains(CURRENT_TERM.replace("ترم ", ""))]
        staff_by_name = {key(s.full_name): s for s in Staff.objects.filter(roles__branch=b).distinct()}
        by_title_teacher = {}
        for _, r in cur.iterrows():
            title, teacher, code = r[12].strip(), r[11].strip(), r[13]
            num = int(m.group(1)) if (m := re.search(r"(\d+)", title)) else 1
            grade = Grade.objects.get(level__name="آموزشگاه زبان", age_group=kids, number=min(max(num, 1), 20))
            c, _ = SchoolClass.objects.update_or_create(
                branch=b, name=f"{title} ({code})", academic_year="1405-1406",
                defaults={"grade": grade, "capacity": int(re.findall(r"\d+", r[5])[-1]) if r[5] else None,
                          "room": f"LIMS {code} · {r[6]} · {r[3]} تا {r[2]}"})
            t = staff_by_name.get(key(teacher))
            if t:
                c.homeroom_teacher = t
                c.save(update_fields=["homeroom_teacher"])
                TeachingAssignment.objects.get_or_create(teacher=t, school_class=c, subject="زبان انگلیسی")
            by_title_teacher[(key(title), key(teacher))] = (c, r[6])
        # learners
        regs = pd.read_excel(LIMS / "06_class_registrations_report.xlsx", header=None, dtype=str).head(CURRENT_ROWS)
        users = pd.read_excel(LIMS / "01_users_all.xlsx", header=None, dtype=str)
        contacts = pd.read_excel(LIMS / "03_contacts_all.xlsx", header=None, dtype=str).iloc[1:]
        by_name = {}
        for _, u in users.iterrows():
            by_name.setdefault(key(u[6]), []).append(u)
        parent_mob = {}
        for _, c in contacts.iterrows():
            if str(c[2]).startswith("تلفن همراه پدر"):
                parent_mob.setdefault(key(c[4]), {})["father"] = normalize_mobile(c[1])
            elif str(c[2]).startswith("تلفن همراه مادر"):
                parent_mob.setdefault(key(c[4]), {})["mother"] = normalize_mobile(c[1])
        n_new = n_skip = 0
        for _, r in regs.iterrows():
            status = str(r[2])
            if "قطعی" not in status:
                n_skip += 1
                continue
            hit = by_title_teacher.get((key(r[4]), key(r[3])))
            if not hit:
                n_skip += 1
                continue
            cls, gender_txt = hit
            name = str(r[6]).strip()
            first, _, last = name.partition(" ")
            cands = by_name.get(key(name), [])
            u = cands[0] if len(cands) == 1 else None
            nc = (u[5] or "").strip() if u is not None and isinstance(u[5], str) else ""
            nc = nc if nc_ok(nc) else None
            pm = parent_mob.get(key(name), {})
            own = normalize_mobile(r[5]) if isinstance(r[5], str) else ""
            gender = "M" if gender_txt == "پسران" else "F"
            lookup = {"national_code": nc} if nc else {"first_name": first, "last_name": last, "branch": b}
            other = Student.objects.filter(**lookup).exclude(branch=b).first()
            if other:                                   # a school student who also takes English: keep his school
                from academics.models import ClassEnrollment
                ClassEnrollment.objects.get_or_create(student=other, school_class=cls, defaults={
                    "class_title": cls.name, "term": CURRENT_TERM, "status": status})
                continue
            st, created = Student.objects.update_or_create(**lookup, defaults=dict(
                first_name=first, last_name=last, branch=b, grade=cls.grade, school_class=cls, status="active",
                father_name=(u[4] if u is not None and isinstance(u[4], str) else ""), gender=gender,
                father_mobile=pm.get("father") or own, mother_mobile=pm.get("mother", ""),
                source=f"LIMS {CURRENT_TERM}"))
            if nc:
                from academics.views import ensure_student_user
                ensure_student_user(st)
            n_new += created
        self.stdout.write(f"language institute: {len(by_title_teacher)} classes, {n_new} new learners, {n_skip} rows skipped")
