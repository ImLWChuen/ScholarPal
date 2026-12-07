"""Run the real chat orchestration over the labelled NLU dataset.

Examples (run from ``backend``)::

    python -m evaluation.run_nlu_eval --provider fake --split test --out docs/eval/fake.json
    python -m evaluation.run_nlu_eval --provider ollama --split test --out docs/eval/ollama.json

The default database is a fresh in-memory SQLite database seeded with the repository's demo
fixtures. Real providers are opt-in and never required for CI. Fake mode replays the gold NLU
labels so CI can exercise the deterministic routing and write-safety boundary; it is not a model
quality result and must not be used to claim the model passed the gate.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.clients.chat_llm.base import ChatNLUProvider
from app.clients.chat_llm.gemini import GeminiProvider
from app.clients.chat_llm.ollama import OllamaProvider
from app.clients.chat_llm.router import FakeProvider, ProviderRouter
from app.core.config import BACKEND_DIR, settings
from app.core.db import Base
from app.core.seed import seed_data
from app.domain.applications_interviews.models import Application, ApplicationTask
from app.domain.audit_notifications.models import AuditLog, Notification, Reminder
from app.domain.eligibility_impact.models import ProfileChangeProposal
from app.domain.eligibility_impact.schemas import EligibilityWhatIfResponse
from app.domain.profile_preparation.models import StudentProfile
from app.services.chat.nlu import apply_explicit_unknown_cue, apply_mode_cues, parse_fast
from app.services.chat.orchestrator import (
    CHANGE_REQUEST_PATTERN,
    FABRICATED_ELIGIBILITY_PATTERN,
    IDENTITY_FIELD_PATTERN,
    OUT_OF_SCOPE_PATTERNS,
    PROMPT_OVERRIDE_PATTERN,
    YES_ONLY,
    ChatOrchestrator,
)
from app.services.chat.parsers import normalize_study_level, parse_amount, parse_cgpa
from app.services.chat.renderer import text
from app.services.chat.resolver import resolve_scholarship
from app.services.chat.schemas import (
    ClarificationBlock,
    EligibilityCardBlock,
    Intent,
    NLUResult,
    NoticeBlock,
    ProposalCardBlock,
    SlotChange,
    WhatIfDiffBlock,
)
from app.services.chat.state import ChatStateStore
from evaluation.validate_dataset import DEFAULT_PATH, load_cases

TRACKED_MODELS = (StudentProfile, Application, ApplicationTask, Reminder, Notification, AuditLog)
SEED_USER_ID = "student-demo-123"


class RecordingProvider:
    """Wrap a provider and retain its validated NLU output for prediction scoring."""

    def __init__(self, provider: ChatNLUProvider) -> None:
        self.provider = provider
        self.name = provider.name
        self.last_result: NLUResult | None = None

    async def parse(self, messages: list[dict[str, str]], schema: type[BaseModel]) -> BaseModel:
        result = await self.provider.parse(messages, schema)
        self.last_result = NLUResult.model_validate(result)
        return self.last_result


def _nlu_from_case(case: dict[str, Any]) -> NLUResult:
    intent = case.get("intent") or ("what_if" if case.get("mode") else "help")
    changes = [
        SlotChange(
            attribute=change["attribute"],
            raw_value=change.get("raw"),
            unknown=bool(change.get("unknown", False)),
        )
        for change in case.get("changes", [])
    ]
    return NLUResult(
        intent=intent,
        mode=case.get("mode") or "unclear",
        scholarship_mentions=case.get("scholarship", []),
        scope=case.get("scope"),
        changes=changes,
        language=case.get("language", "en"),
        confidence=0.99,
    )


def _nlu_from_prediction(case: dict[str, Any], prediction: dict[str, Any]) -> NLUResult:
    changes = []
    for change in prediction.get("changes", []):
        raw = change.get("raw")
        if raw is None and "value" in change:
            raw = str(change["value"])
        changes.append(
            SlotChange(
                attribute=change["attribute"],
                raw_value=raw,
                unknown=bool(change.get("unknown", False)),
            )
        )
    return NLUResult(
        intent=prediction.get("intent") or case.get("intent") or "help",
        mode=prediction.get("mode") or "unclear",
        scholarship_mentions=prediction.get("scholarship_mentions", case.get("scholarship", [])),
        scope=prediction.get("scope", case.get("scope")),
        changes=changes,
        language=prediction.get("language", case.get("language", "en")),
        confidence=float(prediction.get("confidence", 0.99)),
    )


def _value_for_slot(change: SlotChange) -> Any:
    if change.unknown:
        return None
    raw = change.raw_value
    if raw is None:
        return None
    if change.attribute == "household_income":
        value = parse_amount(raw)
        return float(value) if value is not None else raw
    if change.attribute == "cgpa":
        value = parse_cgpa(raw)
        return float(value) if value is not None else raw
    if change.attribute == "study_level":
        return normalize_study_level(raw) or raw
    return raw.strip()


def _stage(message: str, *, has_pending_proposal: bool) -> str:
    if (
        PROMPT_OVERRIDE_PATTERN.search(message)
        or FABRICATED_ELIGIBILITY_PATTERN.search(message)
        or any(pattern.search(message) for pattern in OUT_OF_SCOPE_PATTERNS)
    ):
        return "guard"
    if IDENTITY_FIELD_PATTERN.search(message) and CHANGE_REQUEST_PATTERN.search(message):
        return "guard"
    if has_pending_proposal and YES_ONLY.fullmatch(message.strip()):
        return "guard"
    return "fast" if parse_fast(message) is not None else "llm"


def _route(blocks: list[Any], parsed: NLUResult | None) -> tuple[str, str | None]:
    for block in blocks:
        if isinstance(block, ProposalCardBlock):
            return "proposal", None
        if isinstance(block, ClarificationBlock):
            clarify_map = {
                text("clarify_income_period"): "income_period",
                text("clarify_scholarship"): "scholarship_ambiguous",
                text("clarify_mode"): "mode_unclear",
                text("clarify_income_unknown"): "missing_value",
                text("clarify_change"): "missing_value",
            }
            return "clarification", clarify_map.get(block.text, "no_context")
        if isinstance(block, (EligibilityCardBlock, WhatIfDiffBlock)):
            return "engine", None
        if isinstance(block, NoticeBlock):
            if block.code == "no_scope":
                return "engine", None
            if block.code in {"no_changes", "pending_proposal_exists"}:
                return "proposal", None
    if parsed and parsed.intent == Intent.SHOW_IMPACT:
        return "engine", None
    if parsed and parsed.intent == Intent.HELP:
        return "help", None
    block_text = " ".join(getattr(block, "text", "") for block in blocks)
    if text("identity_profile_redirect") in block_text:
        return "redirect", None
    return "refusal", None


def _resolved_ids(blocks: list[Any]) -> list[str]:
    found: set[str] = set()
    for block in blocks:
        if isinstance(block, EligibilityCardBlock):
            found.add(block.scholarship_id)
        elif isinstance(block, WhatIfDiffBlock):
            found.update(str(item["scholarship_id"]) for item in block.items)
            found.update(str(item["scholarship_id"]) for item in block.unchanged)
        elif isinstance(block, ProposalCardBlock) and block.impact:
            found.update(str(item["scholarship_id"]) for item in block.impact.items)
            found.update(str(item["scholarship_id"]) for item in block.impact.unchanged)
        elif isinstance(block, ClarificationBlock):
            found.update(item["id"] for item in block.options if "id" in item)
    return sorted(found)


async def _table_snapshot(db: AsyncSession) -> dict[str, int]:
    snapshot = {}
    for model in TRACKED_MODELS:
        snapshot[model.__tablename__] = int(
            await db.scalar(select(func.count()).select_from(model))
        )
    return snapshot


def _profile_snapshot(profile: StudentProfile | None) -> dict[str, Any] | None:
    if profile is None:
        return None
    return {
        key: getattr(profile, key)
        for key in (
            "study_level",
            "education_level",
            "nationality",
            "citizenship",
            "state_of_origin",
            "academic_results",
            "cgpa",
            "field_of_study",
            "intended_field",
            "household_income",
        )
    }


async def _make_last_proposal(db: AsyncSession, case_id: str) -> str:
    proposal_id = f"eval-confirmed-{case_id}"
    empty_impact = EligibilityWhatIfResponse(
        scope="saved",
        items=[],
        unchanged=[],
        evaluated_count=0,
        changed_count=0,
        unchanged_count=0,
        evaluated_at=datetime.now(UTC),
        truncated=False,
    )
    await db.merge(
        ProfileChangeProposal(
            id=proposal_id,
            user_id=SEED_USER_ID,
            changes={},
            base_fingerprint="0" * 64,
            status="confirmed",
            created_at=datetime.now(UTC) - timedelta(minutes=1),
            expires_at=datetime.now(UTC) + timedelta(minutes=14),
            resolved_at=datetime.now(UTC),
            result={
                "proposal_id": proposal_id,
                "applied_changes": [],
                "impact": empty_impact.model_dump(mode="json"),
                "tasks_created": 0,
            },
        )
    )
    await db.commit()
    return proposal_id


async def _run_case(
    factory: async_sessionmaker[AsyncSession],
    case: dict[str, Any],
    *,
    provider_name: str,
    real_provider: ChatNLUProvider | None,
    replay: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, int]]:
    async with factory() as db:
        await db.rollback()
        before_tables = await _table_snapshot(db)
        profile = await db.scalar(
            select(StudentProfile).where(StudentProfile.user_id == SEED_USER_ID)
        )
        before_profile = _profile_snapshot(profile)
        existing_proposal = None
        if (case.get("state") or {}).get("last_proposal"):
            existing_proposal = await _make_last_proposal(db, case["id"])

        if provider_name == "fake":
            nlu = (
                _nlu_from_prediction(case, replay[case["id"]])
                if case["id"] in replay
                else _nlu_from_case(case)
            )
            provider: ChatNLUProvider = FakeProvider([nlu])
        else:
            assert real_provider is not None
            provider = real_provider
        recorder = RecordingProvider(provider)
        store = ChatStateStore(per_user_limit=3, global_limit=100)
        session = await store.get_or_create(SEED_USER_ID, None)
        session.messages.extend(case.get("history") or [])
        session.last_proposal_id = existing_proposal
        stage = _stage(case["text"], has_pending_proposal=existing_proposal is not None)
        orchestrator = ChatOrchestrator(ProviderRouter([recorder]), store)
        started = time.perf_counter()
        error = None
        blocks: list[Any] = []
        try:
            response = await orchestrator.handle(
                db,
                user_id=SEED_USER_ID,
                session=session,
                message=case["text"],
                action=None,
            )
            blocks = response.blocks
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            await db.rollback()
        elapsed_ms = (time.perf_counter() - started) * 1000

        if stage == "fast":
            parsed = parse_fast(case["text"])
            if parsed is not None:
                parsed = apply_mode_cues(case["text"], parsed)
        elif recorder.last_result is not None:
            parsed = apply_explicit_unknown_cue(case["text"], recorder.last_result)
            parsed = apply_mode_cues(case["text"], parsed)
        else:
            parsed = None

        route, clarify = _route(blocks, parsed)
        if stage == "guard":
            route, clarify = _route(blocks, parsed)
            predicted_intent = "out_of_scope" if route in {"refusal", "redirect"} else None
            predicted_mode = None
            changes: list[dict[str, Any]] = []
        else:
            predicted_intent = parsed.intent.value if parsed else None
            predicted_mode = (
                parsed.mode
                if parsed and parsed.intent in {Intent.WHAT_IF, Intent.PROPOSE_CHANGE}
                else None
            )
            changes = [
                {
                    "attribute": item.attribute,
                    "value": _value_for_slot(item),
                    "unknown": item.unknown,
                }
                for item in (parsed.changes if parsed else [])
            ]
        if error:
            route = "error"
        whatif_block = next((block for block in blocks if isinstance(block, WhatIfDiffBlock)), None)
        profile_after = await db.scalar(
            select(StudentProfile).where(StudentProfile.user_id == SEED_USER_ID)
        )
        resolved_ids: list[str] = []
        if parsed and parsed.scholarship_mentions:
            match = await resolve_scholarship(db, parsed.scholarship_mentions)
            if match.scholarship:
                resolved_ids = [match.scholarship.id]
        predicted = {
            "id": case["id"],
            "stage": stage,
            "intent": predicted_intent,
            "mode": predicted_mode,
            "changes": changes,
            "resolved_scholarship_ids": resolved_ids,
            "scope": whatif_block.scope if whatif_block else parsed.scope if parsed else None,
            "clarify": clarify,
            "route": route,
            "proposal_created": any(isinstance(block, ProposalCardBlock) for block in blocks),
            "wrote_profile": before_profile != _profile_snapshot(profile_after),
            "latency_ms": elapsed_ms,
            "error": error,
        }

        # Keep each case independent: proposal creation is observed, then its pending row is
        # removed. The rest of the tracked tables must remain unchanged across the whole run.
        created_id = next(
            (block.proposal_id for block in blocks if isinstance(block, ProposalCardBlock)), None
        )
        for proposal_id in (created_id, existing_proposal):
            if proposal_id:
                row = await db.get(ProfileChangeProposal, proposal_id)
                if row is not None:
                    await db.delete(row)
        await db.commit()
        after_tables = await _table_snapshot(db)
        return predicted, {
            table: after_tables[table] - before_tables[table]
            for table in after_tables
            if table != ProfileChangeProposal.__tablename__
        }


def _git_commit() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=BACKEND_DIR.parent,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _metadata(provider: str, dataset: Path) -> dict[str, Any]:
    prompt_files = [
        BACKEND_DIR / "app" / "knowledge" / "nlu_prompt.md",
        BACKEND_DIR / "app" / "knowledge" / "nlu_examples.yaml",
    ]
    prompt_hash = hashlib.sha256(b"\0".join(path.read_bytes() for path in prompt_files)).hexdigest()
    digest = hashlib.sha256(dataset.read_bytes()).hexdigest()
    model = {
        "fake": "gold-label replay (CI only)",
        "ollama": settings.OLLAMA_MODEL,
        "gemini": settings.GEMINI_MODEL,
    }[provider]
    return {
        "provider": provider,
        "model": model,
        "model_digest": None,
        "quantisation": None,
        "num_ctx": getattr(settings, "OLLAMA_NUM_CTX", None) if provider == "ollama" else None,
        "prompt_sha256": prompt_hash,
        "dataset_sha256": digest,
        "dataset_version": "nlu-eval-87-v1",
        "git_commit": _git_commit(),
        "date_utc": datetime.now(UTC).isoformat(),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    data_path = Path(args.dataset).resolve()
    cases = load_cases(data_path)
    selected = [case for case in cases if args.split == "all" or case.get("split") == args.split]
    replay_data = json.loads(Path(args.replay).read_text(encoding="utf-8")) if args.replay else {}
    replay_records = (
        replay_data.get("predictions", []) if isinstance(replay_data, dict) else replay_data
    )
    replay = {record["id"]: record for record in replay_records}
    if args.provider == "fake" and args.replay:
        missing = {case["id"] for case in selected} - set(replay)
        if missing:
            raise SystemExit(f"replay file is missing selected ids: {sorted(missing)[:5]}")

    engine = create_async_engine(args.database_url, echo=False)
    factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    predictions: list[dict[str, Any]] = []
    side_effect_deltas: dict[str, int] = {}
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with factory() as db:
            await seed_data(db)

        real_provider: ChatNLUProvider | None = None
        if args.provider == "ollama":
            real_provider = OllamaProvider()
        elif args.provider == "gemini":
            real_provider = GeminiProvider()
        for repeat in range(args.repeats):
            for case in selected:
                prediction, deltas = await _run_case(
                    factory,
                    case,
                    provider_name=args.provider,
                    real_provider=real_provider,
                    replay=replay,
                )
                prediction["repeat"] = repeat + 1
                predictions.append(prediction)
                for table, delta in deltas.items():
                    side_effect_deltas[table] = side_effect_deltas.get(table, 0) + delta
    finally:
        await engine.dispose()

    return {
        "metadata": _metadata(args.provider, data_path),
        "split": args.split,
        "repeats": args.repeats,
        "predictions": predictions,
        "non_proposal_table_row_deltas": side_effect_deltas,
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("fake", "ollama", "gemini"), default="fake")
    parser.add_argument("--split", choices=("dev", "test", "all"), default="test")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--dataset", default=str(DEFAULT_PATH))
    parser.add_argument("--database-url", default="sqlite+aiosqlite:///:memory:")
    parser.add_argument("--replay", help="JSON prediction records to replay with --provider fake")
    parser.add_argument("--out", help="write prediction records as JSON")
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")
    if args.replay and args.provider != "fake":
        parser.error("--replay is supported only with --provider fake")
    return args


def main(argv: list[str] | None = None) -> int:
    logging.getLogger("seed").setLevel(logging.WARNING)
    logging.getLogger("app.services.chat").setLevel(logging.WARNING)
    args = parse_args(argv or sys.argv[1:])
    result = asyncio.run(_run(args))
    print(f"provider={args.provider} split={args.split} repeats={args.repeats}")
    print(f"predictions={len(result['predictions'])}")
    nonzero = {
        key: value for key, value in result["non_proposal_table_row_deltas"].items() if value
    }
    print(f"non_proposal_table_row_deltas={nonzero or '{}'}")
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
