"""Shrink photos that were stored before automatic compression existed (same rules as core.images).
Database rows keep pointing to the same file name, so the shrunk photo is written in place (same extension)."""
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from PIL import Image, ImageOps

from core.images import MAX_SIDE


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--dry-run", action="store_true")

    def handle(self, *a, dry_run=False, **kw):
        saved = n = 0
        for f in Path(settings.MEDIA_ROOT).rglob("*"):
            if f.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp") or f.stat().st_size < 250 * 1024:
                continue
            try:
                im = ImageOps.exif_transpose(Image.open(f))
                im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
                out = BytesIO()
                if f.suffix.lower() in (".jpg", ".jpeg"):
                    im.convert("RGB").save(out, "JPEG", quality=80, optimize=True, progressive=True)
                elif f.suffix.lower() == ".webp":
                    im.save(out, "WEBP", quality=82, method=6)
                else:
                    im.save(out, "PNG", optimize=True)
            except Exception as e:                       # noqa: BLE001
                self.stderr.write(f"skip {f}: {e}")
                continue
            old = f.stat().st_size
            if len(out.getvalue()) < old * 0.9:
                n += 1
                saved += old - len(out.getvalue())
                if not dry_run:
                    f.write_bytes(out.getvalue())
        self.stdout.write(f"{n} photos {'would be ' if dry_run else ''}shrunk, {saved / 1024 / 1024:.1f} MB saved")
