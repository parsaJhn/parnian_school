"""LIMS debtors (07) and bounced cheques (09) → LegacyItem follow-up list. Idempotent (replaces pending items)."""
import re
from pathlib import Path

from django.core.management.base import BaseCommand

from academics.models import Student
from core.jalali import parse_jalali
from finance.models import LegacyItem

RAW = Path(r"D:\parnian_school\data\raw\lims\2026-11-26")


def _num(v):
    s = re.sub(r"[^\d-]", "", str(v))
    return int(s) if s not in ("", "-") else 0


def _phone(v):
    try:
        return "0" + str(int(float(v)))
    except (TypeError, ValueError):
        return ""


class Command(BaseCommand):
    help = "Loads LIMS legacy debts and bounced cheques into the finance follow-up list"

    def handle(self, *args, **kw):
        import pandas as pd
        by_nc = {s.national_code: s for s in Student.objects.exclude(national_code__isnull=True)}
        LegacyItem.objects.filter(source="LIMS", state="pending").delete()
        x = pd.read_excel(RAW / "07_tuition_debtors.xlsx", header=None)
        n = 0
        for _, r in x.iterrows():
            nc = "" if pd.isna(r[9]) else str(int(r[9])).zfill(10)
            name = str(r[10]).rsplit(" - ", 1)[0].strip()
            LegacyItem.objects.create(
                kind="debt", student=by_nc.get(nc), national_code=nc, name=name,
                father_name="" if pd.isna(r[8]) else str(r[8]), class_name=str(r[6]), class_code=str(r[7]),
                amount=_num(r[4]), total_debt=_num(r[5]),
                phones=" ".join(p for p in (_phone(r[3]), _phone(r[2]), _phone(r[1])) if p))
            n += 1
        y = pd.read_excel(RAW / "09_cheques_report.xlsx", header=None)
        b = y[y[1] == "برگشتی"]
        for _, r in b.iterrows():
            LegacyItem.objects.create(kind="bounced", name=str(r[7]) if str(r[7]) not in ("nan", "---") else "نامشخص",
                                      amount=int(float(r[3])), cheque_no=str(int(float(r[9]))) if str(r[9]) != "nan" else "",
                                      due_date=parse_jalali(str(r[6])))
        self.stdout.write(self.style.SUCCESS(f"{n} بدهی و {len(b)} چک برگشتی از LIMS"))
