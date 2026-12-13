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
    """Use the psycopg 3 driver for Postgres URLs (Render gives postgres://...)."""
    if not url:
        return None
    for prefix in ('postgres://', 'postgresql://'):
        if url.startswith(prefix):
            return 'postgresql+psycopg://' + url[len(prefix):]
    return url


def _env_list(name, default):
    value = os.getenv(name)
    items = [item.strip() for item in (value or '').split(',') if item.strip()]
    return items or list(default)


class Config:
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-only-change-me-before-production')
    DEBUG = _env_bool('FLASK_DEBUG', False)
    TESTING = _env_bool('FLASK_TESTING', False)

    database_url = _normalize_database_url(os.getenv('DATABASE_URL'))
    SQLALCHEMY_DATABASE_URI = database_url or f"sqlite:///{BASE_DIR / 'database.db'}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    TEMPORARY_ACCOUNT_STORAGE = (
        _env_bool('RENDER', False) and SQLALCHEMY_DATABASE_URI.startswith('sqlite:')
    )

    SQLALCHEMY_ENGINE_OPTIONS = {'pool_pre_ping': True, 'pool_recycle': 300}
    # SQLite (local development and tests) creates its tables on start-up.
    # Postgres is managed by migrations: `flask --app app db upgrade`.
    AUTO_CREATE_TABLES = _env_bool(
        'AUTO_CREATE_TABLES', SQLALCHEMY_DATABASE_URI.startswith('sqlite:')
    )

    GEMINI_API_KEY = os.getenv('GEMINI_API_KEY')
    # Tried in order; the second covers overloads of the first.
    # gemini-2.5-flash now routes to gemini-3.5-flash-lite (since 1 Dec 2026)
    # and gemini-2.5-flash-lite is closed to new keys. gemini-3.1-flash-lite
    # shuts down on 7 May 2027. The 3.6/3.8 Flash models cost several times
    # more and double in price on 1 January 2027.
    GEMINI_MODELS = _env_list('GEMINI_MODELS', ['gemini-3.5-flash-lite', 'gemini-3.1-flash-lite'])
    # Reasoning ("thinking") tokens are billed as output. Measured on a
    # 736-word document, 'low' cost about 6x 'minimal' with the same number of
    # paragraphs passing the quality checks. Models that do not support the
    # configured level fall back to 'low'.
    GEMINI_THINKING_LEVEL = os.getenv('GEMINI_THINKING_LEVEL', 'minimal')
    MAX_CONTENT_LENGTH = int(os.getenv('MAX_CONTENT_LENGTH', 16 * 1024 * 1024))

    # Credits: 1 credit = 1 word of humanizing in Standard mode. Prices per
    # tool are in services/credits.py. Packs are 'code:price_usd:credits'.
    CREDIT_PACKS = _env_list('CREDIT_PACKS', [
        'starter:5.00:30000', 'standard:10.00:65000', 'plus:20:140000', 'pro:50:400000',
    ])
    # Any amount from CUSTOM_MIN_USD to CUSTOM_MAX_USD can also be bought, at the
    # Starter pack's rate, so the larger packs stay the better value.
    CUSTOM_CREDITS_PER_USD = int(os.getenv('CUSTOM_CREDITS_PER_USD', 6000))
    CUSTOM_MIN_USD = os.getenv('CUSTOM_MIN_USD', '1.00')
    CUSTOM_MAX_USD = os.getenv('CUSTOM_MAX_USD', '500.00')
    FREE_SIGNUP_CREDITS = int(os.getenv('FREE_SIGNUP_CREDITS', 1000))
    # Abuse limits on AI requests per account; credits are the real allowance.
    TOOL_REQUESTS_PER_MINUTE = int(os.getenv('TOOL_REQUESTS_PER_MINUTE', 10))
    TOOL_REQUESTS_PER_DAY = int(os.getenv('TOOL_REQUESTS_PER_DAY', 500))

    # Redis runs the document queue and shares state between processes. Without
    # it (local development, tests) documents run on an in-process thread pool.
    REDIS_URL = os.getenv('REDIS_URL') or None
    DOCUMENT_JOB_WORKERS = int(os.getenv('DOCUMENT_JOB_WORKERS', 2))
    DOCUMENT_JOBS_PER_USER = int(os.getenv('DOCUMENT_JOBS_PER_USER', 2))
    DOCUMENT_QUEUE_LIMIT = int(os.getenv('DOCUMENT_QUEUE_LIMIT', 100))
    DOCUMENT_JOB_TTL_SECONDS = int(os.getenv('DOCUMENT_JOB_TTL_SECONDS', 3600))
    # Tests run each document job inside the request that submits it.
    DOCUMENT_JOBS_INLINE = _env_bool('DOCUMENT_JOBS_INLINE', TESTING)

    SENTRY_DSN = os.getenv('SENTRY_DSN') or None
    SENTRY_ENVIRONMENT = os.getenv('SENTRY_ENVIRONMENT', 'production')
    LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')

    # Payments (Paynow: EcoCash and InnBucks). Billing stays hidden until
    # both credentials are set.
    # Values pasted into a dashboard often carry stray spaces or quotes.
    PAYNOW_INTEGRATION_ID = (os.getenv('PAYNOW_INTEGRATION_ID') or '').strip().strip('"\'') or None
    PAYNOW_INTEGRATION_KEY = (os.getenv('PAYNOW_INTEGRATION_KEY') or '').strip().strip('"\'') or None
    # Paynow test mode only accepts payments made with the merchant's email.
    PAYNOW_AUTH_EMAIL = (os.getenv('PAYNOW_AUTH_EMAIL') or '').strip().strip('"\'') or None
    PUBLIC_BASE_URL = (os.getenv('PUBLIC_BASE_URL') or '').strip().strip('"\'').rstrip('/') or None
    # Extra addresses that forward every visitor to the main site, as
    # "old-host=https://main-host" pairs separated by commas. The second
    # Render copy of the app has no payment settings, so it sends people to
    # the one that does.
    SITE_REDIRECTS = {
        host.strip().lower(): target.strip().rstrip('/')
        for host, _, target in (pair.partition('=') for pair in os.getenv(
            'SITE_REDIRECTS',
            'pro-brainy-ai-toolkit-vgvz.onrender.com=https://pro-brainy-ai-toolkit.onrender.com',
        ).split(','))
        if host.strip() and target.strip().startswith('https://')
    }

    BUSINESS_NAME = os.getenv('BUSINESS_NAME', 'Pro Brainy AI')
    SUPPORT_EMAIL = os.getenv('SUPPORT_EMAIL') or None

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = _env_bool('SESSION_COOKIE_SECURE', False)
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_DURATION = timedelta(days=7)
