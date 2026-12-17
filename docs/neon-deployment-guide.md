# Neon Postgres Deployment Guide

This guide explains how to deploy the Synq procurement payment terms service backed by **Neon Postgres**, rehearse migrations safely on a disposable Neon branch, run a real smoke check, and roll back a bad release without losing newly ingested records.

---

## 1. Prerequisites

- [Neon](https://neon.com) account and project (or `neonctl` CLI installed and authenticated)
- Docker / OCI container runtime (or a container hosting platform such as Cloud Run, Fly.io, Render, or Railway)
- Python 3.11+ locally for running credential generation, fixture replay, and smoke checks

---

## 2. Database Connections: Pooled vs. Direct (and Session State)

Neon provides two connection strings for every branch:

| Variable | Neon Endpoint | Used By | Purpose |
| --- | --- | --- | --- |
| `DIRECT_DATABASE_URL` | Direct host (`ep-xxx.region.aws.neon.tech`) | `python -m app.migrations` | Schema DDL & `pg_advisory_xact_lock` |
| `DATABASE_URL` | Pooler host (`ep-xxx-pooler.region.aws.neon.tech`) | Web service (`uvicorn app.main:app`) | High-concurrency runtime `POST /events` and `POST /answers` |

### Why this split matters

- **Runtime uses the Neon pooled connection (`-pooler`)**: Neon's pooler runs PgBouncer in **transaction pooling** mode, allowing many short-lived API requests to share a small number of backend Postgres connections.
- **Zero session state in our transaction design**:
  - Every write (`ingest_event`) and read (`answer_question`) runs inside a single `with conn.transaction():` block using standard row-level locks (`INSERT ... ON CONFLICT DO NOTHING`, `INSERT ... ON CONFLICT DO UPDATE ... WHERE ...`).
  - We do **not** rely on session-level `SET` commands, temporary tables, `LISTEN/NOTIFY`, or session-scoped advisory locks.
  - In [app/db.py](file:///c:/Users/varsh/OneDrive/Desktop/Sync/app/db.py), `create_pool` sets `prepare_threshold=None` on `psycopg` connections to disable implicit server-side prepared statements (which are incompatible with PgBouncer transaction pooling) and enables `check=ConnectionPool.check_connection` so connections dropped during Neon scale-to-zero suspend are transparently recycled.
- **Migrations use `DIRECT_DATABASE_URL`**: Running `python -m app.migrations` directly against the unpooled endpoint avoids pooler statement/session restrictions during DDL changes.

---

## 3. Generate Demo Credentials (No Secrets in Git)

Never commit tokens to source control, `.env.example`, `README.md`, or container images. Generate fresh high-entropy credentials locally:

```bash
python scripts/generate_credentials.py --out-dir .local
```

This creates two gitignored files in `.local/`:
- `.local/credentials.json` — contains raw bearer tokens for client tools (`replay_fixtures.py`, `smoke_check.py`, `curl`).
- `.local/server_credentials_hashed.json` — contains **only SHA-256 digests** (`token_sha256`) for the server (`AUTH_CREDENTIALS_JSON` or `AUTH_CREDENTIALS_FILE`), so even server config does not store plaintext tokens.

Identities created:
- Feeds: `alder_feed` (company `alder`), `birch_feed` (company `birch`)
- Readers: `alder_ops_reader`, `alder_finance_reader`, `birch_ops_reader`, `birch_finance_reader`

---

## 4. Rehearse Migrations on a Disposable Neon Branch

Before migrating `main`, rehearse on a copy-on-write [Neon branch](https://neon.com/docs/introduction/branching):

```bash
# 1. Create a disposable branch from main
neonctl branches create --project-id <PROJECT_ID> --name migration-rehearsal --parent main

# 2. Fetch the direct (unpooled) connection string for the rehearsal branch
export REHEARSAL_DIRECT_URL=$(neonctl connection-string migration-rehearsal --project-id <PROJECT_ID>)
export REHEARSAL_POOLED_URL=$(neonctl connection-string migration-rehearsal --project-id <PROJECT_ID> --pooled)

# 3. Run versioned SQL migrations on the rehearsal branch
DIRECT_DATABASE_URL="$REHEARSAL_DIRECT_URL" python -m app.migrations

# 4. Run the full integration + concurrency test suite against the rehearsal branch
TEST_DATABASE_URL="$REHEARSAL_POOLED_URL" pytest -v

# 5. Delete the disposable rehearsal branch when done
neonctl branches delete migration-rehearsal --project-id <PROJECT_ID>
```

Expected output from `python -m app.migrations` on a fresh branch:
```text
Applied migrations: 0001_initial_schema.sql
```
Re-running `python -m app.migrations` is idempotent and verifies checksums stored in `schema_migrations`:
```text
Database schema is already up to date.
```

---

## 5. Deploy to Neon + Container Runtime

### Step A: Apply migrations to Neon `main`

```bash
export NEON_DIRECT_URL=$(neonctl connection-string main --project-id <PROJECT_ID>)
export NEON_POOLED_URL=$(neonctl connection-string main --project-id <PROJECT_ID> --pooled)

DIRECT_DATABASE_URL="$NEON_DIRECT_URL" python -m app.migrations
```

### Step B: Build and push (or run) the container

```bash
docker build -t synq-procurement-service:v0.1.0 .
```

Supply secrets at runtime via your platform's secret manager (for example, Cloud Run `--set-secrets`, Fly.io `fly secrets set`, or Render Environment Groups) — **never** bake `.env` or `.local/` into the image:

- `DATABASE_URL`: Neon **pooled** URI (`...?sslmode=require`)
- `DIRECT_DATABASE_URL`: Neon **direct** URI (`...?sslmode=require`)
- `AUTH_CREDENTIALS_JSON`: contents of `.local/server_credentials_hashed.json`

Example container run (local Docker connected to Neon):

```bash
docker run --rm -p 8000:8000 \
  -e DATABASE_URL="$NEON_POOLED_URL" \
  -e DIRECT_DATABASE_URL="$NEON_DIRECT_URL" \
  -e AUTH_CREDENTIALS_JSON="$(cat .local/server_credentials_hashed.json)" \
  synq-procurement-service:v0.1.0
```

Example with Fly.io:

```bash
fly secrets set \
  DATABASE_URL="$NEON_POOLED_URL" \
  DIRECT_DATABASE_URL="$NEON_DIRECT_URL" \
  AUTH_CREDENTIALS_JSON="$(cat .local/server_credentials_hashed.json)"
fly deploy
```

Example with Google Cloud Run (with pre-deploy migration job or release step):

```bash
gcloud run deploy synq-procurement \
  --image <REGISTRY>/synq-procurement-service:v0.1.0 \
  --port 8000 \
  --set-secrets DATABASE_URL=neon-pooled-url:latest,AUTH_CREDENTIALS_JSON=synq-creds:latest
```

---

## 6. Smoke Check Against Deployed Neon Service

Replace `<SERVICE_URL>` with your deployed HTTPS endpoint (or `http://127.0.0.1:8000` for local container testing).

```bash
# 1. Verify liveness and Neon database readiness + latest migration
curl -fsS "<SERVICE_URL>/healthz"
curl -fsS "<SERVICE_URL>/readyz"
# Expected /readyz: {"status":"ready","database":"ok","latest_migration":"0001_initial_schema.sql"}

# 2. Replay fixtures/events.jsonl line by line (continues past expected 409 on evt-010)
python scripts/replay_fixtures.py --base-url "<SERVICE_URL>" --credentials .local/credentials.json

# 3. Verify answers across all 4 reader identities (and isolation rules)
python scripts/smoke_check.py --base-url "<SERVICE_URL>" --credentials .local/credentials.json
```

Manual `curl` verification (using tokens extracted into shell variables, never pasted into docs or logs):

```bash
export ALDER_OPS_TOKEN=$(python -c "import json; d=json.load(open('.local/credentials.json'))['records']; print(next(r['token'] for r in d if r['identity']=='alder_ops_reader'))")

curl -fsS -X POST "<SERVICE_URL>/answers" \
  -H "Authorization: Bearer $ALDER_OPS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"supplier":"Kite Bearings","question":"What are the payment terms?"}'
```

Expected response:
```json
{
  "status": "answered",
  "net_days": 30,
  "citations": [
    {
      "document_id": "terms-02",
      "revision": 1,
      "line": "Payment terms: net 30 days."
    }
  ]
}
```

---

## 7. Stopping a Bad Release Without Losing Newly Ingested Records

If a newly deployed release exhibits elevated `5xx` errors or incorrect answer logic after going live:

1. **Do NOT restore a Neon snapshot or revert database state over `main`.** Point-in-time recovery or branch resets would discard valid events ingested since the release started.
2. **Shift traffic / roll back only the application container** to the previous known-good image tag (for example, `fly releases rollback` or `gcloud run services update-traffic --to-revisions <PREV_REV>=100`).
3. **Keep migrations backward-compatible (expand-and-contract)**:
   - New migrations only add nullable columns, new tables, or concurrent indexes so the previous container revision continues running cleanly against the migrated Neon schema.
   - Destructive drops happen only in a later release after rollback risk has passed.
4. **Recover any failed upstream deliveries**:
   - Because `POST /events` is atomic (`with conn.transaction():`) and idempotent on `(company_id, event_id)`, any caller whose request failed with `5xx` during the bad release can safely retry with the same `event_id` after rollback.
   - Because `events` and `document_revisions` store the full immutable history per `(company_id, document_id, revision)`, if a future bug ever miscomputed derived state in `documents`, `documents` can be deterministically rebuilt from `document_revisions` without losing any ingested record.

---

## 8. Offline / Local Container Fallback

If cloud hosting or Neon network access is unavailable, run the exact same containerized workflow locally with Docker Compose:

```bash
python scripts/generate_credentials.py --out-dir .local
docker compose up --build -d
python scripts/replay_fixtures.py --base-url http://127.0.0.1:8000 --credentials .local/credentials.json
python scripts/smoke_check.py --base-url http://127.0.0.1:8000 --credentials .local/credentials.json
```

Stop local containers with `docker compose down -v`.
