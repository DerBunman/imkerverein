"""Shared settings for the minimal foundation; production deployment is not enabled."""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .report_keyring import parse_report_hmac_keys

BASE_DIR = Path(__file__).resolve().parents[2]

CLUB_NAME_MAX_LENGTH = 100
CLUB_TAGLINE_MAX_LENGTH = 140
CLUB_HOME_EYEBROW_MAX_LENGTH = 120


def _club_text_setting(variable, default, max_length):
    value = os.environ.get(variable, default).strip()
    if not value or len(value) > max_length or not value.isprintable():
        raise ImproperlyConfigured(
            f"{variable} must be a non-empty single-line value of at most {max_length} characters."
        )
    return value


CLUB_NAME = _club_text_setting("CLUB_NAME", "Imkerverein Brohltal", CLUB_NAME_MAX_LENGTH)
CLUB_TAGLINE = _club_text_setting(
    "CLUB_TAGLINE", "Bienen · Natur · Gemeinschaft", CLUB_TAGLINE_MAX_LENGTH,
)
CLUB_HOME_EYEBROW = _club_text_setting(
    "CLUB_HOME_EYEBROW", "Imkern im Brohltal", CLUB_HOME_EYEBROW_MAX_LENGTH,
)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
SECRET_KEY_FALLBACKS = [
    key.strip() for key in os.environ.get("DJANGO_SECRET_KEY_FALLBACKS", "").split(",") if key.strip()
]
try:
    MEMBERSHIP_REPORT_HMAC_KEYS = parse_report_hmac_keys(
        os.environ.get("DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS"),
        required=os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings_test",
    )
except ValueError:
    raise ImproperlyConfigured("DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS must be a non-empty valid key ring.") from None
DEBUG = os.environ.get("DJANGO_DEBUG") == "1"
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "website",
    "members",
    "notifications",
    "payments",
    "cashbook",
    "fees",
    "events",
    "equipment",
    "orders",
    "fulfillment",
    "circulars",
    "annualcycle",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "website.media.UploadLimitMiddleware",
    "website.security_headers.ContentSecurityPolicyReportOnly",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "accounts.middleware.ExpiredSessionRedirectMiddleware",
]

ROOT_URLCONF = "config.urls"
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
                "website.context.design",
            ],
        },
    },
]
WSGI_APPLICATION = "config.wsgi.application"

# Bounded opt-in tuning; production defaults are unchanged until measured.
DB_CONN_MAX_AGE = {"0": 0, "30": 30, "60": 60}.get(os.environ.get("DJANGO_DB_CONN_MAX_AGE", "0"))
if DB_CONN_MAX_AGE is None:
    raise ValueError("DJANGO_DB_CONN_MAX_AGE must be 0, 30 or 60.")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "imkerverein"),
        "USER": os.environ.get("POSTGRES_USER", "imkerverein"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
        "HOST": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": DB_CONN_MAX_AGE,
        "CONN_HEALTH_CHECKS": bool(DB_CONN_MAX_AGE),
        "OPTIONS": {"connect_timeout": 5},
    }
}

AUTH_USER_MODEL = "accounts.User"
# Django's Argon2id defaults; retain old hashers for transparent upgrades.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "accounts:home"
LOGOUT_REDIRECT_URL = "accounts:login"
PASSWORD_RESET_TIMEOUT = 1800
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_SAVE_EVERY_REQUEST = True  # refresh the 8-hour inactivity window on activity
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
# Preserve same-origin form Origin/Referer for Django CSRF; omit cross-origin referrers.
SECURE_REFERRER_POLICY = "same-origin"
AUTH_TRUST_PROXY = os.environ.get("DJANGO_TRUST_PROXY") == "1"
AUTH_LOCAL_RESET_ORIGIN = False
AUTH_RESET_ORIGIN = os.environ.get("DJANGO_AUTH_RESET_ORIGIN", "")
# Live SMTP/outbox and origin validation must be explicitly qualified in EPIC-06.
AUTH_RESET_EMAIL_ENABLED = False
PILOT_MAILPIT_ENABLED = (
    os.environ.get("IMKERVEREIN_OPERATIONS_ENABLED") == "1"
    and os.environ.get("IMKERVEREIN_MAILPIT") == "1"
)
DEFAULT_FROM_EMAIL = os.environ.get(
    "DEFAULT_FROM_EMAIL", "pilot@example.invalid" if PILOT_MAILPIT_ENABLED else "webmaster@localhost",
)
if PILOT_MAILPIT_ENABLED:
    if DEBUG:
        raise ImproperlyConfigured("Pilot-Mailpit is not allowed with DEBUG enabled.")
    if not AUTH_RESET_ORIGIN.startswith("https://"):
        raise ImproperlyConfigured(
            "Pilot-Mailpit requires DJANGO_AUTH_RESET_ORIGIN with an HTTPS origin."
        )
    EMAIL_BACKEND = "notifications.mail.GuardedMailpitBackend"
    EMAIL_HOST = "mailpit"
    EMAIL_PORT = 1025
    EMAIL_USE_TLS = False
    EMAIL_USE_SSL = False
    EMAIL_TIMEOUT = 5
    AUTH_RESET_EMAIL_ENABLED = True
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "redact_reset": {"()": "accounts.logging.RedactResetPath"},
    },
    "handlers": {
        "auth_request_console": {
            "class": "logging.StreamHandler",
            "filters": ["redact_reset"],
        },
    },
    "loggers": {
        "django.server": {"handlers": ["auth_request_console"], "propagate": False},
        "django.request": {"handlers": ["auth_request_console"], "propagate": False},
        "website.media": {"handlers": ["auth_request_console"], "level": "INFO", "propagate": False},
    },
}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "de-de"
TIME_ZONE = "Europe/Berlin"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": ("django.contrib.staticfiles.storage.StaticFilesStorage" if DEBUG
                    else "whitenoise.storage.CompressedManifestStaticFilesStorage"),
    },
}
# Only collected code-owned static files, never CMS media. Unhashed module imports revalidate.
WHITENOISE_MAX_AGE = 0
WHITENOISE_USE_FINDERS = DEBUG
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG

# Only enable this behind the controlled reverse proxy; no direct production app port.
if os.environ.get("DJANGO_TRUST_PROXY") == "1":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", BASE_DIR / "media" / "private"))
PUBLIC_MEDIA_ROOT = Path(os.environ.get("PUBLIC_MEDIA_ROOT", BASE_DIR / "media" / "public"))

# Contact delivery is local-only until the reviewed SMTP/outbox integration.
CONTACT_FORM_ENABLED = False
CONTACT_FORM_TEST_MODE = False
# Optional business-date simulation exists only in isolated development settings.
ANNUAL_TEST_DATE = None
CONTACT_RECIPIENT = ""

NOTIFICATION_ORIGIN = os.environ.get("DJANGO_NOTIFICATION_ORIGIN", "")

# Pilot Mailpit enables membership applications for synthetic test addresses only.
# Form and submission still accept only @example.invalid; production stays disabled.
MEMBER_APPLICATIONS_ENABLED = PILOT_MAILPIT_ENABLED
