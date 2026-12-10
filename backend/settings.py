"""Environment-driven settings (Phase 0). Read on every call so tests can change the environment."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    env: str
    database_url: str | None
    redis_url: str | None

    @property
    def is_production(self) -> bool:
        return self.env == "production"


def load() -> Settings:
    return Settings(
        env=os.environ.get("AGNIMARG_ENV", "development").strip().lower() or "development",
        database_url=os.environ.get("DATABASE_URL") or None,
        redis_url=os.environ.get("REDIS_URL") or None,
    )
