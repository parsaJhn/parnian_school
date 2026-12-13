"""Run backups. Once: `backup_run` (database) · `backup_run --media` (database + files).
Service mode: `backup_run --loop` → database every hour, files every night (and at start), alert on failure."""
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from core import backup


def alert(text):
    try:
        from core.permissions import users_with_perm
        from core.tiles import notify
        notify(list(users_with_perm("dashboard.founder")), "messages", "⚠️ مشکل در پشتیبان‌گیری", text[:200], "/backups/")
    except Exception:                                    # noqa: BLE001
        pass


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--media", action="store_true")
        p.add_argument("--loop", action="store_true")
        p.add_argument("--every", type=int, default=3600)

    def once(self, media):
        try:
            r = backup.run_db()
            self.stdout.write(f"db backup {r['size'] // 1024} KB -> {', '.join(r['files'])}"
                              f"{' | ' + r['error'] if r['error'] else ''}")
            failed, msg = bool(r["error"]), r["error"]
        except Exception as e:                           # noqa: BLE001
            failed, msg = True, str(e)
            backup._write_status(db={"time": timezone.localtime().isoformat(), "error": msg})
            self.stderr.write(f"db backup FAILED: {e}")
        if media:
            r = backup.run_media()
            self.stdout.write(f"files: {r.get('files', 0)} new/changed{' | ' + r['error'] if r.get('error') else ''}")
        return failed, msg

    def handle(self, *a, media=False, loop=False, every=3600, **kw):
        if not loop:
            self.once(media)
            return
        last_media_day, was_failing = None, False
        while True:
            close_old_connections()
            now = timezone.localtime()
            do_media = last_media_day is None or (now.hour >= 2 and last_media_day != now.date())
            failed, msg = self.once(do_media)
            if do_media:
                last_media_day = now.date()
            if failed and not was_failing:
                alert(msg)
            was_failing = failed
            time.sleep(every)
