from __future__ import annotations

import os
import secrets
import shutil
import tempfile
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.auth import CredentialStore
from app.config import Settings
from app.db import create_pool
from app.main import create_app
from app.migrations import apply_migrations


@pytest.fixture(scope="session")
def pg_dsn() -> str:
    external_dsn = os.getenv("TEST_DATABASE_URL", "").strip()
    if external_dsn:
        apply_migrations(external_dsn)
        yield external_dsn
        return

    import pgserver

    tmp_dir = Path(tempfile.mkdtemp(prefix="synq_pg_test_"))
    server = pgserver.get_server(str(tmp_dir))
    dsn = server.get_uri()
    try:
        apply_migrations(dsn)
        yield dsn
    finally:
        server.cleanup()
        shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture()
def clean_db(pg_dsn: str) -> str:
    with psycopg.connect(pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE events, document_revisions, documents")
    return pg_dsn


@pytest.fixture()
def test_tokens() -> dict[str, str]:
    return {
        "alder_feed": secrets.token_urlsafe(24),
        "birch_feed": secrets.token_urlsafe(24),
        "alder_ops_reader": secrets.token_urlsafe(24),
        "alder_finance_reader": secrets.token_urlsafe(24),
        "birch_ops_reader": secrets.token_urlsafe(24),
        "birch_finance_reader": secrets.token_urlsafe(24),
    }


@pytest.fixture()
def credential_store(test_tokens: dict[str, str]) -> CredentialStore:
    records = [
        {"identity": "alder_feed", "company_id": "alder", "role": "feed", "token": test_tokens["alder_feed"]},
        {"identity": "birch_feed", "company_id": "birch", "role": "feed", "token": test_tokens["birch_feed"]},
        {
            "identity": "alder_ops_reader",
            "company_id": "alder",
            "role": "reader",
            "visibility": "operations",
            "token": test_tokens["alder_ops_reader"],
        },
        {
            "identity": "alder_finance_reader",
            "company_id": "alder",
            "role": "reader",
            "visibility": "finance",
            "token": test_tokens["alder_finance_reader"],
        },
        {
            "identity": "birch_ops_reader",
            "company_id": "birch",
            "role": "reader",
            "visibility": "operations",
            "token": test_tokens["birch_ops_reader"],
        },
        {
            "identity": "birch_finance_reader",
            "company_id": "birch",
            "role": "reader",
            "visibility": "finance",
            "token": test_tokens["birch_finance_reader"],
        },
    ]
    return CredentialStore.from_raw_records(records)


@pytest.fixture()
def client(clean_db: str, credential_store: CredentialStore):
    pool = create_pool(clean_db, min_size=1, max_size=8)
    settings = Settings(
        database_url=clean_db,
        direct_database_url=clean_db,
        auth_credentials_json=None,
        auth_credentials_file=None,
        db_pool_min_size=1,
        db_pool_max_size=8,
        log_level="WARNING",
    )
    app = create_app(settings=settings, pool=pool, credential_store=credential_store)
    with TestClient(app) as test_client:
        yield test_client
    pool.close()
