from __future__ import annotations

import psycopg
from psycopg_pool import ConnectionPool


def create_pool(
    dsn: str,
    *,
    min_size: int = 1,
    max_size: int = 10,
) -> ConnectionPool:
    """Create a psycopg connection pool safe for Neon PgBouncer transaction pooling.

    Setting prepare_threshold=None disables implicit server-side prepared statements
    so pooled connections never retain session-level prepared statement state.
    """
    return ConnectionPool(
        conninfo=dsn,
        min_size=min_size,
        max_size=max_size,
        open=True,
        check=ConnectionPool.check_connection,
        kwargs={
            "autocommit": False,
            "prepare_threshold": None,
        },
    )


def connect_direct(dsn: str) -> psycopg.Connection:
    """Open a direct (non-pooled) connection for schema migrations or diagnostics."""
    return psycopg.connect(
        conninfo=dsn,
        autocommit=False,
        prepare_threshold=None,
    )
