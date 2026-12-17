from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import threading

import psycopg

from app.models import EventRequest
from app.service import ConflictError, ingest_event


def test_concurrent_out_of_order_revisions_separate_connections(clean_db: str) -> None:
    """Simultaneous valid requests over separate Postgres connections preserve the highest revision."""
    revisions = [2, 5, 1, 4, 3]
    barrier = threading.Barrier(len(revisions))

    def worker(rev: int) -> tuple[int, str]:
        event = EventRequest(
            event_id=f"conc-ooo-{rev}",
            document_id="conc-doc-1",
            revision=rev,
            operation="upsert",
            supplier="Aspen Motors",
            visibility="operations",
            excerpt=f"Revision {rev}\nPayment terms: net {rev * 10} days.",
        )
        with psycopg.connect(clean_db, autocommit=False, prepare_threshold=None) as conn:
            barrier.wait(timeout=10)
            result = ingest_event(conn, company_id="alder", event=event)
            return rev, result.status

    with ThreadPoolExecutor(max_workers=len(revisions)) as pool:
        outcomes = list(pool.map(worker, revisions))

    statuses = {rev: status for rev, status in outcomes}
    assert set(statuses.values()).issubset({"applied", "stale"})
    # Regardless of execution interleaving, rev 5 MUST be applied and MUST win final state.
    assert statuses[5] == "applied"

    with psycopg.connect(clean_db) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT current_revision, operation, supplier, visibility, excerpt
                FROM documents
                WHERE company_id = 'alder' AND document_id = 'conc-doc-1'
                """
            )
            row = cur.fetchone()
            assert row == (
                5,
                "upsert",
                "Aspen Motors",
                "operations",
                "Revision 5\nPayment terms: net 50 days.",
            )
            cur.execute(
                "SELECT COUNT(*) FROM document_revisions WHERE company_id = 'alder' AND document_id = 'conc-doc-1'"
            )
            assert cur.fetchone()[0] == 5


def test_concurrent_same_event_id_retry_separate_connections(clean_db: str) -> None:
    """Simultaneous retries of the same event_id yield exactly 1 applied and N-1 retry."""
    worker_count = 5
    barrier = threading.Barrier(worker_count)

    def worker(_: int) -> str:
        event = EventRequest(
            event_id="conc-retry-evt",
            document_id="conc-doc-retry",
            revision=1,
            operation="upsert",
            supplier="Birchline Goods",
            visibility="operations",
            excerpt="Payment terms: net 30 days.",
        )
        with psycopg.connect(clean_db, autocommit=False, prepare_threshold=None) as conn:
            barrier.wait(timeout=10)
            return ingest_event(conn, company_id="alder", event=event).status

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        results = list(pool.map(worker, range(worker_count)))

    assert results.count("applied") == 1
    assert results.count("retry") == worker_count - 1


def test_concurrent_duplicate_and_conflicting_revisions_separate_connections(clean_db: str) -> None:
    """Simultaneous new event_ids on the same (document_id, revision) enforce duplicate vs 409 conflict."""
    # Case 1: Identical business fields -> 1 applied, 1 duplicate_revision.
    barrier_dup = threading.Barrier(2)

    def dup_worker(idx: int) -> str:
        event = EventRequest(
            event_id=f"conc-dup-{idx}",
            document_id="conc-doc-dup",
            revision=2,
            operation="upsert",
            supplier="Rowan Parts",
            visibility="operations",
            excerpt="Payment terms: net 45 days.",
        )
        with psycopg.connect(clean_db, autocommit=False, prepare_threshold=None) as conn:
            barrier_dup.wait(timeout=10)
            return ingest_event(conn, company_id="alder", event=event).status

    with ThreadPoolExecutor(max_workers=2) as pool:
        dup_results = list(pool.map(dup_worker, [1, 2]))

    assert sorted(dup_results) == ["applied", "duplicate_revision"]

    # Case 2: Conflicting business fields on same revision -> 1 applied, 1 ConflictError (409).
    barrier_conflict = threading.Barrier(2)

    def conflict_worker(net_days: int) -> str:
        event = EventRequest(
            event_id=f"conc-conf-{net_days}",
            document_id="conc-doc-conflict",
            revision=3,
            operation="upsert",
            supplier="Rowan Parts",
            visibility="operations",
            excerpt=f"Payment terms: net {net_days} days.",
        )
        with psycopg.connect(clean_db, autocommit=False, prepare_threshold=None) as conn:
            barrier_conflict.wait(timeout=10)
            try:
                return ingest_event(conn, company_id="alder", event=event).status
            except ConflictError:
                return "conflict_409"

    with ThreadPoolExecutor(max_workers=2) as pool:
        conflict_results = list(pool.map(conflict_worker, [30, 60]))

    assert sorted(conflict_results) == ["applied", "conflict_409"]

    with psycopg.connect(clean_db) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM events WHERE company_id = 'alder' AND document_id = 'conc-doc-conflict'"
            )
            assert cur.fetchone()[0] == 1
