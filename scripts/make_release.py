"""Release packages for the server:
  release/parnian-site-<date>.zip  — code + server kit (no personal data, no passwords)
  release/parnian-data-<date>.zip  — database snapshot + uploaded files (PERSONAL DATA: copy straight to the server)
"""
import datetime as dt
import os
import sqlite3
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "release"
SKIP_DIRS = {"__pycache__", "staticfiles", ".pytest_cache", "node_modules"}
SKIP_FILES = {"LOCAL_CREDENTIALS.txt", "db.sqlite3"}
SKIP_EXT = {".pyc", ".pyo", ".log", ".sqlite3", ".enc"}


def add_tree(z, src, arc):
    for dirpath, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for f in files:
            p = Path(dirpath) / f
            if f in SKIP_FILES or p.suffix in SKIP_EXT:
                continue
            z.write(p, Path(arc) / p.relative_to(src))


def main():
    OUT.mkdir(exist_ok=True)
    stamp = dt.date.today().isoformat()
    site = OUT / f"parnian-site-{stamp}.zip"
    with zipfile.ZipFile(site, "w", zipfile.ZIP_DEFLATED) as z:
        add_tree(z, ROOT / "web", "web")
        add_tree(z, ROOT / "deploy" / "site", "deploy/site")
        z.write(ROOT / "deploy" / "README_SERVER_FA.md", "README_SERVER_FA.md")
    data = OUT / f"parnian-data-{stamp}.zip"
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "parnian_app.sqlite3"
        src = sqlite3.connect(ROOT / "data" / "app" / "parnian_app.sqlite3")
        dst = sqlite3.connect(snap)
        src.backup(dst)                      # consistent copy even while the site runs
        dst.close()
        src.close()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, "data/app/parnian_app.sqlite3")
            media = ROOT / "data" / "app" / "media"
            if media.exists():
                add_tree(z, media, "data/app/media")
    for p in (site, data):
        print(f"{p}  {p.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
