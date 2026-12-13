"""Emergency: turn off two-step login for one account (the person sets it up again at the next sign-in)."""
from django.core.management.base import BaseCommand, CommandError

from core.models import User
from core.twofa import disable


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("username")

    def handle(self, *a, username=None, **kw):
        u = User.objects.filter(username=username).first()
        if not u:
            raise CommandError("no such user")
        disable(u)
        self.stdout.write(f"two-step login reset for {u.display_name}")
