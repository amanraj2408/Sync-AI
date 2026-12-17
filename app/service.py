from __future__ import annotations

import psycopg

from app.models import (
    AnswerRequest,
    AnswerResponse,
    Citation,
    EventRequest,
    EventResponse,
)
from app.parser import extract_payment_term_lines, is_supported_question


class ConflictError(Exception):
    """Raised when an event violates idempotency or revision consistency."""


class UnsupportedQuestionError(Exception):
    """Raised when a question is outside the supported question catalog."""


def ingest_event(
    conn: psycopg.Connection,
    *,
    company_id: str,
    event: EventRequest,
) -> EventResponse:
    """Atomically record an event, enforce deduplication, and advance document state."""
    payload_hash = event.payload_hash()
    business_hash = event.business_hash()

    with conn.transaction():
        with conn.cursor() as cur:
            # 1. Claim event_id within the company scope. Concurrent retries on the same
            #    event_id block on the PK index until this transaction finishes.
            cur.execute(
                """
                INSERT INTO events (
                    company_id, event_id, document_id, revision, operation,
                    supplier, visibility, excerpt, payload_hash, business_hash, outcome
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending')
                ON CONFLICT (company_id, event_id) DO NOTHING
                RETURNING event_id
                """,
                (
                    company_id,
                    event.event_id,
                    event.document_id,
                    event.revision,
                    event.operation,
                    event.supplier,
                    event.visibility,
                    event.excerpt,
                    payload_hash,
                    business_hash,
                ),
            )
            inserted_event = cur.fetchone()
            if inserted_event is None:
                cur.execute(
                    "SELECT payload_hash FROM events WHERE company_id = %s AND event_id = %s",
                    (company_id, event.event_id),
                )
                existing_row = cur.fetchone()
                if existing_row is None:
                    raise RuntimeError("Event row vanished after conflict")
                if existing_row[0] == payload_hash:
                    return EventResponse(
                        status="retry",
                        event_id=event.event_id,
                        document_id=event.document_id,
                        revision=event.revision,
                    )
                raise ConflictError("event_id already exists with different payload")

            # 2. Claim (company_id, document_id, revision) to detect duplicate or conflicting
            #    revisions across distinct event IDs, even when the revision is stale.
            cur.execute(
                """
                INSERT INTO document_revisions (
                    company_id, document_id, revision, business_hash,
                    operation, supplier, visibility, excerpt, first_event_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (company_id, document_id, revision) DO NOTHING
                RETURNING first_event_id
                """,
                (
                    company_id,
                    event.document_id,
                    event.revision,
                    business_hash,
                    event.operation,
                    event.supplier,
                    event.visibility,
                    event.excerpt,
                    event.event_id,
                ),
            )
            inserted_rev = cur.fetchone()
            if inserted_rev is None:
                cur.execute(
                    """
                    SELECT business_hash
                    FROM document_revisions
                    WHERE company_id = %s AND document_id = %s AND revision = %s
                    """,
                    (company_id, event.document_id, event.revision),
                )
                rev_row = cur.fetchone()
                if rev_row is None:
                    raise RuntimeError("Document revision row vanished after conflict")
                if rev_row[0] != business_hash:
                    raise ConflictError(
                        "document revision already exists with conflicting business fields"
                    )
                cur.execute(
                    "UPDATE events SET outcome = 'duplicate_revision' WHERE company_id = %s AND event_id = %s",
                    (company_id, event.event_id),
                )
                return EventResponse(
                    status="duplicate_revision",
                    event_id=event.event_id,
                    document_id=event.document_id,
                    revision=event.revision,
                )

            # 3. Advance current document state only when this revision is strictly newer.
            cur.execute(
                """
                INSERT INTO documents (
                    company_id, document_id, current_revision, operation,
                    supplier, visibility, excerpt, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (company_id, document_id) DO UPDATE
                SET
                    current_revision = EXCLUDED.current_revision,
                    operation = EXCLUDED.operation,
                    supplier = EXCLUDED.supplier,
                    visibility = EXCLUDED.visibility,
                    excerpt = EXCLUDED.excerpt,
                    updated_at = NOW()
                WHERE EXCLUDED.current_revision > documents.current_revision
                RETURNING current_revision
                """,
                (
                    company_id,
                    event.document_id,
                    event.revision,
                    event.operation,
                    event.supplier,
                    event.visibility,
                    event.excerpt,
                ),
            )
            outcome = "applied" if cur.fetchone() is not None else "stale"
            cur.execute(
                "UPDATE events SET outcome = %s WHERE company_id = %s AND event_id = %s",
                (outcome, company_id, event.event_id),
            )
            return EventResponse(
                status=outcome,
                event_id=event.event_id,
                document_id=event.document_id,
                revision=event.revision,
            )


def answer_question(
    conn: psycopg.Connection,
    *,
    company_id: str,
    reader_visibility: str,
    query: AnswerRequest,
) -> AnswerResponse:
    """Answer the structured payment-terms question using only accessible latest revisions."""
    if not is_supported_question(query.question):
        raise UnsupportedQuestionError(
            "Unsupported question. Supported question: 'What are the payment terms?'"
        )

    allowed_visibilities = (
        ["operations", "finance"] if reader_visibility == "finance" else ["operations"]
    )

    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT document_id, current_revision, excerpt
                FROM documents
                WHERE company_id = %s
                  AND operation = 'upsert'
                  AND visibility = ANY(%s)
                  AND LOWER(BTRIM(supplier)) = LOWER(BTRIM(%s))
                ORDER BY document_id ASC
                """,
                (company_id, allowed_visibilities, query.supplier),
            )
            rows = cur.fetchall()

    citations: list[Citation] = []
    distinct_terms: set[int] = set()
    for document_id, revision, excerpt in rows:
        for net_days, line in extract_payment_term_lines(excerpt):
            distinct_terms.add(net_days)
            citations.append(
                Citation(
                    document_id=document_id,
                    revision=revision,
                    line=line,
                )
            )

    if not citations:
        return AnswerResponse(
            status="insufficient_evidence",
            net_days=None,
            citations=[],
        )

    if len(distinct_terms) == 1:
        return AnswerResponse(
            status="answered",
            net_days=next(iter(distinct_terms)),
            citations=citations,
        )

    return AnswerResponse(
        status="conflicting_evidence",
        net_days=None,
        citations=citations,
    )
