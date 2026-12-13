"""Online classes against a fake BigBlueButton server (checks every request's checksum, keeps meetings in memory)."""
import datetime as dt
import hashlib
import os
import urllib.parse
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import OnlineClass, SchoolClass
from core.models import User

from . import bbb
from .models import OnlineAttendance

ENV = {"PARNIAN_BBB_URL": "https://bbb.test/bigbluebutton/api/", "PARNIAN_BBB_SECRET": "s3cret", "PARNIAN_BBB_CAPACITY": "40"}


class FakeBBB:
    def __init__(self):
        self.meetings, self.calls = {}, []

    def __call__(self, url):
        base, _, qs = url.partition("?")
        name = base.rsplit("/", 1)[1]
        query, _, check = qs.rpartition("&checksum=")
        assert hashlib.sha1((name + query + "s3cret").encode()).hexdigest() == check, "bad checksum"
        p = dict(urllib.parse.parse_qsl(query))
        self.calls.append((name, p))
        ok = "<returncode>SUCCESS</returncode>"
        mid = p.get("meetingID")
        if name == "create":
            self.meetings.setdefault(mid, {"params": p, "people": []})
            return f"<response>{ok}<createTime>1700000000000</createTime><internalMeetingID>i-{mid}</internalMeetingID></response>".encode()
        if name == "isMeetingRunning":
            return f"<response>{ok}<running>{'true' if mid in self.meetings else 'false'}</running></response>".encode()
        if name == "getMeetingInfo":
            m = self.meetings.get(mid)
            if not m:
                return b"<response><returncode>FAILED</returncode><messageKey>notFound</messageKey></response>"
            att = "".join(f"<attendee><userID>{u}</userID><fullName>x</fullName><role>VIEWER</role></attendee>" for u in m["people"])
            return (f"<response>{ok}<running>true</running><createTime>1700000000000</createTime>"
                    f"<participantCount>{len(m['people'])}</participantCount><attendees>{att}</attendees></response>").encode()
        if name == "end":
            self.meetings.pop(mid, None)
            return f"<response>{ok}</response>".encode()
        if name == "getMeetings":
            ms = "".join(f"<meeting><meetingName>m</meetingName><meetingID>{k}</meetingID><participantCount>{len(v['people'])}"
                         f"</participantCount><videoCount>1</videoCount><running>true</running></meeting>" for k, v in self.meetings.items())
            return f"<response>{ok}<meetings>{ms}</meetings></response>".encode()
        if name == "getRecordings":
            return f"<response>{ok}<recordings></recordings><messageKey>noRecordings</messageKey></response>".encode()
        raise AssertionError(name)


class OnlineClassTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)
        call_command("complete_classes", verbosity=0)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.fake = FakeBBB()
        self.p1 = mock.patch.dict(os.environ, ENV)
        self.p2 = mock.patch.object(bbb, "_http_get", self.fake)
        self.p1.start(), self.p2.start()
        self.addCleanup(self.p1.stop), self.addCleanup(self.p2.stop)
        self.teacher = User.objects.get(username="0000000035")
        self.student = User.objects.get(username="0000000078")
        self.cls = SchoolClass.objects.get(pk=self.student.student.school_class_id)

    def make(self, mode="class", minutes_from_now=5):
        from core.jalali import to_jalali
        self.client.force_login(self.teacher)
        start = timezone.localtime() + dt.timedelta(minutes=minutes_from_now)
        j = to_jalali(start.date())
        r = self.client.post(reverse("hub:online"), {
            "school_class": self.cls.pk, "title": "ریاضی آنلاین", "duration_minutes": 45, "mode": mode,
            "date_0": j.day, "date_1": j.month, "date_2": j.year, "time": start.strftime("%H:%M")})
        oc = OnlineClass.objects.get(title="ریاضی آنلاین")
        self.assertRedirects(r, reverse("hub:online_class", args=[oc.pk]))
        return oc

    def test_full_class_journey(self):
        oc = self.make()
        # student before the teacher: waiting room, not the video server
        self.client.force_login(self.student)
        r = self.client.get(reverse("hub:online_join", args=[oc.pk]))
        self.assertContains(r, "منتظر معلم")
        self.assertFalse(self.client.get(reverse("hub:online_status", args=[oc.pk])).json()["running"])
        # teacher starts: room created with the load-saving defaults, teacher enters as host
        self.client.force_login(self.teacher)
        r = self.client.get(reverse("hub:online_start", args=[oc.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("https://bbb.test/bigbluebutton/api/join?"))
        self.assertIn("role=MODERATOR", r["Location"])
        created = self.fake.calls[[c[0] for c in self.fake.calls].index("create")][1]
        for k in ("webcamsOnlyForModerator", "lockSettingsDisableCam", "muteOnStart"):
            self.assertEqual(created[k], "true", k)
        self.assertEqual(created["record"], "false")
        self.assertIn("/online/cb/", created["meta_endCallbackUrl"])
        self.assertTrue(self.student.notifications.filter(title__contains="شروع شد").exists())
        # student now goes straight in, as a viewer, with his own user id
        self.client.force_login(self.student)
        self.assertTrue(self.client.get(reverse("hub:online_status", args=[oc.pk])).json()["running"])
        r = self.client.get(reverse("hub:online_join", args=[oc.pk]))
        self.assertIn("role=VIEWER", r["Location"])
        self.assertIn(f"userID={self.student.pk}", r["Location"])
        self.assertNotIn("force_listen_only", r["Location"])
        # attendance minutes from the server's participant list
        self.fake.meetings[bbb.meeting_id(oc)]["people"] = [str(self.student.pk)]
        a = OnlineAttendance.objects.get(online_class=oc, user=self.student)
        OnlineAttendance.objects.filter(pk=a.pk).update(last_seen=timezone.now() - dt.timedelta(minutes=3))
        call_command("bbb_sync", verbosity=0)
        a.refresh_from_db()
        self.assertEqual(a.minutes, 3)
        self.client.force_login(self.teacher)
        r = self.client.get(reverse("hub:online_class", args=[oc.pk]))
        self.assertContains(r, "الان در کلاس")
        self.assertContains(r, "۳ دقیقه")
        # teacher ends the class
        self.client.post(reverse("hub:online_end", args=[oc.pk]))
        oc.refresh_from_db()
        self.assertIsNotNone(oc.ended_at)
        self.assertNotIn(bbb.meeting_id(oc), self.fake.meetings)

    def test_webinar_mode_is_listen_only(self):
        oc = self.make(mode="webinar")
        self.client.get(reverse("hub:online_start", args=[oc.pk]))
        self.client.force_login(self.student)
        r = self.client.get(reverse("hub:online_join", args=[oc.pk]))
        self.assertIn("userdata-bbb_force_listen_only=true", r["Location"])

    def test_access_rules_and_callback(self):
        oc = self.make()
        other = User.objects.filter(kind="student", is_active=True).exclude(
            student__school_class_id=self.cls.pk).first()
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("hub:online_join", args=[oc.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("hub:online_start", args=[oc.pk])).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("hub:online_end_cb", args=[oc.pk, "forged"])).status_code, 404)
        from .views_online import _callback_sig
        self.assertEqual(self.client.get(reverse("hub:online_end_cb", args=[oc.pk, _callback_sig(oc)])).status_code, 200)
        oc.refresh_from_db()
        self.assertIsNotNone(oc.ended_at)
        # the teacher can reopen inside the time window (e.g. after a dropped connection)
        self.client.force_login(self.teacher)
        self.client.get(reverse("hub:online_start", args=[oc.pk]))
        oc.refresh_from_db()
        self.assertIsNone(oc.ended_at)

    def test_too_early_and_capacity_warning_and_status_page(self):
        oc = self.make(minutes_from_now=120)
        self.client.force_login(self.student)
        r = self.client.get(reverse("hub:online_join", args=[oc.pk]))
        self.assertContains(r, "هنوز باز نشده")
        self.client.force_login(self.teacher)
        r = self.client.get(reverse("hub:online_start", args=[oc.pk]))
        self.assertRedirects(r, reverse("hub:online_class", args=[oc.pk]))
        self.assertEqual([c for c, _ in self.fake.calls].count("create"), 0)
        # capacity 40: a second overlapping class makes the hour «full» → warning
        from core.jalali import to_jalali
        start = timezone.localtime(oc.starts_at)
        j = to_jalali(start.date())
        r = self.client.post(reverse("hub:online"), {
            "school_class": self.cls.pk, "title": "علوم آنلاین", "duration_minutes": 45, "mode": "class",
            "date_0": j.day, "date_1": j.month, "date_2": j.year, "time": start.strftime("%H:%M")}, follow=True)
        n = self.cls.students.filter(status="active").count()
        if 2 * (n + 1) > 40:
            self.assertContains(r, "ظرفیت سرور")
        founder = User.objects.get(username="0000000019")
        self.client.force_login(founder)
        r = self.client.get(reverse("hub:online_server"))
        self.assertContains(r, "سرور در دسترس است")

    def test_without_server_link_is_required(self):
        with mock.patch.dict(os.environ, {"PARNIAN_BBB_URL": "", "PARNIAN_BBB_SECRET": ""}):
            with mock.patch.object(bbb, "_file_cfg", lambda: {}):
                self.client.force_login(self.teacher)
                from core.jalali import to_jalali
                j = to_jalali(timezone.localdate())
                r = self.client.post(reverse("hub:online"), {
                    "school_class": self.cls.pk, "title": "بدون سرور", "duration_minutes": 45, "mode": "class",
                    "date_0": j.day, "date_1": j.month, "date_2": j.year, "time": "10:00"})
                self.assertFalse(OnlineClass.objects.filter(title="بدون سرور").exists())
                self.client.post(reverse("hub:online"), {
                    "school_class": self.cls.pk, "title": "با لینک", "duration_minutes": 45, "mode": "class",
                    "link": "https://www.skyroom.online/ch/x/y", "date_0": j.day, "date_1": j.month, "date_2": j.year,
                    "time": "10:00"})
                self.assertTrue(OnlineClass.objects.filter(title="با لینک").exists())
