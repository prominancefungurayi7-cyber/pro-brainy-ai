import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent


def _env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {'1', 'true', 'yes', 'on'}


def _normalize_database_url(url):
    if not url:
        return None
    if url.startswith('postgres://'):
        return url.replace('postgres://', 'postgresql+psycopg://', 1)
    if url.startswith('postgresql://'):
        return url.replace('postgresql://', 'postgresql+psycopg://', 1)
    return url


class Config:
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-only-change-me-before-production')
    DEBUG = _env_bool('FLASK_DEBUG', False)
    TESTING = _env_bool('FLASK_TESTING', False)

    database_url = _normalize_database_url(os.getenv('DATABASE_URL'))
    if _env_bool('REQUIRE_PERSISTENT_DB') and (not database_url or database_url.startswith('sqlite:')):
        raise RuntimeError('Set DATABASE_URL to a persistent database before deploying.')
    SQLALCHEMY_DATABASE_URI = database_url or f"sqlite:///{BASE_DIR / 'database.db'}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {'pool_pre_ping': True, 'pool_recycle': 300}

    GEMINI_API_KEY = os.getenv('GEMINI_API_KEY')
    EMAIL_PROVIDER = os.getenv('EMAIL_PROVIDER', 'smtp').strip().lower()
    BREVO_API_KEY = os.getenv('BREVO_API_KEY')
    EMAIL_SENDER = os.getenv('EMAIL_SENDER') or os.getenv('SMTP_EMAIL') or os.getenv('SMTP_email')
    SMTP_EMAIL = os.getenv('SMTP_EMAIL') or os.getenv('SMTP_email')
    SMTP_KEY = ''.join((os.getenv('SMTP_KEY') or '').split())
    SMTP_HOST = os.getenv('SMTP_HOST', 'smtp.gmail.com')
    SMTP_PORT = int(os.getenv('SMTP_PORT', 465))
    if _env_bool('REQUIRE_EMAIL_DELIVERY') and (
        EMAIL_PROVIDER != 'brevo' or not BREVO_API_KEY or not EMAIL_SENDER
    ):
        raise RuntimeError('Configure Brevo email delivery before deploying.')
    PUBLIC_BASE_URL = os.getenv('PUBLIC_BASE_URL', 'http://127.0.0.1:5000').rstrip('/')
    MAX_CONTENT_LENGTH = int(os.getenv('MAX_CONTENT_LENGTH', 16 * 1024 * 1024))
    FREE_TOOL_DAILY_LIMIT = int(os.getenv('FREE_TOOL_DAILY_LIMIT', 30))

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = _env_bool('SESSION_COOKIE_SECURE', False)
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_DURATION = timedelta(days=7)
