"""Parnian school complex — Django settings.

Secrets and production switches come from environment variables:
  PARNIAN_SECRET_KEY, PARNIAN_DEBUG=0, PARNIAN_ALLOWED_HOSTS=example.ir,www.example.ir,
  PARNIAN_SMS_BACKEND=core.sms.ConsoleBackend (default) or a real provider backend.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _secret_key() -> str:
    key = os.environ.get("PARNIAN_SECRET_KEY")
    if key:
        return key
    f = BASE_DIR / ".secret_key"          # local development only (git-ignored)
    if not f.exists():
        from django.core.management.utils import get_random_secret_key
        f.write_text(get_random_secret_key(), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip()


SECRET_KEY = _secret_key()
DEBUG = os.environ.get("PARNIAN_DEBUG", "1") == "1"
ALLOWED_HOSTS = [h for h in os.environ.get("PARNIAN_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver").split(",") if h]
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("PARNIAN_CSRF_ORIGINS", "").split(",") if o]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django.forms",
    "core",
    "academics",
    "finance",
    "games",
    "public",
    "hub",
    "library",
    "workflow",
    "assets",
    "docarchive",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",          # serves /static/ when DEBUG is off
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.middleware.NotificationSeenMiddleware",
    "core.middleware.ForcePasswordChangeMiddleware",
    "core.middleware.SecurityHeadersMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "academics.middleware.YearMiddleware",
    "workflow.middleware.WorkflowSwitchMiddleware",
]

ROOT_URLCONF = "parnian.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context.site_context",
            ],
            "builtins": ["core.templatetags.ui"],
        },
    },
]

WSGI_APPLICATION = "parnian.wsgi.application"
FORM_RENDERER = "django.forms.renderers.TemplatesSetting"

if os.environ.get("DATABASE_URL"):
    # hosted server (e.g. Render): PostgreSQL from DATABASE_URL
    import dj_database_url
    DATABASES = {"default": dj_database_url.config(conn_max_age=600, conn_health_checks=True)}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("PARNIAN_DB", str(BASE_DIR.parent / "data" / "app" / "parnian_app.sqlite3")),
            # WAL: readers never wait for writers; IMMEDIATE: no "database is locked" surprises under load
            "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE",
                        "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=20000;"},
        }
    }

AUTH_USER_MODEL = "core.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "core:login"
LOGIN_REDIRECT_URL = "core:home"
LOGOUT_REDIRECT_URL = "public:index"

LANGUAGE_CODE = "fa"
TIME_ZONE = "Asia/Tehran"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR.parent / "data" / "app" / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = os.environ.get("PARNIAN_MEDIA", str(BASE_DIR.parent / "data" / "app" / "media"))   # test copy: its own folder

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SESSION_COOKIE_AGE = 60 * 60 * 12          # 12 hours
SESSION_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = "SAMEORIGIN"              # games run in same-origin iframes
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "SAMEORIGIN"                 # the site cannot be shown inside other sites (clickjacking)
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
FILE_UPLOAD_PERMISSIONS = 0o640
SERVE_MEDIA_WITH_NGINX = os.environ.get("PARNIAN_XACCEL", "0") == "1"   # real server: nginx sends files after the check
if not DEBUG:
    _TEST_HTTP = os.environ.get("PARNIAN_TEST_HTTP") == "1"      # test server by IP address only, never for launch
    SESSION_COOKIE_SECURE = not _TEST_HTTP
    CSRF_COOKIE_SECURE = not _TEST_HTTP
    SECURE_SSL_REDIRECT = os.environ.get("PARNIAN_SSL_REDIRECT", "1") == "1"
    SECURE_HSTS_SECONDS = int(os.environ.get("PARNIAN_HSTS_SECONDS", 60 * 60 * 24 * 30))
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# login lock-outs, OTP limits and rate limits must be shared by every server process → a file cache on disk
# (tests keep the in-memory cache)
import sys as _sys
_TESTING = len(_sys.argv) > 1 and _sys.argv[1] == "test"
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}} if _TESTING else {
    "default": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
                "LOCATION": os.environ.get("PARNIAN_CACHE", str(BASE_DIR.parent / "data" / "app" / "cache")), "OPTIONS": {"MAX_ENTRIES": 20000}}}

# SMS: ConsoleBackend stores messages in the outbox (visible to founder/developer) until a real provider is bought.
SMS_BACKEND = os.environ.get("PARNIAN_SMS_BACKEND", "core.sms.ConsoleBackend")
SMS_SHOW_CODES_ON_SCREEN = DEBUG            # local testing only: shows the SMS code on the page
OTP_TTL_SECONDS = 120
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_SECONDS = 60
LOGIN_MAX_FAILS = 5
LOGIN_LOCK_SECONDS = 15 * 60

CSRF_FAILURE_VIEW = "core.errors.csrf_failure"

# «فرم‌ها و درخواست‌ها» (workflow app) is switched off until its architecture is reviewed; the data is kept.
# Turn it back on with PARNIAN_WORKFLOW=1.
WORKFLOW_ENABLED = os.environ.get("PARNIAN_WORKFLOW", "0") == "1"
