from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = {"env_prefix": "OPENUCC_"}

    database_url: str = "postgresql+asyncpg://openucc:openucc@localhost:5432/openucc"
    database_url_sync: str = "postgresql://openucc:openucc@localhost:5432/openucc"

    api_host: str = "0.0.0.0"
    api_port: int = 8000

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
