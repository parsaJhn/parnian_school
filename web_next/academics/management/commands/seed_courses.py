from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Builds the course catalog («فهرست درس‌های پایه‌ها») and links teachers (safe to run again)."

    def handle(self, *a, **kw):
        from academics.courses import seed
        seed(self.stdout)
