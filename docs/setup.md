# ScholarPal Setup Guide

This guide covers setting up the ScholarPal monorepo for local development and containerized deployment.

---

## Prerequisites

- **Docker & Docker Compose**: Recommended for one-command startup.
- **Python**: 3.12+ (for local development without Docker)
- **Node.js**: 22.12+ (within the Node 22 series) or 24+ (matching frontend `engines.node` specification)
- **PostgreSQL**: 15+ (if running natively)

---

## 1. Quickstart with Docker (Recommended)

Start the entire ScholarPal stack (PostgreSQL, Backend API, Scheduler daemon, Frontend Nginx):

```bash
docker compose up --build
```
Or with Makefile:
```bash
make docker-up
```

### Services Started:
- **Frontend**: [http://localhost:5173](http://localhost:5173) (Proxies `/api/` and `/health` to backend)
- **Backend API**: [http://localhost:9000](http://localhost:9000) (Interactive Swagger docs at `/docs`)
- **Health Check**: [http://localhost:9000/health](http://localhost:9000/health)
- **Database**: PostgreSQL 16 on port `5432`
- **Scheduler**: Daemon executing freshness audits & crawler synchronization

To inspect logs:
```bash
make docker-logs
```

To stop:
```bash
make docker-down
```

---

## 2. Environment Configuration

Copy the sample environment file to `.env`:

```bash
cp .env.example .env
```

Key environment options handled by `pydantic-settings`:
- `POSTGRES_SERVER`: Database host (`db` for Docker, `localhost` for local run)
- `POSTGRES_USER`: Database user (`postgres`)
- `POSTGRES_PASSWORD`: Database password
- `POSTGRES_DB`: Database name (`scholarpal`)
- `DATABASE_URL`: Full connection string (assembled automatically if omitted)
- `RUN_MIGRATIONS`: Set to `true` to auto-apply migrations on startup
- With `SEED_DATA=true`, startup seeds scholarship sources only by default. Set `SEED_INCLUDE_DEMO=true` as well to load demo scholarships and eligibility rules.
- `SCHEDULER_INTERVAL_SECONDS`: Periodic interval for scheduler loop

---

## 3. Seed Data Entry Point

To seed or re-seed scholarships and deterministic rules manually:

```bash
# In Docker:
docker compose exec backend python -m app.core.seed

# Locally:
cd backend
python -m app.core.seed
```

Or via Makefile:
```bash
make seed
```

---

## 4. Local Manual Development (Without Docker)

> **Note for `.env` users:** The default `.env` sets `POSTGRES_SERVER=db` for Docker Compose. When running the backend directly on your host machine, make sure PostgreSQL is running on `localhost:5432` (e.g. `docker compose up -d db`) and override `POSTGRES_SERVER=localhost` in your shell.

### Backend (`/backend`)

Windows PowerShell:
```powershell
# Optional: start only PostgreSQL via Docker if not installed natively
docker compose up -d db

cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -e ".[dev]" greenlet
$env:POSTGRES_SERVER="localhost"
alembic upgrade head
python -m app.core.seed
uvicorn app.main:app --reload --port 9000
```

macOS / Linux:
```bash
cd backend
python -m venv .venv
source .venv/bin/activate

pip install -e ".[dev]" greenlet
POSTGRES_SERVER=localhost alembic upgrade head
POSTGRES_SERVER=localhost python -m app.core.seed
POSTGRES_SERVER=localhost uvicorn app.main:app --reload --port 8000
```

> **Optional SQLite local fallback (no PostgreSQL required):**
> ```powershell
> $env:POSTGRES_SERVER=""
> $env:DATABASE_URL="sqlite+aiosqlite:///./scholarpal_dev.db"
> alembic upgrade head
> python -m app.core.seed
> uvicorn app.main:app --reload --port 8000
> ```

- **Backend API**: [http://localhost:8000](http://localhost:8000)
- **Swagger Docs**: [http://localhost:8000/docs](http://localhost:8000/docs)
- **Health Check**: [http://localhost:8000/health](http://localhost:8000/health)

### Frontend (`/frontend`)
```powershell
cd frontend
npm install
npm run dev
```
- **Frontend**: [http://localhost:5173](http://localhost:5173) (proxies `/api` to `http://127.0.0.1:8000`)

### Crawler (`/crawler`)
```bash
cd crawler
pip install -e .
scrapy list
```

---

## 5. Verification & Testing

Run all lint and test suites:
```bash
make test
make lint
```

### Deploying tiered SPM requirements

Tiered `academic_spm` values store both `count` and `min_grade`. Older backend
versions only understand numeric totals. Use a coordinated deployment for this
upgrade. Pause writes and scheduled jobs, drain older API and worker processes,
and back up the database. Upgrade all API, eligibility and verification workers
together before enabling admin edits or extraction. Verify a tiered rule in
eligibility and reverification before resuming traffic. For rollback, keep
compatible readers running or restore the pre-upgrade snapshot after reconciling
later writes. Converting A+ thresholds to totals would change eligibility.
