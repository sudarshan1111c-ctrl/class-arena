import os


BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    SECRET_KEY = os.environ.get("CLASS_ARENA_SECRET_KEY") or "class-arena-2030-dev-secret-change-in-prod"
    DATABASE_PATH = os.environ.get("CLASS_ARENA_DB_PATH") or os.path.join(BASE_DIR, "class_arena.db")
    MOBILE_HASH_PEPPER = os.environ.get("CLASS_ARENA_MOBILE_PEPPER") or "class-arena-mobile-pepper-2030"

    # Default initial organiser credentials (override via environment variables in production)
    DEFAULT_ORGANISER_USERNAME = os.environ.get("ORGANISER_USERNAME") or "organiser"
    DEFAULT_ORGANISER_PASSWORD = os.environ.get("ORGANISER_PASSWORD") or "ClassArena2030!"

    # SMS / OTP Configuration
    # Supported values: None / "" (Demo Mode), "twilio", "webhook"
    SMS_PROVIDER = os.environ.get("SMS_PROVIDER", "").strip().lower()
    TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
    TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
    TWILIO_FROM_NUMBER = os.environ.get("TWILIO_FROM_NUMBER", "").strip()
    SMS_WEBHOOK_URL = os.environ.get("SMS_WEBHOOK_URL", "").strip()

    # Session hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
    TEMPLATES_AUTO_RELOAD = True
    SEND_FILE_MAX_AGE_DEFAULT = 0

    # Event constraints
    TEAM_COUNT = 6
    MEMBERS_PER_TEAM = 6
    TOTAL_MEMBERS = TEAM_COUNT * MEMBERS_PER_TEAM  # 36
    TOTAL_RATINGS_PER_BALLOT = TOTAL_MEMBERS * 5   # 180
