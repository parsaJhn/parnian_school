"""Backups that survive a hacked or broken server.

  * Database: every hour a consistent SQLite snapshot (online backup API), checked with integrity_check, gzipped and
    ENCRYPTED with a public key. Kept: 48 hourly · 35 daily · 13 monthly.
  * Photos / files: every night, new or changed files are encrypted and copied (never deleted from the copy).
  * Config (secret key, video-server settings): daily, encrypted.
  * Copies: local folder + optional second disk ("mirror") + optional S3-compatible cloud storage ("remote", e.g.
    ArvanCloud Object Storage). With a write-only cloud key and versioning/object lock, an attacker who takes the server
    can neither read nor delete the backups.
  * Encryption: AES-256-GCM per file, the AES key wrapped with RSA-4096-OAEP. The server only holds the PUBLIC key, so
    even the server cannot read its own backups; the PRIVATE key lives offline (owner's USB / laptop).
  * Verification: `backup_verify` decrypts the newest backup and checks it like a real restore.
File format: b"PBK1" | u16 len | RSA-wrapped key | 12-byte nonce | AES-GCM ciphertext (+tag).
"""
import gzip
import io
import json
import os
import shutil
import sqlite3
import struct
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.utils import timezone

MAGIC = b"PBK1"
KEEP = {"hourly": 48, "daily": 35, "monthly": 13}
ROOT = Path(settings.BASE_DIR).parent
SECRETS = ROOT / "data" / "app" / "secrets"


# ----------------------------------------------------------------------------- configuration
def cfg():
    f = SECRETS / "backup.json"
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        c = {}
    c["local"] = os.environ.get("PARNIAN_BACKUP_DIR") or c.get("local") or str(ROOT / "backups")
    c["mirror"] = os.environ.get("PARNIAN_BACKUP_MIRROR") or c.get("mirror") or ""
    c.setdefault("remote", {})
    return c


def save_cfg(c):
    SECRETS.mkdir(parents=True, exist_ok=True)
    (SECRETS / "backup.json").write_text(json.dumps(c, indent=1, ensure_ascii=False), encoding="utf-8")


def public_key_path():
    return SECRETS / "backup_public.pem"


def status_path():
    return Path(cfg()["local"]) / "status.json"


def read_status():
    try:
        return json.loads(status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_status(**kw):
    st = read_status()
    st.update(kw)
    p = status_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return st


# ----------------------------------------------------------------------------- encryption
def make_keys(private_out):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=4096)
    private_out = Path(private_out)
    private_out.parent.mkdir(parents=True, exist_ok=True)
    private_out.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
    SECRETS.mkdir(parents=True, exist_ok=True)
    public_key_path().write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                                serialization.PublicFormat.SubjectPublicKeyInfo))
    return private_out


def _pub():
    from cryptography.hazmat.primitives import serialization
    return serialization.load_pem_public_key(public_key_path().read_bytes())


