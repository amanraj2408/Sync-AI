from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import httpx


def load_reader_tokens(credentials_path: Path) -> dict[str, str]:
    payload = json.loads(credentials_path.read_text(encoding="utf-8"))
    records = payload["records"] if isinstance(payload, dict) else payload
    tokens: dict[str, str] = {}
    for rec in records:
        if rec.get("role") == "reader" and rec.get("token"):
            tokens[str(rec["identity"])] = str(rec["token"])
    return tokens


def run_smoke_check(*, base_url: str, credentials_path: Path) -> int:
    reader_tokens = load_reader_tokens(credentials_path)
    expected_checks = [
        ("alder_ops_reader", "Kite Bearings", "answered", 30, 1),
        ("alder_finance_reader", "Kite Bearings", "conflicting_evidence", None, 2),
        ("birch_ops_reader", "Kite Bearings", "answered", 90, 1),
        ("alder_ops_reader", "Finch Metals", "insufficient_evidence", None, 0),
        ("alder_ops_reader", "Cedar Components", "insufficient_evidence", None, 0),
        ("alder_ops_reader", "Wren Plastics", "insufficient_evidence", None, 0),
        ("alder_finance_reader", "Wren Plastics", "answered", 75, 1),
    ]

    with httpx.Client(base_url=base_url.rstrip("/"), timeout=15.0) as client:
        health = client.get("/healthz")
        health.raise_for_status()
        ready = client.get("/readyz")
        ready.raise_for_status()
        ready_body = ready.json()
        print(
            f"readiness=ok database={ready_body.get('database')} "
            f"latest_migration={ready_body.get('latest_migration')}"
        )

        failures = 0
        for identity, supplier, exp_status, exp_days, exp_citations in expected_checks:
            token = reader_tokens.get(identity)
            if not token:
                raise RuntimeError(f"Missing reader credential for {identity}")
            resp = client.post(
                "/answers",
                json={"supplier": supplier, "question": "What are the payment terms?"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code != 200:
                failures += 1
                print(f"FAIL identity={identity} supplier={supplier} http={resp.status_code}")
                continue
            body = resp.json()
            ok = (
                body.get("status") == exp_status
                and body.get("net_days") == exp_days
                and len(body.get("citations", [])) == exp_citations
            )
            tag = "PASS" if ok else "FAIL"
            if not ok:
                failures += 1
            print(
                f"{tag} identity={identity} supplier={supplier} "
                f"status={body.get('status')} net_days={body.get('net_days')} "
                f"citations={len(body.get('citations', []))}"
            )

    return 1 if failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run readiness and fixture answer smoke checks.")
    parser.add_argument(
        "--base-url",
        default=os.getenv("BASE_URL", "http://127.0.0.1:8000"),
        help="Target service base URL",
    )
    parser.add_argument(
        "--credentials",
        type=Path,
        default=Path(os.getenv("AUTH_CREDENTIALS_FILE", ".local/credentials.json")),
        help="Path to credentials JSON containing reader tokens",
    )
    args = parser.parse_args()
    raise SystemExit(
        run_smoke_check(base_url=args.base_url, credentials_path=args.credentials)
    )


if __name__ == "__main__":
    main()
