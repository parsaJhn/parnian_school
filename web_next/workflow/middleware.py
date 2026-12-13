"""While «فرم‌ها و درخواست‌ها» is switched off (settings.WORKFLOW_ENABLED), its pages show a short notice instead.
Nothing is deleted; turning the switch on brings everything back."""
from django.conf import settings
from django.shortcuts import render


class WorkflowSwitchMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith("/forms/") and not getattr(settings, "WORKFLOW_ENABLED", False):
            return render(request, "workflow/disabled.html", {"bar_title": "فرم‌ها و درخواست‌ها"}, status=200)
        return self.get_response(request)
