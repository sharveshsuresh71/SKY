from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./sky.db"
    jwt_secret: str = "dev-only-change-me-please-32-bytes-min"
    jwt_expire_minutes: int = 60 * 24
    cors_origins: str = "http://localhost:5173"
    scanner_user_agent: str = "SKYBot/1.0 (+website health monitoring for site owners; contact via your SKY account)"
    free_plan_website_limit: int = 1
    scan_daily_limit_free: int = 10


settings = Settings()
