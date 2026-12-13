"""Photo compression, encrypted backups + restore, two-step login, IP throttle, private files, security headers."""
import io
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from core import backup, twofa
from core.models import User

from .models import Attachment


def jpeg_with_gps(w=4000, h=3000):
    im = Image.new("RGB", (w, h), (120, 160, 200))
    exif = Image.Exif()
    exif[0x0112] = 6                                          # orientation: rotated
    exif[0x8825] = {1: "N", 2: (35.0, 41.0, 0.0)}             # GPS info
    b = io.BytesIO()
    im.save(b, "JPEG", quality=95, exif=exif.tobytes())
    return b.getvalue()


class SecurityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.override = override_settings(MEDIA_ROOT=self.media.name)
        self.override.enable()
        self.addCleanup(self.override.disable)

    # ------------------------------------------------------------------ photos
    def test_photo_is_shrunk_upright_and_without_location(self):
        self.client.force_login(User.objects.get(username="0000000027"))
        st = User.objects.get(username="0000000051")
        raw = jpeg_with_gps()
        f = SimpleUploadedFile("IMG_1234.JPG", raw, content_type="image/jpeg")
        self.client.post(reverse("hub:task_new"), {"title": "عکس", "who": [st.pk], "files": [f]})
        a = Attachment.objects.get(task__title="عکس")
        self.assertTrue(a.file.name.endswith(".jpg"))
        self.assertLess(a.size, len(raw))
        self.assertEqual(a.size, a.file.size)
        im = Image.open(a.file.path)
        self.assertLessEqual(max(im.size), 1600)
        self.assertEqual(im.size, (1200, 1600))                # turned upright (portrait)
        self.assertNotIn(0x8825, im.getexif())                 # no GPS
        self.assertEqual(a.name, "IMG_1234.JPG")              # the name people see stays the same

    def test_transparent_png_keeps_transparency_and_small_files_untouched(self):
        from core.images import compress
        im = Image.new("RGBA", (2400, 2400), (255, 0, 0, 0))
        b = io.BytesIO()
        im.save(b, "PNG")
        f = SimpleUploadedFile("logo.png", b.getvalue())
        data, name = compress(f, "logo.png")
        self.assertTrue(name.endswith(".webp"))
        self.assertEqual(Image.open(io.BytesIO(data)).mode, "RGBA")
        small = io.BytesIO()
        Image.new("RGB", (300, 300)).save(small, "JPEG")
        self.assertIsNone(compress(SimpleUploadedFile("s.jpg", small.getvalue()), "s.jpg"))
        self.assertIsNone(compress(SimpleUploadedFile("x.pdf", b"%PDF-1.4"), "x.pdf"))

    # ------------------------------------------------------------------ backups
    def _fake_db(self, folder):
        p = Path(folder) / "live.sqlite3"
        con = sqlite3.connect(p)
        for t in ("core_user", "academics_student", "academics_gradeentry", "finance_payment"):
            con.execute(f"CREATE TABLE {t} (id INTEGER PRIMARY KEY, x TEXT)")
        con.executemany("INSERT INTO core_user (x) VALUES (?)", [("a",), ("b",), ("c",)])
        con.commit()
        con.close()
        return p

    def test_encrypted_backup_restore_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            live = self._fake_db(tmp)
            with mock.patch.object(backup, "SECRETS", tmp / "secrets"), \
                    mock.patch.object(backup, "db_path", lambda: live), \
                    mock.patch.dict(os.environ, {"PARNIAN_BACKUP_DIR": str(tmp / "bk"),
                                                 "PARNIAN_BACKUP_MIRROR": str(tmp / "mirror")}):
                priv = backup.make_keys(tmp / "usb" / "private.pem")
                r = backup.run_db()
                self.assertEqual(r["users"], 3)
                self.assertEqual(len(r["files"]), 3)                 # hourly + first daily + first monthly
                enc = tmp / "bk" / r["files"][0]
                blob = enc.read_bytes()
                self.assertNotIn(b"SQLite format", blob)             # unreadable without the key
                self.assertTrue((tmp / "mirror" / r["files"][0]).exists())
                v = backup.verify(priv, "local")
                self.assertTrue(v["ok"])
                self.assertEqual(v["counts"]["core_user"], 3)
                bad = bytearray(blob)
                bad[-40] ^= 1
                enc.write_bytes(bytes(bad))
                with self.assertRaises(Exception):                    # any change is detected
                    backup.restore_db(enc, priv)
                enc.write_bytes(blob)
                con = sqlite3.connect(live)
                con.execute("DELETE FROM core_user")                  # «vandalism»
                con.commit()
                con.close()
                res = backup.restore_db(enc, priv, apply=True)
                con = sqlite3.connect(live)
                self.assertEqual(con.execute("SELECT count(*) FROM core_user").fetchone()[0], 3)
                con.close()
                self.assertTrue(Path(res["previous_saved_as"]).exists())
                # files: encrypted copy in the mirror, restorable with the key
                media = Path(self.media.name)
                (media / "files").mkdir(parents=True)
                (media / "files" / "a.txt").write_bytes(b"hello")
                m = backup.run_media()
                self.assertEqual(m["files"], 1)
                self.assertEqual(backup.run_media()["files"], 0)      # unchanged files are not copied again
                out = tmp / "restored"
                self.assertEqual(backup.restore_media(priv, out), 1)
                self.assertEqual((out / "files" / "a.txt").read_bytes(), b"hello")

    # ------------------------------------------------------------------ two-step login
    def test_two_step_login_with_recovery_code(self):
        u = User.objects.get(username="0000000027")
        u.set_password("Strong-Pass-123")
        u.save()
        self.client.force_login(u)
        self.client.get(reverse("core:twofa_setup"))
        secret = self.client.session["2fa_new"]
        r = self.client.post(reverse("core:twofa_setup"), {"code": twofa._code(secret, int(time.time() // 30))})
        codes = r.context["codes"]
        u.refresh_from_db()
        self.assertTrue(u.totp_enabled)
        self.client.logout()
        r = self.client.post(reverse("core:login"), {"username": u.username, "password": "Strong-Pass-123"})
        self.assertRedirects(r, reverse("core:twofa_verify"))
        self.assertNotIn("_auth_user_id", self.client.session)               # password alone is not enough
        self.client.post(reverse("core:twofa_verify"), {"code": "000000"})
        self.assertNotIn("_auth_user_id", self.client.session)
        self.client.post(reverse("core:twofa_verify"), {"code": codes[0]})   # recovery code
        self.assertEqual(int(self.client.session["_auth_user_id"]), u.pk)
        self.client.logout()
        self.client.post(reverse("core:login"), {"username": u.username, "password": "Strong-Pass-123"})
        self.client.post(reverse("core:twofa_verify"), {"code": codes[0]})   # used once only
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_two_step_required_for_managers_when_enforced(self):
        founder = User.objects.get(username="0000000019")
        founder.is_demo = False
        founder.save()
        teacher = User.objects.get(username="0000000035")
        teacher.is_demo = False
        teacher.save()
        with mock.patch.dict(os.environ, {"PARNIAN_2FA_ENFORCE": "1"}):
            self.client.force_login(founder)
            self.assertRedirects(self.client.get(reverse("core:home")), reverse("core:twofa_setup"))
            self.client.force_login(teacher)
            self.assertEqual(self.client.get(reverse("core:home")).status_code, 200)

    # ------------------------------------------------------------------ throttle, files, headers
    def test_faked_forwarded_address_does_not_bypass_ip_limit(self):
        for i in range(31):
            self.client.post(reverse("core:login"), {"username": f"99999999{i:02d}", "password": "x"},
                             HTTP_X_FORWARDED_FOR=f"10.0.0.{i}, 203.0.113.7")
        r = self.client.post(reverse("core:login"), {"username": "1111111111", "password": "x"},
                             HTTP_X_FORWARDED_FOR="10.9.9.9, 203.0.113.7")
        self.assertContains(r, "از این اینترنت زیاد بود")

    def test_private_files_and_headers(self):
        (Path(self.media.name) / "files").mkdir(parents=True)
        (Path(self.media.name) / "files" / "abc.pdf").write_bytes(b"%PDF-1.4 test")
        (Path(self.media.name) / "files" / "abc.docx").write_bytes(b"PK")
        r = self.client.get("/media/files/abc.pdf")
        self.assertEqual(r.status_code, 302)                                  # not for visitors
        self.client.force_login(User.objects.get(username="0000000035"))
        r = self.client.get("/media/files/abc.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), b"%PDF-1.4 test")
        r.close()
        r = self.client.get("/media/files/abc.docx")
        self.assertEqual(r["Content-Disposition"], "attachment")
        r.close()
        self.assertEqual(self.client.get("/media/../../etc/passwd").status_code, 404)
        r = self.client.get(reverse("core:home"))
        self.assertIn("camera=(self)", r["Permissions-Policy"])
        self.assertIn("no-store", r["Cache-Control"])
