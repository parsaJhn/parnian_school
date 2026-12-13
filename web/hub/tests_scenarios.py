"""End-to-end simulation of the everyday flows between roles (teacher ↔ student ↔ parent ↔ managers).

Each test follows one real situation from the first click to the last notification, through the pages people
actually use, and checks that every side sees what it needs to see."""
import datetime as dt
import io
import tempfile

import jdatetime
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from academics.models import GradeEntry, Homework, HomeworkSubmission, Student
from core.models import Message, Notification, SiteSettings, Task, User
from hub.models import Circular


def jpeg(name="page.jpg"):
    b = io.BytesIO()
    Image.new("RGB", (800, 600), (200, 120, 40)).save(b, "JPEG")
    return SimpleUploadedFile(name, b.getvalue(), content_type="image/jpeg")


def jparts(d):
    j = jdatetime.date.fromgregorian(date=d)
    return {"due_date_0": str(j.day), "due_date_1": str(j.month), "due_date_2": str(j.year)}


class ScenarioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)
        st = Student.objects.get(national_code="0000000078")
        st.father_national_code = "0000000094"
        st.save()
        call_command("create_parent_accounts", verbosity=0)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        o = override_settings(MEDIA_ROOT=self.media.name)
        o.enable()
        self.addCleanup(o.disable)
        site = SiteSettings.get()
        site.workday_end = dt.time(23, 59, 59)
        site.save()
        self.teacher = User.objects.get(username="0000000035")
        self.manager = User.objects.get(username="0000000027")
        self.counselor = User.objects.get(username="0000000051")
        self.student = User.objects.get(username="0000000078")
        self.parent = User.objects.get(username="0000000094")
        self.st = self.student.student

    def notes(self, user, **kw):
        return Notification.objects.filter(user=user, **kw)

    # ------------------------------------------------------------------ homework, from the teacher to the parent
    def test_homework_round_trip(self):
        c = self.st.school_class
        self.client.force_login(self.teacher)
        self.client.post(reverse("academics:homework_manage"), {
            "school_class": c.pk, "category": "classwork", "subject": "ریاضی", "title": "صفحه‌ی ۳۰", "description": "تمرین ۱ تا ۵",
            "link": "", "max_score": "20", "allow_files": "on", **jparts(timezone.localdate() + dt.timedelta(days=2))})
        hw = Homework.objects.get(title="صفحه‌ی ۳۰")
        self.assertTrue(self.notes(self.student, kind="homework").exists())          # the student hears about it
        # the student sees a tile and the page
        self.client.force_login(self.student)
        self.assertContains(self.client.get(reverse("hub:my_homework")), "صفحه‌ی ۳۰")
        self.assertContains(self.client.get(reverse("hub:homework_view", args=[hw.pk])), "تمرین ۱ تا ۵")
        # the parent sees it too
        self.client.force_login(self.parent)
        self.assertContains(self.client.get(reverse("hub:parent_exams"), follow=True), "صفحه‌ی ۳۰")
        # the teacher reminds the ones without an answer (student + parents)
        self.client.force_login(self.teacher)
        self.client.post(reverse("academics:homework_detail", args=[hw.pk]), {"remind": "1", "parents": "1"})
        self.assertTrue(self.notes(self.student, title__contains="یادآوری تکلیف").exists())
        self.assertTrue(self.notes(self.parent, title__contains="یادآوری تکلیف").exists())
        # the student answers with a photo → the teacher is told
        self.client.force_login(self.student)
        self.client.post(reverse("hub:homework_view", args=[hw.pk]),
                         {"action": "answer", "note": "حل کردم", "files": [jpeg()]})
        sub = HomeworkSubmission.objects.get(homework=hw, student=self.st)
        self.assertEqual(sub.files.count(), 1)
        self.assertTrue(self.notes(self.teacher, title__contains="جواب تکلیف").exists())
        # a second reminder skips the student who already answered
        self.client.force_login(self.teacher)
        before = self.notes(self.student, title__contains="یادآوری تکلیف").count()
        self.client.post(reverse("academics:homework_detail", args=[hw.pk]), {"remind": "1"})
        self.assertEqual(self.notes(self.student, title__contains="یادآوری تکلیف").count(), before)
        # the teacher checks it and gives a score → student + parent are told, the report card has it
        r = self.client.get(reverse("academics:homework_detail", args=[hw.pk]))
        self.assertContains(r, "حل کردم")
        self.client.post(reverse("academics:homework_detail", args=[hw.pk]),
                         {f"s{sub.pk}": "checked", f"f{sub.pk}": "آفرین", f"g{sub.pk}": "۱۹"})
        self.assertTrue(self.notes(self.student, title__contains="بررسی کرد").exists())
        self.assertTrue(self.notes(self.parent, kind="grades").exists())
        self.assertTrue(GradeEntry.objects.filter(student=self.st, batch=f"hw-{hw.pk}", score=19).exists())
        self.client.force_login(self.student)
        r = self.client.get(reverse("hub:homework_view", args=[hw.pk]))
        self.assertContains(r, "آفرین")
        self.client.post(reverse("hub:homework_view", args=[hw.pk]), {"action": "answer", "note": "دیر"})
        sub.refresh_from_db()
        self.assertEqual(sub.note, "حل کردم")                     # locked once the teacher has checked it

    # ------------------------------------------------------------------ absence: teacher → parent → teacher
    def test_absence_parent_message_and_reply(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("academics:attendance_take", args=[self.st.school_class_id]), {f"s{self.st.pk}": "absent"})
        self.assertTrue(self.notes(self.parent, kind="attendance").exists())
        self.client.force_login(self.parent)
        r = self.client.get(reverse("hub:parent_attendance"))
        self.assertContains(r, "st-absent")
        r = self.client.get(reverse("hub:compose"), {"kind": "text"})
        self.assertContains(r, f'value="{self.teacher.pk}"')                      # the teacher is reachable
        self.client.post(reverse("hub:compose"), {"kind": "text", "who": [self.teacher.pk], "subject": "غیبت امروز",
                                                  "body": "بیمار بود"})
        m = Message.objects.get(subject="غیبت امروز")
        self.client.force_login(self.teacher)
        r = self.client.get(reverse("hub:message", args=[m.pk]))
        self.assertContains(r, "پاسخ به")                                          # reply button
        self.client.post(reverse("hub:compose"), {"kind": "text", "who": [self.parent.pk], "subject": "پاسخ",
                                                  "body": "ممنون، ثبت شد"})
        reply = Message.objects.get(subject="پاسخ")
        self.client.force_login(self.parent)
        self.client.get(reverse("hub:message", args=[reply.pk]))
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(reverse("hub:sent_view", args=[reply.pk])), "✓✓ خوانده شد")

    # ------------------------------------------------------------------ circular: manager → teachers, with receipts
    def test_circular_receipts(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("hub:circular_new"), {"title": "جلسه‌ی شورا", "body": "پنجشنبه ساعت ۱۰",
                                                       "who": [self.teacher.pk]})
        c = Circular.objects.get(title="جلسه‌ی شورا")
        self.assertTrue(self.notes(self.teacher, kind="circulars").exists())
        self.client.force_login(self.teacher)
        self.client.get(reverse("hub:circular", args=[c.pk]))
        self.assertIsNotNone(c.recipients.get(user=self.teacher).read_at)

    # ------------------------------------------------------------------ task: manager → counsellor → manager
    def test_task_cycle(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("hub:task_new"), {"title": "گزارش ماهانه", "who": [self.counselor.pk], "priority": "high"})
        t = Task.objects.get(title="گزارش ماهانه")
        self.client.force_login(self.counselor)
        self.assertContains(self.client.get(reverse("hub:my_tasks")), "گزارش ماهانه")
        self.client.post(reverse("hub:task", args=[t.pk]), {"status": "done"})
        self.assertTrue(self.notes(self.manager, kind="tasks").exists())
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("hub:tasks_given")).status_code, 200)

    # ------------------------------------------------------------------ a closure reaches the students
    def test_closure_announced(self):
        self.client.force_login(self.manager)
        today = jdatetime.date.fromgregorian(date=timezone.localdate() + dt.timedelta(days=1)).strftime("%Y/%m/%d")
        self.client.post(reverse("hub:holidays"), {"date": today, "title": "آلودگی هوا", "kind": "closure",
                                                   "branch": self.st.branch_id, "notify": "1"})
        self.assertTrue(self.notes(self.student, title__contains="آلودگی هوا").exists())

    # ------------------------------------------------------------------ old links land on the new pages
    def test_old_links_redirect(self):
        for user, url, target in [(self.student, "/my/grades/", "/me/report/"), (self.parent, "/my/grades/", "/family/report/"),
                                  (self.student, "/my/homework/", "/me/homework/"), (self.teacher, "/messages/", "/inbox/"),
                                  (self.manager, "/tasks/", "/my-tasks/")]:
            self.client.force_login(user)
            r = self.client.get(url)
            self.assertEqual((r.status_code, r["Location"]), (302, target), url)


class SearchTests(TestCase):
    """typos, Arabic letter forms, partial words and word order"""
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)

    def test_forgiving_search(self):
        from core.models import Staff
        from core.search import smart_search
        Staff.objects.create(national_code="0000000132", first_name="علي", last_name="كريمي", gender="M", mobile="09120000555")
        qs = Staff.objects.all()
        for q in ["علی کریمی", "کریمی علی", "کریم", "۰۰۰۰۰۰۰۱۳۲", "علي"]:
            found, fuzzy = smart_search(qs, q, ["first_name", "last_name", "national_code"])
            self.assertTrue(found.filter(national_code="0000000132").exists(), q)
            self.assertFalse(fuzzy, q)
        found, fuzzy = smart_search(qs, "کرییمی", ["first_name", "last_name", "national_code"])     # typo
        self.assertTrue(fuzzy)
        self.assertEqual(found.first().national_code, "0000000132")
        self.client.force_login(User.objects.get(username="0000000019"))
        r = self.client.get(reverse("core:staff"), {"q": "كريمي"})
        self.assertContains(r, "كريمي")
