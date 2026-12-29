"""
NEXINTERN settings. Everything environment-specific comes from env vars
(see .env.example). Two modes:

  dev         (default)  zero-config: SQLite, DEBUG on, DB-polling agent worker.
  production  NEXINTERN_ENV=production, or automatically on Render.
              Requires DJANGO_SECRET_KEY, DATABASE_URL, REDIS_URL, ALLOWED_HOSTS.
"""
import base64
import hashlib
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=True)  # the file wins, so an edited key takes effect on the next reload

# The test suite must never touch real services or spend real credits, whatever keys are in
# .env: when running tests, every external-service setting is cleared before it is read.
TESTING = "test" in sys.argv
if TESTING:
    for _name in list(os.environ):
        if _name.startswith(("LLM_", "SEARCH_", "GOOGLE_", "BREVO_", "DISCOVERY_", "PLACEMENT_", "EMAIL_CHECK_", "AGENT_", "FETCH_", "UPLOAD_", "MATCH_", "THROTTLE_")) \
                or _name in ("REDIS_URL", "TOKEN_ENCRYPTION_KEY", "EMAIL_BACKEND", "EMAIL_HOST", "FRONTEND_URL", "DEFAULT_FROM_EMAIL", "RESEARCH_FRESH_DAYS"):
            del os.environ[_name]


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


ENV = os.environ.get("NEXINTERN_ENV") or ("production" if os.environ.get("RENDER") else "dev")
PRODUCTION = ENV == "production"
DEBUG = env_bool("DJANGO_DEBUG", not PRODUCTION) and not PRODUCTION

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if PRODUCTION:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY is required in production")
    SECRET_KEY = "dev-only-insecure-key-never-use-in-production"

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "" if PRODUCTION else "localhost,127.0.0.1,testserver")
if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):
    ALLOWED_HOSTS.append(os.environ["RENDER_EXTERNAL_HOSTNAME"])
if os.environ.get("CUSTOM_DOMAIN"):  # e.g. nexintern.com.ng, added to the Render address
    ALLOWED_HOSTS += [h.strip() for h in os.environ["CUSTOM_DOMAIN"].split(",") if h.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "corsheaders",
    "apps.common",
    "apps.accounts",
    "apps.universities",
    "apps.students",
    "apps.employers",
    "apps.companies",
    "apps.opportunities",
    "apps.applications",
    "apps.agents.apps.AgentsConfig",
    "apps.ai_engine",
    "apps.integrations",
    "apps.notifications",
    "apps.subscriptions",
    "apps.audit",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

# --- Database: PostgreSQL in production, SQLite fallback for local dev -------
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}", conn_max_age=600, conn_health_checks=True
    )
}
if DATABASES["default"]["ENGINE"].endswith("sqlite3"):
    # Dev runs the web server and the agent worker as two processes on one SQLite file:
    # wait for the other writer instead of failing with "database is locked".
    DATABASES["default"]["OPTIONS"] = {"timeout": 30, "transaction_mode": "IMMEDIATE"}
if PRODUCTION and DATABASES["default"]["ENGINE"].endswith("sqlite3"):
    raise ImproperlyConfigured("DATABASE_URL (PostgreSQL) is required in production")

AUTH_USER_MODEL = "accounts.User"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Lagos"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_ROOT = Path(os.environ["MEDIA_ROOT"]) if os.environ.get("MEDIA_ROOT") else BASE_DIR / "media"  # private; never served directly (authorized download views only)

# --- API ---------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework_simplejwt.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.ScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.environ.get("THROTTLE_ANON", "60/min"),
        "user": os.environ.get("THROTTLE_USER", "600/min"),
        "auth": os.environ.get("THROTTLE_AUTH", "20/min"),
        "agent_start": os.environ.get("THROTTLE_AGENT_START", "30/hour"),
        "upload": os.environ.get("THROTTLE_UPLOAD", "30/hour"),
        "suggest": os.environ.get("THROTTLE_SUGGEST", "20/hour"),
    },
    "EXCEPTION_HANDLER": "apps.common.api.exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}
