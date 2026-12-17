# Operations Note

## 1. Checking Readiness

- **Liveness**: `GET /healthz` returns `200 {"status": "ok"}` when the FastAPI process is serving HTTP traffic.
- **Readiness**: `GET /readyz` executes a real query against the Postgres pool (`SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1`) and returns:
  - `200 {"status": "ready", "database": "ok", "latest_migration": "0001_initial_schema.sql"}` when Neon/Postgres is reachable and migrations are applied.
  - `503 {"status": "not_ready", "error": "..."}` if the database is unreachable, credentials are invalid, or `schema_migrations` has not been created yet.

Configure container platform readiness probes against `/readyz` so traffic is withheld until database connectivity and schema readiness are confirmed.

---

## 2. Diagnosing Repeated Errors After a Deploy

Logs intentionally omit authorization headers, tokens, document excerpts, and supplier answers, recording only `company`, `identity`, `event_id`, `document_id`, `revision`, `outcome`, and exception class names.

| Symptom | Likely Cause | Diagnostic / Remediation |
| --- | --- | --- |
| Repeated `503` on `/readyz` | Missing migration, Neon branch/endpoint mismatch, or rotated DB password | Run `DIRECT_DATABASE_URL=... python -m app.migrations`; verify `DATABASE_URL` points to the active Neon branch and includes `sslmode=require`. |
| Spike in `401` / `403` | `AUTH_CREDENTIALS_JSON` secret missing, malformed, or wrong role/token distributed | Verify secret payload parses cleanly and matches client SHA-256 digests; check logs for feed vs reader role mismatch (`403`). |
| Spike in `409` on `POST /events` | Upstream reused an `event_id` with mutated JSON, or emitted two different payloads for the same `(document_id, revision)` | Inspect logged `(company, event_id, document_id, revision)` to verify whether upstream is sending conflicting amendments without bumping `revision`. |
| Intermittent `500` / DB errors | Pool exhaustion, Neon compute limit, or PgBouncer prepared-statement conflict | Confirm `prepare_threshold=None` is set on pooled connections, check `DB_POOL_MAX_SIZE`, and inspect Neon Monitoring for connection/compute saturation. |

---

## 3. Helping a Customer Verify an Answer

When a procurement user asks why the service gave a specific answer (without reading code):

1. **When `status` is `answered`**:
   - Point them to `citations`: each citation identifies the exact `document_id`, `revision`, and matching line (`Payment terms: net N days.`) used.
   - Remind them that each document uses only its **latest revision**; older amendments are superseded.
2. **When `status` is `conflicting_evidence`**:
   - Show all returned `citations`. Two or more active documents (or multiple lines within a document) for that supplier disagree on `net_days`.
   - Procurement should confirm which contract supersedes the other and either withdraw the obsolete document or publish a higher-revision amendment.
3. **When `status` is `insufficient_evidence`**:
   - There are three legitimate reasons, and the API intentionally uses the same response shape for all three so restricted documents are not leaked:
     1. No document for that supplier is currently active (for example, `Finch Metals` was withdrawn at revision 4).
     2. The active document does not contain a line in the exact form `Payment terms: net N days.` (for example, `Cedar Components` mentions *"10 days ago"* in prose).
     3. The latest revision is marked `finance` visibility and the caller is using an `operations` credential (for example, `alder_ops_reader` querying `Kite Bearings` `terms-01` or `Wren Plastics` `terms-05`). Have a Finance-authorized user query `/answers` if appropriate.

---

## 4. Implementation Decision & Key Regression Test

- **Key implementation decision**: Instead of reading the current `documents` row in Python, deciding stale vs applied in application memory, and then writing, `ingest_event` uses a single PostgreSQL transaction with three ordered steps:
  1. `INSERT INTO events ... ON CONFLICT (company_id, event_id) DO NOTHING` (claims `event_id` and enforces exact payload retry vs `409`).
  2. `INSERT INTO document_revisions ... ON CONFLICT (company_id, document_id, revision) DO NOTHING` (claims `(company_id, document_id, revision)` and enforces `duplicate_revision` vs `409` even on stale revisions).
  3. `INSERT INTO documents ... ON CONFLICT (company_id, document_id) DO UPDATE ... WHERE EXCLUDED.current_revision > documents.current_revision` (atomic highest-revision latch in Postgres `READ COMMITTED`).
  This eliminates check-then-act race conditions, avoids deadlocks via fixed lock ordering, and requires zero session state.
- **Test that catches mistakes**:
  - `test_concurrent_out_of_order_revisions_separate_connections` in [tests/test_concurrency_postgres.py](file:///c:/Users/varsh/OneDrive/Desktop/Sync/tests/test_concurrency_postgres.py) launches 5 simultaneous transactions on separate real Postgres connections with a `threading.Barrier` (`revisions = [2, 5, 1, 4, 3]`) and verifies that revision 5 always wins final state. If someone replaced the conditional `ON CONFLICT DO UPDATE ... WHERE` with a naive read-then-write, concurrent out-of-order arrivals would overwrite revision 5 with a lower revision.
  - `test_withdrawal_then_stale_update_then_higher_restore` in [tests/test_api_and_rules.py](file:///c:/Users/varsh/OneDrive/Desktop/Sync/tests/test_api_and_rules.py) verifies that a stale upsert cannot resurrect a withdrawn document and that a finance-only latest revision never falls back to an older `operations` revision.

---

## 5. Known Gaps and Next Priority

- **Known gaps**:
  1. **Static credential configuration**: Bearer credentials are loaded from environment/JSON at startup rather than a database-backed key management table with zero-downtime rotation and expiration.
  2. **Single structured question**: Only `"What are the payment terms?"` is supported; additional procurement fields (early-payment discounts, currency, notice periods) are out of scope.
  3. **No rate limiting or metrics endpoint**: The service exposes `/healthz` and `/readyz` and structured logs, but does not yet export Prometheus/OpenTelemetry latency histograms or enforce per-feed rate limits.
- **Next priority**: Move bearer credential verification to a hashed, rotatable `api_credentials` table (with short-lived cached lookups and `revoked_at` support) and add structured OpenTelemetry metrics for `409` rates and database transaction latency.
