"""Round 8: read receipts only downwards, teachers ↔ counsellor, attendance corrections (logged, locked), exam bank,
holidays on the student calendar, poll option removal UI, single login box, the ☰ menu."""
import datetime as dt

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import AttendanceEdit, AttendanceRecord, Holiday, Student
from core.models import Message, SiteSettings, User


class Round8Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.teacher = User.objects.get(username="0000000035")
        self.manager = User.objects.get(username="0000000027")
        self.counselor = User.objects.get(username="0000000051")
        self.student = User.objects.get(username="0000000078")
        site = SiteSettings.get()
        site.workday_end = dt.time(23, 59, 59)
        site.save()

    def test_read_receipts_only_for_people_below(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("hub:compose"), {"kind": "text", "subject": "به مدیر", "body": "سلام",
                                                  "who": [self.manager.pk]})
        self.client.post(reverse("hub:compose"), {"kind": "text", "subject": "به شاگرد", "body": "سلام",
                                                  "who": [self.student.pk]})
        up, down = Message.objects.get(subject="به مدیر"), Message.objects.get(subject="به شاگرد")
        up.recipients.update(read_at=timezone.now())
        down.recipients.update(read_at=timezone.now())
        r = self.client.get(reverse("hub:sent_view", args=[up.pk]))
        self.assertNotContains(r, "✓✓ خوانده شد")
        self.assertContains(r, "ارسال شد")
        r = self.client.get(reverse("hub:sent_view", args=[down.pk]))
        self.assertContains(r, "✓✓ خوانده شد")

    def test_teacher_can_always_message_the_counsellor(self):
        self.client.force_login(self.teacher)
        r = self.client.get(reverse("hub:compose"), {"kind": "text", "to": self.counselor.pk})
        self.assertContains(r, f'value="{self.counselor.pk}"')
        st = Student.objects.get(national_code="0000000078")
        r = self.client.get(reverse("hub:counsel_file", args=[st.pk]))
        self.assertContains(r, "&to=")                               # a counsellor of the branch is preselected
        self.client.post(reverse("hub:compose"), {"kind": "text", "subject": "درباره‌ی دانش‌آموز", "body": "…",
                                                  "who": [self.counselor.pk]})
        self.assertTrue(Message.objects.filter(subject="درباره‌ی دانش‌آموز", recipients__user=self.counselor).exists())

    def test_attendance_edits_are_logged_and_locked_after_checkout(self):
        st = Student.objects.get(national_code="0000000078")
        url = reverse("academics:attendance_take", args=[st.school_class_id])
        self.client.force_login(self.teacher)
        self.client.post(url, {f"s{st.pk}": "present"})
        self.client.post(url, {f"s{st.pk}": "excused", f"n{st.pk}": "بیماری"})
        rec = AttendanceRecord.objects.get(student=st, session__date=timezone.localdate())
        self.assertEqual((rec.status, rec.note), ("excused", "بیماری"))
        self.assertEqual(AttendanceEdit.objects.count(), 1)
        self.assertTrue(self.manager.notifications.exists())
        from hub.models import StaffPunch
        StaffPunch.objects.create(user=self.teacher, kind="out", at=timezone.now(), method="manual", status="approved")
        self.client.post(url, {f"s{st.pk}": "absent"})
        rec.refresh_from_db()
        self.assertEqual(rec.status, "excused")                       # locked after «ثبت خروج»
        r = self.client.get(url, {"d": "1300/01/01"})
        self.assertEqual(r.status_code, 200)

    def test_exam_bank_and_no_ready_quizzes_tile(self):
        self.client.force_login(self.teacher)
        r = self.client.get(reverse("hub:exams"))
        self.assertContains(r, "بانک آزمون")
        self.assertNotContains(r, "بانک سؤالات")
        r = self.client.get(reverse("hub:quizzes"))
        self.assertNotContains(r, "آزمون‌های آماده")

    def test_holiday_on_student_calendar(self):
        Holiday.objects.create(date=timezone.localdate(), title="آلودگی هوا", kind="closure")
        self.client.force_login(self.student)
        r = self.client.get(reverse("hub:my_attendance"))
        self.assertContains(r, "آلودگی هوا")

    def test_manager_home_has_sections_and_menu(self):
        self.client.force_login(self.manager)
        r = self.client.get(reverse("core:home"))
        self.assertContains(r, 'id="mbar"')                        # the staff menu bar (click to open)
        self.assertContains(r, "app-sec")                          # the mosaic home in groups
        self.assertContains(r, "کارهای روزانه")
        self.assertContains(r, "بایگانی مدارک")
        self.assertContains(r, "اموال و تجهیزات")                  # مدیر شعبه و بالاتر

    def test_first_attendance_after_working_hours(self):
        """the first «ثبت» of the day works even after hours; only later changes are locked"""
        site = SiteSettings.get()
        site.workday_end = dt.time(0, 0, 1)
        site.save()
        st = Student.objects.get(national_code="0000000078")
        url = reverse("academics:attendance_take", args=[st.school_class_id])
        self.client.force_login(self.teacher)
        r = self.client.get(url)
        self.assertContains(r, "ثبت حضور و غیاب")
        self.client.post(url, {f"s{st.pk}": "absent"})
        rec = AttendanceRecord.objects.get(student=st, session__date=timezone.localdate())
        self.assertEqual(rec.status, "absent")
        r = self.client.get(url)
        self.assertContains(r, "ساعت کاری تمام شده")
        self.client.post(url, {f"s{st.pk}": "present"})
        rec.refresh_from_db()
        self.assertEqual(rec.status, "absent")
