from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import httpx


def load_feed_tokens(credentials_path: Path) -> dict[str, str]:
    payload = json.loads(credentials_path.read_text(encoding="utf-8"))
    records = payload["records"] if isinstance(payload, dict) else payload
    tokens: dict[str, str] = {}
    for rec in records:
        if rec.get("role") == "feed" and rec.get("token"):
            tokens[str(rec["identity"])] = str(rec["token"])
    return tokens


def replay_file(
    *,
    base_url: str,
    fixtures_path: Path,
    credentials_path: Path,
) -> int:
    feed_tokens = load_feed_tokens(credentials_path)
    lines = [
        line.strip()
        for line in fixtures_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    unexpected_errors = 0
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=15.0) as client:
        for idx, raw_line in enumerate(lines, start=1):
            envelope = json.loads(raw_line)
            feed_label = str(envelope["feed"])
            event_payload = envelope["event"]
            token = feed_tokens.get(feed_label)
            if not token:
                raise RuntimeError(f"Missing feed credential for label: {feed_label}")

            response = client.post(
                "/events",
                json=event_payload,
                headers={"Authorization": f"Bearer {token}"},
            )
            event_id = event_payload.get("event_id")
            if 200 <= response.status_code < 300:
                body = response.json()
                print(
                    f"line={idx} feed={feed_label} event_id={event_id} "
                    f"http={response.status_code} outcome={body.get('status')}"
                )
            elif response.status_code == 409:
                print(
                    f"line={idx} feed={feed_label} event_id={event_id} "
                    f"http=409 outcome=conflict"
                )
            else:
                unexpected_errors += 1
                print(
                    f"line={idx} feed={feed_label} event_id={event_id} "
                    f"http={response.status_code} outcome=unexpected_error"
                )

    return 1 if unexpected_errors else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay events.jsonl line by line against POST /events.")
    parser.add_argument(
        "--base-url",
        default=os.getenv("BASE_URL", "http://127.0.0.1:8000"),
        help="Target service base URL",
    )
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=Path("fixtures/events.jsonl"),
        help="Path to events.jsonl",
    )
    parser.add_argument(
        "--credentials",
        type=Path,
        default=Path(os.getenv("AUTH_CREDENTIALS_FILE", ".local/credentials.json")),
        help="Path to credentials JSON containing feed tokens",
    )
    args = parser.parse_args()
    raise SystemExit(
        replay_file(
            base_url=args.base_url,
            fixtures_path=args.fixtures,
            credentials_path=args.credentials,
        )
    )


if __name__ == "__main__":
    main()
