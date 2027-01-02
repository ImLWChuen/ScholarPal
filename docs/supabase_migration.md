# Shared Supabase PostgreSQL Setup & Migration Guide

ScholarPal uses a **single centralized Supabase PostgreSQL database** so all developers and users across different machines access the same persistent data (users, profiles, supplementary details, crawled scholarships, admin reviews, applications, tasks, checklists, interviews, award offers, reminders, notifications, comparison boards, and support reports).

---

## 1. Architecture Overview

| Layer | Responsibility |
|---|---|
| **Frontend (React + Vite)** | Communicates exclusively with FastAPI (`/api/v1/...`). Uses `localStorage` only for UI preferences (sidebar collapse) and non-authoritative hydration cache; PostgreSQL is always the source of truth. |
| **Backend (FastAPI + SQLAlchemy Async + `asyncpg`)** | Connects server-side to Supabase PostgreSQL over TLS (`ssl="require"`). Enforces JWT authentication, RBAC (`student` vs `administrator`), student IDOR scoping, optimistic concurrency, and append-only audit logging. |
| **Database (Supabase PostgreSQL)** | Centralized PostgreSQL instance (`db.temxbtimppnirauzexnh.supabase.co`, Singapore `ap-southeast-1`). All 28 application tables + `alembic_version` have Row Level Security (RLS) enabled and direct PostgREST privileges revoked from Supabase `anon` and `authenticated` roles (migrations `0019`–`0021`). |
| **Migrations (Alembic)** | Schema changes live in `backend/alembic/versions/` and are shared via Git. Run `alembic upgrade head` whenever pulling new migrations. |

---

## 2. Developer Onboarding (Teammate Setup)

Each developer keeps their own local `.env` file (ignored by Git via `.gitignore`). **Never commit real database passwords or API keys.**

1. Copy `.env.example` to `.env` in the repository root:
   ```bash
   cp .env.example .env
   ```
2. Set your shared Supabase PostgreSQL credentials in `.env`:
   ```env
   SUPABASE_URL=https://temxbtimppnirauzexnh.supabase.co
   POSTGRES_SERVER=db.temxbtimppnirauzexnh.supabase.co
   POSTGRES_PORT=5432
   POSTGRES_USER=postgres
   POSTGRES_PASSWORD=<ASK_TEAMMATE_FOR_DB_PASSWORD>
   POSTGRES_DB=postgres
   DATABASE_URL=postgresql+asyncpg://postgres:<ASK_TEAMMATE_FOR_DB_PASSWORD>@db.temxbtimppnirauzexnh.supabase.co:5432/postgres?sslmode=require
   DB_SSL_MODE=require
   DB_USE_PGBOUNCER=false
   ```
   > **IPv4 / Docker Note:** `db.temxbtimppnirauzexnh.supabase.co` resolves to **IPv6 only**.
   > - On an IPv6-enabled host machine (running `uvicorn` directly), the direct connection works out of the box.
   > - Inside Docker containers (IPv4 bridge network) or on an IPv4-only Wi-Fi/ISP network, use the **Supabase Session Pooler** URI from *Supabase Dashboard -> Connect -> Session pooler* (IPv4 compatible):
   >   ```env
   >   DATABASE_URL=postgresql+asyncpg://postgres.temxbtimppnirauzexnh:<DB_PASSWORD>@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require
   >   ```
   > - If using the **Transaction Pooler** (port `6543`), `backend/app/core/db.py` automatically disables `asyncpg` prepared statement caching (`statement_cache_size=0`), or you can set `DB_USE_PGBOUNCER=true`.

3. Verify connectivity and apply any pending migrations:
   ```bash
   cd backend
   alembic upgrade head
   ```
4. Start the application:
   - **Docker Compose (connects to shared Supabase, no local DB container spawned):**
     ```bash
     docker compose up --build
     ```
   - **Local dev (Backend + Frontend):**
     ```bash
     # Terminal 1 (Backend)
     cd backend && uvicorn app.main:app --reload --port 9000
     # Terminal 2 (Frontend)
     cd frontend && npm run dev
     ```
5. Verify database health:
   ```bash
   curl http://localhost:9000/api/v1/health/db
   # Expected: {"status":"ok","database":"connected","dialect":"postgresql"}
   ```

