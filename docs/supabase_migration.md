# Shared Supabase PostgreSQL Setup & Migration Guide

ScholarPal uses a **single centralized Supabase PostgreSQL database** so all developers and users across different machines access the same persistent data (users, profiles, supplementary details, crawled scholarships, admin reviews, applications, tasks, checklists, interviews, award offers, reminders, notifications, comparison boards, and support reports).

---

## 1. Architecture Overview

| Layer | Responsibility |
|---|---|
| **Frontend (React + Vite)** | Communicates exclusively with FastAPI (`/api/v1/...`). Uses `localStorage` only for UI preferences (sidebar collapse) and non-authoritative hydration cache; PostgreSQL is always the source of truth. |
| **Backend (FastAPI + SQLAlchemy Async + `asyncpg`)** | Connects server-side to Supabase PostgreSQL over TLS (`ssl="require"`). Enforces JWT authentication, RBAC (`student` vs `administrator`), student IDOR scoping, optimistic concurrency, and append-only audit logging. |
| **Database (Supabase PostgreSQL)** | Centralized PostgreSQL instance (`db.jyubnhfimfuvfzeeqypf.supabase.co`). All 24 application tables + `alembic_version` have Row Level Security (RLS) enabled and direct PostgREST privileges revoked from Supabase `anon` and `authenticated` roles (migration `0019_supabase_rls_hardening`). |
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
   SUPABASE_URL=https://jyubnhfimfuvfzeeqypf.supabase.co
   POSTGRES_SERVER=db.jyubnhfimfuvfzeeqypf.supabase.co
   POSTGRES_PORT=5432
   POSTGRES_USER=postgres
   POSTGRES_PASSWORD=<ASK_TEAMMATE_FOR_DB_PASSWORD>
   POSTGRES_DB=postgres
   DATABASE_URL=postgresql+asyncpg://postgres:<ASK_TEAMMATE_FOR_DB_PASSWORD>@db.jyubnhfimfuvfzeeqypf.supabase.co:5432/postgres?sslmode=require
   DB_SSL_MODE=require
   DB_USE_PGBOUNCER=false
   ```
   > **IPv4 / Docker Note:** `db.jyubnhfimfuvfzeeqypf.supabase.co` resolves to **IPv6 only**.
   > - On an IPv6-enabled host machine (running `uvicorn` directly), the direct connection works out of the box.
   > - Inside Docker containers (IPv4 bridge network) or on an IPv4-only Wi-Fi/ISP network, use the **Supabase Session Pooler** URI from *Supabase Dashboard -> Connect -> Session pooler* (IPv4 compatible):
   >   ```env
   >   DATABASE_URL=postgresql+asyncpg://postgres.jyubnhfimfuvfzeeqypf:<DB_PASSWORD>@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require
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

To copy records from an existing local PostgreSQL database into the shared Supabase database without deleting local data:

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
