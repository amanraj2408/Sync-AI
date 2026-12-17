# Synq Procurement Payment Terms Service

A Python + FastAPI + PostgreSQL service for ingesting out-of-order, duplicate, and withdrawal-capable supplier document feeds (`POST /events`) and answering structured payment-terms questions (`POST /answers`) with strict tenant/visibility isolation and verifiable citations.

## Repository Layout

- [app/](file:///c:/Users/varsh/OneDrive/Desktop/Sync/app/main.py) — FastAPI service, auth (`SHA-256` bearer digest matching), Postgres pool, migration runner, parser, and transactional ingest/query logic
- [migrations/0001_initial_schema.sql](file:///c:/Users/varsh/OneDrive/Desktop/Sync/migrations/0001_initial_schema.sql) — Versioned SQL schema (`events`, `document_revisions`, `documents`)
- [fixtures/events.jsonl](file:///c:/Users/varsh/OneDrive/Desktop/Sync/fixtures/events.jsonl) — Synthetic multi-company pilot event stream
- [scripts/](file:///c:/Users/varsh/OneDrive/Desktop/Sync/scripts/generate_credentials.py) — Credential generator, fixture replay CLI, and readiness/answer smoke check
- [tests/](file:///c:/Users/varsh/OneDrive/Desktop/Sync/tests/test_api_and_rules.py) — End-to-end API, isolation, validation, and real multi-connection PostgreSQL concurrency tests
- [docs/neon-deployment-guide.md](file:///c:/Users/varsh/OneDrive/Desktop/Sync/docs/neon-deployment-guide.md) — Step-by-step Neon Postgres deployment, branching rehearsal, secrets, and safe rollback guide
- [docs/operations-note.md](file:///c:/Users/varsh/OneDrive/Desktop/Sync/docs/operations-note.md) — Readiness, error triage, customer answer verification, architecture decision, and known gaps

## Quickstart (Clean Checkout)

### 1. Create a virtual environment and install dependencies

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

For local tests without Docker or a separate Postgres installation, install dev dependencies (includes `pgserver`):

```bash
pip install -e ".[dev]"
```

### 2. Run tests (including real Postgres concurrency tests)

```bash
# Uses TEST_DATABASE_URL if set, or spins up an ephemeral local PostgreSQL server via pgserver
pytest -v
```

### 3. Generate demo credentials (gitignored)

```bash
python scripts/generate_credentials.py --out-dir .local
```

### 4. Apply migrations and start the service

Set `DATABASE_URL`, `DIRECT_DATABASE_URL`, and `AUTH_CREDENTIALS_FILE=.local/server_credentials_hashed.json` (see [.env.example](file:///c:/Users/varsh/OneDrive/Desktop/Sync/.env.example)):

```bash
python -m app.migrations
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### 5. Replay fixtures and run smoke checks

```bash
python scripts/replay_fixtures.py --base-url http://127.0.0.1:8000 --credentials .local/credentials.json
python scripts/smoke_check.py --base-url http://127.0.0.1:8000 --credentials .local/credentials.json
```

## API Summary

- `GET /healthz` — Liveness probe (`{"status":"ok"}`)
- `GET /readyz` — Readiness probe verifying Postgres connectivity and `schema_migrations`
- `POST /events` — Feed-role only (`Authorization: Bearer <token>`). Returns `200` with `status` in `applied | stale | retry | duplicate_revision`, `409` on payload/revision conflict, `4xx` on invalid payloads, `401/403` on auth/role errors.
- `POST /answers` — Reader-role only (`Authorization: Bearer <token>`). Supports `"What are the payment terms?"` (case/whitespace insensitive) and returns `status` in `answered | insufficient_evidence | conflicting_evidence`, `net_days`, and `citations`. Out-of-scope questions return `400`.

## Container & Neon Deployment

See [docs/neon-deployment-guide.md](file:///c:/Users/varsh/OneDrive/Desktop/Sync/docs/neon-deployment-guide.md) for full instructions on deploying with Neon Postgres, connection pooling vs direct connections, Neon branch migration rehearsal, secret management, and safe rollback.

## Neon Managed Better Auth (Email Sign-Up)

- [neon.ts](file:///c:/Users/varsh/OneDrive/Desktop/Sync/neon.ts) declares `auth: true` for Neon Managed Better Auth (`NEON_AUTH_BASE_URL` and `NEON_AUTH_JWKS_URL` in `.env.local`).
- [auth/neonAuthClient.mjs](file:///c:/Users/varsh/OneDrive/Desktop/Sync/auth/neonAuthClient.mjs) wraps `@neon/auth` (`createAuthClient` + `BetterAuthVanillaAdapter`) with `signUpWithEmail` and `getCurrentUser`.
- Verify live email-and-password sign-up and session round-trip against your linked Neon branch:

```bash
npm run auth:test
```
