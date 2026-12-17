from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator, model_validator


def _require_non_blank(value: str, field_name: str) -> str:
    if not value or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


class EventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: StrictStr
    document_id: StrictStr
    revision: StrictInt = Field(gt=0)
    operation: Literal["upsert", "withdraw"]
    supplier: StrictStr | None = None
    visibility: Literal["operations", "finance"] | None = None
    excerpt: StrictStr | None = None

    @field_validator("event_id", "document_id")
    @classmethod
    def validate_ids(cls, value: str, info: Any) -> str:
        return _require_non_blank(value, info.field_name)

    @field_validator("supplier", "excerpt")
    @classmethod
    def validate_optional_text(cls, value: str | None, info: Any) -> str | None:
        if value is not None:
            return _require_non_blank(value, info.field_name)
        return None

    @model_validator(mode="after")
    def validate_operation_fields(self) -> EventRequest:
        optional_fields = {"supplier", "visibility", "excerpt"}
        if self.operation == "upsert":
            missing = [f for f in ("supplier", "visibility", "excerpt") if getattr(self, f) is None]
            if missing:
                raise ValueError(f"upsert requires fields: {', '.join(missing)}")
        else:
            present = sorted(self.model_fields_set & optional_fields)
            if present:
                raise ValueError(
                    f"withdraw must omit fields: {', '.join(present)}"
                )
        return self

    def canonical_payload_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "event_id": self.event_id,
            "document_id": self.document_id,
            "revision": self.revision,
            "operation": self.operation,
        }
        if self.operation == "upsert":
            payload["supplier"] = self.supplier
            payload["visibility"] = self.visibility
            payload["excerpt"] = self.excerpt
        return payload

    def business_fields_dict(self) -> dict[str, Any]:
        fields: dict[str, Any] = {"operation": self.operation}
        if self.operation == "upsert":
            fields["supplier"] = self.supplier
            fields["visibility"] = self.visibility
            fields["excerpt"] = self.excerpt
        return fields

    def payload_hash(self) -> str:
        encoded = json.dumps(
            self.canonical_payload_dict(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def business_hash(self) -> str:
        encoded = json.dumps(
            self.business_fields_dict(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


class EventResponse(BaseModel):
    status: Literal["applied", "stale", "retry", "duplicate_revision"]
    event_id: str
    document_id: str
    revision: int


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supplier: StrictStr
    question: StrictStr

    @field_validator("supplier", "question")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _require_non_blank(value, info.field_name)


class Citation(BaseModel):
    document_id: str
    revision: int
    line: str


class AnswerResponse(BaseModel):
    status: Literal["answered", "insufficient_evidence", "conflicting_evidence"]
    net_days: int | None = None
    citations: list[Citation]
