"""Measure structured scholarship extraction on labelled held-out source texts."""

import argparse
import asyncio
import hashlib
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parent / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from run_evidence_benchmark import (  # noqa: E402
    DEFAULT_OUTPUT,
    f1_score,
    latency_summary,
    load_jsonl,
    positive_int,
    ratio,
    write_reports,
)

from app.clients.llm.client import LLMClient, LLMExtractionError  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.domain.extraction_review.schemas import StructuredScholarshipExtraction  # noqa: E402
from app.services.deterministic_extractor import (  # noqa: E402
    extract_structured_deterministically,
)
from app.services.hybrid_extractor import extract_structured_hybrid  # noqa: E402
from app.services.source_excerpt import locate_excerpt  # noqa: E402

DEFAULT_DATASET = ROOT / "datasets" / "extraction_texts_20.jsonl"
MODES = ("mock_perfect", "live_llm", "deterministic", "improved_llm", "hybrid")


def as_extraction(value):
    if isinstance(value, dict) and "coverage_details" in value:
        value = dict(value)
        value["coverage"] = value.pop("coverage_details")
    return StructuredScholarshipExtraction.model_validate(value)


def load_extraction_dataset(path=DEFAULT_DATASET):
    rows = load_jsonl(path)
    for row in rows:
        as_extraction(row["expected"])
    return rows


def normalized_text(value):
    return None if value is None else " ".join(value.casefold().split())


def normalized_value(value):
    if isinstance(value, str):
        return normalized_text(value)
    if isinstance(value, dict):
        return tuple(sorted((key, normalized_value(item)) for key, item in value.items()))
    if isinstance(value, list):
        return tuple(sorted(normalized_text(item) for item in value))
    if isinstance(value, bool):
        return ("bool", value)
    return value


def requirement_counts(extraction):
    return Counter(
        (req.type, req.operator, normalized_value(req.value)) for req in extraction.requirements
    )


def score_extraction(row, prediction):
    expected = as_extraction(row["expected"])
    try:
        actual = as_extraction(prediction)
    except ValidationError:
        actual = None
    valid = actual is not None
    expected_rules = requirement_counts(expected)
    actual_rules = requirement_counts(actual) if valid else Counter()
    expected_docs = {normalized_text(doc.name) for doc in expected.required_documents}
    actual_docs = (
        {normalized_text(doc.name) for doc in actual.required_documents} if valid else set()
    )
    deadline = actual.deadline.date() if valid and actual.deadline else None
    expected_deadline = expected.deadline.date() if expected.deadline else None
    currency = actual.coverage.currency if valid and actual.coverage else None
    expected_currency = expected.coverage.currency if expected.coverage else None
    quotes = [req.source_excerpt for req in actual.requirements] if valid else []
    warnings = actual.extraction_warnings if valid else []
    is_single_doc = "<<<SOURCE_DOC " not in row["cleaned_snapshot"]
    fabricated_cross_source = is_single_doc and any(
        w.code == "CROSS_SOURCE_CONFLICT" for w in warnings
    )
    unmatched_predictions = []
    missed_requirements = []
    if valid:
        rem_exp = Counter(expected_rules)
        for req in actual.requirements:
            sig = (req.type, req.operator, normalized_value(req.value))
            if rem_exp[sig] > 0:
                rem_exp[sig] -= 1
            else:
                unmatched_predictions.append(
                    {
                        "type": req.type.value,
                        "operator": req.operator.value,
                        "value": req.value,
                        "is_mandatory": req.is_mandatory,
                        "is_subjective": req.is_subjective,
                        "study_level_scope": req.study_level_scope,
                        "source_excerpt": req.source_excerpt,
                    }
                )
        rem_act = Counter(actual_rules)
        for req in expected.requirements:
            sig = (req.type, req.operator, normalized_value(req.value))
            if rem_act[sig] > 0:
                rem_act[sig] -= 1
            else:
                missed_requirements.append(
                    {
                        "type": req.type.value,
                        "operator": req.operator.value,
                        "value": req.value,
                        "source_excerpt": req.source_excerpt,
                    }
                )
    else:
        for req in expected.requirements:
            missed_requirements.append(
                {
                    "type": req.type.value,
                    "operator": req.operator.value,
                    "value": req.value,
                    "source_excerpt": req.source_excerpt,
                }
            )
    return {
        "id": row["id"],
        "schema_valid": valid,
        "title_match": valid and normalized_text(actual.title) == normalized_text(expected.title),
        "description_match": valid
        and normalized_text(actual.description) == normalized_text(expected.description),
        "provider_match": valid
        and normalized_text(actual.provider) == normalized_text(expected.provider),
        "cycle_match": valid and actual.application_cycle == expected.application_cycle,
        "deadline_match": valid and deadline == expected_deadline,
        "currency_match": valid and normalized_text(currency) == normalized_text(expected_currency),
        "expected_null_deadline": expected_deadline is None,
        "expected_null_cycle": expected.application_cycle is None,
        "expected_null_currency": expected_currency is None,
        "fabricated_cross_source_warning": fabricated_cross_source,
        "matched_requirements": (expected_rules & actual_rules).total(),
        "expected_requirements": expected_rules.total(),
        "predicted_requirements": actual_rules.total(),
        "grounded_quotes": sum(
            locate_excerpt(row["cleaned_snapshot"], quote)["status"] == "located"
            for quote in quotes
        ),
        "predicted_quotes": len(quotes),
        "matched_documents": len(expected_docs & actual_docs),
        "expected_documents": len(expected_docs),
        "unmatched_predictions": unmatched_predictions,
        "missed_requirements": missed_requirements,
    }


