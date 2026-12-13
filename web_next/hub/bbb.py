"""BigBlueButton (BBB) API client — the online-class video runs on a separate BBB server (or a Scalelite cluster),
never on the school site's server, so a crowded class can never slow the site down.

Configuration (never in the database): environment variables PARNIAN_BBB_URL / PARNIAN_BBB_SECRET /
PARNIAN_BBB_CAPACITY / PARNIAN_BBB_CHECKSUM, or the file data/app/secrets/bbb.json written by
`manage.py bbb_config --url ... --secret ...`. The URL is the API root, e.g. https://bbb.example.ir/bigbluebutton/api/
A single BBB server and a Scalelite load balancer expose the same API, so growing from one server to a cluster only
changes the URL and secret.

Load-saving defaults (the main lever for cost + stability): only the teacher's webcam, students' microphones muted
on join (or listen-only in «webinar» mode), no echo test, no recording unless the teacher asks for it.
"""
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from django.conf import settings
from django.core.cache import cache

TIMEOUT = 8


class BBBError(Exception):
    pass


def _file_cfg():
    f = Path(settings.BASE_DIR).parent / "data" / "app" / "secrets" / "bbb.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def config():
    f = _file_cfg()
    url = os.environ.get("PARNIAN_BBB_URL") or f.get("url") or ""
    if url and not url.endswith("/"):
        url += "/"
    return {"url": url, "secret": os.environ.get("PARNIAN_BBB_SECRET") or f.get("secret") or "",
            "capacity": int(os.environ.get("PARNIAN_BBB_CAPACITY") or f.get("capacity") or 200),
            "checksum": (os.environ.get("PARNIAN_BBB_CHECKSUM") or f.get("checksum") or "sha1").lower()}


def enabled():
    c = config()
    return bool(c["url"] and c["secret"])


def _checksum(call, query, c):
    algo = getattr(hashlib, c["checksum"], hashlib.sha1)
    return algo((call + query + c["secret"]).encode("utf-8")).hexdigest()


def url_for(call, params):
    c = config()
    if not c["url"]:
        raise BBBError("سرور کلاس آنلاین تنظیم نشده است.")
    query = urllib.parse.urlencode([(k, v) for k, v in params.items() if v is not None])
    return f"{c['url']}{call}?{query}&checksum={_checksum(call, query, c)}"


