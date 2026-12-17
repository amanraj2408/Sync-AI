from __future__ import annotations

import json
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_fixture_replay_and_answers(client: TestClient, test_tokens: dict[str, str]) -> None:
    fixtures_path = Path(__file__).resolve().parent.parent / "fixtures" / "events.jsonl"
    lines = [
        json.loads(line)
        for line in fixtures_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    expected_outcomes = [
        (200, "applied"),
        (200, "applied"),
        (200, "applied"),
        (200, "stale"),
        (200, "retry"),
        (200, "duplicate_revision"),
        (200, "applied"),
        (200, "applied"),
        (200, "stale"),
        (200, "applied"),
        (200, "applied"),
        (409, None),
    ]
    assert len(lines) == len(expected_outcomes)

    for idx, (entry, (exp_code, exp_status)) in enumerate(zip(lines, expected_outcomes), start=1):
        resp = client.post(
            "/events",
            json=entry["event"],
            headers=_auth(test_tokens[entry["feed"]]),
        )
        assert resp.status_code == exp_code, f"line {idx}: {resp.text}"
        if exp_status is not None:
            assert resp.json()["status"] == exp_status

    # Alder operations reader: terms-01 rev 3 is finance-only (no fallback to rev 1 or rev 2),
    # so only terms-02 rev 1 (net 30 days) is visible.
    r_alder_ops = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=_auth(test_tokens["alder_ops_reader"]),
    )
    assert r_alder_ops.status_code == 200
    assert r_alder_ops.json() == {
        "status": "answered",
        "net_days": 30,
        "citations": [
            {
                "document_id": "terms-02",
                "revision": 1,
                "line": "Payment terms: net 30 days.",
            }
        ],
    }

    # Alder finance reader sees both terms-01 rev 3 (45) and terms-02 rev 1 (30) -> conflict.
    r_alder_fin = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=_auth(test_tokens["alder_finance_reader"]),
    )
    assert r_alder_fin.status_code == 200
    assert r_alder_fin.json() == {
        "status": "conflicting_evidence",
        "net_days": None,
        "citations": [
            {
                "document_id": "terms-01",
                "revision": 3,
                "line": "Payment terms: net 45 days.",
            },
            {
                "document_id": "terms-02",
                "revision": 1,
                "line": "Payment terms: net 30 days.",
            },
        ],
    }

    # Birch operations reader is isolated from Alder and sees Birch terms-01 rev 1 (90).
    r_birch_ops = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=_auth(test_tokens["birch_ops_reader"]),
    )
    assert r_birch_ops.status_code == 200
    assert r_birch_ops.json() == {
        "status": "answered",
        "net_days": 90,
        "citations": [
            {
                "document_id": "terms-01",
                "revision": 1,
                "line": "Payment terms: net 90 days.",
            }
        ],
    }

    # Withdrawn document (Finch Metals) cannot be resurrected by stale rev 3.
    r_finch = client.post(
        "/answers",
        json={"supplier": "Finch Metals", "question": "What are the payment terms?"},
        headers=_auth(test_tokens["alder_ops_reader"]),
    )
    assert r_finch.status_code == 200
    assert r_finch.json() == {
        "status": "insufficient_evidence",
        "net_days": None,
        "citations": [],
    }

    # "10 days ago" does not match 'Payment terms: net N days.'.
    r_cedar = client.post(
        "/answers",
        json={"supplier": "Cedar Components", "question": "What are the payment terms?"},
        headers=_auth(test_tokens["alder_ops_reader"]),
    )
    assert r_cedar.status_code == 200
    assert r_cedar.json() == {
        "status": "insufficient_evidence",
        "net_days": None,
        "citations": [],
    }

    # Restricted finance-only supplier returns same shape/status to operations as absent supplier.
    r_wren_ops = client.post(
        "/answers",
        json={"supplier": "Wren Plastics", "question": "What are the payment terms?"},
        headers=_auth(test_tokens["alder_ops_reader"]),
    )
    r_absent = client.post(
        "/answers",
        json={"supplier": "Nonexistent Supplier", "question": "What are the payment terms?"},
        headers=_auth(test_tokens["alder_ops_reader"]),
    )
    assert r_wren_ops.status_code == 200
    assert r_absent.status_code == 200
    assert r_wren_ops.json() == r_absent.json() == {
        "status": "insufficient_evidence",
        "net_days": None,
        "citations": [],
    }

    # Finance reader sees Wren Plastics.
    r_wren_fin = client.post(
        "/answers",
        json={"supplier": "  wren plastics ", "question": "  WHAT ARE THE PAYMENT TERMS?  "},
        headers=_auth(test_tokens["alder_finance_reader"]),
    )
    assert r_wren_fin.status_code == 200
    assert r_wren_fin.json() == {
        "status": "answered",
        "net_days": 75,
        "citations": [
            {
                "document_id": "terms-05",
                "revision": 2,
                "line": "Payment terms: net 75 days.",
            }
        ],
    }


