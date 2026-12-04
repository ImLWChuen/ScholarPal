# ScholarPal Backend

FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2, pytest, and ruff service for ScholarPal.

## Package Architecture

```
app/
├── api/                  # API routers, v1 endpoints, and dependencies
│   └── v1/endpoints/
│       ├── chat.py       # Student chat messages and session deletion
│       └── profile_changes.py # Proposal, confirm, cancel, and read API
├── core/                 # Config, database engine, and security/ownership
├── domain/               # Business modules (models & schemas)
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
│   └── reassessment_service.py   # Post-change tasks, version notifications, repair job
├── clients/              # External provider clients
│   └── chat_llm/         # Ollama/Gemini NLU adapters, router, and FakeProvider
├── knowledge/            # Chat prompt, examples, aliases, and response templates
├── services/chat/        # Chat schemas, parsers, resolver, state, renderer, orchestrator
└── jobs/                 # Scheduled background jobs and change orchestration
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
   uvicorn app.main:app --reload --port 8000
   ```
5. Run tests and linting:
   ```bash
   pytest
   ruff check .
   ```

## Eligibility and Assistant

The deterministic eligibility, durable profile proposals, and Phase 3 chat backend are documented in [docs/assistant_setup.md](../docs/assistant_setup.md).

## Chat backend (Phase 3)

Chat is disabled by default. Set `CHAT_ENABLED=true` to expose `/api/v1/chat/messages`; Ollama is the default local provider. Gemini fallback requires both `CHAT_ALLOW_EXTERNAL_LLM=true` and `GEMINI_API_KEY`. The NLU provider receives only user messages and returns structured intent/slots; deterministic services calculate every eligibility result. Chat can create a profile-change proposal but cannot confirm it. See [assistant_setup.md](../docs/assistant_setup.md) for the settings and safety boundaries.
