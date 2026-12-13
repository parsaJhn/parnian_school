"""Official holidays of a Jalali year into the school calendar (run once a year, e.g. in Esfand for next year).
  manage.py import_holidays --year 1405 [--offline]"""
from django.core.management.base import BaseCommand

from academics.holidays import import_year
from core.jalali import today_jalali


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--year", type=int)
        p.add_argument("--offline", action="store_true", help="only the fixed solar holidays")

    def handle(self, *a, year=None, offline=False, **kw):
        y = year or today_jalali().year
        added, source = import_year(y, use_api=not offline)
        self.stdout.write(f"{y}: {added} holidays added (source: {source})")