*(If you ever need an isolated local PostgreSQL container for offline testing only, override both `DATABASE_URL` (using Compose host `db`, matching `POSTGRES_USER`/`POSTGRES_PASSWORD`/`POSTGRES_DB`) and `DB_SSL_MODE=disable`:)*

```bash
DATABASE_URL=postgresql+asyncpg://postgres:postgres@db:5432/scholarpal DB_SSL_MODE=disable docker compose --profile local-db up --build
```

---

## 3. Migrating Existing Local PostgreSQL Data into Supabase

### 3.1 Scholarship-only migration (crawler and review data)

Use this workflow when transferring crawled scholarships from a developer's local database, rather than merging all application data. The crawler continues to submit retrievals through the backend ingestion API, and FastAPI plus the scheduler use the shared `DATABASE_URL` from `.env`. No Supabase credentials are needed by the crawler itself.

**What is transferred:**

| Tables | Data |
|---|---|
| `sources`, `retrievals` | Provider configuration, retrieval outcomes, cleaned snapshots and source documents |
| `scholarships`, `scholarship_versions` | Programme identity, deadlines, freshness, application cycles and version history |
| `requirements`, `required_documents`, `extraction_reviews` | Structured extraction and the administrator review queue |
| `evidence_checks` | Existing evidence and administrator verdicts; no new evidence checks are executed |
| `retrieval_processing_claims`, `audit_log` | Relevant completed processing claims and scholarship-specific audit history |

Users, passwords, sessions, OAuth accounts, student profiles, applications and other personal application data are not copied. Administrator references are mapped to an existing, active, verified central administrator with the same verified email. Demo scholarships and the historical seed examples are excluded by default. Existing evidence rows are preserved without changing the Jev integration.

#### Step 1: Freeze and back up the local database

- Coordinate a maintenance window with the team. Pause ingestion, admin review, and scheduled jobs on both the local and central services before the final preview/apply. Do not stop or delete the local database container or volume.
- Confirm the local database name/user and take a database backup outside the Git repository. For a running local Docker database named `scholarpal` with user `postgres`, use PowerShell:

  ```powershell
  docker exec scholarpal-db pg_dump -U postgres -d scholarpal -Fc -f /tmp/scholarpal-local.dump
  docker exec scholarpal-db pg_restore --list /tmp/scholarpal-local.dump
  docker cp scholarpal-db:/tmp/scholarpal-local.dump "$env:USERPROFILE\scholarpal-local.dump"
  ```

- Confirm `pg_dump` and `pg_restore --list` succeeded, the copied file is non-empty, and the team has a suitable central backup. The dump can contain personal information; store it securely and never commit it. Adjust database/container names if your existing local setup differs.

#### Step 2: Configure the shared database

- Follow Section 2 to set the repository root `.env` using the team's real PostgreSQL connection URL and secrets. Avoid conflicting `backend/.env` overrides and shell environment variables; these take precedence over root `.env` when running locally.
- Use the **direct connection or Session Pooler (port 5432)** for this migration, not the Transaction Pooler (port 6543). Use a migration role that can read all rows and insert records (RLS must not hide any records). Do not disable RLS on the server.
- Set `SEED_DATA=false` for the shared backend unless the team explicitly needs its seed operation. Keep the source database settings separate from the target settings: the migration script reads `DATABASE_URL` for the target and `MIGRATION_SOURCE_URL` or `--source-url` for the source. The default source is `postgresql://postgres:postgres@localhost:5432/scholarpal`.
- If the local schema is older, upgrade a backed-up local database with the correct **local** connection settings before switching to the shared settings. Exact scholarship table columns/types must match; migration 0019 changes RLS, not the data columns.
- Confirm `alembic current` uses the intended central database; coordinate with the team before running `alembic upgrade head` on that database.

#### Step 3: Preview and reconcile conflicts

From the repository root in PowerShell:

```powershell
cd backend
python scripts/migrate_local_to_supabase.py --scope scholarships --dry-run --report
```

The read-only preview reports selected, planned inserts, unchanged/skipped and excluded rows for each table, source and administrator ID mappings, and any blocking conflicts. `ready: true` means the preflight passed; `applied: false` means no data has changed. An empty transfer is possible, so verify that the planned counts match your local database. This preview does not exercise every PostgreSQL insert constraint.

For a limited rollout, add `--source-id <local-source-id>` (repeatable). Related retrievals and sources are included even if they came from another provider. Only use `--include-demo` when the team explicitly wants the seed/demo records.