async def evaluate_extraction_dataset(
    rows,
    *,
    mode="mock_perfect",
    predictor=None,
    llm_client=None,
    use_source_provider=False,
):
    if mode not in MODES:
        raise ValueError(f"Unknown extraction mode: {mode}")
    if predictor is None:
        if mode == "mock_perfect":

            async def predictor(row):
                return row["expected"]
        elif mode == "deterministic":

            async def predictor(row):
                return extract_structured_deterministically(
                    row["cleaned_snapshot"],
                    default_provider=row.get("provider") if use_source_provider else None,
                )
        elif mode == "improved_llm":
            client = llm_client or LLMClient()

            async def predictor(row):
                return await client.extract_scholarship(row["cleaned_snapshot"])
        elif mode == "hybrid":
            client = llm_client or LLMClient()

            async def predictor(row):
                return await extract_structured_hybrid(
                    row["cleaned_snapshot"],
                    llm_client=client,
                    default_provider=row.get("provider") if use_source_provider else None,
                    fallback_on_llm_error=False,
                    use_focused_schema=True,
                )
        else:
            client = llm_client or LLMClient()

            async def predictor(row):
                return await client.extract_structured(
                    row["cleaned_snapshot"], StructuredScholarshipExtraction
                )

    results = []
    latencies = []
    timeout_error_count = 0
    for row in rows:
        started = perf_counter()
        error = None
        error_detail = None
        is_timeout = False
        try:
            prediction = await predictor(row)
        except (LLMExtractionError, ValidationError) as exc:
            prediction = None
            error = type(exc).__name__
            error_detail = str(exc)
            cause = exc.__cause__
            cause_text = f"{type(cause).__name__}: {cause}" if cause is not None else ""
            combined_err = f"{error_detail} {cause_text}".lower()
            is_timeout = "timeout" in combined_err or "timed out" in combined_err
            if is_timeout:
                timeout_error_count += 1
        latencies.append((perf_counter() - started) * 1000)
        case = score_extraction(row, prediction)
        case["error"] = error or (None if case["schema_valid"] else "InvalidSchema")
        case["error_detail"] = error_detail
        case["is_timeout"] = is_timeout
        results.append(case)

    def total(key):
        return sum(case[key] for case in results)

    def null_preserved(field):
        subset = [case for case in results if case[f"expected_null_{field}"]]
        return ratio(sum(case[f"{field}_match"] for case in subset), len(subset))

    def explicit_matched(field):
        subset = [case for case in results if not case[f"expected_null_{field}"]]
        return ratio(sum(case[f"{field}_match"] for case in subset), len(subset))

    count = len(results)
    precision = ratio(total("matched_requirements"), total("predicted_requirements"))
    recall = ratio(total("matched_requirements"), total("expected_requirements"))
    error_count = sum(1 for case in results if case["error"] is not None)
    schema_mode_map = {
        "mock_perfect": "gold_replay",
        "deterministic": "deterministic",
        "live_llm": "full",
        "improved_llm": "focused_single_doc",
        "hybrid": "focused_single_doc",
    }
    llm_config = None
    if llm_client is not None and isinstance(llm_client, LLMClient):
        llm_config = {
            "provider": "ollama"
            if (not llm_client.api_key and llm_client.ollama_fallback_enabled)
            else "gemini",
            "model": (
                llm_client.ollama_model
                if (not llm_client.api_key and llm_client.ollama_fallback_enabled)
                else llm_client.model
            ),
            "timeout_seconds": llm_client.timeout_seconds,
            "max_retries": llm_client.max_retries,
            "ollama_fallback_enabled": llm_client.ollama_fallback_enabled,
        }
    deterministic_fallback_enabled = False
    if llm_config and llm_config["provider"] == "ollama":
        provider_fallback_enabled = False
        provider_fallback_status = "not_applicable_ollama_primary"
    elif llm_config and llm_config["provider"] == "gemini":
        provider_fallback_enabled = bool(llm_config["ollama_fallback_enabled"])
        provider_fallback_status = "enabled_unobserved" if provider_fallback_enabled else "disabled"
    else:
        provider_fallback_enabled = False
        provider_fallback_status = "not_applicable"

    fallback = {
        "deterministic_fallback_enabled": deterministic_fallback_enabled,
        "deterministic_fallback_events": None,
        "deterministic_fallback_status": ("disabled" if mode == "hybrid" else "not_applicable"),
        "provider_fallback_enabled": provider_fallback_enabled,
        "provider_fallback_events": None,
        "provider_fallback_status": provider_fallback_status,
    }
    return {
        "mode": mode,
        "schema_mode": schema_mode_map[mode],
        "use_source_provider": bool(use_source_provider),
        "deterministic_fallback_enabled": deterministic_fallback_enabled,
        "fallback": fallback,
        "error_count": error_count,
        "timeout_error_count": timeout_error_count,
        "llm_config": llm_config,
        "count": count,
        "cases": results,
        "schema_valid_rate": ratio(total("schema_valid"), count),
        "title_match_rate": ratio(total("title_match"), count),
        "description_match_rate": ratio(total("description_match"), count),
        "provider_match_rate": ratio(total("provider_match"), count),
        "cycle_exact_match_rate": ratio(total("cycle_match"), count),
        "deadline_date_match_rate": ratio(total("deadline_match"), count),
        "currency_match_rate": ratio(total("currency_match"), count),
        "explicit_cycle_match_rate": explicit_matched("cycle"),
        "explicit_deadline_match_rate": explicit_matched("deadline"),
        "explicit_currency_match_rate": explicit_matched("currency"),
        "null_deadline_preserved_rate": null_preserved("deadline"),
        "null_cycle_preserved_rate": null_preserved("cycle"),
        "null_currency_preserved_rate": null_preserved("currency"),
        "quote_grounding_rate": ratio(total("grounded_quotes"), total("predicted_quotes")),
        "requirement_precision": precision,
        "requirement_recall": recall,
        "requirement_f1": f1_score(precision, recall),
        "document_recall": ratio(total("matched_documents"), total("expected_documents")),
        "fabricated_cross_source_warnings": total("fabricated_cross_source_warning"),
        "matched_requirements_total": total("matched_requirements"),
        "predicted_requirements_total": total("predicted_requirements"),
        "expected_requirements_total": total("expected_requirements"),
        "latency_ms": latency_summary(latencies),
    }


