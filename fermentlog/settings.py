"""
Django settings for fermentlog project.
"""

import os
import sys
from collections.abc import Mapping
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
TESTING = "test" in sys.argv


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("true", "1", "yes")


def _load_env_file(env_path: Path) -> None:
    """Load environment variables from .env without overriding existing env vars."""
    try:
        from dotenv import load_dotenv

        load_dotenv(env_path, override=False)
        return
    except ImportError:
        pass

    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_env_file(BASE_DIR / ".env")

DEBUG = _env_bool("DEBUG", False)

_raw_secret_key = os.environ.get("SECRET_KEY", "").strip()
if not _raw_secret_key:
    if DEBUG:
        SECRET_KEY = "django-insecure-fermentlog-dev-key-change-before-production"
    else:
        raise ImproperlyConfigured(
            "SECRET_KEY environment variable must be set when DEBUG is False."
        )
else:
    if not DEBUG and _raw_secret_key.startswith("django-insecure-"):
        raise ImproperlyConfigured(
            "SECRET_KEY must not start with 'django-insecure-' when DEBUG is False."
        )
    SECRET_KEY = _raw_secret_key

def _build_allowed_hosts(raw_hosts: str, render_hostname: str = "") -> list[str]:
    """Parse ALLOWED_HOSTS and append Render's external hostname if present."""
    hosts = [host.strip() for host in raw_hosts.split(",") if host.strip()]
    hostname = render_hostname.strip()
    if hostname and hostname not in hosts:
        hosts.append(hostname)
    return hosts


def _build_csrf_trusted_origins(raw_origins: str, render_hostname: str = "") -> list[str]:
    """Parse CSRF_TRUSTED_ORIGINS and include Render's HTTPS origin if present."""
    origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
    hostname = render_hostname.strip()
    if hostname:
        render_origin = f"https://{hostname}"
        if render_origin not in origins:
            origins.append(render_origin)
    return origins


def _build_databases(env: Mapping[str, str], base_dir: Path) -> dict:
    """Build DATABASES from DATABASE_URL or explicit DB_* settings."""
    db_engine = env.get("DB_ENGINE", "django.db.backends.postgresql")
    database_url = env.get("DATABASE_URL", "").strip()

    if database_url and db_engine != "django.db.backends.sqlite3":
        is_postgres = database_url.startswith(("postgres://", "postgresql://"))
        return {
            "default": dj_database_url.parse(
                database_url,
                conn_max_age=600,
                conn_health_checks=True,
                ssl_require=is_postgres,
            )
        }

    if db_engine == "django.db.backends.sqlite3":
        sqlite_name = env.get("DB_NAME", "db.sqlite3")
        if sqlite_name == ":memory:":
            sqlite_path: str | Path = ":memory:"
        else:
            sqlite_path = Path(sqlite_name)
            if not sqlite_path.is_absolute():
                sqlite_path = base_dir / sqlite_path
        return {
            "default": {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": sqlite_path,
            }
        }

    db_config: dict = {
        "ENGINE": db_engine,
        "NAME": env.get("DB_NAME", "postgres"),
        "USER": env.get("DB_USER", "postgres"),
        "PASSWORD": env.get("DB_PASSWORD", ""),
        "HOST": env.get("DB_HOST", "localhost"),
        "PORT": env.get("DB_PORT", "5432"),
    }
    if db_engine == "django.db.backends.postgresql":
        db_config["OPTIONS"] = {
            "sslmode": env.get("DB_SSLMODE", "prefer"),
        }
    return {"default": db_config}


_render_external_hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "")
ALLOWED_HOSTS = _build_allowed_hosts(
    os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1"),
    _render_external_hostname,
)
CSRF_TRUSTED_ORIGINS = _build_csrf_trusted_origins(
    os.environ.get("CSRF_TRUSTED_ORIGINS", ""),
    _render_external_hostname,
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "dashboard",
    "batches",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "fermentlog.urls"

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
            ],
        },
    },
]

WSGI_APPLICATION = "fermentlog.wsgi.application"

DATABASES = _build_databases(os.environ, BASE_DIR)

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"] if (BASE_DIR / "static").exists() else []
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if (DEBUG or TESTING)
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "accounts.CustomUser"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", not DEBUG)
CSRF_COOKIE_SECURE = _env_bool("CSRF_COOKIE_SECURE", not DEBUG)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = _env_bool("SECURE_SSL_REDIRECT", False)

SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")

def _build_email_backend(env: Mapping[str, str]) -> str:
    """Use explicit EMAIL_BACKEND, SMTP when EMAIL_HOST is set, or safe console fallback."""
    explicit = env.get("EMAIL_BACKEND", "").strip()
    if explicit:
        return explicit
    return (
        "django.core.mail.backends.smtp.EmailBackend"
        if env.get("EMAIL_HOST", "").strip()
        else "django.core.mail.backends.console.EmailBackend"
    )


EMAIL_HOST = os.environ.get("EMAIL_HOST", "").strip()
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = _env_bool("EMAIL_USE_TLS", True)
DEFAULT_FROM_EMAIL = os.environ.get(
    "DEFAULT_FROM_EMAIL", "FermentLog <no-reply@fermentlog.app>"
)
EMAIL_BACKEND = _build_email_backend(os.environ)
