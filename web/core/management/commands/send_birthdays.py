"""Daily: birthday greetings to students (+ parents, SMS) and staff. Safe to run more than once a day."""
from django.core.management.base import BaseCommand

from hub.events import send_birthdays


class Command(BaseCommand):
    def handle(self, *a, **kw):
        self.stdout.write(f"birthday greetings sent: {send_birthdays()}")
