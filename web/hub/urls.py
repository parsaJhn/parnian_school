from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.urls import path

from . import (views_reportcard, views_counsel, bank, launcher, views_backup, views_homework, views_online, views_password, views_circulars, views_exams, views_messages, views_monitor, views_parent, views_punch,
               views_requests, views_school, views_tasks)


@login_required
def folder(request, code):
    if code not in launcher.APPS or not launcher.APPS[code][7]:
        raise Http404
    t = launcher.tile(request.user, code)
    if not t:
        raise Http404
    return render(request, "hub/folder.html", {"folder": t, "bar_title": t["title"]})


app_name = "hub"
urlpatterns = [
    path("app/<slug:code>/", folder, name="folder"),
    # ---------------------------------------------------------------- check-in / out
    path("punch/in/", views_punch.punch, {"kind": "in"}, name="punch_in"),
    path("punch/out/", views_punch.punch, {"kind": "out"}, name="punch_out"),
    path("p/<int:branch_id>/<str:sig>/", views_punch.punch_scan, name="punch_scan"),
    path("punch/qr/", views_punch.punch_qr, name="punch_qr"),
    path("punch/qr/<int:branch_id>.svg", views_punch.punch_qr_svg, name="punch_qr_svg"),
    path("punch/kiosk/<int:branch_id>/", views_punch.punch_kiosk, name="punch_kiosk"),
    path("punch/approvals/", views_punch.punch_approvals, name="punch_approvals"),
    path("punch/report/", views_punch.punch_report, name="punch_report"),
    # ---------------------------------------------------------------- tasks
    path("my-tasks/", views_tasks.tasks, name="tasks"),
    path("requests/", views_requests.requests_home, name="requests"),
    path("requests/new/", views_requests.request_new, name="request_new"),
    path("follow-up/", views_requests.followups_page, name="followups"),
    path("students/<int:pk>/refer/", views_requests.refer_student, name="refer_student"),
    path("my-tasks/list/", views_tasks.my_tasks, name="my_tasks"),
    path("my-tasks/new/", views_tasks.task_new, name="task_new"),
    path("my-tasks/given/", views_tasks.tasks_given, name="tasks_given"),
    path("my-tasks/<int:pk>/", views_tasks.task_view, name="task"),
    # ---------------------------------------------------------------- messages
    path("inbox/", views_messages.messages_hub, name="messages"),
    path("inbox/received/", views_messages.inbox, name="inbox"),
    path("inbox/sent/", views_messages.sent, name="sent"),
    path("inbox/sent/<int:pk>/", views_messages.sent_view, name="sent_view"),
    path("inbox/new/", views_messages.compose, name="compose"),
    path("inbox/<int:pk>/", views_messages.message_open, name="message"),
    # ---------------------------------------------------------------- circulars
    path("circulars/", views_circulars.circulars, name="circulars"),
    path("circulars/list/", views_circulars.circular_list, name="circular_list"),
    path("circulars/new/", views_circulars.circular_new, name="circular_new"),
    path("circulars/<int:pk>/", views_circulars.circular_view, name="circular"),
    # ---------------------------------------------------------------- exams, grading, bank
    path("exams/", views_exams.exams, name="exams"),
    path("exams/quizzes/", views_exams.quizzes, name="quizzes"),
    path("exams/grading/", views_exams.grading, name="grading"),
    path("exams/grading/<int:pk>/", views_exams.grading_quiz, name="grading_quiz"),
    path("exams/grading/<int:pk>/<int:att_pk>/", views_exams.attempt_review, name="attempt_review"),
    path("exams/bank/", bank.bank_hub, name="bank"),
    path("exams/bank/list/", bank.bank_list, name="bank_list"),
    path("exams/bank/add/", bank.bank_add, name="bank_add"),
    path("exams/bank/<int:pk>/edit/", bank.bank_add, name="bank_edit"),
    path("exams/bank/json/", bank.bank_json, name="bank_json"),
    path("exams/bank/<int:pk>/used/", bank.bank_used, name="bank_used"),
    path("exams/ready/", bank.quiz_archive, name="quiz_archive"),
    path("exams/ready/<int:pk>/send/", bank.quiz_resend, name="quiz_resend"),
    # ---------------------------------------------------------------- grades & report cards
    path("gradebook/", views_reportcard.home, name="gradebook"),
    path("gradebook/classes/", views_reportcard.home, name="report_classes"),
    path("gradebook/class/<int:pk>/", views_reportcard.class_view, name="report_class"),
    path("gradebook/student/<int:pk>/", views_reportcard.student_view, name="report_student"),
    # ---------------------------------------------------------------- counselling
    path("counsel-files/", views_school.counsel_files, name="counsel_files"),
    path("counsel-files/<int:pk>/", views_school.counsel_file, name="counsel_file"),
    path("counseling/", views_counsel.counseling, name="counseling"),
    path("counseling/student/<int:pk>/", views_counsel.counsel_student, name="counsel_student"),
    path("counseling/student/<int:pk>/dossier/", views_counsel.counsel_dossier, name="counsel_dossier"),
    path("counseling/session/new/", views_counsel.counsel_session_new, name="counsel_session_new"),
    path("counseling/session/<int:pk>/", views_counsel.counsel_session, name="counsel_session"),
    path("counseling/session/<int:pk>/status/", views_counsel.counsel_session_status, name="counsel_session_status"),
    path("counseling/week/", views_counsel.counsel_week, name="counsel_week"),
    path("counseling/sessions/", views_counsel.counsel_sessions, name="counsel_sessions"),
    path("counseling/refer/", views_counsel.counsel_refer, name="counsel_refer"),
    # old addresses of the previous version → the desk / the file
    path("counseling/students/", views_counsel.legacy, name="counsel_students"),
    path("counseling/new/", views_counsel.counsel_new, name="counsel_new"),
    path("counseling/cases/", views_counsel.counsel_cases, name="counsel_cases"),
    path("counseling/student/<int:pk>/note/", views_counsel.legacy, name="counsel_note"),
    path("counseling/referrals/", views_counsel.counsel_referrals, name="counsel_referrals"),
    path("counseling/referrals/<int:pk>/", views_counsel.legacy, name="counsel_referral"),
    path("counseling/appointment/new/", views_counsel.legacy, name="appointment_new"),
    path("counseling/appointment/<int:pk>/", views_counsel.legacy, name="appointment_edit"),
    # ---------------------------------------------------------------- online, timetable
    path("online/", views_online.online, name="online"),
    path("online/server/", views_online.online_server, name="online_server"),
    path("online/<int:pk>/", views_online.online_class, name="online_class"),
    path("online/<int:pk>/start/", views_online.online_start, name="online_start"),
    path("online/<int:pk>/end/", views_online.online_end, name="online_end"),
    path("online/<int:pk>/join/", views_online.online_join, name="online_join"),
    path("online/<int:pk>/status/", views_online.online_status, name="online_status"),
    path("online/<int:pk>/delete/", views_online.online_delete, name="online_delete"),
    path("online/cb/<int:pk>/<str:sig>/", views_online.online_end_cb, name="online_end_cb"),
    path("me/online/", views_online.my_online, name="my_online"),
    path("timetable/", views_school.timetable, name="timetable"),
    path("holidays/", views_school.holidays, name="holidays"),
    path("timetable/class/<int:pk>/", views_school.timetable_class, name="timetable_class"),
    path("password-reset/", views_password.password_reset, name="password_reset"),
    path("backups/", views_backup.backups, name="backups"),
    # ---------------------------------------------------------------- supervision
    path("monitoring/", views_monitor.monitor, name="monitor"),
    path("monitoring/<slug:kind>/", views_monitor.monitor_list, name="monitor_list"),
    # ---------------------------------------------------------------- students
    path("me/attendance/", views_school.my_attendance, name="my_attendance"),
    path("me/exams/", views_exams.my_exams, name="my_exams"),
    path("me/homework/", views_homework.my_homework, name="my_homework"),
    path("me/homework/<int:pk>/", views_homework.homework_view, name="homework_view"),
    path("me/report/", views_reportcard.my_report, name="my_report"),
    # ---------------------------------------------------------------- parents
    path("family/report/", views_parent.parent_report, name="parent_report"),
    path("family/attendance/", views_parent.parent_attendance, name="parent_attendance"),
    path("family/exams/", views_parent.parent_exams, name="parent_exams"),
    path("family/timetable/", views_parent.parent_timetable, name="parent_timetable"),
    path("family/finance/", views_parent.parent_finance, name="parent_finance"),
]
