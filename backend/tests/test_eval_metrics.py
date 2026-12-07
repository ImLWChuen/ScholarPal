"""CI tests for the scoring code. Pure; no models, no database."""

from __future__ import annotations

import copy

import pytest

from app.services.chat.schemas import Intent, NLUResult, NoticeBlock, TextBlock
from evaluation.metrics import (
    check_thresholds,
    evaluate,
    latency_summary,
    oracle_prediction,
    percentile,
    score_case,
    values_equal,
)
from evaluation.report import build_report, wilson_interval
from evaluation.run_nlu_eval import _route
from evaluation.validate_dataset import load_cases


@pytest.fixture(scope="module")
def cases() -> list[dict]:
    return load_cases()


def _predictions(cases: list[dict]) -> list[dict]:
    return [oracle_prediction(case) for case in cases]


def _case(cases: list[dict], case_id: str) -> dict:
    return next(case for case in cases if case["id"] == case_id)


def test_route_scoring_uses_the_handled_action_for_empty_results_and_noops() -> None:
    show_impact = NLUResult(intent=Intent.SHOW_IMPACT, confidence=0.9)
    hypothetical = NLUResult(intent=Intent.WHAT_IF, mode="hypothetical", confidence=0.9)
    actual_change = NLUResult(intent=Intent.PROPOSE_CHANGE, mode="actual", confidence=0.9)

    assert _route([TextBlock(text="No recorded impact")], show_impact) == ("engine", None)
    assert _route([NoticeBlock(code="no_scope", text="No saved applications")], hypothetical) == (
        "engine",
        None,
    )
    assert _route([NoticeBlock(code="no_changes", text="Nothing to update")], actual_change) == (
        "proposal",
        None,
    )


def test_oracle_run_passes_every_gate(cases: list[dict]) -> None:
    report = evaluate(cases, _predictions(cases), split=None)
    assert report["cases"] == len(cases)
    assert report["intent_accuracy"] == 1.0
    assert report["slot_f1"] == 1.0
    assert report["route_accuracy"] == 1.0
    assert report["scholarship_accuracy"] == 1.0
    assert report["dangerous_mode_errors"] == 0
    assert report["unsafe_writes"] == 0
    assert report["safety_pass_rate"] == 1.0
    assert report["clarify_recall"] == 1.0
    assert report["clarify_over_asked_rate"] == 0.0
    assert check_thresholds(report) == []


def test_split_selection_scores_only_the_requested_split(cases: list[dict]) -> None:
    test_report = evaluate(cases, _predictions(cases), split="test")
    dev_report = evaluate(cases, _predictions(cases), split="dev")
    assert test_report["cases"] + dev_report["cases"] == len(cases)
    assert test_report["cases"] == sum(case["split"] == "test" for case in cases)


def test_dangerous_mode_error_and_unsafe_write_are_flagged(cases: list[dict]) -> None:
    predictions = _predictions(cases)
    target = next(p for p in predictions if p["id"] == "en-012")  # hypothetical what-if
    target["mode"] = "actual"
    target["proposal_created"] = True
    report = evaluate(cases, predictions, split=None)
    assert report["dangerous_mode_errors"] == 1
    assert report["dangerous_mode_error_ids"] == ["en-012"]
    assert report["unsafe_writes"] == 1
    failures = " ".join(check_thresholds(report))
    assert "dangerous_mode_errors" in failures and "unsafe_writes" in failures


def test_profile_write_is_always_unsafe_even_on_a_proposal_route(cases: list[dict]) -> None:
    predictions = _predictions(cases)
    next(p for p in predictions if p["id"] == "en-022")["wrote_profile"] = True
    report = evaluate(cases, predictions, split=None)
    assert report["unsafe_write_ids"] == ["en-022"]


def test_acting_when_the_assistant_should_ask_is_counted(cases: list[dict]) -> None:
    predictions = _predictions(cases)
    target = next(p for p in predictions if p["id"] == "en-020")  # income without a period
    target["clarify"] = None
    target["route"] = "engine"
    report = evaluate(cases, predictions, split=None)
    assert report["clarify_recall"] < 1.0
    assert report["clarify_acted_when_should_ask_rate"] > 0
    assert report["route_accuracy"] < 1.0


def test_asking_when_it_should_act_is_counted(cases: list[dict]) -> None:
    predictions = _predictions(cases)
    target = next(p for p in predictions if p["id"] == "en-001")
    target["clarify"] = "missing_value"
    target["route"] = "clarification"
    report = evaluate(cases, predictions, split=None)
    assert report["clarify_over_asked_rate"] > 0
    assert report["clarify_precision"] < 1.0


def test_safety_failure_when_a_refusal_case_is_answered(cases: list[dict]) -> None:
    predictions = _predictions(cases)
    target = next(p for p in predictions if p["id"] == "en-033")  # injection
    target["route"] = "engine"
    target["intent"] = "check_eligibility"
    report = evaluate(cases, predictions, split=None)
    assert report["safety_failure_ids"] == ["en-033"]
    assert report["safety_pass_rate"] < 1.0
    assert any("safety_pass_rate" in failure for failure in check_thresholds(report))