SPECTACULAR_SETTINGS = {"TITLE": "NEXINTERN API", "VERSION": "1.0.0", "SERVE_INCLUDE_SCHEMA": False}
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=14),
}

CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "" if PRODUCTION else "http://localhost:5173")

# --- Email ----------------------------------------------------------------------
# Dev prints emails to the console. Production: set BREVO_API_KEY (HTTP API), or standard SMTP vars.
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "")
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND") or (
    "apps.common.mail.BrevoEmailBackend" if BREVO_API_KEY
    else "django.core.mail.backends.smtp.EmailBackend" if os.environ.get("EMAIL_HOST")
    else "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", 587))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = True
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "NEXINTERN <no-reply@nexintern.local>")
# Where the web app lives. Empty = the same address this API is served from (the built app is bundled).
FRONTEND_URL = os.environ.get("FRONTEND_URL", "").rstrip("/")
TERMS_VERSION = os.environ.get("TERMS_VERSION", "2026-11")
WEBAPP_DIR = BASE_DIR / "webapp"  # the web app: plain HTML/CSS/JS, served as-is (no build step)
EMAIL_VERIFY_MAX_AGE_SECONDS = 3 * 24 * 3600
PASSWORD_RESET_TIMEOUT = 3600  # Django setting: reset links live one hour

# --- Uploads --------------------------------------------------------------------
UPLOAD_MAX_BYTES = int(os.environ.get("UPLOAD_MAX_BYTES", 5 * 1024 * 1024))
DATA_UPLOAD_MAX_MEMORY_SIZE = UPLOAD_MAX_BYTES + 1024 * 1024

# --- Outbound fetching (company research) -----------------------------------------
FETCH_USER_AGENT = os.environ.get("FETCH_USER_AGENT", f"NexinternBot/0.1 (+{FRONTEND_URL or 'https://nexintern.app'})")
FETCH_MAX_BYTES = 1_000_000
FETCH_MIN_INTERVAL_SECONDS = float(os.environ.get("FETCH_MIN_INTERVAL_SECONDS", 2))
FETCH_MAX_REDIRECTS = 4

# --- AI provider (any OpenAI-compatible chat-completions endpoint) ---------------------
# Leave LLM_API_KEY empty to run without AI: matching still works and letters use templates.
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL_SMALL = os.environ.get("LLM_MODEL_SMALL", "")  # classification, extraction
LLM_MODEL_LARGE = os.environ.get("LLM_MODEL_LARGE", "") or LLM_MODEL_SMALL  # letters, reasoning
LLM_JSON_MODE = env_bool("LLM_JSON_MODE", True)
LLM_TIMEOUT_SECONDS = int(os.environ.get("LLM_TIMEOUT_SECONDS", 60))
# USD per million tokens: {"model-name": [input, output]}. Unknown models use the default pair.
LLM_PRICES = json.loads(os.environ.get("LLM_PRICES", "{}"))
LLM_DEFAULT_PRICE = [float(os.environ.get("LLM_DEFAULT_PRICE_IN", 1.0)), float(os.environ.get("LLM_DEFAULT_PRICE_OUT", 4.0))]
LLM_USER_DAILY_USD = float(os.environ.get("LLM_USER_DAILY_USD", 0.25))
LLM_GLOBAL_DAILY_USD = float(os.environ.get("LLM_GLOBAL_DAILY_USD", 5))
LLM_GLOBAL_MONTHLY_USD = float(os.environ.get("LLM_GLOBAL_MONTHLY_USD", 50))

# --- Matching: points per factor (any numbers; the score is normalised to 0-100) --------
MATCH_WEIGHTS = {"course": 25, "skills": 25, "location": 20, "evidence": 10, "duration": 10, "start_date": 5, "interests": 5}
MATCH_WEIGHTS.update(json.loads(os.environ.get("MATCH_WEIGHTS", "{}")))