def test_withdrawal_then_stale_update_then_higher_restore(
    client: TestClient, test_tokens: dict[str, str]
) -> None:
    feed_hdr = _auth(test_tokens["alder_feed"])
    ops_hdr = _auth(test_tokens["alder_ops_reader"])

    assert client.post(
        "/events",
        json={
            "event_id": "w-1",
            "document_id": "doc-w",
            "revision": 2,
            "operation": "upsert",
            "supplier": "Lark Steel",
            "visibility": "operations",
            "excerpt": "Payment terms: net 30 days.",
        },
        headers=feed_hdr,
    ).json()["status"] == "applied"

    assert client.post(
        "/events",
        json={
            "event_id": "w-2",
            "document_id": "doc-w",
            "revision": 5,
            "operation": "withdraw",
        },
        headers=feed_hdr,
    ).json()["status"] == "applied"

    # Stale update at revision 4 must not revive the withdrawn document.
    stale_resp = client.post(
        "/events",
        json={
            "event_id": "w-3",
            "document_id": "doc-w",
            "revision": 4,
            "operation": "upsert",
            "supplier": "Lark Steel",
            "visibility": "operations",
            "excerpt": "Payment terms: net 45 days.",
        },
        headers=feed_hdr,
    )
    assert stale_resp.status_code == 200
    assert stale_resp.json()["status"] == "stale"

    ans_withdrawn = client.post(
        "/answers",
        json={"supplier": "Lark Steel", "question": "What are the payment terms?"},
        headers=ops_hdr,
    )
    assert ans_withdrawn.json() == {
        "status": "insufficient_evidence",
        "net_days": None,
        "citations": [],
    }

    # Higher upsert at revision 6 restores the document.
    restore_resp = client.post(
        "/events",
        json={
            "event_id": "w-4",
            "document_id": "doc-w",
            "revision": 6,
            "operation": "upsert",
            "supplier": "Lark Steel",
            "visibility": "operations",
            "excerpt": "Payment terms: net 50 days.",
        },
        headers=feed_hdr,
    )
    assert restore_resp.status_code == 200
    assert restore_resp.json()["status"] == "applied"

    ans_restored = client.post(
        "/answers",
        json={"supplier": "Lark Steel", "question": "What are the payment terms?"},
        headers=ops_hdr,
    )
    assert ans_restored.json() == {
        "status": "answered",
        "net_days": 50,
        "citations": [
            {
                "document_id": "doc-w",
                "revision": 6,
                "line": "Payment terms: net 50 days.",
            }
        ],
    }