def _http_get(url):                     # separate so tests can replace it
    req = urllib.request.Request(url, headers={"User-Agent": "parnian-school"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def call(_api, **params):
    try:
        raw = _http_get(url_for(_api, params))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise BBBError(f"سرور کلاس آنلاین در دسترس نیست ({type(e).__name__}).") from e
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise BBBError("پاسخ نامعتبر از سرور کلاس آنلاین.") from e
    if (root.findtext("returncode") or "") != "SUCCESS":
        key = root.findtext("messageKey") or ""
        if key in ("notFound", "noRecordings"):
            return root
        raise BBBError(root.findtext("message") or key or "خطای سرور کلاس آنلاین")
    return root


# ----------------------------------------------------------------------------- meetings
def meeting_id(oc):
    """Stable, unguessable meeting id per online class."""
    sig = hmac.new(settings.SECRET_KEY.encode(), f"oc:{oc.pk}".encode(), hashlib.sha256).hexdigest()[:12]
    return f"parnian-{oc.pk}-{sig}"


def create(oc, logout_url, end_callback, class_size):
    params = {
        "name": f"{oc.title} — {oc.school_class.grade} {oc.school_class.name}"[:250],
        "meetingID": meeting_id(oc),
        "record": "true" if oc.record else "false",
        "autoStartRecording": "false", "allowStartStopRecording": "true" if oc.record else "false",
        "notifyRecordingIsOn": "true",
        "duration": str(oc.duration_minutes + 60),                 # safety: the meeting ends by itself
        "maxParticipants": str(class_size + 10),
        "logoutURL": logout_url,
        "welcome": "به کلاس آنلاین خوش آمدید 🌱 برای سؤال از «دست بالا» یا گفت‌وگو استفاده کنید.",
        "muteOnStart": "true",
        "webcamsOnlyForModerator": "true",
        "lockSettingsDisableCam": "true",                          # only the teacher's camera → far less bandwidth
        "lockSettingsDisablePrivateChat": "true",
        "lockSettingsLockOnJoin": "true",
        "meta_endCallbackUrl": end_callback,
        "meta_bbb-origin": "parnian-school",
        "meta_parnian-class": str(oc.pk),
    }
    root = call("create", **params)
    return {"create_time": root.findtext("createTime") or "", "internal_id": root.findtext("internalMeetingID") or ""}


def join_url(oc, user, moderator, create_time=""):
    params = {
        "fullName": user.display_name[:80], "meetingID": meeting_id(oc),
        "role": "MODERATOR" if moderator else "VIEWER", "userID": str(user.pk), "redirect": "true",
        "createTime": create_time or None,
        "userdata-bbb_override_default_locale": "fa",
        "userdata-bbb_skip_check_audio": "true",
    }
    if not moderator and oc.mode == "webinar":
        params["userdata-bbb_listen_only_mode"] = "true"
        params["userdata-bbb_force_listen_only"] = "true"
    return url_for("join", params)


def meeting_info(oc):
    root = call("getMeetingInfo", meetingID=meeting_id(oc))
    if (root.findtext("returncode") or "") != "SUCCESS" or (root.findtext("running") or "") != "true":
        return None
    people = []
    for a in root.iter("attendee"):
        people.append({"user_id": a.findtext("userID") or "", "name": a.findtext("fullName") or "",
                       "role": a.findtext("role") or "", "video": (a.findtext("hasVideo") or "") == "true",
                       "voice": (a.findtext("hasJoinedVoice") or "") == "true"})
    return {"create_time": root.findtext("createTime") or "", "people": people,
            "count": int(root.findtext("participantCount") or 0)}


def is_running(oc):
    root = call("isMeetingRunning", meetingID=meeting_id(oc))
    return (root.findtext("running") or "") == "true"


def end(oc):
    call("end", meetingID=meeting_id(oc))


def recordings(oc):
    key = f"bbb-rec-{oc.pk}"
    hit = cache.get(key)
    if hit is not None:
        return hit
    out = []
    try:
        root = call("getRecordings", meetingID=meeting_id(oc))
        for r in root.iter("recording"):
            url = next((p.findtext("url") for p in r.iter("playback") if p.findtext("url")), None) or \
                next((f.findtext("url") for f in r.iter("format") if f.findtext("url")), None)
            if url and (r.findtext("published") or "true") == "true":
                start = int(r.findtext("startTime") or 0) / 1000
                out.append({"url": url, "start": start, "minutes": round((int(r.findtext("endTime") or 0) / 1000 - start) / 60)
                            if start else None})
    except BBBError:
        return []
    cache.set(key, out, 300)
    return out


def server_status():
    """For «وضعیت سرور کلاس آنلاین»: reachable? how many meetings / people / cameras right now."""
    if not enabled():
        return {"enabled": False}
    t = time.monotonic()
    try:
        root = call("getMeetings")
    except BBBError as e:
        return {"enabled": True, "ok": False, "error": str(e)}
    meetings = []
    for m in root.iter("meeting"):
        meetings.append({"name": m.findtext("meetingName") or "", "id": m.findtext("meetingID") or "",
                         "people": int(m.findtext("participantCount") or 0),
                         "video": int(m.findtext("videoCount") or 0),
                         "listeners": int(m.findtext("listenerCount") or 0),
                         "voice": int(m.findtext("voiceParticipantCount") or 0),
                         "running": (m.findtext("running") or "") == "true"})
    total = sum(m["people"] for m in meetings)
    cap = config()["capacity"]
    return {"enabled": True, "ok": True, "ms": round((time.monotonic() - t) * 1000), "meetings": meetings,
            "people": total, "capacity": cap, "pct": min(100, round(total * 100 / cap)) if cap else 0}
