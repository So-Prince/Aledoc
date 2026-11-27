
from functools import lru_cache
from urllib.parse import urlsplit

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    app_env: str = "development"
    app_name: str = "AleDoc API"

    secret_key: str

    database_url: str = "sqlite:///./aledoc_v2.db"

    frontend_origins: str = (
        "http://localhost:3000,http://localhost:8000"
    )

    email_backend: str = "console"

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "AleDoc <no-reply@example.com>"
    smtp_use_tls: bool = True

    # Optional Paystack integration. Keep the secret only in the server environment.
    paystack_secret_key: str = ""

    otp_expire_minutes: int = 10
    otp_resend_seconds: int = 60
    otp_max_attempts: int = 5

    session_expire_hours: int = 12

    login_max_attempts: int = 5
    login_window_minutes: int = 15
    login_block_minutes: int = 15

    auth_request_max_attempts: int = 5
    auth_request_window_minutes: int = 15

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )

    @property
    def cors_origins(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.frontend_origins.split(",")
            if origin.strip()
        ]


def validate_positive_settings(settings: Settings) -> None:
    positive_values = {
        "OTP_EXPIRY_MINUTES": settings.otp_expire_minutes,
        "OTP_RESEND_SECONDS": settings.otp_resend_seconds,
        "OTP_MAX_ATTEMPTS": settings.otp_max_attempts,
        "SESSION_EXPIRE_HOURS": settings.session_expire_hours,
        "LOGIN_MAX_ATTEMPTS": settings.login_max_attempts,
        "LOGIN_WINDOW_MINUTES": settings.login_window_minutes,
        "LOGIN_BLOCK_MINUTES": settings.login_block_minutes,
        "AUTH_REQUEST_MAX_ATTEMPTS": settings.auth_request_max_attempts,
        "AUTH_REQUEST_WINDOW_MINUTES": settings.auth_request_window_minutes,
        "SMTP_PORT": settings.smtp_port,
    }

    for name, value in positive_values.items():
        if value < 1:
            raise RuntimeError(f"{name} must be greater than zero.")


def validate_production_settings(settings: Settings) -> None:
    if len(settings.secret_key) < 32:
        raise RuntimeError(
            "Production SECRET_KEY must contain at least 32 characters."
        )

    if settings.secret_key.startswith("CHANGE_ME"):
        raise RuntimeError(
            "Production SECRET_KEY must be replaced with a unique secret."
        )

    if settings.email_backend != "smtp":
        raise RuntimeError(
            "Production requires EMAIL_BACKEND=smtp."
        )

    if not all([
        settings.smtp_host,
        settings.smtp_username,
        settings.smtp_password,
        settings.smtp_from,
    ]):
        raise RuntimeError(
            "Production SMTP configuration is incomplete."
        )

    if not settings.smtp_use_tls:
        raise RuntimeError(
            "Production SMTP must use STARTTLS."
        )

    database_url = make_url(settings.database_url)

    if database_url.drivername != "postgresql+psycopg":
        raise RuntimeError(
            "Production requires PostgreSQL using the psycopg driver."
        )

    if not database_url.host:
        raise RuntimeError(
            "Production DATABASE_URL must specify a database host."
        )

    if database_url.query.get("sslmode") != "verify-full":
        raise RuntimeError(
            "Production PostgreSQL requires sslmode=verify-full."
        )

    if not database_url.database:
        raise RuntimeError(
            "Production DATABASE_URL must specify a database name."
        )

    origins = settings.cors_origins

    if not origins:
        raise RuntimeError(
            "Production must configure at least one frontend origin."
        )

    for origin in origins:
        parsed = urlsplit(origin)

        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
            or "*" in origin
        ):
            raise RuntimeError(
                "Production CORS origins must be exact HTTPS origins "
                "without paths, query strings, fragments or wildcards."
            )


@lru_cache
def get_settings() -> Settings:
    config = Settings()

    if config.app_env not in {
        "development",
        "test",
        "production",
    }:
        raise RuntimeError(
            "APP_ENV must be development, test, or production."
        )

    if config.email_backend not in {"console", "smtp"}:
        raise RuntimeError(
            "EMAIL_BACKEND must be console or smtp."
        )

    validate_positive_settings(config)

    if config.app_env == "production":
        validate_production_settings(config)

    return config


settings = get_settings()
