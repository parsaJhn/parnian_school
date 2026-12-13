"""Everything LIMS exported (data/raw/lims/2026-11-26) into its place in the app. Safe to re-run.

  01 users + 03 contacts  → fill empty fields of existing students (father, mobiles, home phone), by national code
                            first, then by unique full name
  05 classes (181)        → language-institute classes of every term (current term active, older inactive)
  06 registrations (3,385)→ enrolment history (ClassEnrollment); learners with a language-class registration who are
                            not in the app yet become students of the language branch (active if in the current
                            term, otherwise inactive) with their LIMS national code / phones
  teachers of 05          → linked to existing staff by name (name kept on the class otherwise)
  08 journal (51,380), 09 cheques (3,547), 10 discounts (600) → ArchiveRecord (read-only history + reports)
"""
import re
from collections import defaultdict

import pandas as pd
from django.core.management.base import BaseCommand
from django.db import transaction

from academics.models import ClassEnrollment, SchoolClass, Student, TeachingAssignment
from core.jalali import parse_jalali
from core.models import AgeGroup, Branch, Grade, Staff
from core.validators import nc_ok, normalize_mobile
from finance.models import ArchiveRecord

from .complete_classes import CURRENT_ROWS, CURRENT_TERM, LIMS, key

TEEN = re.compile(r"advance|mastery|pre.?inter|inter|upper|dreamer|ielts", re.I)


def s(v):
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) or str(v) == "nan" else str(v).strip()


def num(v):
    t = re.sub(r"[^\d-]", "", s(v))
    return int(t) if t not in ("", "-") else 0


def nc10(v):
    t = re.sub(r"\D", "", s(v).split(".")[0])
    return t.zfill(10) if t else ""


