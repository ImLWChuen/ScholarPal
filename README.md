# ScholarPal

ScholarPal is an intelligent scholarship discovery, deterministic eligibility evaluation, and application tracking platform designed for Malaysian secondary, pre-university, undergraduate, and postgraduate students.

---

## 🏛️ Monorepo Structure

```
ScholarPal/
├── .github/workflows/ci.yml   # GitHub Actions CI (Ruff lint, format, pytest, tsc, compose validate)
├── docker-compose.yml        # Multi-container stack (db, backend, scheduler, frontend)
├── backend/                  # FastAPI + SQLAlchemy 2.0 + Alembic + Pydantic v2
│   ├── alembic/              # Database migration scripts & environments
│   │   └── versions/0008_scholarship_demo_flag.py # Demo-data marker for chat listings
│   │   └── versions/0007_profile_change_proposals.py # Proposal and reassessment indexes
│   ├── app/
│   │   ├── api/              # API routers, v1 endpoints, and dependencies
│   │   │   └── v1/endpoints/
│   │   │       ├── admin_reviews.py # Administrator review and approval endpoints
│   │   │       ├── chat.py              # Student chat messages; no confirm/cancel route
│   │   │       ├── eligibility.py   # Deterministic evaluate, saved, and what-if endpoints
│   │   │       ├── profile_changes.py # Profile proposal, confirm, cancel, and read API
│   │   │       └── scholarships.py   # Published scholarship catalogue API
│   │   ├── core/             # Config (pydantic-settings), async DB engine, security & seed
│   │   │   ├── config.py     # Environment-driven settings (DATABASE_URL assembly, flags)
│   │   │   ├── seed.py       # Seed data entrypoint (rules, scholarships, profiles)
│   │   │   └── security.py   # Student ownership enforcement (Rule 8)
│   │   ├── domain/           # Six decoupled business modules:
│   │   │   ├── academic_results.py # Shared typed academic-results validation
│   │   │   ├── profile_preparation/
│   │   │   ├── scholarship_discovery/
│   │   │   ├── extraction_review/
│   │   │   ├── eligibility_impact/
│   │   │   │   ├── engine.py       # Pure, deterministic requirement evaluation
│   │   │   │   ├── registry.py     # Profile fields and safe comparison vocabularies
│   │   │   │   ├── schemas.py      # Evaluation, what-if, and proposal API contracts
│   │   │   │   ├── models.py       # Requirements and durable profile proposals
│   │   │   │   ├── whatif.py       # Non-persistent profile override application
│   │   │   │   └── income_bands.py # Versioned DOSM reference data (not used by engine)
│   │   │   ├── applications_interviews/
│   │   │   └── comparison/
│   │   ├── repositories/     # Scholarship retrieval, review and async database access
│   │   ├── services/         # Application service layer
│   │   │   ├── eligibility_service.py # Batched eligibility and what-if orchestration
│   │   │   ├── profile_change_service.py # Proposal lifecycle and atomic confirmation
│   │   │   ├── reassessment_service.py   # Profile/version impact tasks and repair hook
│   │   │   ├── extraction_review.py # Draft extraction and administrator review workflow
│   │   │   ├── evidence_verification.py # Evidence checks supporting admin decisions
│   │   │   ├── ingestion.py # Crawled-source ingestion and version lifecycle
│   │   │   └── chat/ # Chat schemas, parser, resolver, state, renderer, and orchestrator
│   │   │       └── conversation.py # Programme questions, application guidance and follow-ups
│   │   ├── clients/          # External clients
│   │   │   ├── chat_llm/     # Ollama/Gemini NLU providers, router, FakeProvider
│   │   │   ├── evidence_verifier/ # Local and hosted evidence-verification providers
│   │   │   └── jev/           # TypeSafe JEV API adapter
│   │   ├── knowledge/        # Chat prompt/examples, aliases, and response templates
│   │   └── jobs/             # Scheduled background jobs & runner daemon
│   │       ├── runner.py     # Scheduler container loop with healthcheck heartbeat
│   │       └── scheduler.py  # Freshness audits & crawler synchronization
│   ├── Dockerfile            # Multi-layer backend container with healthcheck
│   ├── entrypoint.sh         # Migration runner, seed entrypoint, and Uvicorn startup
│   ├── evaluation/           # Phase 5 NLU dataset, validation, scoring, reports and latency harness
│   │   ├── datasets/nlu_eval.yaml # Labelled dev and frozen test utterances
│   │   ├── sealed_set.py   # Custodian hash, overlap, and label-free blind-sample tools
│   │   ├── agreement.py    # Blind-label agreement and Cohen's kappa
│   │   ├── custodian_tools.py # Label-change counts and fresh private sampling
│   │   ├── run_nlu_eval.py   # Real-orchestrator fake/Ollama/Gemini evaluation harness
│   │   ├── run_sealed_eval.py # Custodian-only sealed-run mode; private per-case output
│   │   ├── metrics.py        # Intent, slot, routing, safety and latency metrics
│   │   ├── validate_dataset.py # Dataset grounding, coverage, and leakage checks
│   │   ├── report.py         # Wilson intervals and evaluation go-gate report
│   │   └── latency_bench.py  # Authenticated 1/3/5-user live API benchmark
│   ├── tests/                # Pytest async test suite
│   │   ├── fixtures/nlu_cases.yaml # 30 labeled Phase 3 chat examples
│   │   ├── test_chat_safety_suite.py # No-write, guard and ownership checks
│   │   ├── test_chat_backend_agreement.py # Chat renderer / engine agreement
│   │   ├── test_eval_dataset.py # Dataset and fast-path conformance
│   │   ├── test_eval_metrics.py # Metrics, reports and confidence intervals
│   │   ├── test_eval_sealed_set.py # Sealed-set custody and agreement checks
│   │   ├── test_agreement.py # Aggregate blind-label agreement and exclusions
│   │   ├── test_custodian_tools.py # Synthetic label diff and fresh-sample tests
│   │   └── test_eval_sealed_runner.py # Hash-first, aggregate-only synthetic runner checks
│   ├── alembic.ini           # Alembic configuration
│   └── pyproject.toml        # Backend dependencies, ruff, and pytest configurations
│
├── frontend/                 # React 19 + TypeScript + Vite + React Router + TanStack Query
│   ├── src/
│   │   ├── api/              # Shared client and typed auth, admin, and eligibility API calls
│   │   │   ├── eligibility.ts # Published catalogue, saved results, and what-if API calls
│   │   │   ├── profiles.ts    # Profile and proposal/confirm/cancel API calls
│   │   │   └── eligibility.test.ts # Confirm endpoint HTTP success/error contract
│   │   ├── features/profile/ # Profile queries, proposal mutations, and expiry countdown
│   │   │   ├── hooks.ts
│   │   │   ├── useProposalCountdown.ts
│   │   │   └── useProposalCountdown.test.tsx
│   │   ├── components/       # UI component library (Button, Card, Badge, Input, Navbar)
│   │   ├── pages/            # View pages, including backend-backed Eligibility and Profile flows
│   │   │   ├── EligibilityPage.tsx # Eligibility overview, what-if, and proposal preview
│   │   │   ├── ScholarshipDetailPage.tsx # Mock content labelled; live eligibility and proposals use API
│   │   │   ├── ProfileChangePage.tsx # Profile create and proposal-confirm flow
│   │   │   ├── eligibility.css # Eligibility and profile workflow styling
│   │   │   ├── phase4-flows.test.tsx # What-if and confirmed-proposal flow tests
│   │   │   ├── ScholarshipDetailPage.test.tsx # API-backed detail what-if and confirmation flow
│   │   ├── routes/           # React Router route tree
│   │   ├── App.tsx           # QueryClientProvider & RouterProvider root
│   │   └── main.tsx          # Application mount point
│   ├── Dockerfile            # Multi-stage production build (Node 22 -> Nginx Alpine)
│   ├── nginx.conf            # Nginx proxy config (/api/ & /health reverse proxy)
│   ├── vitest.config.ts # jsdom frontend test configuration
│   └── package.json          # Frontend dependencies and build scripts
│
├── crawler/                  # Scrapy web crawler project
│   ├── crawler/
│   │   ├── items.py          # Scholarship crawled items
│   │   ├── pipelines.py      # Trafilatura + BeautifulSoup text cleaning pipelines
│   │   ├── settings.py       # Polite crawling policies and bot identification
│   │   └── spiders/          # Portal spiders
│   ├── scrapy.cfg            # Scrapy project configuration
│   └── pyproject.toml        # Scrapy dependencies
│
├── docs/                     # Architectural and domain documentation
│   ├── architecture.md       # Four-tier system architecture and data flows
│   ├── er_diagram.md         # Mermaid Entity-Relationship (ER) diagram & schema specs
│   ├── non_negotiable_rules.md # The 8 core invariant rules
│   ├── modules.md            # Detailed breakdown of the 6 domain modules
│   ├── setup.md              # Local developer environment setup guide
│   ├── supabase_migration.md # Shared Supabase PostgreSQL setup, RLS & data migration guide
│   ├── phase4-frontend-alignment.md # Phase 4 screen/component alignment for teammate review
│   ├── phase5-evaluation.md # Frozen-split NLU evaluation and live latency run guide
│   ├── evaluation/SEALED_SET_GUIDE.md # Abstract custody and blind-labelling rules
│   ├── evaluation/           # Phase 5 model results and gate status
│   │   ├── phase5-sealed-run-guide.md # Step-by-step custodian runbook; sealed data stays private
│   │   ├── phase5-ollama-initial-test.md # First frozen-split Ollama run; gate failed
│   │   ├── phase5-v1-postfix-development.md # Post-fix v1 regression and PostgreSQL API latency; not validation
│   │   └── phase5-local-latency.md # Local SQLite 1/3/5-user diagnostic
│   └── source_feasibility_checklist.md # Malaysian scholarship source feasibility checklist (KPH)
│
├── scripts/                  # Automation & diagnostic utility scripts
│   └── scholarship_feasibility.py # KPH source feasibility probe (robots, render, feeds, data location)
│
├── .env.example              # Sample environment configuration
├── Makefile                  # Automated commands: docker-up, test, migrate, lint, seed
├── .pre-commit-config.yaml   # Pre-commit hooks for formatting and linting
└── .gitignore                # Workspace git ignore specifications
```

