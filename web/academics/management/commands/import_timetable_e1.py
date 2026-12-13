"""Real weekly timetable of «دبستان - شعبه مرکز» for 1405-1406 (from the school's 11 class posters «برنامه کلاسی …»).
Idempotent: safe to run again (e.g. after the managers name the homeroom teachers or change the bell times).

  · 6 periods a day, Saturday → Wednesday; the bell times are PERIODS below (one place to change them)
  · a cell with two lessons («علوم / هنر», alternating weeks) becomes two lessons in the same period
  · teacher of a lesson: ورزش / کامپیوتر / خلاقیت → the specialist (SPECIALIST); every other lesson → the class's
    homeroom teacher («معلم اصلی»); a class without a homeroom teacher keeps those lessons without a teacher
  · --homeroom "پرتو=18" "پونه=17" … sets homeroom teachers first (staff id), then rebuilds
  · «معلم-کلاس-درس» (TeachingAssignment) of these classes is rebuilt from the timetable (assignments of the demo
    staff «… نمونه» are kept, they are needed for the staff test accounts); missing courses are added to the catalog
"""
import datetime as dt

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

BRANCH = 1
PERIODS = [("07:45", "08:30"), ("08:30", "09:15"), ("09:30", "10:15"), ("10:15", "11:00"), ("11:15", "12:00"),
           ("12:00", "12:45")]
# poster word → catalog name
SUBJECT = {"فارسی": "فارسی", "ریاضی": "ریاضی", "علوم": "علوم", "قرآن": "قرآن", "هنر": "هنر", "ورزش": "ورزش",
           "هدیه": "هدیه‌های آسمان", "مطالعات": "مطالعات اجتماعی", "کامپیوتر": "کامپیوتر", "خلاقیت": "خلاقیت",
           "مهارت": "مهارت", "ریاضی پیشرفته": "ریاضی پیشرفته", "فارسی پیشرفته": "فارسی پیشرفته",
           "ریاضی مکمل": "ریاضی مکمل", "فارسی مکمل": "فارسی مکمل", "تفکر": "تفکر و پژوهش", "کار": "کار و فناوری",
           "هنر تلفیقی": "هنر تلفیقی", "نماز": "نماز"}
