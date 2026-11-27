from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "development"
    app_name: str = "AleDoc API"
    secret_key: str
    database_url: str = "sqlite:///./aledoc_v2.db"
    frontend_origins: str = "http://localhost:3000,http://localhost:8000"

    email_backend: str = "console"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "AleDoc <no-reply@example.com>"
    smtp_use_tls: bool = True

    otp_expire_minutes: int = 10
    otp_resend_seconds: int = 60
    otp_max_attempts: int = 5
    session_expire_hours: int = 12

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.frontend_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.app_env == "production":
        if len(settings.secret_key) < 32 or settings.secret_key.startswith("CHANGE_ME"):
            raise RuntimeError("Production SECRET_KEY must be a unique secret of at least 32 characters.")
        if settings.email_backend != "smtp":
            raise RuntimeError("Production requires EMAIL_BACKEND=smtp.")
    if settings.email_backend not in {"console", "smtp"}:
        raise RuntimeError("EMAIL_BACKEND must be 'console' or 'smtp'.")
    return settings


settings = get_settings()
