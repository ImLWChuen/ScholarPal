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
from app.domain.extraction_review.schemas import StructuredScholarshipExtraction  # noqa: E402
from app.services.source_excerpt import locate_excerpt  # noqa: E402

DEFAULT_DATASET = ROOT / "datasets" / "extraction_texts_20.jsonl"
MODES = ("mock_perfect", "live_llm")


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
    }


async def evaluate_extraction_dataset(rows, *, mode="mock_perfect", predictor=None):
    if mode not in MODES:
        raise ValueError(f"Unknown extraction mode: {mode}")
    if predictor is None:
        if mode == "mock_perfect":

            async def predictor(row):
                return row["expected"]
        else:
            client = LLMClient()

            async def predictor(row):
                return await client.extract_structured(
                    row["cleaned_snapshot"], StructuredScholarshipExtraction
                )

    results = []
    latencies = []
    for row in rows:
        started = perf_counter()
        error = None
        try:
            prediction = await predictor(row)
        except (LLMExtractionError, ValidationError) as exc:
            prediction = None
            error = type(exc).__name__
        latencies.append((perf_counter() - started) * 1000)
        case = score_extraction(row, prediction)
        case["error"] = error or (None if case["schema_valid"] else "InvalidSchema")
        results.append(case)

    def total(key):
        return sum(case[key] for case in results)

    def null_preserved(field):
        subset = [case for case in results if case[f"expected_null_{field}"]]
        return ratio(sum(case[f"{field}_match"] for case in subset), len(subset))

    count = len(results)
    precision = ratio(total("matched_requirements"), total("predicted_requirements"))
    recall = ratio(total("matched_requirements"), total("expected_requirements"))
    return {
        "mode": mode,
        "count": count,
        "cases": results,
        "schema_valid_rate": ratio(total("schema_valid"), count),
        "title_match_rate": ratio(total("title_match"), count),
        "description_match_rate": ratio(total("description_match"), count),
        "provider_match_rate": ratio(total("provider_match"), count),
        "cycle_exact_match_rate": ratio(total("cycle_match"), count),
        "deadline_date_match_rate": ratio(total("deadline_match"), count),
        "currency_match_rate": ratio(total("currency_match"), count),
        "null_deadline_preserved_rate": null_preserved("deadline"),
        "null_cycle_preserved_rate": null_preserved("cycle"),
        "null_currency_preserved_rate": null_preserved("currency"),
        "quote_grounding_rate": ratio(total("grounded_quotes"), total("predicted_quotes")),
        "requirement_precision": precision,
        "requirement_recall": recall,
        "requirement_f1": f1_score(precision, recall),
        "document_recall": ratio(total("matched_documents"), total("expected_documents")),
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
    lines.extend(
        f"| Latency {key} (ms) | {value:.2f} |" for key, value in report["latency_ms"].items()
    )
    errors = [f"- {case['id']}: {case['error']}" for case in report["cases"] if case["error"]]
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
):
    rows = load_extraction_dataset(dataset)[:limit]
    report = await evaluate_extraction_dataset(rows, mode=mode, predictor=predictor)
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
    args = parser.parse_args(argv)
    report = asyncio.run(run_extraction_benchmark(**vars(args)))
    print(
        f"{args.mode}: {report['count']} cases, "
        f"schema_valid_rate={report['schema_valid_rate']:.6f}, "
        f"requirement_f1={report['requirement_f1']:.6f}, "
        f"quote_grounding_rate={report['quote_grounding_rate']:.6f}"
    )
    print(f"Wrote {args.report_name}.json and {args.report_name}.md to {args.output_dir}")


if __name__ == "__main__":
    main()
