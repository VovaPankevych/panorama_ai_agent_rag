from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PANORAMA_", env_file=".env", extra="ignore"
    )

    base_url: str = "https://api.panorama-studio.com.ua"
    email: str | None = None
    password: str | None = None
    timeout: float = 30.0
    sealing_key: str | None = None
    public_base_url: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
