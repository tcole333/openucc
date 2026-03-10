from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPENUCC_", populate_by_name=True)

    database_url: str = Field(
        default="postgresql+asyncpg://openucc:openucc@localhost:5432/openucc",
        validation_alias=AliasChoices("OPENUCC_DATABASE_URL", "DATABASE_URL"),
    )
    database_url_sync: str = Field(
        default="postgresql://openucc:openucc@localhost:5432/openucc",
        validation_alias=AliasChoices("OPENUCC_DATABASE_URL_SYNC", "DATABASE_URL_SYNC"),
    )

    api_host: str = "0.0.0.0"
    api_port: int = 8000
    app_env: str = "development"
    api_require_keys: bool = True
    api_enable_docs: bool | None = None
    log_json: bool | None = None
    log_level: str = "INFO"

    # Socrata
    socrata_app_token: str | None = None

    # California
    ca_api_key: str | None = None

    # Anti-bot / CAPTCHA
    capsolver_api_key: str | None = None
    proxy_url: str | None = None
    headless: bool = True

    # Rate limiting defaults
    default_rate_limit_seconds: float = 1.0

    # Scraper defaults
    scraper_batch_size: int = 5000
    scraper_max_retries: int = 3


settings = Settings()
