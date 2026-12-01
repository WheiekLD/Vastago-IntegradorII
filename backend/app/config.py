"""Configuración centralizada: TODOS los secretos vienen de variables de entorno."""
import base64
import os


def _required(name, default=None):
    value = os.environ.get(name, default)
    if value is None:
        raise RuntimeError(f"Falta la variable de entorno obligatoria: {name}")
    return value


class Config:
    ENV = os.environ.get("APP_ENV", "development")
    DATABASE_URL = _required("DATABASE_URL", "postgresql://vastago_app:app-secret@127.0.0.1:5433/vastago")
    # Clave de firma JWT (>= 32 caracteres) y clave AES-256 (32 bytes en base64)
    JWT_SECRET = _required("JWT_SECRET", "dev-only-secret-change-me-32-chars-minimum!!")
    FIELD_ENCRYPTION_KEY = _required("FIELD_ENCRYPTION_KEY", "ZGV2LW9ubHktYWVzLWtleS0zMi1ieXRlcy1sb25nISE=")
    ACCESS_TOKEN_MINUTES = int(os.environ.get("ACCESS_TOKEN_MINUTES", "15"))
    REFRESH_TOKEN_DAYS = int(os.environ.get("REFRESH_TOKEN_DAYS", "7"))
    MAX_LOGIN_ATTEMPTS = int(os.environ.get("MAX_LOGIN_ATTEMPTS", "5"))
    LOCKOUT_MINUTES = int(os.environ.get("LOCKOUT_MINUTES", "15"))
    BCRYPT_ROUNDS = int(os.environ.get("BCRYPT_ROUNDS", "12"))
    ENABLE_COMPRESSION = os.environ.get("ENABLE_COMPRESSION", "true").lower() == "true"
    COOKIE_SECURE = ENV == "production"          # cookie solo por HTTPS en producción
    RATELIMIT_ENABLED = os.environ.get("RATELIMIT_ENABLED", "true").lower() == "true"
    TRUST_PROXY = os.environ.get("RENDER", "").lower() == "true"
    STATIC_DIR = os.environ.get("STATIC_DIR", os.path.join(os.path.dirname(__file__), "..", "static"))
    RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
    EMAIL_FROM = os.environ.get("EMAIL_FROM", "Vástago y Co <onboarding@resend.dev>")
    EMAIL_TO = os.environ.get("EMAIL_TO", "")
    EMAIL_SCHEDULER_ENABLED = os.environ.get("EMAIL_SCHEDULER_ENABLED", "true").lower() == "true"
    SEED_EXTRA_DEMO = os.environ.get("SEED_EXTRA_DEMO", "true").lower() == "true"
    AUDIT_PUBLIC_URL = os.environ.get("AUDIT_PUBLIC_URL", os.environ.get("RENDER_EXTERNAL_URL", "http://127.0.0.1:8000" if ENV != "production" else ""))
    AUDIT_BACKUP_DIR = os.environ.get("AUDIT_BACKUP_DIR", os.path.join(os.path.dirname(__file__), "..", "..", "backups", "auditoria"))
    AUDIT_RESTORE_DATABASE_URL = os.environ.get("AUDIT_RESTORE_DATABASE_URL", "")
    AUDIT_RUN_INLINE = False

    @classmethod
    def validate(cls):
        if cls.ENV == "production":
            if "dev-only" in cls.JWT_SECRET or len(cls.JWT_SECRET.encode()) < 32:
                raise RuntimeError("JWT_SECRET de desarrollo no permitido en producción")
            if cls.FIELD_ENCRYPTION_KEY == "ZGV2LW9ubHktYWVzLWtleS0zMi1ieXRlcy1sb25nISE=":
                raise RuntimeError("FIELD_ENCRYPTION_KEY de desarrollo no permitido en producción")
            try:
                key = base64.b64decode(cls.FIELD_ENCRYPTION_KEY, validate=True)
            except (ValueError, TypeError) as exc:
                raise RuntimeError("FIELD_ENCRYPTION_KEY debe ser base64 válido") from exc
            if len(key) != 32:
                raise RuntimeError("FIELD_ENCRYPTION_KEY debe contener 32 bytes")
            if not 12 <= cls.BCRYPT_ROUNDS <= 16:
                raise RuntimeError("BCRYPT_ROUNDS debe estar entre 12 y 16 en producción")
