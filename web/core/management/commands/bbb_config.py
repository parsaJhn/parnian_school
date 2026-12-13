"""Connect the site to the BigBlueButton server (or Scalelite cluster). The secret is stored outside the database.
  manage.py bbb_config --url https://bbb.example.ir/bigbluebutton/api/ --secret XXXX [--capacity 250] [--checksum sha256]
  manage.py bbb_config --show        manage.py bbb_config --test        manage.py bbb_config --off"""
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

F = Path(settings.BASE_DIR).parent / "data" / "app" / "secrets" / "bbb.json"


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--url"), p.add_argument("--secret"), p.add_argument("--capacity", type=int)
        p.add_argument("--checksum", choices=["sha1", "sha256", "sha384", "sha512"])
        p.add_argument("--show", action="store_true"), p.add_argument("--test", action="store_true")
        p.add_argument("--off", action="store_true")

    def handle(self, *a, url=None, secret=None, capacity=None, checksum=None, show=False, test=False, off=False, **kw):
        from hub import bbb
        cfg = bbb._file_cfg()
        if off:
            F.unlink(missing_ok=True)
            self.stdout.write("online-class server disconnected")
            return
        if url or secret or capacity or checksum:
            cfg.update({k: v for k, v in {"url": url, "secret": secret, "capacity": capacity, "checksum": checksum}.items() if v})
            F.parent.mkdir(parents=True, exist_ok=True)
            F.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
            self.stdout.write(f"saved to {F}")
        c = bbb.config()
        self.stdout.write(f"url={c['url'] or '-'}  secret={'set' if c['secret'] else '-'}  capacity={c['capacity']}  checksum={c['checksum']}")
        if test or url or secret:
            st = bbb.server_status()
            self.stdout.write(str({k: v for k, v in st.items() if k != "meetings"}))
