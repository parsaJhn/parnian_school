"""Finish online payments whose return from the bank was lost. Once, or --loop SECONDS."""
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from finance import online


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--loop", type=int, default=0)

    def handle(self, *a, loop=0, **kw):
        while True:
            close_old_connections()
            try:
                n = online.reconcile()
                if n or not loop:
                    self.stdout.write(f"recovered payments: {n}")
            except Exception as e:                       # noqa: BLE001
                self.stderr.write(f"gateway_reconcile: {e}")
            if not loop:
                return
            time.sleep(loop)
