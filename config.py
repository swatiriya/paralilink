"""Central application configuration. All secrets come from the environment
(.env locally, real environment variables in production) - never from code."""
import os
import re
from pathlib import Path
from datetime import timedelta

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("true", "1", "yes", "on")


class Config:
    # --- secrets / connections (from environment only) ---
    SECRET_KEY = os.getenv("SECRET_KEY")
    MONGODB_URI = os.getenv("MONGODB_URI")
    DB_NAME = os.getenv("DB_NAME")

    # --- server ---
    HOST = os.getenv("HOST", "127.0.0.1")
    PORT = int(os.getenv("PORT", "5000"))
    APP_ENV = os.getenv("APP_ENV", "development").lower()
    IS_PRODUCTION = APP_ENV == "production"
    # Debug can NEVER be on in production, whatever FLASK_DEBUG says.
    DEBUG = env_bool("FLASK_DEBUG", False) and not IS_PRODUCTION

    # --- sessions / cookies ---
    # "__Host-" prefix: browser only accepts it if Secure, Path=/ and no Domain (blocks cookie injection
    # from sibling subdomains). Needs HTTPS, so it is used in production only.
    SESSION_COOKIE_NAME = "__Host-paralilink" if IS_PRODUCTION else "paralilink_session"
    SESSION_COOKIE_PATH = "/"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SECURE = env_bool("COOKIE_SECURE", IS_PRODUCTION)
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(
        seconds=int(os.getenv("SESSION_LIFETIME_SECONDS", "3600")))

    MAX_CONTENT_LENGTH = int(os.getenv("MAX_REQUEST_BYTES", "1048576"))

    # --- rate limiting (Flask-Limiter) ---
    RATELIMIT_STORAGE_URI = os.getenv("RATELIMIT_STORAGE_URI", "memory://")
    DEFAULT_RATE_LIMIT = os.getenv("DEFAULT_RATE_LIMIT", "1000 per hour")
    LOGIN_RATE_LIMIT_IP = os.getenv("LOGIN_RATE_LIMIT_IP", "10 per 15 minutes")
    LOGIN_RATE_LIMIT_ACCOUNT = os.getenv("LOGIN_RATE_LIMIT_ACCOUNT", "5 per 15 minutes")
    REGISTER_RATE_LIMIT = os.getenv("REGISTER_RATE_LIMIT", "10 per hour")

    # --- demo data (seed.py) ---
    DEMO_ACCOUNTS_ENABLED = env_bool("DEMO_ACCOUNTS_ENABLED", False)
    DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "")

    @classmethod
    def validate(cls):
        if not cls.SECRET_KEY or len(cls.SECRET_KEY) < 32:
            raise RuntimeError("Set a random SECRET_KEY (32+ chars) in .env. "
                               "Generate one: python -c \"import secrets;print(secrets.token_hex(32))\"")
        if not cls.MONGODB_URI:
            raise RuntimeError("MONGODB_URI is missing in .env")
        if not cls.DB_NAME:
            raise RuntimeError("DB_NAME is missing in .env")

        if cls.IS_PRODUCTION:
            if re.search(r"(?i)secret|change|example|password|dev", cls.SECRET_KEY):
                raise RuntimeError("SECRET_KEY looks hand-written. In production use "
                                   "a random value from secrets.token_hex(32).")
            if not cls.SESSION_COOKIE_SECURE:
                raise RuntimeError("COOKIE_SECURE must be true in production (serve over HTTPS).")
            if cls.DEMO_ACCOUNTS_ENABLED:
                raise RuntimeError("DEMO_ACCOUNTS_ENABLED must be false in production.")
            if cls.RATELIMIT_STORAGE_URI.startswith("memory://"):
                print("WARNING: rate limits use in-process memory; set "
                      "RATELIMIT_STORAGE_URI to Redis when running multiple workers.")
