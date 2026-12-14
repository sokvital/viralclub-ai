from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки приложения; секреты читаются только из окружения или .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")
    bot_token: str = ""
    database_url: str = "sqlite+aiosqlite:///./viralclub.db"
    log_level: str = "DEBUG"
    privacy_policy_url: str = "https://example.com/privacy"
    data_retention_days: int = 365
    # Telegram ID оператора платформы. Только он может перепривязать уже
    # подключённую группу после дополнительной проверки прав создателя группы.
    platform_admin_telegram_id: int | None = None
    openrouter_api_key: str = ""
    openrouter_models: str = (
        "meta/muse-ember-1.1:free,nvidia/nemotron-3-ultra-550b-a55b:free,"
        "nvidia/nemotron-3.5-super-vl:free,nvidia/nemotron-3.5-lightning:free,"
        "recursive/flint-v1.1:free,nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free,"
        "liquid/lfm-3-1.7b:free,google/gemma-4-26b-a4b-it:free,openrouter/free"
    )
    ai_content_model_attempts: int = 2
    groq_api_key: str = ""
    groq_primary_model: str = "openai/gpt-oss-120b"
    groq_model: str = "openai/gpt-oss-20b"
    mistral_api_key: str = ""
    mistral_model: str = "mistral-small-latest"

    @field_validator("database_url")
    @classmethod
    def normalize_postgres_url(cls, value: str) -> str:
        """Приводит стандартный Railway PostgreSQL URL к async-драйверу SQLAlchemy."""
        if value.startswith("postgresql://"):
            return "postgresql+asyncpg://" + value.removeprefix("postgresql://")
        if value.startswith("postgres://"):
            return "postgresql+asyncpg://" + value.removeprefix("postgres://")
        return value


settings = Settings()
