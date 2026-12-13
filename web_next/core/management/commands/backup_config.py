"""Where backups go. Stored in data/app/secrets/backup.json (never in the database, never in git).
  backup_config --mirror E:/parnian_backups
  backup_config --endpoint https://<s3-endpoint> --bucket parnian-backup --access-key K --secret-key S
  backup_config --show          backup_config --test"""
import json

from django.core.management.base import BaseCommand

from core import backup


class Command(BaseCommand):
    def add_arguments(self, p):
        for a in ("--local", "--mirror", "--endpoint", "--bucket", "--access-key", "--secret-key", "--region", "--prefix"):
            p.add_argument(a)
        p.add_argument("--show", action="store_true")
        p.add_argument("--test", action="store_true", help="upload a small test object to the cloud")

    def handle(self, *a, show=False, test=False, **kw):
        try:
            raw = json.loads((backup.SECRETS / "backup.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        raw.setdefault("remote", {})
        changed = False
        for k in ("local", "mirror"):
            if kw.get(k):
                raw[k], changed = kw[k], True
        for k in ("endpoint", "bucket", "access_key", "secret_key", "region", "prefix"):
            if kw.get(k):
                raw["remote"][k], changed = kw[k], True
        if changed:
            backup.save_cfg(raw)
        c = backup.cfg()
        r = c["remote"]
        self.stdout.write(f"local={c['local']}\nmirror={c['mirror'] or '-'}\nremote={r.get('endpoint') or '-'} "
                          f"bucket={r.get('bucket') or '-'} key={'set' if r.get('access_key') else '-'}")
        if test:
            backup._put_remote("test/hello.txt", b"parnian backup test")
            self.stdout.write("cloud upload OK")
