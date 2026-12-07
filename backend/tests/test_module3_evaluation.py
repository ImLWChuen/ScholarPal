"""Integrity and offline benchmark checks for the Module 3 held-out fixtures."""

import importlib
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.clients.llm.client import LLMExtractionError
from app.domain.extraction_review.schemas import ExtractedRequirement
from app.services.source_excerpt import locate_excerpt

EVALUATION = Path(__file__).resolve().parents[2] / "evaluation"


@pytest.fixture
def runners(monkeypatch):
    monkeypatch.syspath_prepend(str(EVALUATION))
    return (
        importlib.import_module("run_evidence_benchmark"),
        importlib.import_module("run_extraction_benchmark"),
    )


def test_evidence_fixture_integrity(runners):
    evidence, _ = runners
    rows = evidence.load_evidence_dataset()
    assert len(rows) == 66
    assert len({r["id"] for r in rows}) == 66
    assert Counter(r["expected_label"] for r in rows) == dict.fromkeys(evidence.LABELS, 22)
    assert sum(r["language"] in {"ms", "mixed"} for r in rows) >= 12
    for row in rows:
        assert row["is_historical_or_simulated"] is True and row["split"] == "held_out"
        assert row["language"] in {"en", "ms", "mixed"}
        assert row["provider"] and row["programme_scope"] and row["notes"]
        requirement = ExtractedRequirement.model_validate(row["requirement"])
        location = locate_excerpt(row["snapshot"], requirement.source_excerpt)
        assert location["status"] == row["expected_locator_status"], row["id"]


def test_extraction_fixture_integrity(runners):
    _, extraction = runners
    rows = extraction.load_extraction_dataset()
    assert len(rows) == len({r["id"] for r in rows}) == 24
    assert sum(r["language"] in {"ms", "mixed"} for r in rows) >= 6
    for field in ("deadline", "application_cycle"):
        assert sum(r["expected"][field] is None for r in rows) >= 4
    assert sum(r["expected"]["coverage_details"]["currency"] is None for r in rows) >= 4
    assert sum(any(q["is_subjective"] for q in r["expected"]["requirements"]) for r in rows) >= 4
    for row in rows:
        assert row["is_historical_or_simulated"] is True and row["split"] == "held_out"
        assert row["language"] in {"en", "ms", "mixed"}
        assert row["notes"] and row["source_url"].startswith("https://example.scholarpal.test/")
        expected = extraction.as_extraction(row["expected"])
        assert expected.provider == row["provider"]
        for req in expected.requirements:
            if req.source_excerpt is not None:
                loc = locate_excerpt(row["cleaned_snapshot"], req.source_excerpt)
                assert loc["status"] == "located", row["id"]


async def test_evidence_baseline(runners, tmp_path):
    evidence, _ = runners
    report = await evidence.run_benchmark(output_dir=tmp_path)
    (result,) = report["providers"]
    assert result["provider"] == "deterministic_only"
    assert sum(map(sum, result["confusion_matrix"])) == report["count"] == 66
    assert result["false_support_rate"] == 0.0
    assert result["locator_accuracy"] == 1.0
    assert result["estimated_cost_usd"] == 0.0
    for case in result["cases"]:
        if case["category"] == "numeric_swap":
            assert case["predicted_label"] == "contradicted", case["id"]
        if case["category"] == "missing_excerpt":
            assert case["predicted_label"] == "unclear"
            assert case["layer"] == "layer1_locator"
        assert not case["missing_qualifiers"], case["id"]
    assert (
        json.loads((tmp_path / "evidence_benchmark_baseline.json").read_text(encoding="utf-8"))
        == report
    )
    assert "Gold / Predicted" in (tmp_path / "evidence_benchmark_baseline.md").read_text(
        encoding="utf-8"
    )


async def test_extraction_baseline_and_imperfect_prediction(runners, tmp_path):
    _, extraction = runners
    report = await extraction.run_extraction_benchmark(output_dir=tmp_path)
    assert report["count"] == 24
    for key, value in report.items():
        if key.endswith("_rate") or key in {
            "requirement_f1",
            "requirement_precision",
            "requirement_recall",
            "document_recall",
        }:
            assert value == 1.0, key

    async def predict(row):
        output = deepcopy(row["expected"])
        if row["id"] == "ext-001":
            output["deadline"] = "2030-01-01"
            output["requirements"][0].update(value=99, source_excerpt="Fabricated hostel deposit.")
        return output

    imperfect = await extraction.run_extraction_benchmark(
        output_dir=tmp_path, report_name="imperfect", predictor=predict
    )
    assert imperfect["schema_valid_rate"] == 1.0
    assert imperfect["null_deadline_preserved_rate"] == pytest.approx(5 / 6)
    assert imperfect["quote_grounding_rate"] == pytest.approx(23 / 24)
    assert imperfect["requirement_f1"] == pytest.approx(23 / 24)
    assert json.loads((tmp_path / "imperfect.json").read_text(encoding="utf-8")) == imperfect
    assert "Quote grounding rate" in (tmp_path / "imperfect.md").read_text(encoding="utf-8")


async def test_live_extraction_uses_snapshot_and_counts_provider_failure(runners, monkeypatch):
    _, extraction = runners
    rows = extraction.load_extraction_dataset()[:2]
    extract_structured = AsyncMock(
        side_effect=[
            LLMExtractionError("unavailable"),
            extraction.as_extraction(rows[1]["expected"]),
        ]
    )
    monkeypatch.setattr(
        extraction, "LLMClient", lambda: SimpleNamespace(extract_structured=extract_structured)
    )
    result = await extraction.evaluate_extraction_dataset(rows, mode="live_llm")
    assert result["schema_valid_rate"] == 0.5
    assert result["null_deadline_preserved_rate"] == 0.5
    assert result["cases"][0]["error"] == "LLMExtractionError"
    assert [call.args[0] for call in extract_structured.await_args_list] == [
        row["cleaned_snapshot"] for row in rows
    ]
