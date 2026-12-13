"""Forms engine: fill → approve / return / reject, confidentiality, what parents see, anonymity, numbering, print,
Excel and the template builder."""
from django.test import override_settings
import datetime as dt
import json

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from academics.models import Student
from core.models import Notification, User

from .models import FormTemplate, Submission


@override_settings(WORKFLOW_ENABLED=True)          # the forms app is switched off in production for now
class FormsTests(TestCase):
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
        self.teacher = User.objects.get(username="0000000035")
        self.manager = User.objects.get(username="0000000027")
        self.counselor = User.objects.get(username="0000000051")
        self.parent = User.objects.get(username="0000000094")
        self.st = Student.objects.get(national_code="0000000078")

    def test_leave_request_approved_by_manager(self):
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(reverse("workflow:pick")), "درخواست مرخصی")
        r = self.client.post(reverse("workflow:fill", args=["leave"]), {"f_kind": "ساعتی", "f_from": "1405/09/12",
                                                                         "f_hours": "۲", "f_reason": "دکتر"})
        sub = Submission.objects.get(template__code="leave")
        self.assertRedirects(r, reverse("workflow:detail", args=[sub.pk]))
        self.assertEqual(sub.status, "pending")
        self.assertTrue(sub.number.endswith("-00001"))
        self.assertTrue(Notification.objects.filter(user=self.manager, kind="forms").exists())
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse("workflow:inbox")), "درخواست مرخصی")
        self.client.post(reverse("workflow:detail", args=[sub.pk]), {"decision": "returned"})     # needs a reason
        sub.refresh_from_db()
        self.assertEqual(sub.status, "pending")
        self.client.post(reverse("workflow:detail", args=[sub.pk]), {"decision": "returned", "comment": "ساعت را بنویسید"})
        sub.refresh_from_db()
        self.assertEqual(sub.status, "returned")
        self.client.force_login(self.teacher)
        self.client.post(reverse("workflow:refill", args=["leave", sub.pk]), {"f_kind": "ساعتی", "f_from": "1405/09/12",
                                                                             "f_hours": "۱۰ تا ۱۲", "f_reason": "دکتر"})
        sub.refresh_from_db()
        self.assertEqual(sub.status, "pending")
        self.client.force_login(self.manager)
        self.client.post(reverse("workflow:detail", args=[sub.pk]), {"decision": "approved"})
        sub.refresh_from_db()
        self.assertEqual(sub.status, "approved")
        self.assertEqual(sub.steps.count(), 4)              # sent, returned, sent again, approved
        self.assertTrue(all(s.signature for s in sub.steps.all()))
        self.assertContains(self.client.get(reverse("workflow:print", args=[sub.pk])), sub.number.translate(
            str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")))

    def test_required_fields_and_validation(self):
        self.client.force_login(self.teacher)
        r = self.client.post(reverse("workflow:fill", args=["leave"]), {"f_kind": "ساعتی"})
        self.assertContains(r, "را کامل کنید")
        self.assertFalse(Submission.objects.exists())

    def test_praise_reaches_the_parent_but_warning_of_other_child_does_not(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("workflow:fill", args=["praise"]), {"student": self.st.pk, "f_reason": "کمک به دوستش",
                                                                      "f_kind": "کارت آفرین"})
        sub = Submission.objects.get(template__code="praise")
        self.assertEqual(sub.status, "done")
        self.client.force_login(self.parent)
        r = self.client.get(reverse("workflow:about_me"))
        self.assertContains(r, "تشویق")
        self.assertEqual(self.client.get(reverse("workflow:detail", args=[sub.pk])).status_code, 200)
        other = Student.objects.exclude(pk=self.st.pk).filter(status="active").first()
        self.client.force_login(self.manager)
        self.client.post(reverse("workflow:fill", args=["warning"]), {"student": other.pk, "f_reason": "x",
                                                                       "f_level": "تذکر شفاهی"})
        w = Submission.objects.filter(template__code="warning").first()
        if w:
            self.client.force_login(self.parent)
            self.assertEqual(self.client.get(reverse("workflow:detail", args=[w.pk])).status_code, 404)

    def test_counselling_referral_is_confidential(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("workflow:fill", args=["counsel-referral"]), {"student": self.st.pk, "f_reason": "گوشه‌گیری",
                                                                                "f_urgency": "مهم"})
        sub = Submission.objects.get(template__code="counsel-referral")
        self.client.force_login(self.counselor)
        self.assertContains(self.client.get(reverse("workflow:inbox")), "ارجاع به مشاور")
        self.client.force_login(self.parent)
        self.assertEqual(self.client.get(reverse("workflow:detail", args=[sub.pk])).status_code, 404)
        # the branch manager sees what the counsellor sees (owner's rule, 1405-09-18); other staff still do not
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("workflow:detail", args=[sub.pk])).status_code, 200)
        other_teacher = User.objects.filter(staff__roles__role__code="teacher").exclude(pk=self.teacher.pk).exclude(
            staff__roles__role__code__in=["branch_manager", "general_manager", "founder", "counselor"]).first()
        if other_teacher:
            self.client.force_login(other_teacher)
            self.assertEqual(self.client.get(reverse("workflow:detail", args=[sub.pk])).status_code, 404)

    def test_anonymous_feedback(self):
        self.client.force_login(self.parent)
        self.client.post(reverse("workflow:fill", args=["feedback"]), {"f_kind": "پیشنهاد", "f_topic": "سرویس",
                                                                        "f_text": "ساعت سرویس زودتر باشد", "anonymous": "1"})
        sub = Submission.objects.get(template__code="feedback")
        self.assertTrue(sub.anonymous)
        self.client.force_login(self.manager)
        r = self.client.get(reverse("workflow:detail", args=[sub.pk]))
        self.assertContains(r, "بی‌نام")
        self.assertNotContains(r, self.parent.display_name)

    def test_archive_excel_and_builder(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("workflow:tpl_new"), {
            "title": "فرم آزمایشی", "category": "office", "fillers": ["staff"], "approvers": "branch_manager",
            "fields_json": json.dumps([{"label": "موضوع", "type": "text", "required": True},
                                       {"label": "رنگ", "type": "choice", "options": ["قرمز", "آبی"]}])})
        self.assertEqual(r.status_code, 302)
        t = FormTemplate.objects.get(title="فرم آزمایشی")
        self.assertEqual([f["type"] for f in t.fields], ["text", "choice"])
        self.client.force_login(self.teacher)
        self.client.post(reverse("workflow:fill", args=[t.code]), {f"f_{t.fields[0]['key']}": "تست", f"f_{t.fields[1]['key']}": "آبی"})
        self.client.force_login(self.manager)
        x = self.client.get(reverse("workflow:archive"), {"export": "xlsx"})
        self.assertEqual(x.content[:2], b"PK")
        r = self.client.get(reverse("workflow:archive"), {"q": "تست"})
        self.assertContains(r, "فرم آزمایشی")
