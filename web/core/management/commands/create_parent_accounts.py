"""Create parent logins for every active student whose father / mother national code AND mobile are known."""
from django.core.management.base import BaseCommand

from academics.models import Student
from hub.models import ParentLink
from hub.parents import ensure_parents


class Command(BaseCommand):
    def handle(self, *a, **kw):
        n_students = 0
        for s in Student.objects.filter(status="active"):
            if ensure_parents(s):
                n_students += 1
        users = ParentLink.objects.values("user").distinct().count()
        self.stdout.write(f"students with a parent account: {n_students}; parent accounts: {users}; "
                          f"links: {ParentLink.objects.count()}")
