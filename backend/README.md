# ScholarPal Backend

FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2, pytest, and ruff service for ScholarPal.

## Package Architecture

```
app/
├── api/                  # API routers, v1 endpoints, and dependencies
│   └── v1/endpoints/
│       ├── chat.py       # Student chat messages and session deletion
│       ├── eligibility.py # Deterministic evaluate, saved, and what-if endpoints
│       ├── scholarships.py # Published, non-demo scholarship catalogue
│       └── profile_changes.py # Proposal, confirm, cancel, and read API
├── core/                 # Config, database engine, and security/ownership
├── domain/               # Business modules (models & schemas)
│   ├── academic_results.py # Shared typed academic-results validation
│   ├── profile_preparation/
│   ├── scholarship_discovery/
│   ├── extraction_review/
│   ├── eligibility_impact/ # Eligibility engine, schemas, requirements, and profile proposals
│   ├── applications_interviews/
│   └── comparison/
├── repositories/         # Database persistence abstractions
├── services/             # Application services
│   ├── eligibility_service.py    # Batched eligibility and what-if orchestration
│   ├── profile_change_service.py # Durable proposals and transactional confirmation
│   ├── reassessment_service.py   # Post-change tasks, version notifications, repair job
│   └── chat/ # Chat schemas, parser, resolver, state, renderer, and orchestrator
├── clients/              # External provider clients
│   └── chat_llm/         # Ollama/Gemini NLU adapters, router, and FakeProvider
├── knowledge/            # Chat prompt, examples, aliases, and response templates
└── jobs/                 # Scheduled background jobs and change orchestration

evaluation/
├── datasets/nlu_eval.yaml # Labelled development and frozen test utterances
├── sealed_set.py          # Custodian hash, overlap, and label-free blind sampling
├── agreement.py           # Blind-label agreement and Cohen's kappa
├── validate_dataset.py   # Dataset grounding, coverage and leakage checks
├── run_nlu_eval.py       # Real-orchestrator harness (fake, Ollama, or Gemini)
├── run_sealed_eval.py    # Custodian-only runner; hash first, private per-case output
├── metrics.py            # Pure NLU, route, safety and latency scoring
├── report.py             # Wilson intervals and go-gate report generation
└── latency_bench.py      # Authenticated 1/3/5-user live API benchmark

tests/
├── test_chat_backend_agreement.py # Deterministic engine and chat rendering agreement
├── test_chat_safety_suite.py      # Chat no-write, ownership and guard coverage
├── test_eval_dataset.py           # Dataset and fast-path conformance
├── test_eval_metrics.py           # Metric, report and interval checks
├── test_eval_sealed_set.py        # Custody, overlap, and agreement CLI checks
└── test_eval_sealed_runner.py     # Synthetic hash-first and output privacy checks
```

## Running Locally

1. Create and activate a virtual environment:
   ```bash
   python -m venv .venv
   .venv\Scripts\activate   # Windows
   # or: source .venv/bin/activate
   ```
2. Install dependencies:
   ```bash
   pip install -e ".[dev]"
   ```
3. Run migrations:
   ```bash
   alembic upgrade head
   ```
4. Start the development server:
   ```bash
   uvicorn app.main:app --reload --port 9000
   ```
5. Run tests and linting:
   ```bash
   pytest
   ruff check .
   ```

## Eligibility and Assistant

The deterministic eligibility, durable profile proposals, and Phase 3 chat backend are documented in [docs/assistant_setup.md](../docs/assistant_setup.md).
Phase 5 dataset and benchmark procedures are in [docs/phase5-evaluation.md](../docs/phase5-evaluation.md).
The abstract custodian and blind-labeller rules are in [docs/evaluation/SEALED_SET_GUIDE.md](../docs/evaluation/SEALED_SET_GUIDE.md).

## Chat backend (Phase 3)

Chat is disabled by default. Set `CHAT_ENABLED=true` to expose `/api/v1/chat/messages`; Ollama is the default local provider. Gemini fallback requires both `CHAT_ALLOW_EXTERNAL_LLM=true` and `GEMINI_API_KEY`. The NLU provider receives only user messages and returns structured intent/slots; deterministic services calculate every eligibility result. Chat can create a profile-change proposal but cannot confirm it. See [assistant_setup.md](../docs/assistant_setup.md) for the settings and safety boundaries.
