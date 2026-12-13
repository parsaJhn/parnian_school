"""Round 6: apps home, check-in/out, tasks, messages, circulars, report cards, bank, counselling, parents, privacy."""
import datetime as dt

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import AttendanceRecord, GradeEntry, SchoolClass, Student
from core.models import Message, SmsMessage, Task, User

from .models import BankQuestion, Circular, ParentLink, StaffPunch


class HubTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_school", demo=True, no_creds_file=True, verbosity=0)
        call_command("complete_classes", verbosity=0)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def as_(self, nc):
        u = User.objects.get(username=nc)
        self.client.force_login(u)
        return u

    def ok(self, name, *args, **params):
        r = self.client.get(reverse(name, args=args), params)
        self.assertEqual(r.status_code, 200, name)
        return r

    # ------------------------------------------------------------------ home + folders
    def test_home_apps_per_role(self):
        self.as_("0000000035")
        r = self.ok("core:home")
        for t in ["ثبت ورود", "ثبت خروج", "پیام‌های من", "آزمون‌ها و تکالیف", "نمره و کارنامه",
                  "پرونده‌های مشاوره و شرایط ویژه", "کلاس آنلاین", "برنامه‌ی هفتگی", "کتابخانه", "آزمایشگاه"]:
            self.assertContains(r, t)
        self.assertNotContains(r, "امور مالی")
        self.assertNotContains(r, "کارهای من")
        self.as_("0000000019")
        r = self.ok("core:home")
        self.assertNotContains(r, "ثبت ورود")              # the founder does not punch
        self.assertContains(r, "نظارت")
        self.ok("hub:folder", "admin")
        self.as_("0000000051")
        r = self.ok("core:home")
        self.assertContains(r, "پنل مشاوره")

    # ------------------------------------------------------------------ check-in / out
    def test_punch_manual_needs_approval_and_warnings(self):
        t = self.as_("0000000035")
        r = self.ok("hub:punch_out")
        self.assertContains(r, "STEPS=1")                   # check-out without check-in → warning
        now = timezone.localtime()
        self.client.post(reverse("hub:punch_in"), {"time": now.strftime("%H:%M"), "confirm": "0"})
        p = StaffPunch.objects.get(user=t)
        self.assertEqual((p.method, p.status), ("manual", "pending"))
        r = self.ok("hub:punch_in")                         # second check-in today → 2 confirmations
        self.assertContains(r, "STEPS=2")
        self.client.post(reverse("hub:punch_in"), {"time": now.strftime("%H:%M"), "confirm": "1"})
        self.assertEqual(StaffPunch.objects.filter(user=t).count(), 1)
        self.as_("0000000027")                              # branch manager approves
        self.client.post(reverse("hub:punch_approvals"), {"punch": p.pk, "decision": "approve"})
        p.refresh_from_db()
        self.assertEqual(p.status, "approved")

    def test_punch_qr_scan(self):
        from .views_punch import _sig
        t = self.as_("0000000035")
        b = t.staff.roles.exclude(branch=None).first().branch
        self.client.get(reverse("hub:punch_in"))
        r = self.client.get(reverse("hub:punch_scan", args=[b.pk, _sig(b, f"static:{b.pk}")]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(StaffPunch.objects.filter(user=t, method="qr", status="approved").exists())
        r = self.client.get(reverse("hub:punch_scan", args=[b.pk, "forged"]))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(StaffPunch.objects.filter(user=t).count(), 1)

    # ------------------------------------------------------------------ tasks: downwards only, must answer
    def test_task_only_downwards_and_status(self):
        self.as_("0000000035")                               # teachers: no «کارهای من» at all
        self.assertEqual(self.client.get(reverse("hub:tasks")).status_code, 403)
        self.assertEqual(self.client.get(reverse("hub:task_new")).status_code, 403)
        self.as_("0000000051")                               # counsellor: nobody below → cannot give tasks
        manager = User.objects.get(username="0000000027")
        self.client.post(reverse("hub:task_new"), {"title": "بالا", "who": [manager.pk]})
        self.assertFalse(Task.objects.filter(title="بالا").exists())
        self.as_("0000000027")
        teacher = User.objects.get(username="0000000035")
        st = User.objects.get(username="0000000078")
        counselor = User.objects.get(username="0000000051")
        self.client.post(reverse("hub:task_new"), {"title": "به معلم", "who": [teacher.pk, st.pk]})
        self.assertFalse(Task.objects.filter(title="به معلم").exists())
        self.client.post(reverse("hub:task_new"), {"title": "تمرین", "who": [counselor.pk]})
        task = Task.objects.get(title="تمرین")
        self.as_("0000000051")
        r = self.ok("hub:task", task.pk)
        self.assertContains(r, "انجام دادم")
        self.client.post(reverse("hub:task", args=[task.pk]), {"status": "done"})
        task.refresh_from_db()
        self.assertEqual(task.status, "done")

    # ------------------------------------------------------------------ messages + poll
    def test_message_and_poll_with_receipts(self):
        self.as_("0000000035")
        st = User.objects.get(username="0000000078")
        r = self.client.post(reverse("hub:compose"), {"kind": "poll", "subject": "اردو کجا؟", "opt": ["پارک", "موزه", "باغ"],
                                                      "who": [st.pk]})
        m = Message.objects.get(subject="اردو کجا؟")
        self.assertRedirects(r, reverse("hub:sent_view", args=[m.pk]))
        self.assertEqual(len(m.poll.questions.get().options), 3)
        self.as_("0000000078")
        self.ok("hub:message", m.pk)
        self.as_("0000000035")
        r = self.ok("hub:sent_view", m.pk)
        self.assertContains(r, "✓✓")

    # ------------------------------------------------------------------ circulars
    def test_circulars_sender_and_receipt(self):
        self.as_("0000000035")
        self.assertEqual(self.client.get(reverse("hub:circular_new")).status_code, 403)   # teachers can't send
        self.as_("0000000027")
        teacher = User.objects.get(username="0000000035")
        self.client.post(reverse("hub:circular_new"), {"title": "ساعت کاری", "body": "از شنبه ۷:۳۰", "who": [teacher.pk]})
        c = Circular.objects.get(title="ساعت کاری")
        self.as_("0000000035")
        self.ok("hub:circular", c.pk)
        self.assertIsNotNone(c.recipients.get().read_at)
        r = self.ok("hub:circular_list", box="all", q="ساعت")
        self.assertContains(r, "ساعت کاری")

    # ------------------------------------------------------------------ report cards + bank
    def test_report_card_and_bank(self):
        self.as_("0000000035")
        c = SchoolClass.objects.get(teachers__teacher__national_code="0000000035")
        s = c.students.filter(status="active").first()
        GradeEntry.objects.create(student=s, school_class=c, subject="ریاضی", title="میان‌ترم", score=15, max_score=20,
                                  category="continuous")
        r = self.ok("hub:report_student", s.pk, t="continuous")
        self.assertContains(r, "میان‌ترم")
        r = self.ok("hub:report_student", s.pk, t="comprehensive")
        self.assertContains(r, "کارنامه‌ی جامع")
        self.client.post(reverse("hub:bank_add"), {"kind": "mcq", "text": "۵×۵؟", "subject": "ریاضی", "c0": "۲۵", "c1": "۱۰",
                                                   "correct": "0", "difficulty": "easy"})
        self.assertTrue(BankQuestion.objects.filter(text="۵×۵؟").exists())
        j = self.client.get(reverse("hub:bank_json"), {"subject": "ریاضی"}).json()
        self.assertTrue(any(i["text"] == "۵×۵؟" for i in j["items"]))
        self.ok("hub:grading")
        self.ok("hub:quiz_archive")
        # one class → straight to its report cards (no picker)
        self.assertRedirects(self.client.get(reverse("hub:report_classes")), reverse("hub:report_class", args=[c.pk]))
        # the founder sees branch → grade → class tiles
        self.as_("0000000019")
        r = self.ok("hub:report_classes")
        self.assertContains(r, 'class="mt')

    # ------------------------------------------------------------------ attendance → parents (in-site + SMS)
    def test_absence_reaches_parents(self):
        s = Student.objects.get(national_code="0000000078")
        s.father_national_code = "0000000094"
        s.save()
        call_command("create_parent_accounts", verbosity=0)
        parent = User.objects.get(username="0000000094")
        self.assertEqual(parent.kind, "parent")
        import datetime as _dt
        from core.models import SiteSettings
        site = SiteSettings.get()
        site.workday_end = _dt.time(23, 59, 59)                 # the lock after working hours is tested elsewhere
        site.save()
        self.as_("0000000035")
        n_sms = SmsMessage.objects.count()
        self.client.post(reverse("academics:attendance_take", args=[s.school_class_id]), {f"s{s.pk}": "absent"})
        self.assertTrue(AttendanceRecord.objects.filter(student=s, status="absent").exists())
        self.assertEqual(SmsMessage.objects.count(), n_sms + 1)
        self.assertTrue(parent.notifications.filter(kind="attendance").exists())
        self.client.post(reverse("academics:attendance_take", args=[s.school_class_id]), {f"s{s.pk}": "absent"})
        self.assertEqual(SmsMessage.objects.count(), n_sms + 1)        # re-saving does not repeat the SMS
        self.client.force_login(parent)
        r = self.ok("core:home")
        self.assertContains(r, "کارنامه و نمره‌ها")
        for n in ["hub:parent_report", "hub:parent_attendance", "hub:parent_exams", "hub:parent_timetable",
                  "hub:parent_finance"]:
            self.ok(n)
        r = self.ok("hub:parent_attendance")
        self.assertContains(r, "غایب")

    def test_parent_registration_match(self):
        s = Student.objects.get(national_code="0000000078")
        s.father_national_code = "0000000094"
        s.save()
        r = self.client.post(reverse("core:verify") + "?as=parent", {"national_code": "0000000094", "mobile": "09120000009"})
        self.assertRedirects(r, reverse("core:verify_code"), fetch_redirect_response=False)
        self.assertTrue(ParentLink.objects.filter(user__username="0000000094", student=s).exists())
        r = self.client.post(reverse("core:verify") + "?as=parent", {"national_code": "0000000094", "mobile": "09129999999"})
        self.assertEqual(r.status_code, 200)

    # ------------------------------------------------------------------ counselling
    def test_counselor_desk_file_and_calendar(self):
        from academics.models import CounselingSession
        from core.jalali import to_jalali
        self.as_("0000000051")
        s = Student.objects.get(national_code="0000000078")
        self.ok("hub:counseling")
        self.ok("hub:counsel_student", s.pk)
        # search with one hit jumps straight into the file
        r = self.client.get(reverse("hub:counseling"), {"q": s.national_code})
        self.assertRedirects(r, reverse("hub:counsel_student", args=[s.pk]), fetch_redirect_response=False)
        # a session in the future = planned → on the desk, the calendar and the home page
        when = timezone.localtime() + dt.timedelta(hours=2)
        if when.date() != timezone.localdate():
            when = timezone.localtime().replace(hour=23, minute=30)
        jd = to_jalali(when.date()).strftime("%Y/%m/%d")
        self.client.post(reverse("hub:counsel_student", args=[s.pk]),
                         {"what": "session", "date": jd, "time": when.strftime("%H:%M"), "minutes": "30",
                          "with_whom": "parents", "title": "جلسه با والدین"})
        se = CounselingSession.objects.get(title="جلسه با والدین")
        self.assertEqual(se.status, "planned")
        self.assertContains(self.ok("hub:counseling"), s.last_name)
        self.assertContains(self.ok("core:home"), "جلسه با والدین")
        self.assertContains(self.ok("hub:counsel_week"), s.last_name)
        # one tap: held → asks for the notes
        r = self.client.post(reverse("hub:counsel_session_status", args=[se.pk]), {"status": "done"})
        se.refresh_from_db()
        self.assertEqual(se.status, "done")
        self.assertTrue(r["Location"].startswith(reverse("hub:counsel_session", args=[se.pk])))
        self.client.post(reverse("hub:counsel_session", args=[se.pk]),
                         {"date": jd, "time": "10:00", "minutes": "30", "status": "done", "notes": "گفتگوی خوب"})
        se.refresh_from_db()
        self.assertEqual(se.notes, "گفتگوی خوب")
        # a message to a teacher is delivered AND kept in the file's history
        teacher = User.objects.get(username="0000000035")
        self.client.post(reverse("hub:counsel_student", args=[s.pk]),
                         {"what": "message", "notes": "پیشرفت خوب بود", "to": [teacher.pk]})
        m = Message.objects.get(body="پیشرفت خوب بود")
        self.assertEqual(m.recipients.get().user, teacher)
        self.assertTrue(CounselingSession.objects.filter(kind="message", notes="پیشرفت خوب بود").exists())
        self.assertContains(self.ok("hub:counsel_student", s.pk), "پیام فرستاده شد")
        # print / Word / Excel
        self.ok("hub:counsel_dossier", s.pk)
        self.assertEqual(self.client.get(reverse("hub:counsel_dossier", args=[s.pk]), {"export": "xlsx"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("hub:counsel_dossier", args=[s.pk]), {"export": "doc"}).status_code, 200)
        # the teacher still sees only the summary page
        self.as_("0000000035")
        self.assertContains(self.ok("hub:counsel_files"), s.last_name)
        self.assertNotContains(self.ok("hub:counsel_file", s.pk), "گفتگوی خوب")

    def test_student_events_and_dossier(self):
        from core.jalali import to_jalali
        self.as_("0000000027")
        s = Student.objects.get(national_code="0000000078")
        s.allergies = "بادام زمینی"
        s.save()
        r = self.client.post(reverse("academics:student_detail", args=[s.pk]),
                             {"form": "event", "date": to_jalali(timezone.localdate()).strftime("%Y/%m/%d"),
                              "kind": "praise", "title": "برنده‌ی مسابقه", "body": ""}, follow=True)
        self.assertContains(r, "برنده‌ی مسابقه")
        self.assertContains(r, "بادام زمینی")                    # «شرایط ویژه» built from the allergy field
        r = self.ok("academics:student_dossier", s.pk)
        self.assertContains(r, "برنده‌ی مسابقه")

    def test_forms_app_switched_off(self):
        self.as_("0000000035")
        r = self.client.get("/forms/")
        self.assertContains(r, "موقتاً غیرفعال")
        self.assertNotContains(self.ok("core:home"), "فرم‌ها و درخواست‌ها")

    def test_academic_year_rollover(self):
        from academics import years as Y
        from academics.models import AcademicYear, ClassEnrollment, SchoolClass, TimetableSlot
        from finance.models import student_balance
        self.as_("0000000035")
        self.assertEqual(self.client.get(reverse("academics:years")).status_code, 403)
        self.as_("0000000019")                                       # founder
        s = Student.objects.get(national_code="0000000078")
        old_class, old_grade, bal = s.school_class, s.grade, student_balance(s)["balance"]
        cur = Y.current_code()
        new = Y.next_code(cur)
        self.ok("academics:years")
        r = self.client.post(reverse("academics:years"), {"do": "rollover", "new_code": new, "confirm": "اشتباه"})
        self.assertEqual(Y.current_code(), cur)                       # wrong confirmation → nothing happens
        self.client.post(reverse("academics:years"), {"do": "rollover", "new_code": new, "confirm": new,
                                                      "copy_teachers": "1"})
        self.assertEqual(Y.current_code(), new)
        self.assertTrue(AcademicYear.objects.get(code=cur).closed_at)
        s.refresh_from_db()
        self.assertIsNone(s.school_class_id)
        self.assertGreater(s.grade.sort_order, old_grade.sort_order)        # one grade up
        self.assertEqual(student_balance(s)["balance"], bal)                  # debts carried over
        self.assertTrue(ClassEnrollment.objects.filter(student=s, school_class=old_class, term=cur).exists())
        old_class.refresh_from_db()
        self.assertFalse(old_class.is_active)
        new_classes = SchoolClass.objects.filter(academic_year=new, is_active=True)
        self.assertTrue(new_classes.exists())
        self.assertFalse(TimetableSlot.objects.filter(school_class__in=new_classes).exists())   # timetable reset
        # bulk placement
        target = new_classes.filter(grade=s.grade).first() or SchoolClass.objects.create(
            branch=s.branch, grade=s.grade, name="آزمایشی")
        self.ok("academics:year_assign")
        self.client.post(reverse("academics:year_assign"), {"to": target.pk, "s": [s.pk]})
        s.refresh_from_db()
        self.assertEqual(s.school_class_id, target.pk)
        # header switch to the past year: read-only, the old class and its students are visible
        self.client.get(reverse("academics:year_switch"), {"y": cur})
        r = self.ok("hub:report_class", old_class.pk)
        self.assertContains(r, s.last_name)
        self.assertContains(r, "فقط مشاهده")
        r = self.client.post(reverse("hub:task_new"), {"title": "x"})
        self.assertEqual(r.status_code, 302)
        self.client.get(reverse("academics:year_switch"))
        self.assertNotContains(self.ok("core:home"), "فقط مشاهده، تغییری")

    def test_referral_to_file_flow(self):
        from academics.models import CounselingCase, CounselingSession
        from core.jalali import to_jalali
        s = Student.objects.get(national_code="0000000078")
        CounselingCase.objects.filter(student=s).delete()
        counselor = User.objects.get(username="0000000051")
        # a teacher refers the student (the reason is required)
        self.as_("0000000035")
        self.ok("hub:counsel_refer")
        self.ok("hub:counsel_refer", student=s.pk)
        self.client.post(reverse("hub:refer_student", args=[s.pk]), {"note": ""})
        self.assertFalse(Task.objects.filter(kind="referral", student=s).exists())
        self.client.post(reverse("hub:refer_student", args=[s.pk]), {"note": "گوشه‌گیر است", "priority": "urgent"})
        t = Task.objects.get(kind="referral", student=s, assignee=counselor)
        self.assertEqual(t.priority, "urgent")
        self.assertContains(self.ok("hub:counsel_refer"), "هنوز دیده نشده")
        # the counsellor sees it on the desk; opening the file marks it as seen
        self.as_("0000000051")
        self.assertContains(self.ok("hub:counseling"), "گوشه‌گیر است")
        self.assertContains(self.ok("hub:counsel_student", s.pk), "شروع پرونده")
        t.refresh_from_db()
        self.assertEqual(t.status, "doing")
        self.assertRedirects(self.client.get(reverse("hub:task", args=[t.pk])),
                             reverse("hub:counsel_student", args=[s.pk]), fetch_redirect_response=False)
        # «تشکیل پرونده» from the referral → the referral is closed with that outcome
        self.client.post(reverse("hub:counsel_student", args=[s.pk]), {"what": "open_case", "ref": t.pk, "priority": "urgent"})
        self.assertEqual(CounselingCase.objects.filter(student=s, is_open=True).count(), 1)
        t.refresh_from_db()
        self.assertEqual(t.status, "done")
        # booking: a busy slot is refused, a free one accepted
        when = timezone.localtime() + dt.timedelta(days=1)
        jd = to_jalali(when.date()).strftime("%Y/%m/%d")
        self.client.post(reverse("hub:counsel_session_new"), {"student": s.pk, "date": jd, "time": "10:00", "minutes": "30"})
        r = self.client.post(reverse("hub:counsel_session_new"),
                             {"title": "جلسه با معلمان", "date": jd, "time": "10:15", "minutes": "30"}, follow=True)
        self.assertContains(r, "جلسه‌ی دیگری دارید")
        self.client.post(reverse("hub:counsel_session_new"),
                         {"title": "جلسه با معلمان", "date": jd, "time": "11:00", "minutes": "30"})
        self.assertEqual(CounselingSession.objects.filter(counselor=counselor, status="planned").count(), 2)
        # close the file; the history stays
        self.client.post(reverse("hub:counsel_student", args=[s.pk]), {"what": "close_case", "summary": "بهبود یافت"})
        self.assertFalse(CounselingCase.objects.filter(student=s, is_open=True).exists())
        self.assertContains(self.ok("hub:counsel_student", s.pk), "تاریخچه")
        # the referrer sees the outcome, not the notes
        self.as_("0000000035")
        self.assertContains(self.ok("hub:counsel_refer"), "پرونده‌ی مشاوره تشکیل شد")
        # old addresses still work
        self.as_("0000000051")
        self.assertRedirects(self.client.get(reverse("hub:counsel_students")), reverse("hub:counsel_cases"),
                             fetch_redirect_response=False)
        for name in ("counsel_cases", "counsel_referrals", "counsel_sessions", "counsel_new", "counsel_week"):
            self.ok("hub:" + name)

    def test_counsel_panel_start_and_shared_notes(self):
        """referral → «شروع پرونده» → one session with a note for the teacher and for the parents"""
        from academics.models import CounselingCase, CounselingSession
        from core.jalali import to_jalali
        from hub.models import ParentLink
        s = Student.objects.get(national_code="0000000078")
        counselor = User.objects.get(username="0000000051")
        teacher = User.objects.get(username="0000000035")
        self.as_("0000000035")
        self.client.post(reverse("hub:refer_student", args=[s.pk]), {"note": "در کلاس ساکت شده", "priority": "normal"})
        t = Task.objects.get(kind="referral", student=s, assignee=counselor)
        self.as_("0000000051")
        self.assertContains(self.ok("hub:counsel_referrals"), "در کلاس ساکت شده")
        r = self.client.post(reverse("hub:counsel_student", args=[s.pk]), {"what": "start", "ref": t.pk})
        self.assertTrue(r["Location"].endswith("#compose"))
        case = CounselingCase.objects.get(student=s, is_open=True)
        self.assertEqual(case.title, "در کلاس ساکت شده")
        t.refresh_from_db()
        self.assertEqual(t.status, "done")
        page = self.ok("hub:counsel_student", s.pk)
        self.assertContains(page, "نکته برای معلم")
        self.assertContains(page, "نکته برای والدین")
        parent = ParentLink.objects.filter(student=s).select_related("user").first()
        today = to_jalali(timezone.localdate()).strftime("%Y/%m/%d")
        data = {"what": "entry", "kind": "session", "date": today, "time": "09:00", "minutes": "45",
                "with_whom": "student", "status": "done", "notes": "محرمانه: نگران امتحان است",
                "teacher_note": "لطفاً تشویقش کنید", "to_t": [teacher.pk]}
        if parent:
            data.update({"parent_note": "خواب منظم مهم است", "to_p": [parent.user_id]})
        self.client.post(reverse("hub:counsel_student", args=[s.pk]), data)
        se = CounselingSession.objects.get(notes="محرمانه: نگران امتحان است")
        self.assertEqual(se.teacher_note, "لطفاً تشویقش کنید")
        self.assertTrue(Message.objects.filter(body="لطفاً تشویقش کنید", recipients__user=teacher).exists())
        self.assertFalse(Message.objects.filter(body__contains="محرمانه").exists())
        if parent:
            self.assertTrue(Message.objects.filter(body="خواب منظم مهم است", recipients__user=parent.user).exists())
        # a note for the teacher without a ticked teacher is refused
        r = self.client.post(reverse("hub:counsel_student", args=[s.pk]),
                             {"what": "entry", "kind": "note", "teacher_note": "بدون گیرنده"}, follow=True)
        self.assertContains(r, "دست‌کم یک معلم")
        # a future date belongs to «تنظیم وقت», not to the composer
        fut = to_jalali(timezone.localdate() + dt.timedelta(days=3)).strftime("%Y/%m/%d")
        r = self.client.post(reverse("hub:counsel_student", args=[s.pk]),
                             {"what": "entry", "date": fut, "notes": "x"}, follow=True)
        self.assertContains(r, "نمی‌تواند در آینده باشد")
        self.client.post(reverse("hub:counsel_student", args=[s.pk]),
                         {"what": "book", "date": fut, "time": "10:00", "minutes": "30", "with_whom": "parents"})
        planned = CounselingSession.objects.get(case=case, status="planned")
        # «شروع جلسه» on a planned session completes THAT session
        self.assertContains(self.client.get(reverse("hub:counsel_student", args=[s.pk]), {"se": planned.pk}),
                            f'name="se" value="{planned.pk}"')
        # everything is on the sessions list; the teacher sees the shared note, not the confidential one
        self.assertContains(self.ok("hub:counsel_sessions"), "نگران امتحان")
        self.as_("0000000035")
        page = self.ok("hub:counsel_file", s.pk)
        self.assertContains(page, "لطفاً تشویقش کنید")
        self.assertNotContains(page, "نگران امتحان")

    # ------------------------------------------------------------------ supervision privacy
    def test_monitor_hides_superiors(self):
        founder = User.objects.get(username="0000000019")
        teacher = User.objects.get(username="0000000035")
        Task.objects.create(title="کار محرمانه‌ی موسس", assigned_by=founder, assignee=teacher)
        Task.objects.create(title="کار عادی", assigned_by=teacher, assignee=User.objects.get(username="0000000078"))
        self.as_("0000000027")
        r = self.ok("hub:monitor_list", "tasks")
        self.assertContains(r, "کار عادی")
        self.assertNotContains(r, "کار محرمانه‌ی موسس")
        self.as_("0000000019")
        r = self.ok("hub:monitor_list", "tasks")
        self.assertContains(r, "کار محرمانه‌ی موسس")
        self.as_("0000000035")
        self.assertEqual(self.client.get(reverse("hub:monitor")).status_code, 403)

    def test_online_and_timetable(self):
        self.as_("0000000035")
        r = self.ok("hub:online", new=1)
        self.assertContains(r, "کلاس آنلاین جدید")
        self.ok("hub:timetable")
        self.as_("0000000078")
        self.ok("hub:my_online")

    def test_birthdays(self):
        from .events import send_birthdays
        n = send_birthdays()                               # demo student's birthday is today
        self.assertGreaterEqual(n, 1)
        self.assertEqual(send_birthdays(), 0)              # idempotent

    # ------------------------------------------------------------------ password reset by a manager
    def test_manager_password_reset_and_forced_change(self):
        import re
        teacher = User.objects.get(username="0000000035")
        founder = User.objects.get(username="0000000019")
        self.as_("0000000035")
        self.assertEqual(self.client.get(reverse("hub:password_reset")).status_code, 403)
        self.as_("0000000027")
        r = self.ok("hub:password_reset", q="0000000035")
        self.assertContains(r, "آموزگار")
        r = self.ok("hub:password_reset", q="0000000019")
        self.assertNotContains(r, 'name="user"')                        # the founder is above a branch manager
        self.assertEqual(self.client.post(reverse("hub:password_reset"), {"user": founder.pk}).status_code, 404)
        r = self.client.post(reverse("hub:password_reset"), {"user": teacher.pk})
        pw = re.search(r'class="mono pw-big">([a-z0-9]{8})<', r.content.decode()).group(1)
        teacher.refresh_from_db()
        self.assertTrue(teacher.must_change_password)
        self.assertNotIn(pw, teacher.password)                           # stored only as a hash
        self.client.logout()
        self.client.post(reverse("core:login"), {"username": "0000000035", "password": pw})
        self.assertRedirects(self.client.get(reverse("core:home")), reverse("core:change_password"))
        self.client.post(reverse("core:change_password"), {"old": pw, "password1": "Kelas-Sabz-77", "password2": "Kelas-Sabz-77"})
        teacher.refresh_from_db()
        self.assertFalse(teacher.must_change_password)
        self.ok("core:home")
