"""Real weekly timetable of «متوسطه اول - هفده شهریور» for 1405-1406 (from the school's PDF «برنامه‌ی هفتگی
دبیرستان پرنیان متوسطه اول ۱۴۰۵-۱۴۰۶»). Idempotent: safe to run again.

  · classes: «الف» of each grade becomes «۱»; «هفتم ۲»، «هشتم ۲»، «نهم ۲»، «نهم ۳» are created (students stay where they
    are until the managers split them)
  · the weekly timetable of these 7 classes is replaced
  · «معلم-کلاس-درس» (TeachingAssignment) of these classes is rebuilt from the timetable → every دبیر sees exactly
    their own classes and subjects (report cards, homework, attendance)
  · a teacher written only by last name is matched inside the branch; «شاهین» (physical education) is ambiguous
    → left without a teacher until a manager picks one (python manage.py import_timetable_m1 --pe <staff id>)
"""
import datetime as dt

from django.core.management.base import BaseCommand
from django.db import transaction

BRANCH = 2
CLASSES = [("پایه هفتم", "۱"), ("پایه هفتم", "۲"), ("پایه هشتم", "۱"), ("پایه هشتم", "۲"),
           ("پایه نهم", "۱"), ("پایه نهم", "۲"), ("پایه نهم", "۳")]
PERIODS = [("07:45", "09:15"), ("09:30", "11:00"), ("11:15", "12:45"), ("13:00", "14:15")]
SUBJECT = {"ریاضی": "ریاضی", "ادبیات": "ادبیات فارسی", "نگارش": "نگارش", "علوم": "علوم", "زیست": "زیست و شیمی",
           "فیزیک": "فیزیک", "عربی": "عربی", "قرآن": "قرآن", "معارف": "معارف", "پیام": "پیام‌های آسمان",
           "مطالعات": "مطالعات اجتماعی", "هنر": "فرهنگ و هنر", "کار": "کار و فناوری", "تفکر": "تفکر و سبک زندگی",
           "ورزش": "تربیت بدنی", "دفاعی": "آمادگی دفاعی", "زبان": "زبان انگلیسی"}
# teacher key → staff id (branch «هفده شهریور»); None = ambiguous, see --pe
TEACHER = {"جعفری": 9, "اصلانی": 7, "عسگری": 3, "رحمتی": 43, "ابراهیمیان": 11, "حاج حیدری": 2, "علی اصغری": 5,
           "عمومی": 52, "فخاری": 4, "پیمانی": 51, "ذاکری": 6, "مسعودیان": 8, "روح الهی": 42, "شیرانی": 53,
           "شاهین": None}
# day → period → 7 cells (هفتم۱، هفتم۲، هشتم۱، هشتم۲، نهم۱، نهم۲، نهم۳); "درس/معلم", two lessons sharing a period: "+"
WEEK = {
    0: [["ریاضی/جعفری", "ادبیات/اصلانی", "ریاضی/عسگری", "علوم/رحمتی", "ریاضی/ابراهیمیان", "عربی/حاج حیدری", "مطالعات/علی اصغری"],
        ["ادبیات/اصلانی", "ریاضی/جعفری", "علوم/رحمتی", "ریاضی/عسگری", "مطالعات/علی اصغری", "ریاضی/ابراهیمیان", "عربی/حاج حیدری"],
        ["قرآن/حاج حیدری", "مطالعات/علی اصغری", "قرآن/عمومی", "ادبیات/اصلانی", "نگارش/عسگری", "دفاعی/جعفری", "ریاضی/ابراهیمیان"]],
    1: [["ریاضی/جعفری", "عربی/حاج حیدری", "هنر/فخاری", "ریاضی/عسگری", "فیزیک/پیمانی", "کار/اصلانی", "مطالعات/علی اصغری"],
        ["علوم/علی اصغری", "ریاضی/جعفری", "ریاضی/عسگری", "عربی/حاج حیدری", "هنر/فخاری", "فیزیک/پیمانی", "کار/اصلانی"],
        ["هنر/فخاری", "علوم/علی اصغری", "عربی/حاج حیدری", "کار/اصلانی", "دفاعی/جعفری", "نگارش/عسگری", "فیزیک/پیمانی"]],
    2: [["ریاضی/جعفری", "معارف/ذاکری", "ریاضی/عسگری", "هنر/فخاری", "کار/اصلانی", "زبان/مسعودیان", "ریاضی/ابراهیمیان"],
        ["نگارش/اصلانی", "زبان/مسعودیان", "مطالعات/جعفری", "ریاضی/عسگری", "ریاضی/ابراهیمیان", "پیام/ذاکری", "هنر/فخاری"],
        ["کار/اصلانی", "هنر/فخاری", "معارف/ذاکری", "زبان/مسعودیان", "ادبیات/عسگری", "ریاضی/ابراهیمیان", "دفاعی/جعفری"],
        ["زبان/مسعودیان", "کار/روح الهی", "نگارش/اصلانی", "معارف/ذاکری", "قرآن/عمومی", "هنر/فخاری", "نگارش/عسگری"]],
    3: [["علوم/علی اصغری", "ریاضی/جعفری", "ریاضی/عسگری+علوم/رحمتی", "علوم/رحمتی+ریاضی/عسگری", "عربی/حاج حیدری",
         "ریاضی/ابراهیمیان", "پیام/ذاکری"],
        ["عربی/حاج حیدری", "علوم/علی اصغری", "تفکر/جعفری", "علوم/رحمتی", "پیام/ذاکری", "ادبیات/عسگری", "ریاضی/ابراهیمیان"],
        ["معارف/ذاکری", "قرآن/حاج حیدری", "علوم/رحمتی", "قرآن/عمومی", "ریاضی/ابراهیمیان", "مطالعات/علی اصغری", "ادبیات/عسگری"]],
    4: [["ورزش/شاهین", "ورزش/شاهین", "ادبیات/اصلانی", "مطالعات/جعفری", "زبان/مسعودیان", "مطالعات/علی اصغری", "زیست/شیرانی"],
        ["تفکر/جعفری", "نگارش/اصلانی", "ورزش/شاهین", "ورزش/شاهین", "مطالعات/علی اصغری", "زیست/شیرانی", "زبان/مسعودیان"],
        ["مطالعات/علی اصغری", "تفکر/جعفری", "زبان/مسعودیان", "نگارش/اصلانی", "زیست/شیرانی", "قرآن/عمومی", "ورزش/شاهین"],
        ["علوم/علی اصغری+زبان/مسعودیان", "زبان/مسعودیان+علوم/علی اصغری", "کار/اصلانی", "تفکر/جعفری", "ورزش/شاهین",
         "ورزش/شاهین", "قرآن/عمومی"]],
}


