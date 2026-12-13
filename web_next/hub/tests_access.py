"""«استفاده» vs «مدیریت»: everyone may use an app, only the people in charge may manage it.

Each check opens a management page (or sends a management action) as a person who should only use the app."""
from django.test import override_settings
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from academics.models import Student, TimetableSlot
from core.models import User

MANAGE_PAGES = ["library:desk", "library:lend", "library:add", "library:categories", "library:settings",
                "lab:desk", "lab:add", "hub:holidays", "workflow:tpl_list", "academics:class_new", "academics:student_new",
                "hub:password_reset", "hub:monitor", "core:staff", "hub:punch_qr", "core:permissions", "core:site_settings"]


@override_settings(WORKFLOW_ENABLED=True)          # the forms app is switched off in production for now
class UseVsManageTests(TestCase):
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

    def blocked(self, username, names):
        self.client.force_login(User.objects.get(username=username))
        for n in names:
            code = self.client.get(reverse(n)).status_code
            self.assertIn(code, (302, 403, 404), f"{username} → {n} ({code})")
            if code == 302:                                     # a redirect may only go to the login page
                self.assertIn("/login", self.client.get(reverse(n))["Location"], n)

    def test_students_and_parents_only_use(self):
        self.blocked("0000000078", MANAGE_PAGES + ["academics:students", "academics:homework_manage", "academics:quiz_manage", "hub:circular_new",
                                                   "lab:home"])
        self.blocked("0000000094", MANAGE_PAGES + ["academics:students", "academics:homework_manage", "hub:circular_new", "lab:home"])
        self.client.force_login(User.objects.get(username="0000000078"))
        for n in ["library:home", "library:catalog", "library:mine", "academics:my_schedule", "games:index"]:
            self.assertEqual(self.client.get(reverse(n)).status_code, 200, n)

    def test_teacher_uses_but_does_not_manage(self):
        self.blocked("0000000035", MANAGE_PAGES)              # (the list of own students is fine: view only)
        t = User.objects.get(username="0000000035")
        self.client.force_login(t)
        for n in ["library:home", "lab:home", "hub:timetable", "workflow:pick"]:
            self.assertEqual(self.client.get(reverse(n)).status_code, 200, n)
        # the weekly timetable: a teacher (even the homeroom teacher) only sees it
        c = Student.objects.get(national_code="0000000078").school_class
        c.homeroom_teacher = t.staff
        c.save()
        n = TimetableSlot.objects.filter(school_class=c).count()
        r = self.client.get(reverse("hub:timetable_class", args=[c.pk]))
        self.assertNotContains(r, 'name="weekday"')
        self.client.post(reverse("hub:timetable_class", args=[c.pk]), {"weekday": 0, "start": "12:00", "end": "13:00",
                                                                     "subject": "ورزش", "teacher": t.staff.pk})
        self.assertEqual(TimetableSlot.objects.filter(school_class=c).count(), n)

    def test_branch_manager_manages(self):
        m = User.objects.get(username="0000000027")
        self.client.force_login(m)
        for n in ["library:desk", "lab:desk", "hub:holidays", "workflow:tpl_list", "academics:students", "hub:monitor"]:
            self.assertEqual(self.client.get(reverse(n)).status_code, 200, n)
        c = Student.objects.get(national_code="0000000078").school_class
        before = TimetableSlot.objects.filter(school_class=c).count()
        self.client.post(reverse("hub:timetable_class", args=[c.pk]), {"weekday": 0, "start": "12:00", "end": "13:00",
                                                                     "subject": "ورزش", "teacher": ""})
        self.assertEqual(TimetableSlot.objects.filter(school_class=c).count(), before + 1)
