"""Open every page reachable from the home screen (2 levels of links) for one user per role and report errors."""
import re

from django.core.management.base import BaseCommand
from django.test import Client
from django.test.utils import setup_test_environment

from core.models import StaffRole, User

SKIP = re.compile(r"(logout|/delete|\.xlsx|export=|/media/|/static/|^#|^javascript|^mailto|^tel|/p/\d+/|kiosk|\?svg)")


def pick_users():
    out = []
    su = User.objects.filter(is_superuser=True, is_active=True).first()
    if su:
        out.append(("superuser", su))
    for code in ["founder", "general_manager", "branch_manager", "deputy", "deputy_edu", "deputy_cult", "counselor", "accountant", "teacher",
                 "coach_extra"]:
        sr = StaffRole.objects.filter(role__code=code, staff__user__is_active=True).select_related("staff__user").first()
        if sr:
            out.append((code, sr.staff.user))
    for kind in ["student", "parent"]:
        u = User.objects.filter(kind=kind, is_active=True).first()
        if u:
            out.append((kind, u))
    lang = User.objects.filter(kind="student", student__branch__name__contains="زبان", is_active=True).first()
    if lang:
        out.append(("language", lang))
    return out


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--depth", type=int, default=2)
        parser.add_argument("--only", default="")

    def handle(self, *a, depth=2, only="", **kw):
        setup_test_environment()
        problems = 0
        for label, user in pick_users():
            if only and label not in only.split(","):
                continue
            c = Client(HTTP_HOST="127.0.0.1")
            c.force_login(user)
            seen, frontier, bad, warn, origin = set(), ["/home/"], [], [], {}
            for _ in range(depth + 1):
                nxt = []
                for url in frontier:
                    if url in seen:
                        continue
                    seen.add(url)
                    try:
                        r = c.get(url)
                    except Exception as e:                       # noqa: BLE001
                        bad.append((url, f"EXC {type(e).__name__}: {e}"[:300]))
                        continue
                    if r.status_code >= 500:
                        bad.append((url, r.status_code))
                        continue
                    if r.status_code in (403, 404):                # a button the user sees but cannot use
                        warn.append((url, f"{r.status_code} (link on {origin.get(url, '?')})"))
                        continue
                    if r.status_code in (301, 302) or "text/html" not in r.get("Content-Type", ""):
                        continue
                    html = r.content.decode("utf-8", "ignore")
                    if 'class="topbar"' in html and url not in ("/home/", "/") and "data-back" not in html:
                        warn.append((url, "no back button"))
                    for junk in (">None<", "None ·", "· None", ">True<", ">False<", "{{", "{%", "[]", "nan"):
                        if junk in re.sub(r"<script.*?</script>|<style.*?</style>", "", html, flags=re.S):
                            if junk != "nan" or re.search(r">[^<]*\bnan\b", html):
                                warn.append((url, f"raw text {junk!r} on page"))
                    for href in re.findall(r'href="([^"]+)"', html):
                        href = href.replace("&amp;", "&")
                        if href.startswith("/") and not SKIP.search(href) and href not in seen:
                            nxt.append(href)
                            origin.setdefault(href, url)
                frontier = nxt
            problems += len(bad)
            self.stdout.write(f"{label:16} {user.username:20} pages={len(seen):4} errors={len(bad)} warnings={len(warn)}")
            for url, err in bad[:25]:
                self.stdout.write(f"    {url}  →  {err}")
            for url, err in warn[:25]:
                self.stdout.write(f"    ⚠ {url}  →  {err}")
        self.stdout.write(f"TOTAL errors: {problems}")