---

## 🔒 Non-Negotiable Core Rules

1. **Deterministic Eligibility**: Eligibility results come only from predefined rules, never from an LLM.
2. **Three-State Requirement Evaluation**: Each requirement is `satisfied`, `unmet`, or `unresolved`. The overall verdict is:
   - *Does not meet recorded requirements* (any mandatory requirement is unmet)
   - *Needs clarification* (no mandatory requirement is unmet, but information is missing or unclear)
   - *Meets recorded requirements* (all mandatory requirements are satisfied)
3. **Assisted Admin Verification**: Jev by TypeSafe AI (`Choice` primitive) results assist the administrator and never auto-publish.
4. **Resilient Record Preservation**: Failed portal retrieval keeps the last-known record and flags uncertain freshness; it never marks a scholarship closed.
5. **Data Integrity for Missing Values**: Unknown values stay unknown (`None`/`null`), never zero.
6. **Ephemeral What-If Checks**: What-if simulations never modify saved student data.
7. **Official Portal Submissions**: Students submit on official provider portals; ScholarPal never marks submission automatically.
8. **Strict Record Ownership**: Backend enforces student ownership on every student endpoint (`403 Forbidden` on unauthorized access).

---

## ⚡ Shared Supabase Database & Docker Stack

All developers connect to the centralized **Supabase PostgreSQL** database configured in their local `.env` file (copied from `.env.example`, never committed to Git). See [docs/supabase_migration.md](docs/supabase_migration.md) for full setup, IPv4 Session Pooler notes, RLS details, and local-to-Supabase data migration instructions.