def render_extraction_markdown(report):
    lines = [
        "# Scholarship extraction benchmark",
        "",
        f"Mode: `{report['mode']}` · Cases: {report['count']} · "
        f"Dataset SHA-256: `{report['dataset_sha256']}`",
        "",
    ]
    if report["mode"] == "mock_perfect":
        lines.extend(
            ["The mock predictor replays gold annotations to verify the scoring harness.", ""]
        )
    lines.extend(["| Metric | Result |", "|---|---:|"])
    lines.extend(
        f"| {key.replace('_', ' ').capitalize()} | {value:.2%} |"
        for key, value in report.items()
        if isinstance(value, float)
    )
    for key in (
        "matched_requirements_total",
        "predicted_requirements_total",
        "expected_requirements_total",
        "fabricated_cross_source_warnings",
        "error_count",
        "timeout_error_count",
    ):
        if key in report:
            lines.append(f"| {key.replace('_', ' ').capitalize()} | {report[key]} |")
    if report.get("fallback"):
        fb = report["fallback"]
        det_label = (
            "Disabled (`fallback_on_llm_error=False`; not applicable)"
            if fb.get("deterministic_fallback_status") == "disabled"
            else (
                f"Enabled (observed: {fb['deterministic_fallback_events']})"
                if fb.get("deterministic_fallback_enabled")
                else "Not applicable"
            )
        )
        prov_status = fb.get("provider_fallback_status")
        prov_label_map = {
            "not_applicable_ollama_primary": "Not active (local Ollama primary)",
            "enabled_unobserved": "Enabled (events not independently observed)",
            "disabled": "Disabled",
            "not_applicable": "Not applicable",
        }
        prov_label = prov_label_map.get(prov_status, str(prov_status))
        lines.append(f"| Deterministic fallback | {det_label} |")
        lines.append(f"| Gemini-to-Ollama provider fallback | {prov_label} |")
    if report.get("llm_config"):
        cfg = report["llm_config"]
        lines.append(f"| LLM provider / model | `{cfg['provider']}` / `{cfg['model']}` |")
        lines.append(f"| Timeout (s) | {cfg['timeout_seconds']} |")
        lines.append(f"| Schema mode | `{report.get('schema_mode')}` |")
    lines.extend(
        f"| Latency {key} (ms) | {value:.2f} |" for key, value in report["latency_ms"].items()
    )
    errors = [
        f"- {case['id']}: {case['error']}"
        + (f" ({case['error_detail']})" if case.get("error_detail") else "")
        for case in report["cases"]
        if case["error"]
    ]
    if errors:
        lines.extend(["", "## Failed predictions", "", *errors])
    return "\n".join(lines) + "\n"


