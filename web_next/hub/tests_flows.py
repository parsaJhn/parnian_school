"""End-to-end flows as the people use them: a teacher makes an exam → the student gets it and answers → the teacher
sees «N answers waiting» and grades → the grade sits in its report-card cell; the whole-class gradebook is editable."""
import datetime as dt

import jdatetime
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import GradeEntry, Quiz, QuizAttempt, SchoolClass, Student
from core.models import User


class FlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)
        call_command("complete_classes", verbosity=0)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def as_(self, nc):
        u = User.objects.get(username=nc)
        self.client.force_login(u)
        return u

    def ok(self, name, *args, **params):
        r = self.client.get(reverse(name, args=args), params)
        self.assertEqual(r.status_code, 200, name)
        return r

    @staticmethod
    def dates(minutes_before=5, hours_after=1):
        now = timezone.localtime()
        start, end = now - dt.timedelta(minutes=minutes_before), now + dt.timedelta(hours=hours_after)
        js, je = jdatetime.date.fromgregorian(date=start.date()), jdatetime.date.fromgregorian(date=end.date())
        return {"open_date_0": js.day, "open_date_1": js.month, "open_date_2": js.year, "open_time": start.strftime("%H:%M"),
                "close_date_0": je.day, "close_date_1": je.month, "close_date_2": je.year, "close_time": end.strftime("%H:%M")}

    def test_exam_round_trip_with_waiting_counter(self):
        teacher = self.as_("0000000035")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        data = {"kind": "essay", "category": "term1", "max_score": 20, "title": "تشریحی جغرافی", "subject": "علوم",
                "duration_minutes": 30, "school_class": c.pk, **self.dates(),
                "q-0-text": "باران چگونه تشکیل می‌شود؟", "q-0-points": "4"}
        self.assertEqual(self.client.post(reverse("academics:quiz_new"), data).status_code, 302)
        quiz = Quiz.objects.get(title="تشریحی جغرافی")
        q = quiz.questions.get()
        # the student gets it: notified + on «آزمون‌های من»
        self.as_("0000000078")
        self.assertContains(self.ok("academics:my_quizzes"), "تشریحی جغرافی")
        self.client.post(reverse("academics:quiz_take", args=[quiz.pk]), {f"t{q.pk}": "از تبخیر و میعان"})
        att = QuizAttempt.objects.get(quiz=quiz, student__national_code="0000000078")
        self.assertIsNotNone(att.submitted_at)
        # the teacher sees «1 answer waiting» while the exam is still open: tile badge, exams folder, grading
        self.as_("0000000035")
        from hub.launcher import badges
        from hub.views_exams import to_grade
        self.assertEqual(to_grade(teacher), 1)
        self.assertGreaterEqual(badges(teacher).get("exams", 0), 1)
        self.assertContains(self.ok("hub:exams"), "پاسخ منتظر تصحیح")
        self.assertContains(self.ok("hub:quizzes"), "پاسخ منتظر تصحیح")
        self.ok("hub:grading_quiz", quiz.pk)
        # grading → the grade sits in its report-card cell (term1, cell 1) and the counter is empty again
        self.client.post(reverse("academics:quiz_grade", args=[quiz.pk, att.pk]), {f"s{q.pk}": "3"})
        self.assertEqual(to_grade(teacher), 0)
        g = GradeEntry.objects.get(quiz=quiz)
        self.assertEqual((g.category, g.subject, g.col, float(g.score)), ("term1", "علوم", 1, 15.0))
        r = self.ok("hub:report_class", c.pk, cat="term1", subject="علوم")
        self.assertContains(r, 'value="15"')
        # after «اعلام نمره» the student sees it in the report card
        self.client.post(reverse("academics:quiz_results", args=[quiz.pk]), {"publish": "1"})
        self.as_("0000000078")
        self.assertContains(self.ok("hub:my_report", t="term1"), "۱۵")

    def test_whole_class_gradebook_is_editable(self):
        self.as_("0000000035")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        r = self.ok("hub:report_class", c.pk, cat="term1", subject="*")
        subjects = r.context["subjects"]
        students = [m["s"] for m in r.context["matrix"]]
        self.assertTrue(len(subjects) >= 1 and students)
        self.assertContains(r, f'name="m-0-{students[0].pk}"')
        s1 = students[0]
        post = {"col": 1, f"m-0-{s1.pk}": "۱۸٫۵"}
        if len(subjects) > 1:
            post[f"m-1-{s1.pk}"] = "خیلی خوب"
        if len(students) > 1:
            post[f"m-0-{students[1].pk}"] = "۲۵"            # out of range → refused with a message
        r = self.client.post(reverse("hub:report_class", args=[c.pk]) + "?cat=term1&subject=*", post, follow=True)
        self.assertContains(r, "نمره‌ی درستی نیست") if len(students) > 1 else None
        e = GradeEntry.objects.get(student=s1, school_class=c, subject=subjects[0], category="term1")
        self.assertEqual((e.col, float(e.score)), (1, 18.5))
        if len(subjects) > 1:
            self.assertEqual(GradeEntry.objects.get(student=s1, subject=subjects[1], category="term1").descriptive,
                             "خیلی خوب")
        # a saved half-year grade is changed only by a manager
        self.client.post(reverse("hub:report_class", args=[c.pk]) + "?cat=term1&subject=*",
                         {"col": 1, f"m-0-{s1.pk}": "10"})
        e.refresh_from_db()
        self.assertEqual(float(e.score), 18.5)
        # classwork in the matrix = a new grade for each filled cell
        before = GradeEntry.objects.filter(school_class=c, subject=subjects[0], category="classwork").count()
        self.client.post(reverse("hub:report_class", args=[c.pk]) + "?cat=classwork&subject=*",
                         {f"m-0-{s1.pk}": "17", f"m-0-{students[-1].pk}": ""})
        self.assertEqual(GradeEntry.objects.filter(school_class=c, subject=subjects[0], category="classwork").count(), before + 1)
        # the student and the student's report
        self.ok("hub:report_student", s1.pk, t="term1")

    def test_student_home_shows_today(self):
        """the student's home: today's lessons, the open exams and the homework not done — one tap each"""
        from academics.models import Homework, HomeworkSubmission
        st = Student.objects.get(national_code="0000000078")
        teacher = User.objects.get(username="0000000035")
        hw = Homework.objects.create(school_class=st.school_class, subject="ریاضی", title="تمرین صفحه‌ی ۱۲",
                                     due_date=timezone.localdate() + dt.timedelta(days=1), created_by=teacher)
        HomeworkSubmission.objects.get_or_create(homework=hw, student=st)
        self.as_("0000000078")
        r = self.ok("core:home")
        self.assertContains(r, "کلاس‌های امروز")
        self.assertContains(r, "تمرین صفحه‌ی ۱۲")
        self.assertContains(r, reverse("hub:homework_view", args=[hw.pk]))
        # an old bookmark of the staff timetable sends the student to their own class timetable
        self.assertRedirects(self.client.get(reverse("hub:timetable")), reverse("academics:my_schedule"),
                             fetch_redirect_response=False)

    def test_assets_register_move_and_log(self):
        """the branch manager: a room → a thing in it → it breaks / moves → the history shows it; teachers can't"""
        from assets.models import Asset, Room
        self.as_("0000000035")
        self.assertEqual(self.client.get(reverse("assets:index")).status_code, 403)
        mgr = self.as_("0000000027")
        self.ok("assets:index")
        from assets.views import units
        u = units(mgr)
        from core.models import Branch
        b = Branch.objects.filter(pk__in=u).first() if u is not None else Branch.objects.first()
        self.client.post(reverse("assets:rooms"), {"branch": b.pk, "name": "کلاس ۱۰۲", "kind": "class", "sort_order": 5})
        self.client.post(reverse("assets:rooms"), {"branch": b.pk, "name": "انبار", "kind": "store", "sort_order": 9})
        r1, r2 = Room.objects.get(name="کلاس ۱۰۲"), Room.objects.get(name="انبار")
        self.client.post(reverse("assets:new"), {"room": r1.pk, "tag": "A-1", "name": "ویدئو پروژکتور", "qty": 1,
                                                 "condition": "good"})
        a = Asset.objects.get(tag="A-1")
        self.client.post(reverse("assets:edit", args=[a.pk]), {"room": r2.pk, "tag": "A-1", "name": "ویدئو پروژکتور",
                                                               "qty": 1, "condition": "broken"})
        a.refresh_from_db()
        self.assertEqual(a.room, r2)
        self.assertEqual(a.logs.count(), 3)
        self.assertContains(self.ok("assets:edit", a.pk), "جابه‌جایی به")
        # a room with things in it is not deleted by mistake
        self.client.post(reverse("assets:rooms"), {"pk": r2.pk, "delete": "1"})
        self.assertTrue(Room.objects.filter(pk=r2.pk).exists())

    def test_report_card_subjects_are_the_class_own(self):
        """the report card lists the subjects the class really has (timetable / teachers / grades), not the whole
        catalog; a class with nothing yet shows the catalog"""
        import datetime as _dt
        from academics import gradebook as GB
        from academics.courses import courses_for_class
        from academics.models import TeachingAssignment, TimetableSlot
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        TimetableSlot.objects.filter(school_class=c).delete()
        TeachingAssignment.objects.filter(school_class=c).update(subject="", course=None)
        GradeEntry.objects.filter(school_class=c).delete()
        catalog = list(courses_for_class(c).values_list("name", flat=True))
        self.assertEqual(set(GB.class_subjects(c)), set(catalog))
        TimetableSlot.objects.create(school_class=c, weekday=0, start=_dt.time(8), end=_dt.time(8, 45), subject="ریاضی")
        TimetableSlot.objects.create(school_class=c, weekday=1, start=_dt.time(8), end=_dt.time(8, 45), subject="فارسی")
        self.assertEqual(set(GB.class_subjects(c)), {"ریاضی", "فارسی"})
        self.as_("0000000019")
        r = self.ok("hub:report_class", c.pk, cat="term1", subject="*")
        self.assertEqual(set(r.context["subjects"]), {"ریاضی", "فارسی"})

    def test_middle_school_grades_are_numbers_only(self):
        from academics import gradebook as GB
        mid = next((c for c in SchoolClass.objects.filter(is_active=True).select_related("grade__level")
                    if not GB.elementary(c) and c.students.filter(status="active").exists()), None)
        if mid is None:
            self.skipTest("no middle-school class in the demo data")
        self.as_("0000000019")
        r = self.ok("hub:report_class", mid.pk, cat="term1", subject="*")
        self.assertNotContains(r, "<datalist")
        subjects = r.context["subjects"]
        s1 = r.context["matrix"][0]["s"]
        url = reverse("hub:report_class", args=[mid.pk]) + "?cat=term1&subject=*"
        r = self.client.post(url, {"col": 1, f"m-0-{s1.pk}": "خیلی خوب"}, follow=True)
        self.assertContains(r, "فقط نمره‌ی عددی")
        self.assertFalse(GradeEntry.objects.filter(student=s1, subject=subjects[0], category="term1").exists())
        self.client.post(url, {"col": 1, f"m-0-{s1.pk}": "۱۷"})
        self.assertEqual(float(GradeEntry.objects.get(student=s1, subject=subjects[0], category="term1").score), 17)

    def test_weekly_timetable_is_one_table(self):
        import datetime as _dt
        from academics.models import TimetableSlot
        st = Student.objects.get(national_code="0000000078")
        if not TimetableSlot.objects.filter(school_class=st.school_class).exists():
            TimetableSlot.objects.create(school_class=st.school_class, weekday=0, start=_dt.time(8),
                                         end=_dt.time(8, 45), subject="ریاضی")
        self.as_("0000000078")
        r = self.ok("academics:my_schedule")
        self.assertContains(r, 'class="wt wt-h"')       # days × periods (desktop / print)
        self.assertContains(r, 'class="wt wt-v"')       # periods × days (phone)
        self.assertContains(r, "زنگ ۱")
        table = r.content.decode().split('class="wt-wrap"')[1].split("</table>")[0]
        self.assertNotIn("📚", table)                   # colours, no emoji

    def test_branch_manager_has_everything_below_except_money(self):
        """مدیر شعبه: every permission of the roles under them (counsellor, teacher, deputies, librarian …), the
        counselling panel with the whole branch's work, the forms of teachers / counsellors — never accounting"""
        from academics.models import CounselingCase, CounselingSession
        from core.models import StaffRole, Task
        from core.permissions import has, user_perms
        mgr = User.objects.get(username="0000000027")
        self.assertTrue(StaffRole.objects.filter(staff__user=mgr, role__code="branch_manager").exists())
        perms = user_perms(mgr)
        for code in ("counseling.use", "library.manage", "lab.manage", "grades.manage", "quizzes.manage",
                     "attendance.manage", "homework.manage"):
            self.assertIn(code, perms, code)
        self.assertFalse(any(c.startswith("finance.") for c in perms))
        self.assertFalse(has(User.objects.get(username="0000000035"), "counseling.use"))    # a teacher: unchanged
        # a teacher refers a student to the counsellor → the manager sees it in their counselling panel
        s = Student.objects.get(national_code="0000000078")
        self.as_("0000000035")
        self.client.post(reverse("hub:refer_student", args=[s.pk]), {"note": "خیلی گوشه‌گیر شده", "priority": "normal"})
        self.assertTrue(Task.objects.filter(kind="referral", student=s, assignee__username="0000000051").exists())
        self.as_("0000000027")
        self.assertContains(self.ok("hub:counsel_referrals"), "خیلی گوشه‌گیر شده")
        for name in ("hub:counseling", "hub:counsel_cases", "hub:counsel_sessions", "hub:counsel_week", "hub:counsel_new",
                     "library:desk", "lab:desk"):
            self.ok(name)
        # a session the counsellor held shows on the manager's panel, with the counsellor's name
        self.as_("0000000051")
        t = Task.objects.filter(kind="referral", student=s, assignee__username="0000000051").first()
        self.client.post(reverse("hub:counsel_student", args=[s.pk]), {"what": "start", "ref": t.pk})
        case = CounselingCase.objects.get(student=s, is_open=True)
        CounselingSession.objects.create(case=case, counselor=User.objects.get(username="0000000051"), kind="session",
                                         status="done", date=timezone.localdate(), notes="جلسه‌ی اول")
        self.as_("0000000027")
        r = self.ok("hub:counsel_sessions", per="all")
        self.assertContains(r, s.full_name)
        self.assertContains(r, "مشاور:")
        self.ok("hub:counsel_student", s.pk)
        # forms: the manager may fill what teachers and counsellors fill
        from workflow.engine import filler_codes
        self.assertTrue({"teacher", "counselor", "manager"} <= filler_codes(mgr))
        self.assertNotIn("accountant", filler_codes(mgr))

    def test_message_groups_for_managers(self):
        """«پیام جدید» → گروهی: founder among the roles, every class of the branch (by grade) with its real number of
        students, «همه‌ی کلاس‌ها» first; a class message reaches the students AND their parents; several groups at once"""
        from academics.models import SchoolClass
        from core import recipients as R
        from core.models import OrgRole
        from core.models import MessageRecipient
        from hub.models import ParentLink
        from hub.scope import message_reach
        mgr = User.objects.get(username="0000000027")
        allowed = message_reach(mgr)
        from core.permissions import user_branch_ids
        classes = SchoolClass.objects.filter(is_active=True, branch_id__in=user_branch_ids(mgr))
        tree = R.group_tree(mgr, allowed, students=True, classes=classes)
        founder_role = OrgRole.objects.get(code="founder")
        self.assertIn(f"role:{founder_role.pk}", [k for k, _l, _n in tree["roles"]])
        shown = {k: n for br in tree["branches"] for g in br["grades"] for k, _l, n in g["classes"]}
        self.assertEqual(set(shown), {f"students:c{c.pk}" for c in classes})          # every class, even an empty one
        for c in classes:
            self.assertEqual(shown[f"students:c{c.pk}"], c.students.filter(status="active").count())
        self.assertTrue(all(br["all_classes"] for br in tree["branches"] if br["grades"]))
        # page + sending to two classes and a role at once
        self.as_("0000000027")
        r = self.client.get(reverse("hub:compose") + "?kind=text")
        self.assertContains(r, "همه‌ی کلاس‌ها")
        self.assertContains(r, founder_role.name)
        two = [c for c in classes if c.students.filter(status="active").exists()][:2]
        # a family whose child has no own account is still reached
        kid = two[0].students.filter(status="active").first()
        if kid.user_id:
            User.objects.filter(pk=kid.user_id).update(is_active=False)
        mom = User.objects.create_user(username="parent_test_77", password="x-unused-1", kind="parent", first_name="مادر")
        ParentLink.objects.create(user=mom, student=kid, relation="mother")
        self.client.post(reverse("hub:compose"), {"kind": "text", "subject": "جلسه‌ی اولیا", "body": "پنجشنبه",
                                                  "grp": [f"students:c{c.pk}" for c in two] + [f"role:{founder_role.pk}"]})
        got = set(MessageRecipient.objects.filter(message__subject="جلسه‌ی اولیا").values_list("user_id", flat=True))
        parents = set(ParentLink.objects.filter(student__school_class__in=two, user__is_active=True)
                      .values_list("user_id", flat=True))
        self.assertTrue(got, "message not sent")
        self.assertIn(mom.pk, got)
        self.assertTrue(parents <= got)
        self.assertTrue(set(User.objects.filter(student__school_class__in=two, is_active=True).values_list("pk", flat=True)) <= got)
        self.assertTrue(set(User.objects.filter(staff__roles__role=founder_role).values_list("pk", flat=True)) <= got)

    def test_branch_manager_sees_only_own_branch_events(self):
        """«رویدادها» for a branch manager: own branch's teachers / deputies / counsellor / students only"""
        from core.models import AuditLog, StaffRole
        from core.permissions import user_branch_ids
        mgr = User.objects.get(username="0000000027")
        b = user_branch_ids(mgr)
        teacher = User.objects.filter(staff__roles__role__code="teacher", staff__roles__branch_id__in=b).first()
        student = User.objects.filter(kind="student", student__branch_id__in=b, is_active=True).first()
        founder = User.objects.get(username="0000000019")
        far = User.objects.filter(staff__roles__role__code="teacher").exclude(staff__roles__branch_id__in=b).first()
        for u, txt in [(teacher, "EV-teacher"), (student, "EV-student"), (founder, "EV-founder"), (far, "EV-far")]:
            if u:
                AuditLog.objects.create(user=u, action="test", detail=txt, ip="10.1.2.3")
        self.as_("0000000027")
        r = self.ok("core:audit")
        self.assertContains(r, "EV-teacher")
        self.assertContains(r, "EV-student")
        self.assertNotContains(r, "EV-founder")
        self.assertNotContains(r, "10.1.2.3")
        if far:
            self.assertNotContains(r, "EV-far")
        self.as_("0000000019")
        self.assertContains(self.ok("core:audit"), "EV-founder")
        self.as_("0000000035")
        self.assertEqual(self.client.get(reverse("core:audit")).status_code, 403)

    def test_who_may_edit_whose_details(self):
        """own contact details: everybody (not students); branch manager: people of their branch; general manager /
        founder: everybody (full form with roles); deputies no longer edit students"""
        from core.models import Staff
        from core.permissions import has, user_branch_ids
        teacher = User.objects.get(username="0000000035")
        ts = Staff.objects.get(user=teacher)
        self.as_("0000000035")
        self.assertContains(self.ok("core:profile"), "ویرایش اطلاعات من")
        r = self.ok("core:staff_info", ts.pk)
        self.assertNotContains(r, 'name="national_code"')
        self.assertNotContains(r, 'name="iban"')
        self.client.post(reverse("core:staff_info", args=[ts.pk]), {"mobile": "09121112233", "address": "خیابان نمونه ۱"})
        ts.refresh_from_db()
        self.assertEqual((ts.mobile, ts.address), ("09121112233", "خیابان نمونه ۱"))
        other = Staff.objects.exclude(pk=ts.pk).filter(is_active=True).first()
        self.assertEqual(self.client.get(reverse("core:staff_info", args=[other.pk])).status_code, 403)
        # branch manager: own branch yes (no roles / national code), another branch no
        mgr = User.objects.get(username="0000000027")
        b = user_branch_ids(mgr)
        self.as_("0000000027")
        mine = Staff.objects.filter(roles__branch_id__in=b, roles__role__code="teacher").exclude(user=mgr).first()
        r = self.ok("core:staff_info", mine.pk)
        self.assertContains(r, 'name="first_name"')
        self.assertNotContains(r, 'name="national_code"')
        self.assertContains(self.ok("core:staff_detail", mine.pk), "ویرایش اطلاعات")
        far = Staff.objects.exclude(roles__branch_id__in=b).filter(roles__branch__isnull=False).first()
        if far:
            self.assertEqual(self.client.get(reverse("core:staff_info", args=[far.pk])).status_code, 403)
        # founder: the full form
        self.as_("0000000019")
        self.assertRedirects(self.client.get(reverse("core:staff_info", args=[ts.pk])),
                             reverse("core:staff_edit", args=[ts.pk]), fetch_redirect_response=False)
        # students edit nothing
        self.as_("0000000078")
        self.assertNotContains(self.client.get(reverse("core:profile")), "ویرایش اطلاعات")
        self.assertEqual(self.client.get(reverse("core:staff_info", args=[ts.pk])).status_code, 403)
        for d in User.objects.filter(staff__roles__role__code__in=["deputy", "deputy_edu", "deputy_cult"]):
            self.assertFalse(has(d, "students.edit"))

    def test_manager_page_lists_teachers_students(self):
        from core.models import Staff
        mgr = User.objects.get(username="0000000027")
        self.as_("0000000027")
        r = self.ok("core:staff_detail", Staff.objects.get(user=mgr).pk)
        self.assertContains(r, "به چه کسانی گزارش می‌دهد")
        self.assertNotContains(r, "دستور")
        self.assertContains(r, 'class="sub-t"')
        st = Student.objects.get(national_code="0000000078")
        if st.school_class_id and st.branch_id in __import__("core.permissions", fromlist=["x"]).user_branch_ids(mgr):
            self.assertContains(r, st.full_name)