- Existing matching central sources keep their configuration and scheduler state. New sources have their in-flight locks cleared.
- Exact matching rows are skipped, and central scholarship freshness is preserved. Conflicting identities, changed rows, missing references, or incompatible versions block the entire apply instead of overwriting central data.
- New approved versions must have a verified administrator reference and the original human approval audit event. The script refuses to publish onto an existing scholarship, modify an immutable version, or import an unreviewed open record with no versions/reviews. Reconcile such records through the supported administrator workflow; never create a synthetic approval or bypass the publication rules.
- Review source settings and the scope of the history before proceeding. The planner reads the scholarship tables into memory and is intended for a bounded development dataset, not a large-scale ETL service.

#### Step 4: Apply the checked transfer

Only after the backup, maintenance window and preview have been confirmed:

```powershell
python scripts/migrate_local_to_supabase.py --scope scholarships --apply --report
```

Use the same source filters as the preview. The script recomputes the plan under a serializable target transaction, locks the scholarship tables against concurrent writes during apply, and rolls back on any unexpected database error. Source connections are read-only. A conflict returns a non-zero exit code and `applied: false`; never ignore the exit code. A lost connection during commit can make the outcome uncertain; run a new read-only preview before retrying.

#### Step 5: Validate and reconnect the application

1. Repeat the exact dry-run command. On unchanged data the planned insert counts should be zero. Confirm row counts and relationships in the shared database and preserve the local backup.
2. From the repository root, start the backend and frontend with the shared `.env`: `docker compose up --build -d backend frontend`. Check `Invoke-RestMethod http://localhost:9000/api/v1/health/db`.
3. In the admin interface confirm source configuration/retrieval history, cleaned content, structured fields, pending reviews and versions. Verify existing approved data is publicly visible and drafts are not. Do not approve a record solely to test the migration.
4. With team approval, run a controlled crawl and confirm its retrieval and any resulting draft appear in the shared database from a second developer's machine. Verify repeating the same content does not create duplicate scholarship/version rows.
5. Start only the agreed scheduler instance using `docker compose up -d scheduler` and monitor the next scheduled retrieval. Confirm freshness and review status remain correct after restart.

### 3.2 Full application migration (legacy workflow)

The original all-table workflow remains available for a coordinated full database migration only. **Do not use this for a scholarship-only transfer**, because it includes user accounts, sessions, applications and other personal records.

```bash
cd backend
# 1. Ensure target Supabase schema is at head (0019+)
alembic upgrade head

# 2. Preview counts (dry run; reads target DATABASE_URL automatically from .env)
python scripts/migrate_local_to_supabase.py \
  --source-url "postgresql://postgres:postgres@localhost:5432/scholarpal" \
  --dry-run

# 3. Run atomic, idempotent migration (ON CONFLICT DO NOTHING, FK-ordered)
python scripts/migrate_local_to_supabase.py \
  --source-url "postgresql://postgres:postgres@localhost:5432/scholarpal"
```

---

## 4. Security Notes

- **Never** expose `POSTGRES_PASSWORD`, `DATABASE_URL`, or a Supabase `service_role` key in `frontend/` (`VITE_*` variables are bundled into browser JavaScript).
- Migration `0019_supabase_rls_hardening` enables Row Level Security on every `public` table and revokes direct `anon` and `authenticated` PostgREST table grants so all data access must flow through FastAPI's authenticated, RBAC- and IDOR-checked endpoints.
- Connection URLs with `?sslmode=require` are automatically translated to `asyncpg` TLS arguments in `backend/app/core/db.py`, `backend/alembic/env.py`, and `backend/entrypoint.sh`.
- **TLS Server Verification:** `DB_SSL_MODE=require` encrypts traffic without CA/hostname verification (default for quick setup because Supabase PostgreSQL uses its own private root CA). For strict CA + hostname verification (`verify-full`), download `prod-ca-2021.crt` from **Supabase Dashboard -> Project Settings -> Database -> SSL Configuration** and set `DB_SSL_ROOT_CERT=/path/to/prod-ca-2021.crt` (with `DB_SSL_MODE=verify-full` or `auto`).
- **Shared Development Secrets:** When connecting a development backend to a shared Supabase database, replace the default placeholder `SECRET_KEY` and `INGESTION_API_KEY` in `.env` with team-specific secrets so placeholder tokens do not have authority over shared data.
