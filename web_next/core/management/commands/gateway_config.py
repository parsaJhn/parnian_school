"""Payment gateway settings (outside the database, never in git): data/app/secrets/gateway.json
  gateway_config --provider zarinpal --merchant XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX [--sandbox]
  gateway_config --provider test              (pretend bank; only demo accounts unless --all-users)
  gateway_config --money-account <id>         (which «درگاه اینترنتی» bank account receives the money)
  gateway_config --off      gateway_config --show"""
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

F = Path(settings.BASE_DIR).parent / "data" / "app" / "secrets" / "gateway.json"


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--provider", choices=["test", "zarinpal"])
        p.add_argument("--merchant")
        p.add_argument("--sandbox", action="store_true")
        p.add_argument("--live", action="store_true", help="turn sandbox off")
        p.add_argument("--all-users", action="store_true", help="test bank for everyone (never on the real site)")
        p.add_argument("--money-account", type=int)
        p.add_argument("--off", action="store_true")
        p.add_argument("--show", action="store_true")

    def handle(self, *a, **o):
        try:
            c = json.loads(F.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            c = {}
        if o["off"]:
            F.unlink(missing_ok=True)
            self.stdout.write("online payment turned off")
            return
        if o["provider"]:
            c["provider"] = o["provider"]
        if o["merchant"]:
            c["merchant_id"] = o["merchant"].strip()
        if o["sandbox"]:
            c["sandbox"] = True
        if o["live"]:
            c["sandbox"] = False
        if o["all_users"]:
            c["demo_only"] = False
        if o["money_account"]:
            from finance.models import MoneyAccount
            if not MoneyAccount.objects.filter(pk=o["money_account"]).exists():
                raise CommandError("no such money account")
            c["money_account"] = o["money_account"]
        if c.get("provider") == "zarinpal" and not c.get("merchant_id"):
            raise CommandError("zarinpal needs --merchant")
        if any(o[k] for k in ("provider", "merchant", "sandbox", "live", "all_users", "money_account")):
            F.parent.mkdir(parents=True, exist_ok=True)
            F.write_text(json.dumps(c, indent=1), encoding="utf-8")
        from finance import online
        cfg = online.config()
        self.stdout.write(f"provider={cfg['provider'] or '-'} merchant={'set' if cfg['merchant_id'] else '-'} "
                          f"sandbox={cfg['sandbox']} demo_only={cfg['demo_only']} money_account={cfg['money_account']}")
