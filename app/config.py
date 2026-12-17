from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    database_url: str
    direct_database_url: str
    auth_credentials_json: str | None
    auth_credentials_file: str | None
    db_pool_min_size: int
    db_pool_max_size: int
    log_level: str


def load_settings() -> Settings:
    # Load .env.local first (populated by `neon init`), then .env, without overriding process env.
    load_dotenv(".env.local", override=False)
    load_dotenv(".env", override=False)

    database_url = os.getenv("DATABASE_URL", "").strip()
    direct_database_url = (
        os.getenv("DIRECT_DATABASE_URL", "").strip()
        or os.getenv("DATABASE_URL_UNPOOLED", "").strip()
        or database_url
    )

    return Settings(
        database_url=database_url,
        direct_database_url=direct_database_url,
        auth_credentials_json=os.getenv("AUTH_CREDENTIALS_JSON"),
        auth_credentials_file=os.getenv("AUTH_CREDENTIALS_FILE"),
        db_pool_min_size=int(os.getenv("DB_POOL_MIN_SIZE", "1")),
        db_pool_max_size=int(os.getenv("DB_POOL_MAX_SIZE", "10")),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
    )


def default_migrations_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "migrations"