class Command(BaseCommand):
    help = "Imports every LIMS export into students, classes, enrolments and the finance archive"

    def handle(self, *a, **kw):
        self.branch = Branch.objects.get(name="آموزشگاه زبان - مرکزی")
        with transaction.atomic():
            self.people()
            self.classes()
            self.registrations()
        with transaction.atomic():
            self.archive()

    # ------------------------------------------------------------------ people & contacts
    def people(self):
        users = pd.read_excel(LIMS / "01_users_all.xlsx", header=None, dtype=str)
        contacts = pd.read_excel(LIMS / "03_contacts_all.xlsx", header=None, dtype=str).iloc[1:]
        self.users_by_name = defaultdict(list)
        self.users_by_nc = {}
        for _, u in users.iterrows():
            rec = {"name": s(u[6]), "father": s(u[4]), "nc": nc10(u[5]), "mobile": normalize_mobile(s(u[3])),
                   "registered": s(u[1])}
            self.users_by_name[key(rec["name"])].append(rec)
            if nc_ok(rec["nc"]):
                self.users_by_nc[rec["nc"]] = rec
        self.phones = defaultdict(dict)
        for _, c in contacts.iterrows():
            kind, val, nm = s(c[2]), s(c[1]), key(c[4])
            field = {"تلفن همراه پدر": "father", "تلفن همراه مادر": "mother", "تلفن همراه": "own",
                     "تلفن منزل": "home"}.get(kind)
            if field and val:
                self.phones[nm].setdefault(field, normalize_mobile(val) if field != "home" else re.sub(r"\D", "", val))
        filled = 0
        for st in Student.objects.all():
            rec = self.users_by_nc.get(st.national_code or "")
            if rec is None:
                cands = self.users_by_name.get(key(st.full_name), [])
                rec = cands[0] if len(cands) == 1 else None
            ph = self.phones.get(key(st.full_name), {})
            changes = {}
            if rec and not st.father_name and rec["father"]:
                changes["father_name"] = rec["father"][:60]
            if rec and not st.national_code and nc_ok(rec["nc"]) and \
                    not Student.objects.filter(national_code=rec["nc"]).exists():
                changes["national_code"] = rec["nc"]
            if not st.father_mobile and len(ph.get("father", "")) == 11:
                changes["father_mobile"] = ph["father"]
            if not st.mother_mobile and len(ph.get("mother", "")) == 11:
                changes["mother_mobile"] = ph["mother"]
            if not st.home_phone and 8 <= len(ph.get("home", "")) <= 11:
                changes["home_phone"] = ph["home"]
            if not st.father_mobile and not st.mother_mobile and "father_mobile" not in changes:
                own = ph.get("own") or (rec or {}).get("mobile", "")
                if len(own) == 11:
                    changes["father_mobile"] = own
            if changes:
                Student.objects.filter(pk=st.pk).update(**changes)
                filled += 1
        self.stdout.write(f"people: {len(users)} LIMS users · {filled} students completed")

    # ------------------------------------------------------------------ classes
    def grade_for(self, title):
        group = "نوجوان" if TEEN.search(title) else "کودک"
        ag = AgeGroup.objects.filter(name=group).first() or AgeGroup.objects.get(name="کودک")
        n = int(m.group(1)) if (m := re.search(r"(\d+)", title)) else 1
        return Grade.objects.filter(level__name="آموزشگاه زبان", age_group=ag, number=min(max(n, 1), 20)).first() or \
            Grade.objects.filter(level__name="آموزشگاه زبان").first()

    def classes(self):
        df = pd.read_excel(LIMS / "05_classes_all_terms.xlsx", header=None, dtype=str)
        staff = {key(x.full_name): x for x in Staff.objects.all()}
        self.class_by_tt = defaultdict(list)            # (title, teacher) -> [class, newest first]
        made = 0
        for _, r in df.iterrows():
            code, title, teacher, term = s(r[13]), s(r[12]), s(r[11]), s(r[8])
            current = CURRENT_TERM.replace("ترم ", "") in term
            c = SchoolClass.objects.filter(branch=self.branch, name=f"{title} ({code})").first()
            enrolled = re.findall(r"\d+", s(r[5]))
            defaults = {"grade": self.grade_for(title), "term": term, "external_code": code, "teacher_name": teacher,
                        "starts_on": s(r[3]), "ends_on": s(r[2]), "is_active": current,
                        "capacity": int(enrolled[-1]) if enrolled else None,
                        "academic_year": "1405-1406" if current else "", "room": f"{s(r[10])} · {s(r[6])}"}
            if c is None:
                c = SchoolClass.objects.create(branch=self.branch, name=f"{title} ({code})", **defaults)
                made += 1
            else:
                for k, v in defaults.items():
                    if k != "grade":
                        setattr(c, k, v)
                c.save()
            t = staff.get(key(teacher))
            if t and not c.homeroom_teacher_id:
                c.homeroom_teacher = t
                c.save(update_fields=["homeroom_teacher"])
                TeachingAssignment.objects.get_or_create(teacher=t, school_class=c, subject="زبان انگلیسی")
            self.class_by_tt[(key(title), key(teacher))].append(c)
        self.stdout.write(f"classes: {len(df)} in LIMS · {made} new")

    # ------------------------------------------------------------------ registrations
    def registrations(self):
        df = pd.read_excel(LIMS / "06_class_registrations_report.xlsx", header=None, dtype=str)
        ClassEnrollment.objects.filter(source="LIMS").delete()
        by_name = defaultdict(list)
        for st in Student.objects.all():
            by_name[key(st.full_name)].append(st)
        new = linked = 0
        rows, seen = [], set()
        for i, r in df.iterrows():
            name, mobile, title, teacher = s(r[6]), normalize_mobile(s(r[5])), s(r[4]), s(r[3])
            if not name:
                continue
            cands = self.class_by_tt.get((key(title), key(teacher)), [])
            current = i < CURRENT_ROWS
            cls = None
            if cands:
                cls = cands[0] if current else (next((c for c in cands if not c.is_active), cands[-1]))
            st = None
            hits = by_name.get(key(name), [])
            if len(hits) == 1:
                st = hits[0]
            elif hits:
                st = next((h for h in hits if mobile and mobile in (h.father_mobile, h.mother_mobile)), None) or \
                    next((h for h in hits if h.source == "LIMS (سابقه)"), None)      # one record per learner
            if st is None and cls is not None:                       # language learner not yet in the app
                users = self.users_by_name.get(key(name), [])
                u = users[0] if len(users) == 1 else None
                nc = u["nc"] if u and nc_ok(u["nc"]) and not Student.objects.filter(national_code=u["nc"]).exists() else None
                ph = self.phones.get(key(name), {})
                first, _, last = name.partition(" ")
                st = Student.objects.create(
                    first_name=first[:60], last_name=(last or "-")[:80], national_code=nc, branch=self.branch,
                    grade=cls.grade, school_class=cls if current else None, status="active" if current else "inactive",
                    father_name=(u or {}).get("father", "")[:60],
                    father_mobile=ph.get("father") or mobile or ph.get("own", ""), mother_mobile=ph.get("mother", ""),
                    home_phone=ph.get("home", "")[:11], source="LIMS (سابقه)")
                by_name[key(name)].append(st)
                new += 1
            if st is None or (cls is not None and (st.pk, cls.pk) in seen):
                continue
            if cls is not None:
                seen.add((st.pk, cls.pk))
            rows.append(ClassEnrollment(student=st, school_class=cls, class_title=title[:80], teacher_name=teacher[:80],
                                        term=cls.term if cls else "", status=s(r[2])[:40],
                                        financial_status=s(r[1])[:60]))
            linked += 1
        ClassEnrollment.objects.bulk_create(rows)
        self.stdout.write(f"registrations: {len(df)} · enrolments {linked} · new learners {new}")

    # ------------------------------------------------------------------ archive
    def archive(self):
        ArchiveRecord.objects.filter(source="LIMS").delete()
        recs = []
        j = pd.read_excel(LIMS / "08_journal_1390_to_1405.xlsx", header=None, dtype=str)
        for _, r in j.iterrows():
            recs.append(ArchiveRecord(kind="journal", jdate=s(r[6]), date=parse_jalali(s(r[6])), doc_no=s(r[5]),
                                      account=s(r[4])[:120], detail=s(r[3])[:120], debit=num(r[1]), credit=num(r[2])))
        c = pd.read_excel(LIMS / "09_cheques_report.xlsx", header=None, dtype=str)
        for _, r in c.iterrows():
            if not s(r[1]) or not s(r[6]):
                continue
            recs.append(ArchiveRecord(kind="cheque", jdate=s(r[6]), date=parse_jalali(s(r[6])),
                                      doc_no=s(r[9]).split(".")[0], detail=s(r[7])[:120], account=s(r[4])[:120],
                                      amount=int(float(s(r[3]) or 0)), status=s(r[1])[:40],
                                      description="LIMS: وضعیت چک‌ها در LIMS به‌روز نشده است"))
        d = pd.read_excel(LIMS / "10_discounts_per_person.xlsx", header=None, dtype=str)
        for _, r in d.iterrows():
            recs.append(ArchiveRecord(kind="discount", jdate=s(r[1]), date=parse_jalali(s(r[1])), detail=s(r[7])[:120],
                                      account=s(r[6])[:120], description=f"{s(r[5])} · {s(r[4])}"[:200],
                                      amount=num(r[2]), status=s(r[3])[:40]))
        ArchiveRecord.objects.bulk_create(recs, batch_size=2000)
        self.stdout.write(f"archive: {sum(r.kind == 'journal' for r in recs)} journal lines · "
                          f"{sum(r.kind == 'cheque' for r in recs)} cheques · {sum(r.kind == 'discount' for r in recs)} discounts")