SPECIALIST = {"ورزش": 47, "کامپیوتر": 54, "خلاقیت": 24}      # ستاره سعیدی، مهشید قدیمی‌نژاد، آزاده عمادی
# class → 5 days (شنبه … چهارشنبه) × 6 periods; «/» = two lessons sharing the period
WEEK = {
    ("پایه اول", "پانیا"): [
        "قرآن، فارسی، فارسی، ریاضی، هنر، مهارت",
        "فارسی، فارسی، ریاضی، ریاضی پیشرفته، کامپیوتر، علوم",
        "فارسی، فارسی، ریاضی، فارسی، علوم، هنر",
        "ورزش، ورزش، فارسی، فارسی، ریاضی، قرآن",
        "فارسی، فارسی، ریاضی، فارسی پیشرفته، خلاقیت، علوم"],
    ("پایه دوم", "پریسا"): [
        "قرآن، ریاضی، کامپیوتر، فارسی، فارسی، علوم",
        "ریاضی، هنر، فارسی، فارسی، هدیه، مهارت",
        "ورزش، ورزش، فارسی، ریاضی، علوم، قرآن",
        "ریاضی، فارسی، فارسی، ریاضی، هدیه، خلاقیت",
        "ریاضی، فارسی، فارسی، هنر، قرآن، علوم"],
    ("پایه سوم", "پرتو"): [
        "کامپیوتر، ریاضی، علوم، فارسی، مطالعات، هنر",
        "ریاضی، فارسی، مهارت، فارسی، هدیه، قرآن",
        "ریاضی، فارسی، ورزش، ورزش، علوم، هنر",
        "ریاضی، خلاقیت، فارسی، فارسی، مطالعات، ریاضی پیشرفته",
        "قرآن، ریاضی، فارسی، علوم، هدیه، فارسی پیشرفته"],
    ("پایه سوم", "پوپک"): [
        "قرآن، فارسی، ریاضی پیشرفته، مهارت، علوم/هنر، هدیه",
        "فارسی، ریاضی، مطالعات، فارسی، علوم، کامپیوتر",
        "ریاضی، فارسی، ورزش، ورزش، فارسی پیشرفته، قرآن",
        "ریاضی، فارسی، ریاضی، مطالعات، علوم، هنر",
        "ریاضی، فارسی، خلاقیت، علوم، هدیه، قرآن"],
    ("پایه چهارم", "پادینا"): [
        "قرآن، ریاضی، فارسی، کامپیوتر، علوم، فارسی",
        "فارسی، ریاضی، مطالعات، فارسی، هدیه، هنر",
        "فارسی، ریاضی، علوم، فارسی، مطالعات، قرآن",
        "ریاضی، فارسی، ورزش، ورزش، مهارت، هدیه",
        "قرآن، ریاضی، علوم، مطالعات/هنر، فارسی، خلاقیت"],
    ("پایه چهارم", "پونه"): [
        "قرآن، ریاضی، فارسی، علوم، کامپیوتر، فارسی",
        "مهارت، ریاضی، فارسی، مطالعات/هنر، هدیه، فارسی",
        "فارسی، ریاضی، علوم، هدیه، مطالعات، قرآن",
        "ریاضی، فارسی، ورزش، ورزش، خلاقیت، فارسی",
        "مطالعات، ریاضی، فارسی، هنر تلفیقی، علوم، قرآن"],
    ("پایه چهارم", "پگاه"): [
        "قرآن، کامپیوتر، فارسی، ریاضی، علوم، فارسی پیشرفته",
        "ریاضی، فارسی، علوم، مطالعات/هنر، فارسی، نماز/هدیه",
        "فارسی، ریاضی، مطالعات، فارسی، قرآن، مهارت",
        "خلاقیت، ورزش، ورزش، هدیه، ریاضی، فارسی",
        "مطالعات، علوم، فارسی، هنر، ریاضی پیشرفته، قرآن"],
    ("پایه پنجم", "پویش"): [
        "فارسی، قرآن، ریاضی، مهارت، فارسی، علوم",
        "فارسی، کامپیوتر، ریاضی، فارسی، علوم، هدیه",
        "ریاضی، فارسی، مطالعات، قرآن، ورزش، ورزش",
        "فارسی، ریاضی، علوم، خلاقیت، مطالعات، قرآن",
        "ریاضی، فارسی، ریاضی، فارسی، هنر/مطالعات، هدیه"],
    ("پایه پنجم", "پژواک"): [
        "قرآن، فارسی، مطالعات، ریاضی، مهارت، هدیه",
        "کامپیوتر، ریاضی، فارسی، علوم، فارسی، قرآن",
        "فارسی، ریاضی، علوم، فارسی، ورزش، ورزش",
        "ریاضی، فارسی، مطالعات، علوم، خلاقیت، هدیه",
        "فارسی، ریاضی، فارسی، ریاضی، هنر/مطالعات، قرآن"],
    ("پایه ششم", "پیشرو"): [
        "فارسی، ریاضی، مهارت، قرآن، فارسی مکمل، تفکر",
        "قرآن، علوم، ریاضی، کامپیوتر، مطالعات، فارسی",
        "فارسی، ریاضی، علوم، ریاضی مکمل، هدیه، هنر",
        "مطالعات، علوم، ریاضی، فارسی، ورزش، ورزش",
        "خلاقیت، ریاضی، قرآن، کار، فارسی، هدیه"],
    ("پایه ششم", "پیشگام"): [
        "قرآن، هدیه، ریاضی، فارسی، تفکر، فارسی مکمل",
        "فارسی، ریاضی، کامپیوتر، علوم، ریاضی مکمل، مطالعات",
        "قرآن، علوم، ریاضی، هدیه، فارسی، هنر",
        "فارسی، ریاضی، علوم، مطالعات، ورزش، ورزش",
        "قرآن، خلاقیت، ریاضی، فارسی، کار، مهارت"],
}


def cells(row):
    out = [c.strip() for c in row.split("،")]
    if len(out) != len(PERIODS):
        raise CommandError(f"expected {len(PERIODS)} periods: {row}")
    return out