def test_retries_key_order_and_conflicts(
    client: TestClient, test_tokens: dict[str, str], clean_db: str
) -> None:
    feed_hdr = {
        **_auth(test_tokens["alder_feed"]),
        "Content-Type": "application/json",
    }

    # Send with one key ordering.
    body_a = (
        '{"event_id":"r-1","document_id":"doc-r","revision":3,'
        '"operation":"upsert","supplier":"Oak Supply","visibility":"operations",'
        '"excerpt":"Payment terms: net 30 days."}'
    )
    r1 = client.post("/events", content=body_a, headers=feed_hdr)
    assert r1.status_code == 200
    assert r1.json()["status"] == "applied"

    # Retry with completely different key order and formatting.
    body_reordered = (
        '{\n  "excerpt": "Payment terms: net 30 days.",\n  "visibility": "operations",\n'
        '  "supplier": "Oak Supply",\n  "operation": "upsert",\n  "revision": 3,\n'
        '  "document_id": "doc-r",\n  "event_id": "r-1"\n}'
    )
    r2 = client.post("/events", content=body_reordered, headers=feed_hdr)
    assert r2.status_code == 200
    assert r2.json()["status"] == "retry"

    # Same event_id with changed payload -> 409.
    r3 = client.post(
        "/events",
        json={
            "event_id": "r-1",
            "document_id": "doc-r",
            "revision": 3,
            "operation": "upsert",
            "supplier": "Oak Supply",
            "visibility": "operations",
            "excerpt": "Payment terms: net 45 days.",
        },
        headers=_auth(test_tokens["alder_feed"]),
    )
    assert r3.status_code == 409

    # New event_id with same business fields -> duplicate_revision, and retrying THAT event_id -> retry.
    dup_payload = {
        "event_id": "r-2",
        "document_id": "doc-r",
        "revision": 3,
        "operation": "upsert",
        "supplier": "Oak Supply",
        "visibility": "operations",
        "excerpt": "Payment terms: net 30 days.",
    }
    r4 = client.post("/events", json=dup_payload, headers=_auth(test_tokens["alder_feed"]))
    assert r4.status_code == 200
    assert r4.json()["status"] == "duplicate_revision"

    r5 = client.post("/events", json=dup_payload, headers=_auth(test_tokens["alder_feed"]))
    assert r5.status_code == 200
    assert r5.json()["status"] == "retry"

    # Conflicting business fields on same revision with new event_id -> 409 and rolled back cleanly.
    r6 = client.post(
        "/events",
        json={
            "event_id": "r-3",
            "document_id": "doc-r",
            "revision": 3,
            "operation": "withdraw",
        },
        headers=_auth(test_tokens["alder_feed"]),
    )
    assert r6.status_code == 409

    with psycopg.connect(clean_db) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM events WHERE event_id = 'r-3'")
            assert cur.fetchone()[0] == 0


def test_role_company_isolation_and_validation(
    client: TestClient, test_tokens: dict[str, str]
) -> None:
    # Unauthenticated & invalid bearer token
    assert client.post("/events", json={}).status_code == 401
    assert client.post("/answers", json={}, headers=_auth("bad-token")).status_code == 401

    # Reader cannot ingest; feed cannot query answers.
    assert (
        client.post(
            "/events",
            json={"event_id": "x1", "document_id": "d1", "revision": 1, "operation": "withdraw"},
            headers=_auth(test_tokens["alder_finance_reader"]),
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/answers",
            json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
            headers=_auth(test_tokens["alder_feed"]),
        ).status_code
        == 403
    )

    # Validation errors return 4xx and do not mutate state.
    feed_hdr = _auth(test_tokens["alder_feed"])
    invalid_payloads = [
        {"event_id": "v1", "document_id": "d1", "revision": 1, "operation": "withdraw", "supplier": "X"},
        {"event_id": "v2", "document_id": "d1", "revision": 1, "operation": "withdraw", "supplier": None},
        {"event_id": "v3", "document_id": "d1", "revision": 0, "operation": "withdraw"},
        {"event_id": "v4", "document_id": "d1", "revision": True, "operation": "withdraw"},
        {
            "event_id": "v5",
            "document_id": "d1",
            "revision": 1,
            "operation": "upsert",
            "supplier": "X",
            "visibility": "operations",
            "excerpt": "Payment terms: net 30 days.",
            "company_id": "birch",
        },
        {
            "event_id": "",
            "document_id": "d1",
            "revision": 1,
            "operation": "withdraw",
        },
    ]
    for payload in invalid_payloads:
        resp = client.post("/events", json=payload, headers=feed_hdr)
        assert 400 <= resp.status_code < 500

    # Unsupported question -> 400
    bad_q = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "Who is the account manager?"},
        headers=_auth(test_tokens["alder_ops_reader"]),
    )
    assert bad_q.status_code == 400

    # Cross-company isolation: Alder ingests, Birch reader cannot see it.
    assert (
        client.post(
            "/events",
            json={
                "event_id": "iso-1",
                "document_id": "iso-doc",
                "revision": 1,
                "operation": "upsert",
                "supplier": "Maple Freight",
                "visibility": "operations",
                "excerpt": "Payment terms: net 15 days.",
            },
            headers=feed_hdr,
        ).status_code
        == 200
    )
    birch_resp = client.post(
        "/answers",
        json={"supplier": "Maple Freight", "question": "What are the payment terms?"},
        headers=_auth(test_tokens["birch_finance_reader"]),
    )
    assert birch_resp.status_code == 200
    assert birch_resp.json() == {
        "status": "insufficient_evidence",
        "net_days": None,
        "citations": [],
    }


def test_readiness_endpoint(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz")
    assert ready.status_code == 200
    body = ready.json()
    assert body["status"] == "ready"
    assert body["database"] == "ok"
    assert body["latest_migration"] == "0001_initial_schema.sql"