def encrypt(data, pub=None):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    pub = pub or _pub()
    k, nonce = AESGCM.generate_key(256), os.urandom(12)
    wrapped = pub.encrypt(k, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    return MAGIC + struct.pack(">H", len(wrapped)) + wrapped + nonce + AESGCM(k).encrypt(nonce, data, MAGIC)


def decrypt(blob, private_pem_path):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if blob[:4] != MAGIC:
        raise ValueError("not a Parnian backup file")
    n = struct.unpack(">H", blob[4:6])[0]
    wrapped, nonce, ct = blob[6:6 + n], blob[6 + n:18 + n], blob[18 + n:]
    priv = serialization.load_pem_private_key(Path(private_pem_path).read_bytes(), password=None)
    k = priv.decrypt(wrapped, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    return AESGCM(k).decrypt(nonce, ct, MAGIC)


# ----------------------------------------------------------------------------- storage targets
def _remote():
    r = cfg()["remote"]
    if not (r.get("endpoint") and r.get("bucket") and r.get("access_key") and r.get("secret_key")):
        return None, None
    import boto3
    from botocore.config import Config
    s3 = boto3.client("s3", endpoint_url=r["endpoint"], aws_access_key_id=r["access_key"],
                      aws_secret_access_key=r["secret_key"], region_name=r.get("region") or "us-east-1",
                      config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                    retries={"max_attempts": 4}, connect_timeout=15, read_timeout=120))
    return s3, r


def _put_remote(key, data):
    s3, r = _remote()
    if not s3:
        return None
    s3.put_object(Bucket=r["bucket"], Key=(r.get("prefix") or "parnian/") + key, Body=data)
    return True


def _put_mirror(rel, data):
    m = cfg()["mirror"]
    if not m:
        return None
    p = Path(m) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return True


def _prune(folder, keep):
    files = sorted(Path(folder).glob("*.enc"))
    for f in files[:-keep] if len(files) > keep else []:
        f.unlink(missing_ok=True)


# ----------------------------------------------------------------------------- database
def db_path():
    return Path(settings.DATABASES["default"]["NAME"])


def snapshot_db():
    """Consistent copy of the live SQLite database (safe while the site is running) → gzip bytes + counts."""
    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp) / "snap.sqlite3"
        src = sqlite3.connect(str(db_path()))
        out = sqlite3.connect(str(dst))
        with out:
            src.backup(out)
        src.close()
        ok = out.execute("PRAGMA integrity_check").fetchone()[0]
        users = out.execute("SELECT count(*) FROM core_user").fetchone()[0]
        out.close()
        if ok != "ok":
            raise RuntimeError(f"database integrity check failed: {ok}")
        raw = dst.read_bytes()
    return gzip.compress(raw, 6), {"users": users, "raw_bytes": len(raw)}


def run_db():
    """One database backup: local hourly (+ daily / monthly copies), mirror, remote. Returns a status dict."""
    c = cfg()
    now = timezone.localtime()
    stamp = now.strftime("%Y%m%d-%H%M")
    data, info = snapshot_db()
    blob = encrypt(data)
    local = Path(c["local"]) / "db"
    made = []
    for kind, cond in (("hourly", True),
                       ("daily", not any((local / "daily").glob(f"db-{now:%Y%m%d}-*.enc"))),
                       ("monthly", not any((local / "monthly").glob(f"db-{now:%Y%m}*.enc")))):
        if not cond:
            continue
        rel = f"db/{kind}/db-{stamp}.sqlite3.gz.enc"
        p = Path(c["local"]) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(blob)
        _prune(p.parent, KEEP[kind])
        made.append(rel)
    res = {"time": now.isoformat(), "size": len(blob), "files": made, **info, "mirror": None, "remote": None,
           "error": ""}
    errors = []
    for rel in made:
        try:
            res["mirror"] = _put_mirror(rel, blob)
            m = cfg()["mirror"]
            if m:
                _prune((Path(m) / rel).parent, KEEP[rel.split("/")[1]])
        except Exception as e:                            # noqa: BLE001
            errors.append(f"mirror: {e}")
        try:
            res["remote"] = _put_remote(rel, blob)
        except Exception as e:                            # noqa: BLE001
            errors.append(f"remote: {e}")
    if now.hour == 3 or not any((Path(c["local"]) / "config").glob(f"config-{now:%Y%m%d}*.enc")):
        try:
            run_config()
        except Exception as e:                            # noqa: BLE001
            errors.append(f"config: {e}")
    res["error"] = "; ".join(errors)
    _write_status(db=res)
    return res


