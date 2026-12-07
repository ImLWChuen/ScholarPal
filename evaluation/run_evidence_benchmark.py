"""Benchmark scholarship evidence verification against labelled held-out examples."""

import argparse
import asyncio
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path
from statistics import mean
from time import perf_counter

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parent / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.clients.evidence_verifier import create_evidence_verifier  # noqa: E402
from app.domain.extraction_review.schemas import EvidenceVerificationHandoff  # noqa: E402
from app.services.evidence_verification import evidence_verification_service  # noqa: E402

LABELS = ("supported", "contradicted", "unclear")
PROVIDERS = {
    "deterministic_only": "deterministic_only",
    "gemini_decision": "gemini_decision",
    "gemini_flash_judge": "gemini_flash",
    "gemini_flash": "gemini_flash",
    "ollama": "ollama",
    "local_nli": "local_nli",
    "jev": "jev",
}
DEFAULT_DATASET = ROOT / "datasets" / "evidence_pairs_60.jsonl"
DEFAULT_OUTPUT = ROOT / "results"
# Illustrative USD per million tokens, not provider quotes or measured charges.
COST_RATES = {"gemini_decision": (1.0, 1.0), "gemini_flash": (0.30, 2.50)}


def load_jsonl(path):
    rows = []
    ids = set()
    for line_number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            case_id = row["id"]
            if not isinstance(case_id, str) or not case_id or case_id in ids:
                raise ValueError("expected a unique non-empty case ID")
            if row["split"] != "held_out" or row["is_historical_or_simulated"] is not True:
                raise ValueError("expected a simulated or historical held-out case")
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError(f"{path}:{line_number}: {exc}") from exc
        ids.add(case_id)
        rows.append(row)
    if not rows:
        raise ValueError(f"{path}: dataset is empty")
    return rows


def load_evidence_dataset(path=DEFAULT_DATASET):
    rows = load_jsonl(path)
    for row in rows:
        if row["expected_label"] not in LABELS:
            raise ValueError(f"{row['id']}: unknown expected evidence label")
        make_handoff(row)
    return rows


def make_handoff(row):
    return EvidenceVerificationHandoff(
        fixture_path="evidence benchmark",
        requirement_id=row["id"],
        programme_scope=row["programme_scope"],
        requirement=row["requirement"],
    )


def ratio(numerator, denominator):
    return numerator / denominator if denominator else 0.0


def f1_score(precision, recall):
    return ratio(2 * precision * recall, precision + recall)


def compute_classification_metrics(gold, predicted):
    matrix = [[0] * len(LABELS) for _ in LABELS]
    for actual, prediction in zip(gold, predicted, strict=True):
        matrix[LABELS.index(actual)][LABELS.index(prediction)] += 1
    total = sum(map(sum, matrix))
    per_class = {}
    for index, label in enumerate(LABELS):
        true_positives = matrix[index][index]
        support = sum(matrix[index])
        precision = ratio(true_positives, sum(row[index] for row in matrix))
        recall = ratio(true_positives, support)
        per_class[label] = {
            "precision": precision,
            "recall": recall,
            "f1": f1_score(precision, recall),
            "support": support,
        }
    return {
        "labels": list(LABELS),
        "confusion_matrix": matrix,
        "accuracy": ratio(sum(matrix[i][i] for i in range(len(LABELS))), total),
        "per_class": per_class,
        "macro_f1": mean(scores["f1"] for scores in per_class.values()),
        "weighted_f1": ratio(sum(s["f1"] * s["support"] for s in per_class.values()), total),
        "false_support_rate": ratio(sum(row[0] for row in matrix[1:]), total - sum(matrix[0])),
    }


def latency_summary(samples):
    ordered = sorted(samples)
    return {
        "total": sum(samples),
        "mean": mean(samples),
        "p50": ordered[math.ceil(len(samples) * 0.50) - 1],
        "p95": ordered[math.ceil(len(samples) * 0.95) - 1],
    }


