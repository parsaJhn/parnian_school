"""One login box for everyone: students, language learners, staff and parents all land on their own home."""
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from academics.models import Student
from core.models import User
from hub.models import ParentLink

PW = "Door-Test-2026"


class LoginDoorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)
        call_command("complete_classes", verbosity=0)
        cls.users = {}
        st = User.objects.get(username="0000000078")
        learner = User.objects.filter(kind="student", is_active=True,
                                      student__branch__name__contains="زبان").first()
        staff = User.objects.get(username="0000000035")
        parent = User.objects.create(username="0000000094", kind="parent", first_name="پدر")
        ParentLink.objects.create(user=parent, student=st.student, relation="father")
        for key, u in (("student", st), ("learner", learner), ("staff", staff), ("parent", parent)):
            u.set_password(PW)
            u.save()
            cls.users[key] = u

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_everyone_through_the_same_box(self):
        for group, user in self.users.items():
            self.client.logout()
            r = self.client.post(reverse("core:login"), {"username": user.username, "password": PW})
            self.assertEqual(r.status_code, 302, group)
            self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)
            home = self.client.get(r["Location"], follow=True).content.decode()
            self.assertIn(user.first_name, home)

    def test_old_door_links_still_work(self):
        r = self.client.post(reverse("core:login") + "?as=staff", {"username": self.users["student"].username,
                                                                   "password": PW})
        self.assertEqual(r.status_code, 302)

    def test_next_and_wrong_password(self):
        r = self.client.post(reverse("core:login") + "?next=/inbox/", {"username": self.users["staff"].username, "password": PW})
        self.assertRedirects(r, "/inbox/", fetch_redirect_response=False)
        self.client.logout()
        r = self.client.post(reverse("core:login"), {"username": self.users["parent"].username, "password": "wrong"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