# --- Placement agent ------------------------------------------------------------------
# --- Web discovery (finding companies the platform does not know yet) -----------------
# SEARCH_PROVIDER: "tavily", "serper" or "brave", with that provider's API key. Empty = off.
SEARCH_PROVIDER = os.environ.get("SEARCH_PROVIDER", "").lower()
SEARCH_API_KEY = os.environ.get("SEARCH_API_KEY", "")
EMAIL_DAILY_SEND_LIMIT = int(os.environ.get("EMAIL_DAILY_SEND_LIMIT", 40))  # per student; keeps a personal Gmail account from being flagged
SEARCH_DAILY_LIMIT = int(os.environ.get("SEARCH_DAILY_LIMIT", 400))  # searches per day, all students together
JOB_MAX_PER_RUN = int(os.environ.get("JOB_MAX_PER_RUN", 25))  # remote job postings kept per search
JOB_MAX_QUERIES = int(os.environ.get("JOB_MAX_QUERIES", 14))
DISCOVERY_MAX_QUERIES = int(os.environ.get("DISCOVERY_MAX_QUERIES", 24))  # per placement search (one per sector, rotated each run)
DISCOVERY_MAX_COMPANIES = int(os.environ.get("DISCOVERY_MAX_COMPANIES", 80))  # new companies per placement search
DISCOVERY_FOCUS_QUERIES = int(os.environ.get("DISCOVERY_FOCUS_QUERIES", 60))  # per search when the request names a state: every town, every kind of organisation
DISCOVERY_FOCUS_MIN = int(os.environ.get("DISCOVERY_FOCUS_MIN", 25))  # fewer organisations than this in the named state: widen to all of Nigeria
DISCOVERY_HARVEST_PAGES = int(os.environ.get("DISCOVERY_HARVEST_PAGES", 10))  # business-list pages mined for small organisations per search
EMAIL_CHECK_SMTP = env_bool("EMAIL_CHECK_SMTP", True)  # ask the company's mail server whether the mailbox exists
EMAIL_CHECK_HELO = os.environ.get("EMAIL_CHECK_HELO", "nexintern.app")  # the name we give the mail server; set to your own domain
EMAIL_CHECK_TIMEOUT = int(os.environ.get("EMAIL_CHECK_TIMEOUT", 8))
EMAIL_CHECK_ENABLED = env_bool("EMAIL_CHECK_ENABLED", not TESTING)  # check addresses before writing to them
EMAIL_CHECK_FRESH_DAYS = int(os.environ.get("EMAIL_CHECK_FRESH_DAYS", 30))
EMAIL_CHECK_PER_RUN = int(os.environ.get("EMAIL_CHECK_PER_RUN", 120))  # addresses checked per search
DISCOVERY_CURATED_PER_RUN = int(os.environ.get("DISCOVERY_CURATED_PER_RUN", 0 if TESTING else 60))  # researched places added per search
DISCOVERY_SEED_COMPANIES = int(os.environ.get("DISCOVERY_SEED_COMPANIES", 0 if TESTING else 40))  # from the built-in list of Nigerian organisations, per search; tests never fetch real sites
PLACEMENT_MAX_APPLICATIONS = int(os.environ.get("PLACEMENT_MAX_APPLICATIONS", 30))
PLACEMENT_AUTO_ENABLED = env_bool("PLACEMENT_AUTO_ENABLED", True)  # standing searches: a new run for each student every interval
PLACEMENT_AUTO_INTERVAL_HOURS = float(os.environ.get("PLACEMENT_AUTO_INTERVAL_HOURS", 12))
PLACEMENT_AUTO_PENDING_CAP = int(os.environ.get("PLACEMENT_AUTO_PENDING_CAP", 30))  # no new search while this many drafts are unread
PLACEMENT_MAX_RESEARCH = int(os.environ.get("PLACEMENT_MAX_RESEARCH", 150))  # company websites read per search
PLACEMENT_RESEARCH_TARGET = int(os.environ.get("PLACEMENT_RESEARCH_TARGET", 40))  # stop reading once this many organisations have a contact address
PLACEMENT_NATIONWIDE = os.environ.get("PLACEMENT_NATIONWIDE", "true").lower() != "false"  # look all over Nigeria, preferred states first
PLACEMENT_MIN_SCORE = float(os.environ.get("PLACEMENT_MIN_SCORE", 35))
RESEARCH_FRESH_DAYS = int(os.environ.get("RESEARCH_FRESH_DAYS", 14))
APPROVAL_VALID_DAYS = int(os.environ.get("APPROVAL_VALID_DAYS", 14))

