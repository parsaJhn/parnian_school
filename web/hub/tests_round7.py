"""Student homework tiles + page + answers, the simple student message form, .jfif photos, rejected-file warning."""
import datetime as dt
import io
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from academics.models import Homework, HomeworkSubmission
from core.models import Message, User

from .models import Attachment


def jpeg(name="a.jpg", size=(2400, 1800)):
    b = io.BytesIO()
    Image.new("RGB", size, (40, 90, 160)).save(b, "JPEG", quality=92)
    return SimpleUploadedFile(name, b.getvalue(), content_type="image/jpeg")


class Round7Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)
        call_command("complete_classes", verbosity=0)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        o = override_settings(MEDIA_ROOT=self.media.name)
        o.enable()
        self.addCleanup(o.disable)
        self.teacher = User.objects.get(username="0000000035")
        self.student = User.objects.get(username="0000000078")

    def hw(self, title, days):
        st = self.student.student
        hw = Homework.objects.create(school_class=st.school_class, subject="ریاضی", title=title, created_by=self.teacher,
                                     due_date=timezone.localdate() + dt.timedelta(days=days), description="صفحه‌ی ۱۰")
        HomeworkSubmission.objects.create(homework=hw, student=st)
        return hw

    def test_homework_tiles_until_deadline_and_full_page(self):
        now = self.hw("تمرین امروز", 0)
        later = self.hw("تمرین هفته", 5)
        old = self.hw("تمرین قدیمی", -3)
        self.client.force_login(self.student)
        r = self.client.get(reverse("hub:my_homework"))
        html = r.content.decode()
        current = html.split("تکالیف گذشته")[0]
        self.assertIn("تمرین امروز", current)                        # a tile until the deadline
        self.assertIn('class="mt', current)
        self.assertIn("مهلت: امروز", html)
        self.assertIn("۵ روز مانده", html)
        self.assertIn("تمرین قدیمی", html.split("تکالیف گذشته")[1])          # past ones go to the archive
        # full page: no «انجام دادم» (the teacher marks it); answer + photo only if the teacher allows files
        r = self.client.get(reverse("hub:homework_view", args=[later.pk]))
        self.assertContains(r, "صفحه‌ی ۱۰")
        self.assertNotContains(r, 'value="done"')
        self.client.post(reverse("hub:homework_view", args=[later.pk]), {"action": "done"})
        sub = HomeworkSubmission.objects.get(homework=later, student=self.student.student)
        self.assertNotEqual(sub.status, "done")
        self.client.post(reverse("hub:homework_view", args=[later.pk]),
                         {"action": "answer", "note": "بی‌فایل", "files": [jpeg("x.jpg")]})
        self.assertFalse(HomeworkSubmission.objects.get(homework=later, student=self.student.student).files.exists())
        now.allow_files = True
        now.save(update_fields=["allow_files"])
        self.client.post(reverse("hub:homework_view", args=[now.pk]),
                         {"action": "answer", "note": "جواب: ۴۲", "files": [jpeg("دفتر.jfif")]})
        sub = HomeworkSubmission.objects.get(homework=now, student=self.student.student)
        self.assertEqual(sub.note, "جواب: ۴۲")
        f = sub.files.get()
        self.assertTrue(f.file.name.endswith(".jpg"))
        self.assertLessEqual(max(Image.open(f.file.path).size), 1600)
        self.assertTrue(self.teacher.notifications.filter(title__contains="جواب تکلیف").exists())
        # the teacher sees the answer
        self.client.force_login(self.teacher)
        r = self.client.get(reverse("academics:homework_detail", args=[now.pk]))
        self.assertContains(r, "جواب: ۴۲")
        # another student cannot open it
        other = User.objects.filter(kind="student", is_active=True).exclude(pk=self.student.pk).first()
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("hub:homework_view", args=[now.pk])).status_code, 404)

    def test_student_message_one_recipient_from_short_list(self):
        self.client.force_login(self.student)
        r = self.client.get(reverse("hub:compose"))
        self.assertContains(r, 'name="to"')
        self.assertContains(r, "آموزگار")
        self.assertNotContains(r, 'name="grp"')                           # no group sending
        self.assertNotContains(r, "نظرسنجی")
        founder = User.objects.get(username="0000000019")
        self.client.post(reverse("hub:compose"), {"to": founder.pk, "body": "سلام"})
        self.assertFalse(Message.objects.filter(body="سلام", sender=self.student).exists())
        r = self.client.post(reverse("hub:compose"), {"to": self.teacher.pk, "body": "سؤال دارم", "files": [jpeg()]})
        m = Message.objects.get(body="سؤال دارم")
        self.assertEqual(list(m.recipients.values_list("user_id", flat=True)), [self.teacher.pk])
        self.assertTrue(m.files.get().is_image)

    def test_jfif_photo_and_rejected_file_warning(self):
        dep = User.objects.get(username="0000000027")
        self.client.force_login(dep)
        self.client.post(reverse("hub:compose"), {"kind": "text", "subject": "عکس", "body": "x", "who": [self.teacher.pk],
                                                  "files": [jpeg("photo.jfif")]})
        a = Attachment.objects.get(message__subject="عکس")
        self.assertTrue(a.is_image)
        r = self.client.post(reverse("hub:compose"), {"kind": "text", "subject": "بد", "body": "x", "who": [self.teacher.pk],
                                                      "files": [SimpleUploadedFile("virus.exe", b"MZ")]}, follow=True)
        self.assertContains(r, "فایل پیوست نشد")
        self.assertContains(r, "virus.exe")