```bash
cp .env.example .env
# Edit .env and set your shared Supabase DATABASE_URL / POSTGRES_PASSWORD
docker compose up --build
```
or via Makefile:
```bash
make docker-up
```
*(Need an offline local PostgreSQL container instead? Override both `DATABASE_URL` and `DB_SSL_MODE` so `backend` and `scheduler` connect to the local `db` container without SSL:)*
```bash
DATABASE_URL=postgresql+asyncpg://postgres:postgres@db:5432/scholarpal DB_SSL_MODE=disable docker compose --profile local-db up --build
```

### Stack Components & Endpoints

| Container | Image / Base | Internal Port | Exposed Port | Health Check |
|---|---|---|---|---|
| `scholarpal-db` | `postgres:16-alpine` | `5432` | `5432` | `pg_isready -U postgres -d scholarpal` |
| `scholarpal-backend` | `python:3.12-slim` | `8000` | `9000` | `curl -f http://localhost:9000/health` |
| `scholarpal-scheduler`| `python:3.12-slim` | N/A | N/A | Heartbeat timestamp freshness (`/tmp/scheduler_heartbeat`) |
| `scholarpal-frontend` | `nginx:alpine` | `80` | `5173` | `wget --spider http://localhost/` |

- **Frontend Web UI**: [http://localhost:5173](http://localhost:5173)
- **Backend API & Swagger Docs**: [http://localhost:9000/docs](http://localhost:9000/docs)
- **API Health Endpoint**: [http://localhost:9000/health](http://localhost:9000/health)

### Automatic Migration & Seeding
On container startup, `entrypoint.sh`:
1. Waits for `scholarpal-db` health check to pass.
2. Runs database migrations automatically when `RUN_MIGRATIONS=true`.
3. With `SEED_DATA=true`, startup seeds scholarship sources only by default. Set `SEED_INCLUDE_DEMO=true` as well to load demo scholarships and eligibility rules.

---

## 🚀 Common Makefile Commands

| Command | Description |
|---|---|
| `make docker-up` | Start all 4 containers with build in detached mode |
| `make docker-down` | Stop all Docker Compose containers |
| `make docker-logs` | Stream logs from all running containers |
| `make seed` | Manually run seed data entrypoint (`python -m app.core.seed`) |
| `make dev` | Print instructions to run `dev-backend` and `dev-frontend` in separate terminals |
| `make test` | Run pytest suite and frontend production build |
| `make lint` | Run ruff check, ruff format check, and TypeScript `tsc --noEmit` |
| `make migrate` | Run Alembic migrations locally |
| `make feasibility` | Probe official Malaysian scholarship portals and output KPH scored table |

---

## 🔄 CI / GitHub Actions

Every Pull Request automatically triggers [`.github/workflows/ci.yml`](.github/workflows/ci.yml):
- **Backend**: Python 3.12 environment, runs `ruff check .`, `ruff format --check .`, and `pytest`.
- **Frontend**: Node.js 22 environment, runs `tsc --noEmit` type checking and `npm run build`.
- **Docker Compose**: Validates `docker compose config` syntax and dependency graphs.
