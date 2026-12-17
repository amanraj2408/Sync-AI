from __future__ import annotations

import argparse
import hashlib
import json
import secrets
from pathlib import Path

IDENTITIES = [
    {"identity": "alder_feed", "company_id": "alder", "role": "feed", "visibility": None},
    {"identity": "birch_feed", "company_id": "birch", "role": "feed", "visibility": None},
    {"identity": "alder_ops_reader", "company_id": "alder", "role": "reader", "visibility": "operations"},
    {"identity": "alder_finance_reader", "company_id": "alder", "role": "reader", "visibility": "finance"},
    {"identity": "birch_ops_reader", "company_id": "birch", "role": "reader", "visibility": "operations"},
    {"identity": "birch_finance_reader", "company_id": "birch", "role": "reader", "visibility": "finance"},
]


def generate_credentials(out_dir: Path, *, force: bool = False) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    client_path = out_dir / "credentials.json"
    hashed_path = out_dir / "server_credentials_hashed.json"

    if client_path.exists() and not force:
        raise FileExistsError(
            f"{client_path} already exists. Pass --force to overwrite."
        )

    client_records: list[dict[str, object]] = []
    server_records: list[dict[str, object]] = []

    for spec in IDENTITIES:
        raw_token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        client_records.append({**spec, "token": raw_token})
        server_records.append({**spec, "token_sha256": digest})

    client_path.write_text(
        json.dumps({"records": client_records}, indent=2) + "\n",
        encoding="utf-8",
    )
    hashed_path.write_text(
        json.dumps({"records": server_records}, indent=2) + "\n",
        encoding="utf-8",
    )
    return client_path, hashed_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate gitignored demo bearer credentials for feeds and readers."
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(".local"),
        help="Directory to write generated credentials (default: .local)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing credentials files",
    )
    args = parser.parse_args()
    client_path, hashed_path = generate_credentials(args.out_dir, force=args.force)
    print(f"Generated client credentials: {client_path}")
    print(f"Generated hashed server credentials: {hashed_path}")
    print("Tokens were not printed to stdout; keep .local/ outside source control.")


if __name__ == "__main__":
    main()
