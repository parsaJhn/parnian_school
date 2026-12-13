"""Polite automatic reminders for overdue books and teaching aids.

The first reminder goes out on the first overdue day, then every `remind_every` days (library settings).
    python manage.py library_reminders            # once
    python manage.py library_reminders --loop 3600   # keep running (start_public.ps1 / server service)
"""
import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from library.models import Config, Loan
from library.views import remind


def run_once():
    today = timezone.localdate()
    sent = 0
    for kind in ("book", "aid"):
        every = max(1, Config.of(kind).remind_every)
        for ln in Loan.objects.filter(kind=kind, status="out", due_date__lt=today).select_related("item", "user"):
            if ln.last_reminder and (today - ln.last_reminder).days < every:
                continue
            if not ln.user.is_active:
                continue
            remind(ln)
            sent += 1
    return sent


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--loop", type=int, default=0, help="repeat every N seconds")

    def handle(self, *a, loop=0, **kw):
        while True:
            try:
                n = run_once()
                self.stdout.write(f"{timezone.now():%Y-%m-%d %H:%M} library reminders sent: {n}")
            except Exception as e:                 # noqa: BLE001 — keep the loop alive
                self.stderr.write(f"library reminders failed: {e}")
            if not loop:
                return
            time.sleep(loop)
