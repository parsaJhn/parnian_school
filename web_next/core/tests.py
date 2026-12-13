"""Smoke + security tests: every screen opens for the right roles, is refused for the wrong ones, flows work."""
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from academics.models import Homework, SchoolClass, Student
from core.models import OneTimeCode, Request, Staff, Task, User


class AppTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)
        call_command("complete_classes", verbosity=0)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()            # login lockouts / throttles must not leak between tests

    def as_(self, nc):
        u = User.objects.get(username=nc)
        self.client.force_login(u)
        return u

    def get_ok(self, name, *args, **params):
        url = reverse(name, args=args)
        r = self.client.get(url, params)
        self.assertEqual(r.status_code, 200, f"{url} → {r.status_code}")
        return r

    def test_public_pages(self):
        for n in ["public:index", "public:contact", "public:address", "public:suggestion", "public:register",
                  "core:login", "core:verify", "core:login_help"]:
            self.get_ok(n)

    def test_founder_sees_everything(self):
        self.as_("0000000019")
        r = self.get_ok("core:home")
        self.assertContains(r, "داشبورد کلان")
        s = Student.objects.exclude(national_code="0000000078").first()
        staff = Staff.objects.first()
        c = SchoolClass.objects.first()
        for n in ["core:dashboard", "hub:tasks", "hub:messages", "hub:compose", "core:daily_reports", "core:reports",
                  "core:staff", "core:branches", "core:org_chart", "core:permissions", "core:site_settings",
                  "core:site_inbox", "core:sms_outbox", "core:audit", "core:notifications", "core:profile",
                  "academics:students", "academics:classes", "academics:homework_manage", "hub:gradebook",
                  "hub:online", "hub:counseling", "hub:counsel_week", "academics:attendance_pick",
                  "finance:dashboard", "finance:students", "finance:receipts", "finance:expenses", "games:index",
                  "core:staff_new", "academics:student_new", "core:branch_new", "academics:class_new"]:
            self.get_ok(n)
        self.get_ok("academics:student_detail", s.pk)
        self.get_ok("academics:student_edit", s.pk)
        self.get_ok("finance:student", s.pk)
        self.get_ok("core:staff_detail", staff.pk)
        self.get_ok("core:staff_edit", staff.pk)
        self.get_ok("academics:class_detail", c.pk)
        self.get_ok("academics:attendance_take", c.pk)
        self.get_ok("hub:report_class", c.pk)
        self.get_ok("games:play", "math-race")

    def test_student_tiles_and_limits(self):
        u = self.as_("0000000078")
        r = self.get_ok("core:home")
        for t in ["برنامه‌ی هفتگی", "نمره‌ها و کارنامه", "آزمون‌ها و تکالیف", "کلاس آنلاین", "پیام‌های من", "حضور و غیاب من"]:
            self.assertContains(r, t)
        self.assertNotContains(r, "داشبورد کلان")
        for n in ["academics:my_schedule", "hub:my_homework", "hub:my_online", "hub:compose",
                  "games:index", "hub:my_report", "hub:my_exams",
                  "hub:my_attendance", "hub:messages", "hub:circular_list"]:
            self.get_ok(n)
        for n in ["core:dashboard", "academics:students", "finance:dashboard", "core:permissions", "core:staff"]:
            self.assertEqual(self.client.get(reverse(n)).status_code, 403, n)
        # old pages of the first version lead to the new ones
        self.assertRedirects(self.client.get("/my/grades/"), reverse("hub:my_report"), fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/requests/"), reverse("hub:messages"), fetch_redirect_response=False)
        # a student writes only to own teachers / managers / counsellor
        from core.models import Message
        r = self.client.get(reverse("hub:compose"))
        teacher = User.objects.get(username="0000000035")
        self.assertContains(r, f'value="{teacher.pk}"')
        self.client.post(reverse("hub:compose"), {"kind": "student", "to": teacher.pk, "body": "سلام، سؤال دارم"})
        self.assertTrue(Message.objects.filter(sender=u, recipients__user=teacher).exists())
        founder = User.objects.get(username="0000000019")
        self.client.post(reverse("hub:compose"), {"kind": "student", "to": founder.pk, "body": "x"})
        self.assertFalse(Message.objects.filter(recipients__user=founder, body="x").exists())

    def test_teacher_flow_and_badges(self):
        t = self.as_("0000000035")
        r = self.get_ok("core:home")
        self.assertNotContains(r, "کارهای من")                     # teachers have no «کارهای من»
        self.assertNotContains(r, "امور مالی")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        self.client.post(reverse("academics:homework_manage"), {
            "school_class": c.pk, "category": "classwork", "subject": "علوم", "title": "آزمایش", "description": "",
            "due_date_0": "10", "due_date_1": "9", "due_date_2": "1405"})
        self.assertTrue(Homework.objects.filter(title="آزمایش").exists())
        st_user = User.objects.get(username="0000000078")
        self.client.force_login(st_user)
        badges = self.client.get(reverse("core:api_badges")).json()
        self.assertGreaterEqual(badges["tiles"]["my_exams"], 1)
        self.get_ok("hub:my_homework")
        self.assertEqual(self.client.get(reverse("core:api_badges")).json()["tiles"]["my_exams"], 0)
        # teacher can't see students of other classes
        self.client.force_login(t)
        other = Student.objects.exclude(school_class=c).first()
        self.assertEqual(self.client.get(reverse("academics:student_detail", args=[other.pk])).status_code, 404)

    def test_task_assignment(self):
        m = self.as_("0000000027")       # branch manager
        teacher = User.objects.get(username="0000000035")
        counselor = User.objects.get(username="0000000051")
        self.get_ok("hub:task_new")
        self.client.post(reverse("hub:task_new"), {"who": [teacher.pk], "title": "به معلم", "priority": "low"})
        self.assertFalse(Task.objects.filter(title="به معلم").exists())        # teachers have no «کارهای من»
        self.client.post(reverse("hub:task_new"), {"who": [counselor.pk], "title": "گزارش هفتگی", "priority": "low"})
        self.assertTrue(Task.objects.filter(title="گزارش هفتگی", assignee=counselor).exists())

    def test_activation_flow(self):
        st = Student.objects.filter(national_code__isnull=False, father_mobile__startswith="09").exclude(
            national_code="0000000078").first()
        r = self.client.post(reverse("core:verify") + "?as=student",
                             {"national_code": st.national_code, "mobile": "09000000000"})
        self.assertContains(r, "مطابقت ندارد")
        self.client.post(reverse("core:verify") + "?as=student", {"national_code": st.national_code,
                                                                  "mobile": st.father_mobile})
        otp = OneTimeCode.objects.latest("id")
        from django.contrib.auth.hashers import make_password
        otp.code_hash = make_password("12345")
        otp.save()
        r = self.client.post(reverse("core:verify_code"), {"code": "12345"})
        self.assertRedirects(r, reverse("core:set_password"))
        r = self.client.post(reverse("core:set_password"), {"password1": "Gol-Sorkh-1405", "password2": "Gol-Sorkh-1405"})
        self.assertRedirects(r, reverse("core:home"))
        self.client.logout()
        r = self.client.post(reverse("core:login"), {"username": st.national_code, "password": "Gol-Sorkh-1405"})
        self.assertRedirects(r, reverse("core:home"))

    def test_monitor_only_for_founder(self):
        self.as_("0000000019")
        self.get_ok("core:monitor")
        for kind in ["requests", "messages", "tasks", "homework", "quizzes", "grades", "attendance", "daily_reports",
                     "notes", "counseling", "surveys", "sms", "audit"]:
            self.get_ok("core:monitor_list", kind)
        self.get_ok("core:org_chart")
        self.as_("0000000035")                     # teacher
        for n in ["core:monitor", "core:org_chart"]:
            self.assertEqual(self.client.get(reverse(n)).status_code, 403, n)
        self.as_("0000000027")                     # branch manager: no org chart either
        self.assertEqual(self.client.get(reverse("core:org_chart")).status_code, 403)

    def test_quiz_flow(self):
        import datetime as dt
        from django.utils import timezone
        from academics.models import Quiz, QuizAttempt
        teacher = self.as_("0000000035")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        now = timezone.localtime()
        start = now - dt.timedelta(minutes=5)
        end = now + dt.timedelta(hours=1)
        import jdatetime
        js, je = jdatetime.date.fromgregorian(date=start.date()), jdatetime.date.fromgregorian(date=end.date())
        data = {"kind": "mcq", "category": "continuous", "max_score": 20, "title": "آزمون ریاضی", "subject": "ریاضی", "duration_minutes": 20, "release": "manual", "shuffle": "on",
                "school_class": c.pk, "open_date_0": js.day, "open_date_1": js.month, "open_date_2": js.year,
                "open_time": start.strftime("%H:%M"), "close_date_0": je.day, "close_date_1": je.month,
                "close_date_2": je.year, "close_time": end.strftime("%H:%M"),
                "q-0-text": "۲+۲؟", "q-0-c0": "۳", "q-0-c1": "۴", "q-0-c2": "۵", "q-0-c3": "۶", "q-0-correct": "1",
                "q-1-text": "۳×۳؟", "q-1-c0": "۹", "q-1-c1": "۶", "q-1-c2": "", "q-1-c3": "", "q-1-correct": "0"}
        r = self.client.post(reverse("academics:quiz_new"), data)
        self.assertEqual(r.status_code, 302, getattr(r, "context", {}) and r.context.get("q_errors"))
        quiz = Quiz.objects.get(title="آزمون ریاضی")
        self.assertEqual(quiz.questions.count(), 2)
        st = self.as_("0000000078")
        self.get_ok("academics:my_quizzes")
        self.get_ok("academics:quiz_take", quiz.pk)
        q1, q2 = quiz.questions.all()
        right1 = q1.choices.get(is_correct=True)
        wrong2 = q2.choices.get(is_correct=False)
        r = self.client.post(reverse("academics:quiz_take", args=[quiz.pk]), {f"q{q1.pk}": right1.pk, f"q{q2.pk}": wrong2.pk})
        att = QuizAttempt.objects.get(quiz=quiz)
        self.assertEqual((att.correct, att.total), (1, 2))
        self.assertNotContains(r, "از ۲۰")             # manual release: score hidden
        self.client.force_login(teacher)
        self.client.post(reverse("academics:quiz_results", args=[quiz.pk]), {"publish": "1"})
        self.assertTrue(Student.objects.get(national_code="0000000078").grades.filter(title="آزمون ریاضی").exists())
        self.as_("0000000078")
        self.assertContains(self.client.get(reverse("academics:my_quizzes")), "۱۰")

    def test_survey_flow(self):
        from core.models import Survey, SurveyResponse
        mgr = self.as_("0000000027")
        bid = Staff.objects.get(national_code="0000000027").roles.first().branch_id
        r = self.client.post(reverse("core:survey_new"), {
            "title": "رضایت از کلاس‌ها", "description": "", "grp": [f"staff:b{bid}"],
            "s-0-text": "کیفیت؟", "s-0-kind": "scale",
            "s-1-text": "پیشنهاد؟", "s-1-kind": "text"})
        self.assertEqual(r.status_code, 302)
        s = Survey.objects.get(title="رضایت از کلاس‌ها")
        self.assertTrue(s.recipients.filter(user__username="0000000035").exists())
        self.as_("0000000035")
        q1, q2 = s.questions.all()
        self.client.post(reverse("core:survey_answer", args=[s.pk]), {f"q{q1.pk}": "4", f"q{q2.pk}": "عالی"})
        self.assertEqual(SurveyResponse.objects.filter(survey=s).count(), 1)
        self.assertEqual(self.client.get(reverse("core:survey_results", args=[s.pk])).status_code, 403)
        self.client.force_login(mgr)
        self.assertContains(self.client.get(reverse("core:survey_results", args=[s.pk])), "عالی")

    def test_homework_attachment_and_scope(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.as_("0000000035")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        img = SimpleUploadedFile("page.png", b"\x89PNG\r\n\x1a\n" + b"0" * 100, content_type="image/png")
        bad = SimpleUploadedFile("virus.exe", b"MZ", content_type="application/octet-stream")
        base = {"school_class": c.pk, "category": "classwork", "subject": "هنر", "title": "نقاشی", "description": "", "link": "",
                "due_date_0": "10", "due_date_1": "9", "due_date_2": "1405"}
        self.client.post(reverse("academics:homework_manage"), {**base, "files": [bad]})
        self.assertFalse(Homework.objects.filter(title="نقاشی").exists())
        self.client.post(reverse("academics:homework_manage"), {**base, "files": [img]})
        hw = Homework.objects.get(title="نقاشی")
        self.assertEqual(hw.attachments.get().kind, "image")
        # branch manager of the elementary branch cannot message the whole school
        self.as_("0000000027")
        r = self.client.get(reverse("hub:compose"), {"kind": "text"})
        self.assertNotContains(r, 'value="students:all"')

    def test_no_open_redirect(self):
        u = User.objects.get(username="0000000019")
        u.set_password("Test-Pass-1405")
        u.save()
        r = self.client.post(reverse("core:login") + "?next=https://evil.example.com/",
                             {"username": "0000000019", "password": "Test-Pass-1405"})
        self.assertRedirects(r, reverse("core:home"))

    def test_login_lockout(self):
        for _ in range(6):
            r = self.client.post(reverse("core:login"), {"username": "0000000019", "password": "wrong"})
        self.assertContains(r, "قفل شد")

    # ------------------------------------------------------------------ round 3
    def _quiz_dates(self):
        import datetime as dt
        import jdatetime
        from django.utils import timezone
        now = timezone.localtime()
        start, end = now - dt.timedelta(minutes=5), now + dt.timedelta(hours=1)
        js, je = jdatetime.date.fromgregorian(date=start.date()), jdatetime.date.fromgregorian(date=end.date())
        return {"open_date_0": js.day, "open_date_1": js.month, "open_date_2": js.year, "open_time": start.strftime("%H:%M"),
                "close_date_0": je.day, "close_date_1": je.month, "close_date_2": je.year, "close_time": end.strftime("%H:%M")}

    def test_mcq_requires_correct_choice(self):
        from academics.models import Quiz
        self.as_("0000000035")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        data = {"kind": "mcq", "category": "continuous", "max_score": 20, "title": "بدون جواب", "subject": "ریاضی", "duration_minutes": 10,
                "release": "immediate", "school_class": c.pk, **self._quiz_dates(),
                "q-0-text": "۱+۱؟", "q-0-c0": "۲", "q-0-c1": "۳", "q-0-c2": "", "q-0-c3": ""}
        r = self.client.post(reverse("academics:quiz_new"), data)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "گزینه‌ی درست را انتخاب نکرده‌اید")
        self.assertFalse(Quiz.objects.filter(title="بدون جواب").exists())
        self.get_ok("academics:quiz_manage")
        self.get_ok("academics:quiz_new", kind="mcq")
        self.get_ok("academics:quiz_new", kind="essay")

    def test_immediate_mcq_goes_to_gradebook(self):
        from academics.models import GradeEntry, Quiz
        self.as_("0000000035")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        data = {"kind": "mcq", "category": "continuous", "max_score": 20, "title": "فوری", "subject": "ریاضی", "duration_minutes": 10,
                "release": "immediate", "school_class": c.pk, **self._quiz_dates(),
                "q-0-text": "۱+۱؟", "q-0-c0": "۲", "q-0-c1": "۳", "q-0-c2": "", "q-0-c3": "", "q-0-correct": "0"}
        self.assertEqual(self.client.post(reverse("academics:quiz_new"), data).status_code, 302)
        quiz = Quiz.objects.get(title="فوری")
        self.as_("0000000078")
        q = quiz.questions.get()
        ch = q.choices.get(is_correct=True)
        self.client.post(reverse("academics:quiz_take", args=[quiz.pk]), {f"q{q.pk}": ch.pk})
        g = GradeEntry.objects.get(quiz=quiz, student__national_code="0000000078")
        self.assertEqual(float(g.score), 20.0)
        r = self.get_ok("academics:quiz_take", quiz.pk)          # review after announcing
        self.assertContains(r, "مرور جواب‌ها")

    def test_essay_quiz_grading_and_announce(self):
        from academics.models import GradeEntry, Quiz, QuizAttempt
        self.as_("0000000035")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        data = {"kind": "essay", "category": "term1", "max_score": 20, "title": "تشریحی علوم", "subject": "علوم", "duration_minutes": 30,
                "school_class": c.pk, **self._quiz_dates(),
                "q-0-text": "فتوسنتز چیست؟", "q-0-points": "3", "q-1-text": "چرخه‌ی آب را بنویس", "q-1-points": "2"}
        r = self.client.post(reverse("academics:quiz_new"), data)
        self.assertEqual(r.status_code, 302)
        quiz = Quiz.objects.get(title="تشریحی علوم")
        self.assertEqual(quiz.release, "manual")
        q1, q2 = quiz.questions.all()
        self.as_("0000000078")
        self.client.post(reverse("academics:quiz_take", args=[quiz.pk]),
                         {f"t{q1.pk}": "تولید غذا با نور", f"t{q2.pk}": "تبخیر"})
        att = QuizAttempt.objects.get(quiz=quiz, student__national_code="0000000078")
        self.assertIsNone(att.score20)
        self.as_("0000000035")
        r = self.client.post(reverse("academics:quiz_grade", args=[quiz.pk, att.pk]), {f"s{q1.pk}": "5", f"s{q2.pk}": "2"})
        self.assertEqual(r.status_code, 200)                   # 5 > 3 points -> error
        self.client.post(reverse("academics:quiz_grade", args=[quiz.pk, att.pk]), {f"s{q1.pk}": "3", f"s{q2.pk}": "1"})
        att.refresh_from_db()
        self.assertEqual(float(att.score20), 16.0)
        # saved into the report-card category at once (the student is told only after «اعلام نمره»)
        self.assertEqual(GradeEntry.objects.get(quiz=quiz).category, quiz.category)
        self.client.post(reverse("academics:quiz_results", args=[quiz.pk]), {"publish": "1"})
        self.assertEqual(float(GradeEntry.objects.get(quiz=quiz).score), 16.0)

    def test_grade_management(self):
        from academics.models import GradeEntry
        self.as_("0000000035")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        studs = list(c.students.filter(status="active")[:2])
        data = {"class": c.pk, "subject": "فارسی", "title": "املا", "max_score": "20", "category": "continuous",
                f"g{studs[0].pk}": "۱۸", f"g{studs[1].pk}": "25"}
        r = self.client.post(reverse("academics:grade_entry"), data)
        self.assertEqual(r.status_code, 200)                   # 25 > 20 -> error, nothing saved
        self.assertFalse(GradeEntry.objects.filter(title="املا").exists())
        data[f"g{studs[1].pk}"] = "17"
        self.client.post(reverse("academics:grade_entry"), data)
        batch = GradeEntry.objects.filter(title="املا").first().batch
        self.assertEqual(GradeEntry.objects.filter(batch=batch).count(), 2)
        data.update({"batch": batch, f"g{studs[1].pk}": ""})
        self.client.post(reverse("academics:grade_entry"), data)
        self.assertEqual(GradeEntry.objects.filter(batch=batch).count(), 1)
        r = self.client.get(reverse("hub:report_class", args=[c.pk]) + "?cat=continuous&subject=فارسی")
        self.assertContains(r, "۱۸")
        r = self.get_ok("core:home")
        self.assertContains(r, "نمره و کارنامه")
        # the grade lands in the «مستمر» report card
        r = self.get_ok("hub:report_student", studs[0].pk, t="continuous")
        self.assertContains(r, "املا")

    def test_group_task_and_notifications(self):
        from core.models import Notification
        self.as_("0000000027")
        bid = Staff.objects.get(national_code="0000000027").roles.first().branch_id
        # teachers no longer use «کارهای من»: a group task reaches only the office staff of the branch
        self.client.post(reverse("hub:task_new"), {"grp": [f"teachers:b{bid}"], "title": "معلمان", "priority": "low"})
        self.assertFalse(Task.objects.filter(title="معلمان").exists())
        self.client.post(reverse("hub:task_new"), {"grp": [f"staff:b{bid}"], "title": "برنامه‌ی هفته", "priority": "low"})
        tasks = Task.objects.filter(title="برنامه‌ی هفته")
        self.assertGreaterEqual(tasks.count(), 1)
        self.assertFalse(tasks.filter(assignee__staff__roles__role__is_teacher=True).exists())
        self.assertEqual(len({t.group_key for t in tasks}), 1)
        self.assertTrue(all(t.assignee.staff.roles.filter(branch_id=bid).exists() for t in tasks))
        self.get_ok("hub:tasks_given")
        t = tasks.first()
        self.client.force_login(t.assignee)
        n = Notification.objects.get(user=t.assignee, kind="tasks", url=reverse("hub:task", args=[t.pk]))
        self.assertGreaterEqual(self.client.get(reverse("core:api_badges")).json()["tiles"]["tasks"], 1)
        self.client.get(reverse("core:notification_open", args=[n.pk]))
        n.refresh_from_db()
        self.assertIsNotNone(n.read_at)

    def test_founder_dashboard_and_missing_info(self):
        self.as_("0000000019")
        r = self.get_ok("core:dashboard")
        self.assertContains(r, "کامل بودن اطلاعات")
        for g in ["students", "teachers", "managers", "others"]:
            self.get_ok("core:missing_info", g=g)
        r = self.client.get(reverse("core:missing_info"), {"export": "xlsx"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content[:2], b"PK")
        self.get_ok("finance:charge_group")
        self.as_("0000000035")
        self.assertEqual(self.client.get(reverse("core:missing_info")).status_code, 403)

    def test_teacher_survey(self):
        from core.models import Survey
        self.as_("0000000035")
        self.get_ok("core:survey_new")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        r = self.client.post(reverse("core:survey_new"), {
            "title": "اردوی کلاس", "grp": [f"students:c{c.pk}"],
            "s-0-text": "کجا برویم؟", "s-0-kind": "single", "s-0-opt": ["موزه", "پارک"]})
        self.assertEqual(r.status_code, 302)
        s = Survey.objects.get(title="اردوی کلاس")
        self.assertTrue(s.recipients.filter(user__username="0000000078").exists())
        self.as_("0000000078")
        q = s.questions.get()
        self.client.post(reverse("core:survey_answer", args=[s.pk]), {f"q{q.pk}": "پارک"})
        self.as_("0000000035")
        r = self.get_ok("core:survey_results", s.pk)
        self.assertContains(r, "پارک")
        self.get_ok("core:surveys", tab="mine")


    # ------------------------------------------------------------------ round 4: accounting
    def test_accounting_end_to_end(self):
        import jdatetime
        from django.db.models import Sum
        from finance.models import Cheque, Expense, Party, Payment, TuitionCharge, VoucherLine
        self.as_("0000000043")                                   # accountant
        s = Student.objects.filter(status="active", branch__name__startswith="دبستان").first()
        today = jdatetime.date.today()
        due = {"c-first_due_0": today.day, "c-first_due_1": today.month, "c-first_due_2": today.year}
        r = self.client.post(reverse("finance:student", args=[s.pk]), {
            "c-kind": "شهریه", "c-title": "شهریه ۱۴۰۵", "c-amount": "100,000,000", "c-discount": "10,000,000",
            "c-academic_year": "1405-1406", "c-installments": "3", "c-gap_months": "1", **due})
        self.assertEqual(r.status_code, 302, r.status_code == 200 and (r.context["charge_form"].errors, [str(m) for m in r.context["messages"]]))
        ch = TuitionCharge.objects.get(student=s, title="شهریه ۱۴۰۵")
        self.assertEqual(ch.installments.count(), 3)
        self.assertEqual(sum(i.amount for i in ch.installments.all()), 90_000_000)
        pay = {"p-date_0": today.day, "p-date_1": today.month, "p-date_2": today.year}
        r = self.client.post(reverse("finance:student", args=[s.pk]), {"p-amount": "30,000,000", "p-method": "cash", **pay})
        p = Payment.objects.get(student=s, method="cash")
        self.assertRedirects(r, f"/finance/receipts/{p.pk}/print/")
        self.assertEqual(p.receipt_no, 1)
        self.get_ok("finance:receipt_print", p.pk)
        self.client.post(reverse("finance:student", args=[s.pk]), {
            "p-amount": "20,000,000", "p-method": "cheque", "p-reference": "123456", "p-cheque_bank": "ملت",
            "p-cheque_due_0": today.day, "p-cheque_due_1": today.month, "p-cheque_due_2": today.year, **pay})
        chq = Cheque.objects.get(student=s)
        self.assertEqual(chq.status, "in_hand")
        self.client.post(reverse("finance:cheques"), {"cheque": chq.pk, "status": "bounced"})
        chq.refresh_from_db()
        self.assertEqual(chq.status, "bounced")
        r = self.get_ok("finance:student", s.pk)
        self.assertEqual(r.context["bal"]["balance"], 90_000_000 - 30_000_000)
        party = Party.objects.create(name="فروشگاه لوازم")
        self.client.post(reverse("finance:expenses"), {
            "date_0": today.day, "date_1": today.month, "date_2": today.year, "category": "لوازم‌التحریر و آموزشی",
            "title": "کاغذ", "amount": "5,000,000", "party": party.pk, "on_credit": "on"})
        self.assertTrue(Expense.objects.filter(title="کاغذ", voucher__isnull=False).exists())
        self.client.post(reverse("finance:parties"), {"pay": party.pk, "amount": "5,000,000", "method": "cash"})
        r = self.get_ok("finance:parties")
        self.assertEqual(r.context["total"], 0)
        self.client.post(reverse("finance:payroll_new"), {
            "year": today.year, "month": today.month, "base-" + str(Staff.objects.filter(is_active=True).first().pk): "200,000,000",
            "insurance-" + str(Staff.objects.filter(is_active=True).first().pk): "14,000,000"})
        from finance.models import PayrollRun
        run = PayrollRun.objects.get()
        self.assertIsNotNone(run.voucher)
        t = VoucherLine.objects.aggregate(d=Sum("debit"), c=Sum("credit"))
        self.assertEqual(t["d"], t["c"])                          # the books balance
        r = self.get_ok("finance:reports", r="trial")
        tot = r.context["rep"]["totals"]
        self.assertEqual(tot[4], tot[5])
        r = self.get_ok("finance:reports", r="balance")
        for slug in ["student_list", "collection", "aging", "receipts_daily", "cheques", "journal", "ledger", "trial",
                     "cashbook", "income", "balance", "expenses", "parties", "payroll"]:
            self.get_ok("finance:reports", r=slug)
            x = self.client.get(reverse("finance:reports"), {"r": slug, "export": "xlsx"})
            self.assertEqual(x.content[:2], b"PK", slug)
        for name in ["finance:dashboard", "finance:students", "finance:receipts", "finance:cheques", "finance:expenses",
                     "finance:parties", "finance:payroll", "finance:vouchers", "finance:reports", "finance:settings",
                     "finance:charge_group", "finance:voucher_new"]:
            r = self.get_ok(name)
            self.assertContains(r, "اسناد حسابداری")              # section tabs on every finance page
        x = self.client.get(reverse("finance:students"), {"export": "xlsx"})
        self.assertEqual(x.content[:2], b"PK")
        # manual voucher must balance
        from finance.models import Account
        a1, a2 = Account.objects.get(code="1101"), Account.objects.get(code="3101")
        d = f"{today.year}/{today.month}/{today.day}"
        r = self.client.post(reverse("finance:voucher_new"), {"date": d, "description": "افتتاحیه",
                                                              "l-0-account": a1.pk, "l-0-debit": "1000",
                                                              "l-1-account": a2.pk, "l-1-credit": "900"})
        self.assertContains(r, "برابر نیست")
        r = self.client.post(reverse("finance:voucher_new"), {"date": d, "description": "افتتاحیه",
                                                              "l-0-account": a1.pk, "l-0-debit": "1000",
                                                              "l-1-account": a2.pk, "l-1-credit": "1000"})
        self.assertEqual(r.status_code, 302)
        # teacher cannot see finance
        self.as_("0000000035")
        self.assertEqual(self.client.get(reverse("finance:dashboard")).status_code, 403)

    def test_message_scope_teacher(self):
        self.as_("0000000035")
        r = self.get_ok("hub:compose", kind="text")
        self.assertContains(r, "مدیران و مسئولان من")
        self.assertNotContains(r, 'value="staff:b')
        self.assertNotContains(r, 'value="role:')
        from core.models import Message
        outsider = User.objects.filter(student__status="active").exclude(
            student__school_class__teachers__teacher__national_code="0000000035").first()
        self.client.post(reverse("hub:compose"), {"kind": "text", "who": [outsider.pk], "subject": "سلام", "body": "متن"})
        self.assertFalse(Message.objects.filter(subject="سلام").exists())

    def test_permissions_page_sticky(self):
        self.as_("0000000019")
        self.assertContains(self.get_ok("core:permissions"), "perm-first")

    def test_excel_exports(self):
        self.as_("0000000019")
        for name, args, params in [("academics:students", [], {}), ("core:staff", [], {}), ("core:audit", [], {})] + \
                [("core:monitor_list", [k], {}) for k in ["requests", "messages", "tasks", "homework", "quizzes", "grades",
                                                           "attendance", "daily_reports", "notes", "counseling",
                                                           "surveys", "sms", "audit"]]:
            r = self.client.get(reverse(name, args=args), {**params, "export": "xlsx"})
            self.assertEqual(r.status_code, 200, name)
            self.assertEqual(r.content[:2], b"PK", (name, args))
        self.as_("0000000035")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        r = self.client.get(reverse("academics:grades_manage"), {"class": c.pk, "export": "xlsx"})
        self.assertEqual(r.content[:2], b"PK")

    def test_legacy_followup(self):
        from finance.models import LegacyItem, TuitionCharge
        s = Student.objects.filter(status="active").first()
        it = LegacyItem.objects.create(kind="debt", student=s, name=s.full_name, class_name="کلاس هفتم", class_code="624",
                                       amount=50_000_000)
        orphan = LegacyItem.objects.create(kind="debt", name="قدیمی", amount=10_000_000)
        self.as_("0000000043")
        self.get_ok("finance:legacy")
        self.client.post(reverse("finance:legacy"), {"item": it.pk, "act": "post"})
        it.refresh_from_db()
        self.assertEqual(it.state, "posted")
        self.assertTrue(TuitionCharge.objects.filter(student=s, amount=50_000_000, voucher=it.voucher).exists())
        self.client.post(reverse("finance:legacy"), {"item": orphan.pk, "act": "post"})
        orphan.refresh_from_db()
        self.assertEqual(orphan.state, "pending")                 # not linked to a student → refused
        x = self.client.get(reverse("finance:legacy"), {"export": "xlsx", "state": ""})
        self.assertEqual(x.content[:2], b"PK")

    def test_landing_brand_and_learner_login(self):
        r = self.get_ok("public:index")
        self.assertContains(r, "welcome-go")                       # welcome page: logo, robot, «ورود به سامانه»
        self.assertContains(r, 'href="/login/"')
        r = self.client.get(reverse("core:login"))                 # the login page: one login box for everyone
        self.assertContains(r, 'name="username"')
        r = self.client.get(reverse("core:verify"), {"as": "learner", "mode": "register"})
        self.assertContains(r, "زبان‌آموز")

    def test_regressions_round5(self):
        from io import StringIO
        from django.core.management import call_command
        from core.jalali import fa
        self.assertEqual(fa(None), "")
        self.as_("0000000043")
        self.get_ok("finance:payroll_new")
        self.get_ok("finance:payroll_new", branch=Staff.objects.first().roles.first().branch_id)
        s = Student.objects.filter(national_code__isnull=True).first() or Student.objects.first()
        self.as_("0000000019")
        r = self.get_ok("academics:student_detail", s.pk)
        self.assertNotContains(r, ">None<")
        out = StringIO()
        call_command("audit_books", stdout=out)          # exits with SystemExit(1) on any error
        self.assertIn("ERRORS: 0", out.getvalue())
