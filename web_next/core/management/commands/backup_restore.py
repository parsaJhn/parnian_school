"""Restore.
Database: `backup_restore --file X.enc --key private.pem` makes a restored copy next to the live database;
          add --apply (with the site STOPPED) to replace the live database (the current one is kept).
Files:    `backup_restore --media-to <folder> --key private.pem` decrypts every backed-up file."""
from django.core.management.base import BaseCommand, CommandError

from core import backup


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--key", required=True)
        p.add_argument("--file")
        p.add_argument("--apply", action="store_true")
        p.add_argument("--media-to")
        p.add_argument("--media-from", help="mirror folder (default: configured mirror, else cloud)")

    def handle(self, *a, key=None, file=None, apply=False, media_to=None, media_from=None, **kw):
        if file:
            self.stdout.write(str(backup.restore_db(file, key, apply)))
        elif media_to:
            self.stdout.write(f"{backup.restore_media(key, media_to, media_from)} files restored to {media_to}")
        else:
            raise CommandError("give --file or --media-to")
