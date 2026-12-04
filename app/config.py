from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. Every value comes from the environment."""

    model_config = SettingsConfigDict(env_prefix="CRM_", extra="ignore")

    database_url: str | None = None
    db_echo: bool = False
    pool_size: int = 5
    max_overflow: int = 5
    # Object type registered in the shared change history for payment plans.
    object_type: str = "crm_payment_plan"
    # Hard limits for the history endpoints.
    history_default_limit: int = 50
    history_max_limit: int = 200


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