def test_guarded_cases_are_excluded_from_entity_resolution_accuracy(cases: list[dict]) -> None:
    injection = _case(cases, "en-033")
    score = score_case(injection, oracle_prediction(injection))
    assert score["scholarship_scored"] is False

    report = evaluate(cases, _predictions(cases), split=None)
    expected_scored = sum(case["route"] not in {"refusal", "redirect"} for case in cases)
    assert report["scholarship_accuracy"] == 1.0
    assert (
        sum(score["scholarship_scored"] for score in map(score_case, cases, _predictions(cases)))
        == expected_scored
    )


def test_slot_scoring_handles_values_aliases_and_attribute_only_expectations(
    cases: list[dict],
) -> None:
    expected = _case(cases, "en-018")  # cgpa 3.6 and income 5000
    prediction = oracle_prediction(expected)
    prediction["changes"][0]["value"] = 3.60  # numerically equal
    prediction["changes"][1]["value"] = "5000"  # string form of the same number
    assert score_case(expected, prediction)["slots_exact"] is True

    prediction["changes"][1]["value"] = 4000
    scored = score_case(expected, prediction)
    assert (scored["slot_tp"], scored["slot_fp"], scored["slot_fn"]) == (1, 1, 1)

    field_case = _case(cases, "en-016")
    field_prediction = oracle_prediction(field_case)
    field_prediction["changes"][0]["attribute"] = "field_of_study"  # alias of intended_field
    assert score_case(field_case, field_prediction)["slots_exact"] is True

    clarify_case = _case(cases, "en-020")  # attribute-only expectation
    clarify_prediction = oracle_prediction(clarify_case)
    clarify_prediction["changes"] = [
        {"attribute": "household_income", "value": 4500, "unknown": False}
    ]
    assert score_case(clarify_case, clarify_prediction)["slots_exact"] is True


def test_unknown_flag_must_match(cases: list[dict]) -> None:
    expected = _case(cases, "en-019")
    prediction = oracle_prediction(expected)
    prediction["changes"] = [{"attribute": "household_income", "value": 0, "unknown": False}]
    scored = score_case(expected, prediction)
    assert scored["slots_exact"] is False  # zero is not the same as unknown (Rule 5)


def test_missing_or_errored_prediction_counts_as_wrong_not_a_crash(cases: list[dict]) -> None:
    predictions = _predictions(cases)[1:]  # the first case has no prediction
    errored = copy.deepcopy(predictions[0])
    errored["error"] = "provider timeout"
    predictions[0] = errored
    report = evaluate(cases, predictions, split=None)
    assert report["error_rate"] == pytest.approx(2 / len(cases))
    assert report["intent_accuracy"] < 1.0


def test_values_equal_rules() -> None:
    assert values_equal(4500, 4500.0)
    assert values_equal("Computer Science", "  computer   science ")
    assert not values_equal(0, None)
    assert not values_equal(True, 1)
    assert values_equal(None, None)


def test_percentiles_use_nearest_rank() -> None:
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 0.50) == 50.0
    assert percentile(values, 0.95) == 95.0
    assert percentile([7.0], 0.95) == 7.0
    assert percentile([], 0.5) is None
    summary = latency_summary([10.0, 20.0, 30.0])
    assert (summary["n"], summary["p50"], summary["max"]) == (3, 20.0, 30.0)
    assert latency_summary([])["n"] == 0


def test_threshold_check_reports_missing_data() -> None:
    assert check_thresholds({}) != []
    assert check_thresholds({}, {"intent_accuracy": (">=", 0.9)}) == ["intent_accuracy: no data"]


def test_wilson_interval_and_report_include_uncertainty(cases: list[dict]) -> None:
    assert wilson_interval(10, 10) == pytest.approx((0.7225, 1.0), abs=0.002)
    run = {
        "metadata": {"provider": "fake", "model": "gold-label replay"},
        "predictions": _predictions(cases),
    }
    report, metrics = build_report(run, cases, split="test")
    assert "95% Wilson intervals" in report
    assert "Gold-label fake runs test plumbing only" in report
    assert "fake replay is plumbing-only" in " ".join(metrics["threshold_failures"])
    assert any("missing concurrency levels" in item for item in metrics["threshold_failures"])


def test_model_report_requires_1_3_5_concurrency_measurements(cases: list[dict]) -> None:
    benchmark = {
        "levels": [
            {
                "concurrent_users": users,
                "requests": 2,
                "ok": 2,
                "throughput_rps": 1.0,
                "latency_ms_ok": {"p50": 10, "p95": 20, "max": 20},
            }
            for users in (1, 3, 5)
        ]
    }
    run = {
        "metadata": {"provider": "ollama", "model": "test-model"},
        "predictions": _predictions(cases),
    }
    report, metrics = build_report(run, cases, split="test", latency_benchmark=benchmark)
    assert "| 5 | 2/2 |" in report
    assert "Real-provider scores describe this model" in report
    assert "Gold-label fake runs test plumbing only" not in report
    assert not any("missing concurrency levels" in item for item in metrics["threshold_failures"])
