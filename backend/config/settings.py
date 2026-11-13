"""
NEXINTERN settings. Everything environment-specific comes from env vars
(see .env.example). Two modes:

  dev         (default)  zero-config: SQLite, DEBUG on, DB-polling agent worker.
  production  NEXINTERN_ENV=production, or automatically on Render.
              Requires DJANGO_SECRET_KEY, DATABASE_URL, REDIS_URL, ALLOWED_HOSTS.
"""
import os
import sys
from datetime import timedelta
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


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
MEDIA_ROOT = BASE_DIR / "media"  # private; never served directly (authorized download views only)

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
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173").rstrip("/")
EMAIL_VERIFY_MAX_AGE_SECONDS = 3 * 24 * 3600
PASSWORD_RESET_TIMEOUT = 3600  # Django setting: reset links live one hour

# --- Uploads --------------------------------------------------------------------
UPLOAD_MAX_BYTES = int(os.environ.get("UPLOAD_MAX_BYTES", 5 * 1024 * 1024))
DATA_UPLOAD_MAX_MEMORY_SIZE = UPLOAD_MAX_BYTES + 1024 * 1024

# --- Outbound fetching (company research) -----------------------------------------
FETCH_USER_AGENT = os.environ.get("FETCH_USER_AGENT", f"NexinternBot/0.1 (+{FRONTEND_URL})")
FETCH_MAX_BYTES = 1_000_000
FETCH_MIN_INTERVAL_SECONDS = float(os.environ.get("FETCH_MIN_INTERVAL_SECONDS", 2))
FETCH_MAX_REDIRECTS = 4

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
AGENT_MAX_RUNTIME_SECONDS = int(os.environ.get("AGENT_MAX_RUNTIME_SECONDS", 3600))
AGENT_MAX_TOOL_CALLS = int(os.environ.get("AGENT_MAX_TOOL_CALLS", 200))

# --- Security ----------------------------------------------------------------
if PRODUCTION:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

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
