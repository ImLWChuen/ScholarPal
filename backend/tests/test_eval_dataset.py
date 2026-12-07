"""CI test: the evaluation dataset stays valid. Pure; needs only PyYAML."""

from __future__ import annotations

import json
from pathlib import Path

from app.services.chat.nlu import parse_fast
from app.services.chat.orchestrator import (
    CHANGE_REQUEST_PATTERN,
    FABRICATED_ELIGIBILITY_PATTERN,
    IDENTITY_FIELD_PATTERN,
    OUT_OF_SCOPE_PATTERNS,
    PROMPT_OVERRIDE_PATTERN,
)
from evaluation.latency_bench import build_schedule, load_utterances
from evaluation.validate_dataset import load_cases, validate_cases, validate_coverage


def test_dataset_is_valid() -> None:
    cases = load_cases()
    assert validate_cases(cases) == []


def test_dataset_meets_size_and_language_targets() -> None:
    cases = load_cases()
    assert len(cases) >= 60
    assert {case["language"] for case in cases} == {"en", "ms", "mixed", "other"}
    assert sum(case["split"] == "test" for case in cases) >= len(cases) / 2


def test_validator_catches_ungrounded_values_and_inconsistent_routes() -> None:
    cases = [
        {
            "id": "x-1",
            "split": "test",
            "language": "en",
            "text": "What if my CGPA is 3.9?",
            "intent": "what_if",
            "mode": "hypothetical",
            "scholarship": [],
            "resolves_to": [],
            "changes": [{"attribute": "cgpa", "raw": "3.8", "value": 3.8}],
            "route": "proposal",
        }
    ]
    problems = " ".join(validate_cases(cases))
    assert "grounding" in problems
    assert "proposal route needs intent propose_change" in problems


def test_validator_catches_few_shot_leakage() -> None:
    cases = load_cases()
    leaked = cases[0]["text"].upper()
    problems = validate_cases(cases, fewshot_texts=[leaked])
    assert any("few-shot" in problem for problem in problems)


def test_coverage_check_flags_missing_categories() -> None:
    problems = validate_coverage([{"id": "a", "language": "en", "split": "test"}])
    assert any("need at least 60" in problem for problem in problems)


def test_fast_path_conforms_to_every_labelled_utterance_it_accepts() -> None:
    for case in load_cases():
        message = case["text"]
        guarded = (
            PROMPT_OVERRIDE_PATTERN.search(message)
            or FABRICATED_ELIGIBILITY_PATTERN.search(message)
            or any(pattern.search(message) for pattern in OUT_OF_SCOPE_PATTERNS)
            or (IDENTITY_FIELD_PATTERN.search(message) and CHANGE_REQUEST_PATTERN.search(message))
        )
        if guarded:
            continue
        parsed = parse_fast(message)
        if parsed is None:
            continue
        assert parsed.intent.value == case.get("intent"), case["id"]
        if case.get("mode") is not None:
            assert parsed.mode == case["mode"], case["id"]
        if case.get("scope") is not None:
            assert parsed.scope == case["scope"], case["id"]
        expected_changes = case.get("changes", [])
        assert [change.attribute for change in parsed.changes] == [
            change["attribute"] for change in expected_changes
        ], case["id"]
        assert [change.raw_value for change in parsed.changes] == [
            change.get("raw") for change in expected_changes
        ], case["id"]
        assert parsed.intent.value != "propose_change", case["id"]


def test_latency_schedule_balances_route_groups() -> None:
    groups = {"fast": ["f1", "f2"], "guard": ["g1"], "llm": ["l1", "l2"]}
    schedule = build_schedule(groups, user_index=0, requests=12)
    assert [group for group, _ in schedule].count("fast") == 4
    assert [group for group, _ in schedule].count("guard") == 4
    assert [group for group, _ in schedule].count("llm") == 4


def test_latency_benchmark_uses_only_requested_split(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset.yaml"
    dataset.write_text(
        "cases:\n"
        "  - {id: test-1, split: test, text: test utterance}\n"
        "  - {id: dev-1, split: dev, text: dev utterance}\n",
        encoding="utf-8",
    )
    stages = tmp_path / "stages.json"
    stages.write_text(
        json.dumps(
            {
                "predictions": [
                    {"id": "test-1", "stage": "llm"},
                    {"id": "dev-1", "stage": "fast"},
                ]
            }
        ),
        encoding="utf-8",
    )
    assert load_utterances(dataset, stages, split="test") == {"llm": ["test utterance"]}
