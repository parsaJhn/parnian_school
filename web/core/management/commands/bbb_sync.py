"""Every minute while online classes run: attendance minutes from the video server + mark finished classes.
Run once (cron / Task Scheduler every minute) or keep running: manage.py bbb_sync --loop 60"""
import datetime as dt
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from academics.models import OnlineClass
from hub import bbb
from hub.views_online import LATE, sync


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--loop", type=int, default=0, help="repeat every N seconds")

    def once(self):
        if not bbb.enabled():
            return 0
        now = timezone.now()
        n = 0
        for oc in OnlineClass.objects.filter(link="", ended_at__isnull=True, started_at__isnull=False,
                                             starts_at__gte=now - dt.timedelta(hours=6)):
            try:
                info = sync(oc)
            except bbb.BBBError:
                continue
            if info:
                n += 1
            elif oc.ends_at + LATE < now:
                # time is over and the room is closed on the video server → the class is finished
                oc.ended_at = now
                oc.save(update_fields=["ended_at"])
        return n

    def handle(self, *a, loop=0, **kw):
        while True:
            close_old_connections()
            try:
                n = self.once()
            except Exception as e:                                # noqa: BLE001 — keep the loop alive
                self.stderr.write(f"bbb_sync: {e}")
                n = -1
            if not loop:
                self.stdout.write(f"running classes synced: {n}")
                return
            time.sleep(loop)
