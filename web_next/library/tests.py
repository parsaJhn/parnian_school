"""Library + teaching aids: who sees what, request → ready → out → return, renew, overdue reminders, fuzzy search,
donations, deputy roles."""
import datetime as dt

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Branch, Message, OrgRole, Staff, StaffRole, User

from .models import Category, Donation, Item, Loan
from .search import norm, rank


def make_staff(nc, role_code, branch):
    from core.management.commands.setup_school import Command as Setup
    s = Staff.objects.create(national_code=nc, first_name="نمونه", last_name=role_code, gender="F", mobile="09120000099")
    StaffRole.objects.create(staff=s, role=OrgRole.objects.get(code=role_code), branch=branch)
    Setup()._user_for_staff(s)
    return User.objects.get(pk=s.user_id)


class LibraryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)
        cls.branch = User.objects.get(username="0000000078").student.branch
        cls.cult = make_staff("0000000108", "deputy_cult", cls.branch)
        cls.edu = make_staff("0000000116", "deputy_edu", cls.branch)
        cat = Category.objects.get(kind="book", name="داستان و رمان")
        cls.book = Item.objects.create(kind="book", title="شازده کوچولو", author="آنتوان دوسنت‌اگزوپری", category=cat,
                                       grades="4,5,6", copies=1, branch=cls.branch)
        cls.mic = Item.objects.create(kind="aid", title="میکروسکوپ نوری", category=Category.objects.get(
            kind="aid", name="وسایل آزمایشگاهی"), copies=2, branch=cls.branch)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.student = User.objects.get(username="0000000078")
        self.teacher = User.objects.get(username="0000000035")

    def test_who_sees_what(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("library:home")).status_code, 200)
        self.assertEqual(self.client.get(reverse("lab:home")).status_code, 403)
        self.assertEqual(self.client.get(reverse("library:desk")).status_code, 403)
        home = self.client.get("/", follow=True).content.decode()
        self.assertIn("کتابخانه", home)
        self.assertNotIn('href="/lab/', home)
        self.assertNotIn("آزمایشگاه", home)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse("lab:home")).status_code, 200)
        self.assertEqual(self.client.get(reverse("lab:desk")).status_code, 403)
        self.client.force_login(self.cult)
        self.assertEqual(self.client.get(reverse("library:desk")).status_code, 200)
        self.assertEqual(self.client.get(reverse("lab:desk")).status_code, 403)
        self.client.force_login(self.edu)
        self.assertEqual(self.client.get(reverse("lab:desk")).status_code, 200)
        self.assertEqual(self.client.get(reverse("library:desk")).status_code, 403)

    def test_search_is_forgiving(self):
        self.assertEqual(norm("كتاب‌ي"), "کتاب ی")
        items = list(Item.objects.filter(kind="book"))
        self.assertEqual(rank(items, "شازده")[0], [self.book])
        self.assertEqual(rank(items, "كوچولو")[0], [self.book])            # Arabic kaf
        found, fuzzy = rank(items, "شاذده")                                 # typo
        self.assertEqual(found, [self.book])
        self.assertTrue(fuzzy)
        self.client.force_login(self.student)
        r = self.client.get(reverse("library:catalog"), {"q": "اگزوپری", "g": "5"})
        self.assertContains(r, "شازده کوچولو")
        r = self.client.get(reverse("library:catalog"), {"g": "9"})
        self.assertNotContains(r, "شازده کوچولو")

    def test_request_ready_out_return_and_renew(self):
        self.client.force_login(self.student)
        self.client.post(reverse("library:item", args=[self.book.pk]), {"act": "request"})
        ln = Loan.objects.get(user=self.student)
        self.assertEqual(ln.status, "requested")
        self.client.force_login(self.cult)
        self.client.post(reverse("library:desk"), {"loan": ln.pk, "act": "ready", "t": "requested"})
        self.client.post(reverse("library:desk"), {"loan": ln.pk, "act": "out", "t": "ready", "due": ""})
        ln.refresh_from_db()
        self.assertEqual(ln.status, "out")
        self.assertEqual(ln.due_date, timezone.localdate() + dt.timedelta(days=30))
        self.client.force_login(self.student)
        self.client.post(reverse("library:mine"), {"loan": ln.pk, "act": "renew"})
        ln.refresh_from_db()
        self.assertEqual(ln.renewals, 1)
        self.assertEqual(ln.due_date, timezone.localdate() + dt.timedelta(days=60))
        self.client.post(reverse("library:mine"), {"loan": ln.pk, "act": "renew"})      # only one renewal allowed
        ln.refresh_from_db()
        self.assertEqual(ln.renewals, 1)
        self.client.force_login(self.cult)
        self.client.post(reverse("library:desk"), {"loan": ln.pk, "act": "return", "t": "out"})
        ln.refresh_from_db()
        self.assertEqual(ln.status, "returned")

    def test_overdue_reminder_once_then_every_few_days(self):
        ln = Loan.objects.create(kind="book", item=self.book, user=self.student, status="out",
                                 due_date=timezone.localdate() - dt.timedelta(days=2))
        call_command("library_reminders", verbosity=0)
        call_command("library_reminders", verbosity=0)
        ln.refresh_from_db()
        self.assertEqual(ln.reminders, 1)
        m = Message.objects.filter(recipients__user=self.student).latest("id")
        self.assertIn("شازده کوچولو", m.body)
        self.assertIn("سپاسگزاریم", m.body)
        self.client.force_login(self.cult)
        r = self.client.get(reverse("library:home"))
        self.assertContains(r, "روز دیرکرد")
        self.client.post(reverse("library:desk"), {"loan": ln.pk, "act": "remind", "t": "late"})
        ln.refresh_from_db()
        self.assertEqual(ln.reminders, 2)

    def test_lab_request_with_dates_and_availability(self):
        self.client.force_login(self.teacher)
        today = timezone.localdate()
        import jdatetime
        j = lambda d: jdatetime.date.fromgregorian(date=d).strftime("%Y/%m/%d")
        self.client.post(reverse("lab:item", args=[self.mic.pk]), {"act": "request", "need_from": j(today + dt.timedelta(days=1)),
                                                                    "need_to": j(today + dt.timedelta(days=3)), "qty": 2})
        ln = Loan.objects.get(user=self.teacher, kind="aid")
        self.assertEqual(ln.qty, 2)
        self.client.force_login(self.edu)
        self.client.post(reverse("lab:desk"), {"loan": ln.pk, "act": "out", "t": "requested", "due": ""})
        ln.refresh_from_db()
        self.assertEqual(ln.status, "out")
        self.assertEqual(ln.due_date, today + dt.timedelta(days=3))             # due = end of the requested range
        from .views import free
        self.assertEqual(free(self.mic, today + dt.timedelta(days=2), today + dt.timedelta(days=2)), 0)
        self.assertEqual(free(self.mic, today + dt.timedelta(days=10), today + dt.timedelta(days=12)), 2)

    def test_donation_becomes_book(self):
        self.client.force_login(self.student)
        self.client.post(reverse("library:donate"), {"title": "قصه‌های مجید", "author": "هوشنگ مرادی کرمانی",
                                                     "count": 2, "note": "سالم است"})
        d = Donation.objects.get()
        self.client.force_login(self.cult)
        r = self.client.post(reverse("library:donations"), {"d": d.pk, "act": "received"})
        self.assertIn(f"donation={d.pk}", r["Location"])
        self.client.post(reverse("library:add") + f"?donation={d.pk}", {
            "title": "قصه‌های مجید", "author": "هوشنگ مرادی کرمانی", "copies": 2, "branch": self.branch.pk,
            "grade_set": ["5", "6"]})
        d.refresh_from_db()
        self.assertEqual(d.status, "accepted")
        self.assertEqual(d.item.donated_by, self.student)
        self.assertEqual(d.item.grades, "5,6")

    def test_deputies_apps(self):
        self.client.force_login(self.cult)
        home = self.client.get("/", follow=True).content.decode()
        for t in ["ثبت ورود", "درخواست‌ها", "پیام‌های من", "بخشنامه‌ها", "کتابخانه", "برنامه‌ی هفتگی"]:
            self.assertIn(t, home)
        self.assertNotIn('href="/monitoring/"', home)              # no supervision page
        r = self.client.get(reverse("hub:timetable"), follow=True)
        self.assertContains(r, "برنامه‌ی جامع")
        self.assertEqual(self.client.get(reverse("hub:task_new")).status_code, 200)
