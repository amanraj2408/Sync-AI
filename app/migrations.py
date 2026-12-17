from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import psycopg

from app.config import default_migrations_dir, load_settings
from app.db import connect_direct

logger = logging.getLogger(__name__)

# Arbitrary constant lock key for serializing concurrent migration runs.
_MIGRATION_LOCK_KEY = 847291034


def _file_checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def apply_migrations(dsn: str, migrations_dir: Path | None = None) -> list[str]:
    """Apply pending versioned *.sql migrations in lexical order and return applied versions."""
    target_dir = migrations_dir or default_migrations_dir()
    if not target_dir.is_dir():
        raise FileNotFoundError(f"Migrations directory not found: {target_dir}")

    files = sorted(p for p in target_dir.iterdir() if p.is_file() and p.suffix == ".sql")
    applied_now: list[str] = []

    with connect_direct(dsn) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (_MIGRATION_LOCK_KEY,))
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        version TEXT PRIMARY KEY,
                        checksum TEXT NOT NULL,
                        applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
                cur.execute("SELECT version, checksum FROM schema_migrations")
                existing = {row[0]: row[1] for row in cur.fetchall()}

                for path in files:
                    version = path.name
                    checksum = _file_checksum(path)
                    if version in existing:
                        if existing[version] != checksum:
                            raise RuntimeError(
                                f"Migration {version} checksum mismatch: "
                                f"recorded={existing[version]}, current={checksum}"
                            )
                        continue

                    sql = path.read_text(encoding="utf-8")
                    cur.execute(sql)
                    cur.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                        (version, checksum),
                    )
                    applied_now.append(version)
                    logger.info("Applied migration %s", version)

    return applied_now


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    if not settings.direct_database_url:
        raise SystemExit("DIRECT_DATABASE_URL or DATABASE_URL must be set")
    applied = apply_migrations(settings.direct_database_url)
    if applied:
        print(f"Applied migrations: {', '.join(applied)}")
    else:
        print("Database schema is already up to date.")


if __name__ == "__main__":
    main()
