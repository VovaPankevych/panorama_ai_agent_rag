from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # Telegram
    tg_api_id: int | None = None
    tg_api_hash: str | None = None
    tg_session: str | None = None

    # Database
    database_url: str | None = None

    # Dialog filtering (comma-separated chat ids or @usernames)
    include_chats: str | None = None
    exclude_chats: str | None = None

    # Tuning
    batch_size: int = 500
    inter_batch_delay: float = 0.0
    flood_sleep_threshold: int = 60


def parse_filter(value: str | None) -> set[str]:
    if not value:
        return set()
    return {part.strip() for part in value.split(",") if part.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
