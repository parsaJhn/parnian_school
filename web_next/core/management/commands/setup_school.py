"""Create the reference structure and import the cleaned master data (data/master/parnian.db).

    python manage.py setup_school            # structure + import + developer account
    python manage.py setup_school --demo     # also demo users/content for trying the app (is_demo=True)

Safe to re-run: records are matched by national code / name and updated.
"""
import secrets
import sqlite3
from pathlib import Path

import jdatetime
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from academics.models import SchoolClass, Student, TeachingAssignment
from core.models import (AgeGroup, Branch, ContactLink, Grade, Level, OrgRole, RolePermission, SiteSettings, Staff,
                         StaffRole, User)
from core.permissions import DEFAULT_ROLE_PERMS
from core.validators import nc_ok

MASTER = Path(settings.BASE_DIR).parent / "data" / "master" / "parnian.db"
CRED_FILE = Path(settings.BASE_DIR) / "LOCAL_CREDENTIALS.txt"

LEVELS = [("کودکستان", "school", "مربی"), ("دبستان", "school", "آموزگار"), ("متوسطه اول", "school", "دبیر"),
          ("متوسطه دوم", "school", "دبیر"), ("آموزشگاه زبان", "language", "مدرس")]
AGE_GROUPS = ["کودک", "نوجوان", "جوان", "بزرگسال"]
WORDS = {1: "اول", 2: "دوم", 3: "سوم", 4: "چهارم", 5: "پنجم", 6: "ششم", 7: "هفتم", 8: "هشتم", 9: "نهم", 10: "دهم",
         11: "یازدهم", 12: "دوازدهم"}
BRANCHES = [("دبستان - شعبه مرکز", "school", "دخترانه", ["دبستان"]),
            ("متوسطه اول - هفده شهریور", "school", "دخترانه", ["متوسطه اول"]),
            ("آموزشگاه زبان - مرکزی", "institute", "دخترانه و پسرانه", ["آموزشگاه زبان"])]
# code, name, parent code, scope, unit, is_teacher, color
ROLES = [
    ("founder", "موسس", None, "organization", "مدیریت", False, "#1c1c1e"),
    ("general_manager", "مدیر کل", "founder", "organization", "مدیریت", False, "#5e5ce6"),
    ("branch_manager", "مدیر شعبه", "general_manager", "branch", "شعبه", False, "#0a84ff"),
    ("accountant", "حسابدار", "general_manager", "organization", "امور مالی", False, "#30d158"),
    ("auditor", "حسابرس", "general_manager", "organization", "امور مالی", False, "#248a3d"),
    ("it", "عضو تیم فناوری", "general_manager", "organization", "تیم فناوری", False, "#64d2ff"),
    ("deputy", "معاون", "branch_manager", "branch", "شعبه", False, "#bf5af2"),
    ("deputy_edu", "معاون آموزشی", "branch_manager", "branch", "شعبه", False, "#7c3aed"),
    ("deputy_cult", "معاون پرورشی", "branch_manager", "branch", "شعبه", False, "#db2777"),
    ("counselor", "مشاور", "branch_manager", "branch", "شعبه", False, "#ff6b9a"),
    ("teacher", "معلم", "branch_manager", "branch", "شعبه", True, "#ff9f0a"),
    ("coach_extra", "مربی فوق برنامه", "branch_manager", "branch", "شعبه", False, "#ffd60a"),
    ("health_coach", "مربی بهداشت", "branch_manager", "branch", "شعبه", False, "#ff453a"),
    ("purchasing", "کارپرداز", "branch_manager", "branch", "شعبه", False, "#a2845e"),
    ("service", "نیروی خدمات", "branch_manager", "branch", "شعبه", False, "#8e8e93"),
    ("office", "امور دفتری", "branch_manager", "branch", "شعبه", False, "#636366"),
    ("trainee", "کارآموز", "branch_manager", "branch", "شعبه", False, "#aeaeb2"),
]
MALE_FIRST = {"رضا", "امید", "حجت", "عزیز", "محمد", "علی", "حسین", "مهدی", "احمد", "حسن", "سعید", "مجید", "عزیز اله"}


def jdate(s):
    try:
        y, m, d = [int(p) for p in str(s).split("/")]
        return jdatetime.date(y, m, d).togregorian()
    except Exception:
        return None