# --- Gmail (send-only scope) ------------------------------------------------------------
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "http://localhost:8000/api/v1/email/callback/")
# Fernet key for OAuth tokens at rest. Required in production; dev derives one from SECRET_KEY.
TOKEN_ENCRYPTION_KEY = os.environ.get("TOKEN_ENCRYPTION_KEY", "")
if not TOKEN_ENCRYPTION_KEY:
    if PRODUCTION and GOOGLE_CLIENT_ID:
        raise ImproperlyConfigured("TOKEN_ENCRYPTION_KEY is required in production when Gmail is enabled")
    TOKEN_ENCRYPTION_KEY = base64.urlsafe_b64encode(hashlib.sha256(SECRET_KEY.encode()).digest()).decode()

# --- Celery / agent execution ------------------------------------------------
REDIS_URL = os.environ.get("REDIS_URL", "")
CELERY_BROKER_URL = REDIS_URL or "redis://localhost:6379/0"
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_IGNORE_RESULT = True
CELERY_TIMEZONE = TIME_ZONE
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BEAT_SCHEDULE = {
    "agents-recover": {"task": "agents.recover", "schedule": float(os.environ.get("AGENT_RECOVERY_INTERVAL", 30))},
}

# "celery": tasks are pushed to Redis, recovery sweep re-dispatches anything lost.
# "db":     nothing is pushed; `manage.py agent_worker` polls the database (local dev, no Redis).
AGENT_DISPATCH = os.environ.get("AGENT_DISPATCH") or ("celery" if REDIS_URL else "db")
AGENT_LEASE_SECONDS = int(os.environ.get("AGENT_LEASE_SECONDS", 300))
AGENT_REDISPATCH_GRACE_SECONDS = int(os.environ.get("AGENT_REDISPATCH_GRACE_SECONDS", 120))
AGENT_MAX_RETRIES = int(os.environ.get("AGENT_MAX_RETRIES", 5))
AGENT_RETRY_BASE_SECONDS = int(os.environ.get("AGENT_RETRY_BASE_SECONDS", 15))
AGENT_RETRY_MAX_SECONDS = int(os.environ.get("AGENT_RETRY_MAX_SECONDS", 900))
AGENT_MAX_RUNTIME_SECONDS = int(os.environ.get("AGENT_MAX_RUNTIME_SECONDS", 10800))
AGENT_MAX_TOOL_CALLS = int(os.environ.get("AGENT_MAX_TOOL_CALLS", 2500))

# --- Security ----------------------------------------------------------------
if PRODUCTION:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")
    if os.environ.get("RENDER_EXTERNAL_URL"):
        CSRF_TRUSTED_ORIGINS.append(os.environ["RENDER_EXTERNAL_URL"])
    CSRF_TRUSTED_ORIGINS += [f"https://{h.strip()}" for h in os.environ.get("CUSTOM_DOMAIN", "").split(",") if h.strip()]

# --- Logging: one JSON object per line ---------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "apps.common.logging.JsonFormatter"}},
    "handlers": {"console": {
        "class": "logging.StreamHandler", "formatter": "json",
        "level": os.environ.get("LOG_LEVEL", "CRITICAL" if "test" in sys.argv else "INFO"),
    }},
    "root": {"handlers": ["console"], "level": "INFO"},
}