def positive_int(raw):
    value = int(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return value


async def evaluate_provider(rows, provider, *, verifier=None):
    registered = PROVIDERS[provider]
    active = verifier if verifier is not None else create_evidence_verifier(registered)
    results = []
    latencies = []
    input_tokens = output_tokens = 0
    for row in rows:
        handoff = make_handoff(row)
        start = perf_counter()
        (outcome,) = await evidence_verification_service.verify_handoffs(
            snapshot=row["snapshot"],
            handoffs=[handoff],
            verifier=active,
        )
        latencies.append((perf_counter() - start) * 1000)
        location = (outcome.excerpt_location or {}).get("status")
        if registered in COST_RATES and outcome.layer_used == "layer3_semantic":
            input_tokens += math.ceil(
                (len(row["snapshot"]) + len(handoff.model_dump_json()) + 512) / 4
            )
            output_tokens += math.ceil((len(outcome.explanation) + 128) / 4)
        expected_qualifiers = row["expected_qualifiers"]
        qualifiers = " ".join(outcome.qualifiers).casefold()
        results.append(
            {
                "id": row["id"],
                "category": row["category"],
                "expected_label": row["expected_label"],
                "predicted_label": outcome.label.value,
                "layer": outcome.layer_used,
                "locator_status": location,
                "expected_locator_status": row["expected_locator_status"],
                "missing_qualifiers": [
                    q for q in expected_qualifiers if q.casefold() not in qualifiers
                ],
            }
        )
    metrics = compute_classification_metrics(
        [r["expected_label"] for r in results],
        [r["predicted_label"] for r in results],
    )
    cost = 0.0
    if registered in COST_RATES:
        input_rate, output_rate = COST_RATES[registered]
        cost = (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000
    elif registered == "jev":
        cost = None
    return {
        "provider": provider,
        "registered_provider": registered,
        "count": len(rows),
        **metrics,
        "locator_accuracy": mean(
            r["locator_status"] == r["expected_locator_status"] for r in results
        ),
        "layer_counts": dict(Counter(r["layer"] for r in results)),
        "latency_ms": latency_summary(latencies),
        "estimated_cost_usd": cost,
        "estimated_tokens": {"input": input_tokens, "output": output_tokens},
        "cases": results,
    }


def render_markdown_report(report):
    lines = [
        "# Evidence verification benchmark",
        "",
        f"Cases: {report['count']} · Dataset SHA-256: `{report['dataset_sha256']}`",
        "",
        "Confusion matrix rows are gold labels and columns are predictions.",
        "",
        "| Provider | Accuracy | Macro F1 | Weighted F1 | False support | "
        "Locator | p95 ms | Est. USD |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for result in report["providers"]:
        cost = result["estimated_cost_usd"]
        cost_text = "Unavailable" if cost is None else f"{cost:.6f}"
        lines.append(
            f"| {result['provider']} | {result['accuracy']:.1%} | {result['macro_f1']:.3f} | "
            f"{result['weighted_f1']:.3f} | {result['false_support_rate']:.1%} | "
            f"{result['locator_accuracy']:.1%} | {result['latency_ms']['p95']:.2f} | {cost_text} |"
        )
    for result in report["providers"]:
        lines.extend(
            [
                "",
                f"## {result['provider']}",
                "",
                "| Gold / Predicted | Supported | Contradicted | Unclear |",
                "|---|---:|---:|---:|",
            ]
        )
        for label, row in zip(LABELS, result["confusion_matrix"], strict=True):
            lines.append(f"| {label} | {row[0]} | {row[1]} | {row[2]} |")
        lines.extend(
            ["", "| Class | Precision | Recall | F1 | Support |", "|---|---:|---:|---:|---:|"]
        )
        for label, v in result["per_class"].items():
            lines.append(
                f"| {label} | {v['precision']:.3f} | {v['recall']:.3f} | "
                f"{v['f1']:.3f} | {v['support']} |"
            )
        layers = ", ".join(f"{layer} {count}" for layer, count in result["layer_counts"].items())
        lines.extend(["", f"Layers: {layers}", "", "### Classification failure sample", ""])
        failures = [r for r in result["cases"] if r["expected_label"] != r["predicted_label"]]
        lines.extend(
            [
                f"- {r['id']} ({r['category']}): {r['expected_label']} → {r['predicted_label']} "
                f"({r['layer']})"
                for r in failures[:10]
            ]
            or ["No classification failures."]
        )
    lines.extend(
        [
            "",
            "Cloud cost uses illustrative token rates and excludes failed requests, "
            "service overhead, and retries. See the evaluation README.",
        ]
    )
    return "\n".join(lines) + "\n"


def write_reports(output_dir, report_name, report, markdown):
    if not report_name or Path(report_name).name != report_name or report_name in {".", ".."}:
        raise ValueError("report name must be a file stem")
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    for suffix, content in (
        ("json", json.dumps(report, ensure_ascii=False, indent=2) + "\n"),
        ("md", markdown),
    ):
        (directory / f"{report_name}.{suffix}").write_text(content, encoding="utf-8")


async def run_benchmark(
    dataset=DEFAULT_DATASET,
    providers=("deterministic_only",),
    output_dir=DEFAULT_OUTPUT,
    report_name="evidence_benchmark_baseline",
    limit=None,
):
    rows = load_evidence_dataset(dataset)[:limit]
    report = {
        "count": len(rows),
        "dataset": Path(dataset).name,
        "dataset_sha256": hashlib.sha256(Path(dataset).read_bytes()).hexdigest(),
        "providers": [await evaluate_provider(rows, provider) for provider in providers],
    }
    write_reports(output_dir, report_name, report, render_markdown_report(report))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument(
        "--providers", default="deterministic_only", help="Comma-separated: " + ", ".join(PROVIDERS)
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report-name", default="evidence_benchmark_baseline")
    parser.add_argument("--limit", type=positive_int)
    args = parser.parse_args(argv)
    providers = [name.strip() for name in args.providers.split(",")]
    if any(name not in PROVIDERS for name in providers):
        parser.error("unknown provider in --providers")
    report = asyncio.run(
        run_benchmark(args.dataset, providers, args.output_dir, args.report_name, args.limit)
    )
    for result in report["providers"]:
        print(
            f"{result['provider']}: {result['count']} cases, accuracy={result['accuracy']:.6f}, "
            f"macro_f1={result['macro_f1']:.6f}, "
            f"false_support_rate={result['false_support_rate']:.6f}"
        )
    print(f"Wrote {args.report_name}.json and {args.report_name}.md to {args.output_dir}")


if __name__ == "__main__":
    main()