def run_config():
    """Secret key + video-server settings (everything needed to bring the site back), encrypted, daily."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        sk = Path(settings.BASE_DIR) / ".secret_key"
        if sk.exists():
            tar.add(sk, arcname=".secret_key")
        for f in SECRETS.glob("*.json"):
            tar.add(f, arcname=f"secrets/{f.name}")
        for f in SECRETS.glob("*_public.pem"):
            tar.add(f, arcname=f"secrets/{f.name}")
        env = Path("/etc/parnian.env")                       # real server: secret key + settings
        if env.exists() and os.access(env, os.R_OK):
            tar.add(env, arcname="parnian.env")
    blob = encrypt(buf.getvalue())
    rel = f"config/config-{timezone.localtime():%Y%m%d-%H%M}.tar.gz.enc"
    p = Path(cfg()["local"]) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(blob)
    _prune(p.parent, 35)
    _put_mirror(rel, blob)
    _put_remote(rel, blob)


# ----------------------------------------------------------------------------- photos / files
def run_media():
    """Copies new or changed uploaded files (encrypted) to the mirror and the remote. Never deletes there."""
    c = cfg()
    if not c["mirror"] and not _remote()[0]:
        res = {"time": timezone.localtime().isoformat(), "error": "مقصدی برای پشتیبان فایل‌ها تنظیم نشده (دیسک دوم یا فضای ابری)."}
        _write_status(media=res)
        return res
    man_path = Path(c["local"]) / "media_manifest.json"
    try:
        manifest = json.loads(man_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    pub = _pub()
    media = Path(settings.MEDIA_ROOT)
    n = size = 0
    errors = []
    for f in media.rglob("*") if media.exists() else []:
        if not f.is_file():
            continue
        rel = f.relative_to(media).as_posix()
        st = f.stat()
        sig = [st.st_size, int(st.st_mtime)]
        if manifest.get(rel) == sig:
            continue
        try:
            blob = encrypt(f.read_bytes(), pub)
            _put_mirror(f"media/{rel}.enc", blob)
            _put_remote(f"media/{rel}.enc", blob)
        except Exception as e:                            # noqa: BLE001
            errors.append(f"{rel}: {e}")
            if len(errors) > 20:
                break
            continue
        manifest[rel] = sig
        n += 1
        size += st.st_size
        if n % 200 == 0:
            man_path.write_text(json.dumps(manifest), encoding="utf-8")
    man_path.parent.mkdir(parents=True, exist_ok=True)
    man_path.write_text(json.dumps(manifest), encoding="utf-8")
    res = {"time": timezone.localtime().isoformat(), "files": n, "bytes": size, "total": len(manifest),
           "error": "; ".join(errors[:5])}
    _write_status(media=res)
    return res


# ----------------------------------------------------------------------------- verify / restore
def newest_local_db():
    files = sorted((Path(cfg()["local"]) / "db").glob("*/*.enc"), key=lambda p: p.name)
    return files[-1] if files else None


def fetch_newest_remote_db():
    s3, r = _remote()
    if not s3:
        return None, None
    prefix = (r.get("prefix") or "parnian/") + "db/hourly/"
    keys, token = [], None
    while True:
        kw = {"Bucket": r["bucket"], "Prefix": prefix}
        if token:
            kw["ContinuationToken"] = token
        resp = s3.list_objects_v2(**kw)
        keys += [o["Key"] for o in resp.get("Contents", [])]
        if not resp.get("IsTruncated"):
            break
        token = resp.get("NextContinuationToken")
    if not keys:
        return None, None
    key = sorted(keys)[-1]
    return key, s3.get_object(Bucket=r["bucket"], Key=key)["Body"].read()


def check_db_bytes(raw):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "check.sqlite3"
        p.write_bytes(raw)
        con = sqlite3.connect(str(p))
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                  for t in ("core_user", "academics_student", "academics_gradeentry", "finance_payment")}
        con.close()
    return ok, counts


def verify(private_pem, source="remote"):
    """Decrypt the newest backup and check it like a real restore."""
    name, blob = (None, None)
    if source == "remote":
        name, blob = fetch_newest_remote_db()
    if blob is None:
        f = newest_local_db()
        if not f:
            raise RuntimeError("هیچ پشتیبانی پیدا نشد")
        name, blob = f.name, f.read_bytes()
    raw = gzip.decompress(decrypt(blob, private_pem))
    ok, counts = check_db_bytes(raw)
    res = {"time": timezone.localtime().isoformat(), "file": name, "ok": ok == "ok", "integrity": ok, "counts": counts}
    _write_status(verify=res)
    return res


def restore_db(enc_file, private_pem, apply=False):
    """Decrypt a database backup next to the live database; with apply=True it replaces the live database
    (the current one is kept as parnian_app.before_restore-<time>.sqlite3). Stop the site before applying."""
    raw = gzip.decompress(decrypt(Path(enc_file).read_bytes(), private_pem))
    ok, counts = check_db_bytes(raw)
    if ok != "ok":
        raise RuntimeError(f"backup is damaged: {ok}")
    live = db_path()
    out = live.with_name(f"parnian_app.restored-{datetime.now():%Y%m%d-%H%M%S}.sqlite3")
    out.write_bytes(raw)
    if apply:
        keep = live.with_name(f"parnian_app.before_restore-{datetime.now():%Y%m%d-%H%M%S}.sqlite3")
        shutil.copy2(live, keep)
        for suffix in ("-wal", "-shm"):
            Path(str(live) + suffix).unlink(missing_ok=True)
        shutil.copy2(out, live)
        return {"restored": str(live), "previous_saved_as": str(keep), "counts": counts}
    return {"restored_copy": str(out), "counts": counts}


def restore_media(private_pem, target, source=None):
    """Decrypt every backed-up file from the mirror folder (or remote) into `target`."""
    target = Path(target)
    n = 0
    src = Path(source or cfg()["mirror"]) / "media" if (source or cfg()["mirror"]) else None
    if src and src.exists():
        for f in src.rglob("*.enc"):
            rel = f.relative_to(src).as_posix()[:-4]
            p = target / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(decrypt(f.read_bytes(), private_pem))
            n += 1
        return n
    s3, r = _remote()
    if not s3:
        raise RuntimeError("no mirror folder or remote storage configured")
    prefix = (r.get("prefix") or "parnian/") + "media/"
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=r["bucket"], Prefix=prefix):
        for o in page.get("Contents", []):
            rel = o["Key"][len(prefix):-4]
            p = target / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(decrypt(s3.get_object(Bucket=r["bucket"], Key=o["Key"])["Body"].read(), private_pem))
            n += 1
    return n


# ----------------------------------------------------------------------------- health (for the admin page)
def disk_report():
    media = Path(settings.MEDIA_ROOT)
    msize = sum(f.stat().st_size for f in media.rglob("*") if f.is_file()) if media.exists() else 0
    du = shutil.disk_usage(str(db_path().parent))
    return {"db": db_path().stat().st_size if db_path().exists() else 0, "media": msize, "total": du.total,
            "used": du.used, "free": du.free, "pct": round(du.used * 100 / du.total) if du.total else 0}


def health():
    """Warnings for the founder: no recent backup, no off-server copy, no key, disk filling up."""
    st, warn = read_status(), []
    c = cfg()
    if not public_key_path().exists():
        warn.append("کلید رمزنگاری پشتیبان ساخته نشده است.")
    last = (st.get("db") or {}).get("time")
    if not last:
        warn.append("هنوز هیچ پشتیبانی گرفته نشده است.")
    else:
        age = (timezone.now() - datetime.fromisoformat(last)).total_seconds() / 3600
        if age > 3:
            warn.append(f"آخرین پشتیبان {int(age)} ساعت پیش بوده است.")
    if (st.get("db") or {}).get("error"):
        warn.append("خطا در آخرین پشتیبان: " + st["db"]["error"][:200])
    if not c["mirror"] and not c["remote"].get("endpoint"):
        warn.append("پشتیبان‌ها فقط روی همین سرور است؛ یک فضای ابری یا دیسک دوم لازم است.")
    d = disk_report()
    if d["pct"] >= 80:
        warn.append(f"دیسک سرور {d['pct']}٪ پر است.")
    return warn