class Command(BaseCommand):
    help = "Imports the real 1405-1406 weekly timetable of the elementary school (دبستان) and the teacher assignments."

    def add_arguments(self, parser):
        parser.add_argument("--homeroom", nargs="*", default=[], help='"<class name>=<staff id>" …')

    @transaction.atomic
    def handle(self, *args, **opts):
        from academics.courses import next_code
        from academics.models import Course, Grade, SchoolClass, TeachingAssignment, TimetableSlot
        from academics.years import current_code
        from core.models import Staff
        year = current_code()
        # ---- check the table before touching anything
        for key, days in WEEK.items():
            if len(days) != 5:
                raise CommandError(f"{key}: 5 days expected")
            for row in days:
                for cell in cells(row):
                    for part in cell.split("/"):
                        if part.strip() not in SUBJECT:
                            raise CommandError(f"{key}: unknown subject «{part}»")
        classes = {}
        for gname, name in WEEK:
            c = SchoolClass.objects.filter(branch_id=BRANCH, grade__name=gname, academic_year=year, name=name).first()
            if not c:
                raise CommandError(f"class not found: {gname} {name}")
            classes[name] = c
        for item in opts["homeroom"]:
            name, _, sid = item.partition("=")
            if name.strip() not in classes or not sid.strip().isdigit():
                raise CommandError(f"--homeroom: {item}")
            c = classes[name.strip()]
            c.homeroom_teacher = Staff.objects.get(pk=int(sid))
            c.save(update_fields=["homeroom_teacher"])
        specialist = {k: Staff.objects.get(pk=v) for k, v in SPECIALIST.items()}

        course_cache = {}

        def course_for(grade, subject):
            key = (grade.pk, subject)
            if key not in course_cache:
                co = Course.objects.filter(grade=grade, name=subject).first()
                if not co:
                    co = Course.objects.create(code=next_code(grade.level, grade), name=subject, level=grade.level,
                                               grade=grade, sort_order=50)
                    self.stdout.write(f"  + course {co.code} {grade.name} {subject}")
                course_cache[key] = co
            return course_cache[key]

        cls = list(classes.values())
        TimetableSlot.objects.filter(school_class__in=cls).delete()
        TeachingAssignment.objects.filter(school_class__in=cls).exclude(teacher__extra__has_key="نمونه").delete()
        times = [tuple(dt.time(*map(int, x.split(":"))) for x in p) for p in PERIODS]
        n, pairs, busy = 0, set(), {}
        for (gname, name), days in WEEK.items():
            c = classes[name]
            for day, row in enumerate(days):
                for pi, cell in enumerate(cells(row)):
                    a, z = times[pi]
                    for part in cell.split("/"):
                        key = part.strip()
                        subject = SUBJECT[key]
                        t = specialist.get(key) or c.homeroom_teacher
                        TimetableSlot.objects.create(school_class=c, weekday=day, start=a, end=z, subject=subject,
                                                     teacher=t)
                        n += 1
                        course_for(c.grade, subject)
                        if t:
                            pairs.add((t.pk, c.pk, subject))
                            busy.setdefault((t.pk, day, pi), set()).add(f"{c.name}")
        for tid, cid, subject in sorted(pairs):
            c = next(x for x in cls if x.pk == cid)
            co = course_for(c.grade, subject)
            TeachingAssignment.objects.get_or_create(teacher_id=tid, school_class=c, subject=subject,
                                                     defaults={"course": co})
            co.teachers.add(tid)
        self.stdout.write(f"classes: {len(cls)}, lessons: {n}, teacher assignments: {len(pairs)}")
        missing = [c.name for c in cls if not c.homeroom_teacher_id]
        if missing:
            self.stdout.write("no homeroom teacher yet (their lessons have no teacher): " + "، ".join(missing))
        day_names = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه"]
        for (tid, day, pi), names in sorted(busy.items()):
            if len(names) > 1:
                self.stdout.write(f"  same time: {Staff.objects.get(pk=tid)} · {day_names[day]} زنگ {pi + 1} · "
                                  + "، ".join(sorted(names)))
