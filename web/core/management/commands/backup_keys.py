"""Create the backup key pair. The PUBLIC key stays on the server (it can only lock backups); the PRIVATE key is
written outside the site folders and must be copied to a USB stick / safe place and REMOVED from the server.
Without the private key no backup can ever be opened — keep two copies."""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core import backup


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--out", default=str(Path(backup.ROOT) / "secure" / "backup_private.pem"))
        p.add_argument("--force", action="store_true", help="replace an existing key pair (old backups need the OLD key)")

    def handle(self, *a, out=None, force=False, **kw):
        if backup.public_key_path().exists() and not force:
            raise CommandError("a key pair already exists; use --force only if the private key is lost")
        p = backup.make_keys(out)
        self.stdout.write(f"public key : {backup.public_key_path()}\nPRIVATE key: {p}\n"
                          "Copy the private key to two safe places (USB + password manager) and delete it from the server.")
