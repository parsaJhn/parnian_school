"""بایگانی مدارک: managers file scans and find them again; teachers and students have no access."""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
import tempfile

from academics.models import Student
from core.models import User
from hub.launcher import archive_user

from .models import Document


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ArchiveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_upload_find_and_permissions(self):
        boss = next(u for u in User.objects.filter(kind="staff") if archive_user(u))
        st = Student.objects.filter(branch__in=boss.staff.roles.values("branch")).first() if not boss.is_superuser else Student.objects.first()
        self.client.force_login(boss)
        self.assertEqual(self.client.get("/archive/").status_code, 200)
        r = self.client.post("/archive/new/", {"title": "فرم ثبت‌نام قدیمی", "doc_date": "1404/06/10", "category": "parents",
                                              "doc_type": "form", "student": st.pk, "keywords": "ثبت نام",
                                              "files": [SimpleUploadedFile("scan.pdf", b"%PDF-1.4 test", "application/pdf")]})
        self.assertEqual(r.status_code, 302, r.content.decode()[:500])
        d = Document.objects.get()
        self.assertTrue(d.number.startswith("1404-"))
        self.assertEqual(d.branch_id, st.branch_id)
        self.assertContains(self.client.get("/archive/", {"q": st.last_name}), d.title)
        self.assertContains(self.client.get("/archive/", {"student": st.pk}), d.title)
        self.assertEqual(self.client.get(f"/archive/file/{d.files.get().pk}/").status_code, 200)
        r = self.client.post("/archive/new/", {"title": "بدون فایل", "doc_date": "1404/06/10", "category": "mgmt", "doc_type": "other"})
        self.assertEqual(r.status_code, 200)                                  # a file is required
        for u in User.objects.filter(kind__in=["student", "parent"])[:2]:
            self.client.force_login(u)
            self.assertEqual(self.client.get("/archive/").status_code, 403)
            self.assertEqual(self.client.get(f"/archive/file/{d.files.get().pk}/").status_code, 403)
        teacher = next(u for u in User.objects.filter(kind="staff") if not archive_user(u))
        self.client.force_login(teacher)
        self.assertEqual(self.client.get(f"/archive/{d.pk}/").status_code, 403)