async def run_extraction_benchmark(
    dataset=DEFAULT_DATASET,
    mode="mock_perfect",
    output_dir=DEFAULT_OUTPUT,
    report_name="extraction_benchmark_baseline",
    limit=None,
    *,
    predictor=None,
    llm_client=None,
    use_source_provider=False,
):
    rows = load_extraction_dataset(dataset)[:limit]
    report = await evaluate_extraction_dataset(
        rows,
        mode=mode,
        predictor=predictor,
        llm_client=llm_client,
        use_source_provider=use_source_provider,
    )
    report["dataset"] = Path(dataset).name
    report["dataset_sha256"] = hashlib.sha256(Path(dataset).read_bytes()).hexdigest()
    write_reports(output_dir, report_name, report, render_extraction_markdown(report))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--mode", choices=MODES, default="mock_perfect")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report-name", default="extraction_benchmark_baseline")
    parser.add_argument("--limit", type=positive_int)
    parser.add_argument("--use-source-provider", action="store_true")
    parser.add_argument("--ollama-only", action="store_true")
    parser.add_argument("--ollama-model", default=None)
    parser.add_argument("--ollama-base-url", default="http://localhost:11434")
    parser.add_argument("--timeout-seconds", type=float, default=None)
    args = parser.parse_args(argv)
    llm_client = None
    if args.ollama_only:
        llm_client = LLMClient(
            api_key="",
            ollama_fallback_enabled=True,
            ollama_base_url=args.ollama_base_url,
            ollama_model=args.ollama_model or "qwen2.5:7b-instruct",
            timeout_seconds=(
                args.timeout_seconds
                if args.timeout_seconds is not None
                else settings.LLM_TIMEOUT_SECONDS
            ),
        )
    elif args.timeout_seconds is not None:
        llm_client = LLMClient(timeout_seconds=args.timeout_seconds)
    report = asyncio.run(
        run_extraction_benchmark(
            dataset=args.dataset,
            mode=args.mode,
            output_dir=args.output_dir,
            report_name=args.report_name,
            limit=args.limit,
            llm_client=llm_client,
            use_source_provider=args.use_source_provider,
        )
    )
    print(
        f"{args.mode}: {report['count']} cases, "
        f"schema_valid_rate={report['schema_valid_rate']:.6f}, "
        f"requirement_f1={report['requirement_f1']:.6f}, "
        f"quote_grounding_rate={report['quote_grounding_rate']:.6f}"
    )
    print(f"Wrote {args.report_name}.json and {args.report_name}.md to {args.output_dir}")


if __name__ == "__main__":
    main()
