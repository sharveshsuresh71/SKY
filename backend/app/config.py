from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./sky.db"
    jwt_secret: str = "dev-only-change-me-please-32-bytes-min"
    jwt_expire_minutes: int = 60 * 24
    cors_origins: str = "http://localhost:5173"
    app_base_url: str = "http://localhost:5173"
    scanner_user_agent: str = "SKYBot/1.0 (+website health monitoring for site owners; contact via your SKY account)"

    # Background work. If REDIS_URL is empty, jobs run inline (development only).
    redis_url: str = ""

    # Full-site crawl: no practical depth limit. Safety ceiling protects the platform
    # from runaway or hostile sites; reaching it is reported on the scan.
    crawl_max_depth: int = 100_000
    crawl_hard_limit: int = 250_000
    rate_limits_enabled: bool = True

    # Email. If SMTP_HOST is empty, emails are written to the log instead.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    email_from: str = "SKY <alerts@sky.example>"

    # AI explanations. "template" needs no key and always works.
    ai_provider: str = "template"          # template | groq | gemini
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"

    # Stripe billing. Leave empty to disable checkout.
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_pro: str = ""
    stripe_price_agency: str = ""


settings = Settings()
