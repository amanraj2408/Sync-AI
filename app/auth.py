from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, Header, HTTPException, Request, status


@dataclass(frozen=True)
class Principal:
    identity: str
    company_id: str
    role: Literal["feed", "reader"]
    visibility: Literal["operations", "finance"] | None = None


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class CredentialStore:
    """In-memory bearer credential store keyed by SHA-256 token digest."""

    def __init__(self, entries: list[tuple[str, Principal]]) -> None:
        self._entries = entries

    @classmethod
    def from_raw_records(cls, raw_data: Any) -> CredentialStore:
        if isinstance(raw_data, dict) and "records" in raw_data:
            records = raw_data["records"]
        elif isinstance(raw_data, list):
            records = raw_data
        else:
            raise ValueError("Credentials payload must be a list or {'records': [...]}")

        entries: list[tuple[str, Principal]] = []
        seen_digests: set[str] = set()
        for item in records:
            if not isinstance(item, dict):
                raise ValueError("Each credential record must be an object")

            if "token_sha256" in item and item["token_sha256"]:
                digest = str(item["token_sha256"]).lower()
            elif "token" in item and item["token"]:
                digest = hash_token(str(item["token"]))
            else:
                raise ValueError("Credential record must define 'token' or 'token_sha256'")

            if digest in seen_digests:
                raise ValueError("Duplicate credential token detected")
            seen_digests.add(digest)

            role = item["role"]
            if role not in ("feed", "reader"):
                raise ValueError(f"Unsupported role: {role!r}")

            visibility = item.get("visibility")
            if role == "reader":
                if visibility not in ("operations", "finance"):
                    raise ValueError("Reader credential must define visibility ('operations' or 'finance')")
            else:
                if visibility is not None:
                    raise ValueError("Feed credential must not define visibility")

            principal = Principal(
                identity=str(item["identity"]),
                company_id=str(item["company_id"]),
                role=role,
                visibility=visibility,
            )
            entries.append((digest, principal))

        return cls(entries)

    @classmethod
    def from_settings(cls, *, json_str: str | None, file_path: str | None) -> CredentialStore:
        if json_str and json_str.strip():
            return cls.from_raw_records(json.loads(json_str))
        if file_path and file_path.strip():
            path = Path(file_path)
            if not path.is_file():
                raise FileNotFoundError(f"Credentials file not found: {path}")
            return cls.from_raw_records(json.loads(path.read_text(encoding="utf-8")))
        raise RuntimeError(
            "No credentials configured. Set AUTH_CREDENTIALS_JSON or AUTH_CREDENTIALS_FILE."
        )

    def authenticate(self, raw_token: str) -> Principal | None:
        candidate = hash_token(raw_token)
        matched: Principal | None = None
        for digest, principal in self._entries:
            if hmac.compare_digest(candidate, digest):
                matched = principal
        return matched


def _extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
        )
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header; expected Bearer token",
        )
    return parts[1].strip()


def get_current_principal(
    request: Request,
    authorization: str | None = Header(default=None),
) -> Principal:
    token = _extract_bearer_token(authorization)
    store: CredentialStore = request.app.state.credential_store
    principal = store.authenticate(token)
    if principal is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token",
        )
    return principal


def require_feed_principal(
    principal: Principal = Depends(get_current_principal),
) -> Principal:
    if principal.role != "feed":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Feed credential required for event ingestion",
        )
    return principal


def require_reader_principal(
    principal: Principal = Depends(get_current_principal),
) -> Principal:
    if principal.role != "reader":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reader credential required for querying answers",
        )
    return principal
