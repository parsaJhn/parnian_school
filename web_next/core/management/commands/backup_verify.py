"""Open the newest backup with the private key and check it like a real restore (run monthly)."""
from django.core.management.base import BaseCommand

from core import backup


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--key", required=True, help="path of the PRIVATE key (from the USB stick)")
        p.add_argument("--local", action="store_true", help="check the newest local copy instead of the cloud copy")

    def handle(self, *a, key=None, local=False, **kw):
        r = backup.verify(key, "local" if local else "remote")
        self.stdout.write(f"{'OK' if r['ok'] else 'DAMAGED'}  {r['file']}  {r['counts']}")