class Command(BaseCommand):
    help = "Imports the real 1405-1406 weekly timetable of the middle school (متوسطه اول) and the teacher assignments."

    def add_arguments(self, parser):
        parser.add_argument("--pe", type=int, help="staff id of the physical-education teacher («خ شاهین»)")

    @transaction.atomic
    def handle(self, *args, **opts):
        from academics.courses import next_code
        from academics.models import Course, Grade, SchoolClass, TeachingAssignment, TimetableSlot
        from academics.years import current_code
        from core.models import Staff
        year = current_code()
        teachers = dict(TEACHER)
        if opts.get("pe"):
            teachers["شاهین"] = opts["pe"]
        staff = {k: (Staff.objects.get(pk=v) if v else None) for k, v in teachers.items()}
        classes = []
        for gname, name in CLASSES:
            g = Grade.objects.get(name=gname)
            c = SchoolClass.objects.filter(branch_id=BRANCH, grade=g, academic_year=year, name=name).first()
            if not c and name == "۱":
                c = SchoolClass.objects.filter(branch_id=BRANCH, grade=g, academic_year=year, name="الف").first()
                if c:
                    c.name = "۱"
                    c.save(update_fields=["name"])
            if not c:
                c = SchoolClass.objects.create(branch_id=BRANCH, grade=g, name=name, academic_year=year, is_active=True)
            classes.append(c)
        # «فیزیک» is taught separately in grade 9
        g9 = Grade.objects.get(name="پایه نهم")
        if not Course.objects.filter(grade=g9, name="فیزیک").exists():
            Course.objects.create(code=next_code(g9.level, g9), name="فیزیک", level=g9.level, grade=g9, sort_order=17)

        def course_for(c, subject):
            return Course.objects.filter(grade=c.grade, name=subject, is_active=True).first()

        TimetableSlot.objects.filter(school_class__in=classes).delete()
        TeachingAssignment.objects.filter(school_class__in=classes).delete()
        n = 0
        pairs = set()
        for day, periods in WEEK.items():
            for pi, cells in enumerate(periods):
                a, b = [dt.time(*map(int, x.split(":"))) for x in PERIODS[pi]]
                for c, cell in zip(classes, cells):
                    for part in cell.split("+"):
                        key, tkey = part.split("/")
                        subject = SUBJECT[key]
                        t = staff[tkey]
                        TimetableSlot.objects.create(school_class=c, weekday=day, start=a, end=b, subject=subject,
                                                     teacher=t)
                        n += 1
                        if t:
                            pairs.add((t.pk, c.pk, subject))
        for tid, cid, subject in sorted(pairs):
            c = next(x for x in classes if x.pk == cid)
            TeachingAssignment.objects.create(teacher_id=tid, school_class=c, subject=subject,
                                              course=course_for(c, subject))
            co = course_for(c, subject)
            if co:
                co.teachers.add(tid)
        self.stdout.write(f"classes: {', '.join(f'{c.grade.name} {c.name}' for c in classes)}")
        self.stdout.write(f"slots: {n}, teacher assignments: {len(pairs)}"
                          + ("" if staff["شاهین"] else "  (physical education: teacher not set, use --pe)"))