class Command(BaseCommand):
    help = "Create structure, import master data, create developer account (and optional demo data)."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true")
        parser.add_argument("--no-creds-file", action="store_true", dest="no_creds_file")

    @transaction.atomic
    def handle(self, *args, demo=False, no_creds_file=False, **kw):
        self.structure()
        from finance.accounting import ensure_setup
        ensure_setup()
        if MASTER.exists():
            self.import_master()
        else:
            self.stdout.write(self.style.WARNING(f"master db not found: {MASTER}"))
        creds = [self.developer()]
        self.site()
        self.games()
        if demo:
            creds += self.demo()
        if no_creds_file:
            return
        CRED_FILE.write_text("Local test accounts (do not share; delete demo users before going live)\n\n" +
                             "\n".join(creds) + "\n", encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"done — credentials written to {CRED_FILE}"))

    # ------------------------------------------------------------------ structure
    def structure(self):
        lv = {}
        for i, (name, kind, title) in enumerate(LEVELS):
            lv[name], _ = Level.objects.update_or_create(name=name, defaults={"kind": kind, "teacher_title": title,
                                                                              "sort_order": i})
        ag = {n: AgeGroup.objects.update_or_create(name=n, defaults={"sort_order": i})[0] for i, n in enumerate(AGE_GROUPS)}
        for n in (1, 2):
            Grade.objects.update_or_create(level=lv["کودکستان"], age_group=None, number=n,
                                           defaults={"name": f"پیش‌دبستانی {n}", "sort_order": n})
        for g in range(1, 13):
            level = lv["دبستان"] if g <= 6 else lv["متوسطه اول"] if g <= 9 else lv["متوسطه دوم"]
            Grade.objects.update_or_create(level=level, age_group=None, number=g,
                                           defaults={"name": f"پایه {WORDS[g]}", "sort_order": 10 + g})
        for gi, gname in enumerate(AGE_GROUPS, start=1):
            for t in range(1, 21):
                Grade.objects.update_or_create(level=lv["آموزشگاه زبان"], age_group=ag[gname], number=t,
                                               defaults={"name": f"{gname} - ترم {t}", "sort_order": 100 + gi * 100 + t})
        for name, kind, gender, levels in BRANCHES:
            b, _ = Branch.objects.update_or_create(name=name, defaults={"kind": kind, "gender": gender})
            b.levels.set([lv[l] for l in levels])
        roles = {}
        for i, (code, name, parent, scope, unit, is_teacher, color) in enumerate(ROLES):
            roles[code], _ = OrgRole.objects.update_or_create(code=code, defaults={
                "name": name, "scope": scope, "unit": unit, "is_teacher": is_teacher, "color": color, "sort_order": i,
                "parent": roles.get(parent)})
            if not RolePermission.objects.filter(role=roles[code]).exists():
                RolePermission.objects.bulk_create([RolePermission(role=roles[code], code=c)
                                                    for c in DEFAULT_ROLE_PERMS.get(code, [])])
        self.stdout.write("structure ok")

    # ------------------------------------------------------------------ import
    def import_master(self):
        con = sqlite3.connect(MASTER)
        con.row_factory = sqlite3.Row
        branch_by_old = {1: Branch.objects.get(name=BRANCHES[0][0]), 2: Branch.objects.get(name=BRANCHES[1][0]),
                         3: Branch.objects.get(name=BRANCHES[2][0])}
        grade_by_no = {g.number: g for g in Grade.objects.filter(age_group__isnull=True, level__kind="school")
                       .exclude(level__name="کودکستان")}
        role_by_name = {r.name: r for r in OrgRole.objects.all()}
        old_role_name = {r["role_id"]: r["name"] for r in con.execute("select role_id, name from org_roles")}
        # classes
        cls = {}
        for r in con.execute("select * from classes"):
            c, _ = SchoolClass.objects.update_or_create(branch=branch_by_old[r["branch_id"]], grade=grade_by_no[r["grade_id"]],
                                                        name=r["name"], academic_year=r["academic_year"])
            cls[r["class_id"]] = c
        # staff
        n_staff = 0
        for r in con.execute("select * from staff"):
            nc = r["national_code"]
            if not nc or not nc_ok(nc):
                continue
            first = r["first_name"] or ""
            s, _ = Staff.objects.update_or_create(national_code=nc, defaults=dict(
                first_name=first, last_name=r["last_name"] or "", father_name=r["father_name"] or "",
                gender="M" if first in MALE_FIRST else "F", birth_date=jdate(r["birth_date"]),
                birth_place=r["birth_place"] or "", education=r["education"] or "",
                field_of_study=r["field_of_study"] or "", marital_status=r["marital_status"] or "",
                children=int(r["children"]) if r["children"] not in (None, "") else None,
                experience_years=int(r["experience_years"]) if r["experience_years"] not in (None, "") else None,
                mobile=r["mobile"] or "", address=r["address"] or "", postal_code=(r["postal_code"] or "")[:10],
                iban=r["iban"] or "", bank_name=r["bank_name"] or "",
                extra={"سمت در فایل اکسل": r["position_raw"] or ""}))
            StaffRole.objects.filter(staff=s).delete()
            for sr in con.execute("select * from staff_roles where staff_id=?", (r["staff_id"],)):
                role = role_by_name[old_role_name[sr["role_id"]]]
                StaffRole.objects.create(staff=s, role=role, branch=branch_by_old.get(sr["branch_id"]),
                                         teacher_type=sr["teacher_type"] or "", subject=sr["subject"] or "",
                                         is_primary=bool(sr["is_primary"]))
                g = sr["teaching_grade_id"]
                if g:      # elementary teacher of a grade with exactly one class → homeroom teacher
                    cands = [c for c in cls.values() if c.grade.number == g and c.branch == branch_by_old.get(sr["branch_id"])]
                    if len(cands) == 1 and not cands[0].homeroom_teacher_id:
                        cands[0].homeroom_teacher = s
                        cands[0].save(update_fields=["homeroom_teacher"])
                        TeachingAssignment.objects.get_or_create(teacher=s, school_class=cands[0], subject="")
            self._user_for_staff(s)
            n_staff += 1
        # students
        n_st = 0
        for r in con.execute("select * from students"):
            nc = r["national_code"] if r["national_code_status"] == "ok" else None
            key = dict(national_code=nc) if nc else dict(first_name=r["first_name"], last_name=r["last_name"] or "",
                                                         father_name=r["father_name"] or "")
            defaults = dict(
                first_name=r["first_name"], last_name=r["last_name"] or "", father_name=r["father_name"] or "",
                gender="F", birth_date=jdate(r["birth_date"]), branch=branch_by_old[r["branch_id"]],
                grade=grade_by_no[r["grade"]], school_class=cls.get(r["class_id"]),
                father_national_code=r["father_national_code"] or "", father_mobile=r["father_mobile"] or "",
                father_job=r["father_job"] or "", father_education=r["father_education"] or "",
                mother_name=r["mother_name"] or "", mother_national_code=r["mother_national_code"] or "",
                mother_mobile=r["mother_mobile"] or "", mother_job=r["mother_job"] or "",
                mother_education=r["mother_education"] or "", home_phone=r["home_phone"] or "",
                address=r["address"] or "", postal_code=r["postal_code"] or "", family_key=r["family_key"] or "",
                source=r["source"] or "")
            s, _ = Student.objects.update_or_create(**key, defaults=defaults)
            if nc:
                self._user_for_student(s)
            n_st += 1
        self.stdout.write(f"imported {n_staff} staff, {n_st} students, {len(cls)} classes")

    def _user_for_staff(self, s):
        u = User.objects.filter(username=s.national_code).first() or User(username=s.national_code)
        u.first_name, u.last_name, u.kind, u.mobile, u.birth_date = s.first_name, s.last_name, "staff", s.mobile, s.birth_date
        if not u.pk:
            u.set_unusable_password()
        u.save()
        if s.user_id != u.pk:
            s.user = u
            s.save(update_fields=["user"])

    def _user_for_student(self, s):
        u = User.objects.filter(username=s.national_code).first() or User(username=s.national_code)
        u.first_name, u.last_name, u.kind, u.birth_date = s.first_name, s.last_name, "student", s.birth_date
        if not u.pk:
            u.set_unusable_password()
        u.save()
        if s.user_id != u.pk:
            s.user = u
            s.save(update_fields=["user"])

    # ------------------------------------------------------------------ accounts & content
    def developer(self):
        u = User.objects.filter(username="developer").first()
        pw = secrets.token_urlsafe(10)
        if not u:
            u = User.objects.create_superuser("developer", password=pw, first_name="برنامه‌نویس", last_name="")
        else:
            u.set_password(pw)
            u.save()
        return f"Developer (full access): username=developer  password={pw}"

    def site(self):
        s = SiteSettings.get()
        if not s.address:
            s.address = "اصفهان، خمینی‌شهر (آدرس دقیق را از «تنظیمات» وارد کنید)"
            s.save()
        if not ContactLink.objects.exists():
            for i, (k, t) in enumerate([("whatsapp", "واتساپ"), ("eitaa", "کانال ایتا"), ("instagram", "اینستاگرام")]):
                ContactLink.objects.create(kind=k, title=t, url="#", sort_order=i)

    def games(self):
        from games.models import Game
        Game.objects.update_or_create(slug="math-race", defaults={
            "title": "مسابقه‌ی حساب", "subject": "ریاضی", "color": "#ff9f0a",
            "description": "در ۶۰ ثانیه هر چند جمع و تفریق که می‌توانی درست جواب بده!"})
        Game.objects.update_or_create(slug="word-match", defaults={
            "title": "جفت کلمه‌ها", "subject": "زبان انگلیسی", "color": "#5e5ce6",
            "description": "کلمه‌ی انگلیسی را به معنی فارسی‌اش وصل کن."})

    def demo(self):
        """Clearly fake people (is_demo=True) to try every screen without touching real accounts."""
        from academics.models import GradeEntry, Homework, HomeworkSubmission, OnlineClass, TimetableSlot
        from core.models import Task
        creds = []
        b1 = Branch.objects.get(name=BRANCHES[0][0])
        cls = SchoolClass.objects.filter(branch=b1, grade__number=1).first()

        def person(nc, first, last, role_code, branch, mobile):
            s, _ = Staff.objects.update_or_create(national_code=nc, defaults=dict(
                first_name=first, last_name=last, gender="F", mobile=mobile, extra={"نمونه": "بله"}))
            StaffRole.objects.filter(staff=s).delete()
            role = OrgRole.objects.get(code=role_code)
            StaffRole.objects.create(staff=s, role=role, branch=branch if role.scope == "branch" else None,
                                     teacher_type="آموزگار" if role.is_teacher else "")
            self._user_for_staff(s)
            u = s.user
            pw = secrets.token_urlsafe(8)
            u.set_password(pw)
            u.is_demo = True
            u.save()
            creds.append(f"{role.name} (نمونه): username={nc}  password={pw}")
            return s

        founder = person("0000000019", "موسس", "نمونه", "founder", None, "09120000001")
        manager = person("0000000027", "مدیر", "نمونه", "branch_manager", b1, "09120000002")
        teacher = person("0000000035", "آموزگار", "نمونه", "teacher", b1, "09120000003")
        person("0000000043", "حسابدار", "نمونه", "accountant", None, "09120000004")
        person("0000000051", "مشاور", "نمونه", "counselor", b1, "09120000005")
        TeachingAssignment.objects.get_or_create(teacher=teacher, school_class=cls, subject="")
        st, _ = Student.objects.update_or_create(national_code="0000000078", defaults=dict(
            first_name="دانش‌آموز", last_name="نمونه", father_name="نمونه", branch=b1, grade=cls.grade,
            school_class=cls, father_mobile="09120000009", birth_date=timezone.localdate(), source="demo"))
        self._user_for_student(st)
        u = st.user
        pw = secrets.token_urlsafe(8)
        u.set_password(pw)
        u.is_demo = True
        u.save()
        creds.append(f"دانش‌آموز (نمونه): username=0000000078  password={pw}")
        tu = teacher.user
        today = timezone.localdate()
        if not TimetableSlot.objects.filter(school_class=cls).exists():
            import datetime as dt
            for wd in range(5):
                TimetableSlot.objects.create(school_class=cls, weekday=wd, start=dt.time(8), end=dt.time(9, 30),
                                             subject=["فارسی", "ریاضی", "علوم", "قرآن", "هنر"][wd], teacher=teacher)
                TimetableSlot.objects.create(school_class=cls, weekday=wd, start=dt.time(10), end=dt.time(11, 30),
                                             subject=["ریاضی", "فارسی", "ورزش", "نگارش", "زبان"][wd], teacher=teacher)
        if not Homework.objects.filter(created_by=tu).exists():
            hw = Homework.objects.create(school_class=cls, subject="ریاضی", title="تمرین صفحه‌ی ۲۴", created_by=tu,
                                         description="سؤال‌های ۱ تا ۵ را در دفتر حل کن.",
                                         due_date=today + timezone.timedelta(days=2))
            HomeworkSubmission.objects.create(homework=hw, student=st)
            GradeEntry.objects.create(student=st, school_class=cls, subject="ریاضی", title="پرسش کلاسی",
                                      descriptive="خیلی خوب", score=None, teacher=tu, batch="demo-pursesh")
            OnlineClass.objects.create(school_class=cls, title="کلاس آنلاین علوم", created_by=tu,
                                       starts_at=timezone.now() + timezone.timedelta(days=1, hours=2),
                                       link="https://example.com/class")
            Task.objects.create(title="ارسال لیست حضور هفته", assigned_by=manager.user, assignee=tu,
                                due_date=today + timezone.timedelta(days=1), priority="high")
            from core.tiles import notify
            notify(st.user, "homework", "تکلیف جدید: تمرین صفحه‌ی ۲۴")
            notify(st.user, "grades", "نمره‌ی جدید: ریاضی")
            notify(tu, "tasks", "کار جدید: ارسال لیست حضور هفته")
        return creds
