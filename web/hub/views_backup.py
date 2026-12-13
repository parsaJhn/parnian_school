"""«پشتیبان‌گیری و امنیت» for the founder: backup health, disk space, run a backup now. Restores are done by the
technical team from the command line (with the offline private key) — never from a web page."""
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render

from core import backup
from core.permissions import has
from core.views_auth import audit


def _allowed(u):
    return u.is_superuser or has(u, "dashboard.founder")


@login_required
def backups(request):
    if not _allowed(request.user):
        raise PermissionDenied
    if request.method == "POST":
        try:
            r = backup.run_db()
            audit(request, "backup_manual", f"{r['size'] // 1024} KB")
            messages.success(request, "پشتیبان گرفته شد." + (f" (هشدار: {r['error']})" if r["error"] else ""))
        except Exception as e:                           # noqa: BLE001
            messages.error(request, f"پشتیبان‌گیری انجام نشد: {e}")
        return redirect("hub:backups")
    c = backup.cfg()
    local = Path(c["local"]) / "db"
    files = sorted(local.glob("*/*.enc"), key=lambda p: p.name, reverse=True)
    seen, recent = set(), []
    for f in files:
        if f.name in seen:
            continue
        seen.add(f.name)
        recent.append({"name": f.name, "kind": f.parent.name, "kb": f.stat().st_size // 1024})
        if len(recent) >= 12:
            break
    counts = {k: len(list((local / k).glob("*.enc"))) for k in ("hourly", "daily", "monthly")}
    return render(request, "hub/backups.html", {
        "st": backup.read_status(), "warn": backup.health(), "disk": backup.disk_report(), "recent": recent,
        "counts": counts, "mirror": c["mirror"], "remote": c["remote"].get("endpoint", ""),
        "key_ok": backup.public_key_path().exists(), "bar_title": "پشتیبان‌گیری و امنیت"})
