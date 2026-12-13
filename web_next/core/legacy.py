"""Pages of the first versions now live in the new apps («کارهای من», «پیام‌های من», «نمره‌ها و کارنامه»…).
Old links (bookmarks, old notifications) are sent to the new page, so nobody lands on an outdated screen that
does not follow the current rules."""
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect


@login_required
def tasks(request):
    return redirect("hub:tasks")


@login_required
def task_detail(request, pk):
    return redirect("hub:task", pk=pk)


@login_required
def messages_list(request):
    return redirect("hub:messages")


@login_required
def message_detail(request, pk):
    return redirect("hub:message", pk=pk)


@login_required
def my_grades(request):
    return redirect("hub:parent_report" if request.user.kind == "parent" else "hub:my_report")


@login_required
def my_homework(request):
    return redirect("hub:parent_exams" if request.user.kind == "parent" else "hub:my_homework")


@login_required
def my_online(request):
    return redirect("hub:my_online")
