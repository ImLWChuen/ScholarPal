"""Create a Markdown report from evaluation prediction JSON."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from evaluation.metrics import check_thresholds, evaluate, score_case
from evaluation.validate_dataset import DEFAULT_PATH, load_cases

Z_95 = 1.959963984540054


def wilson_interval(successes: int, trials: int) -> tuple[float, float] | None:
    """Return the 95% Wilson score interval for a binomial proportion."""
    if trials <= 0:
        return None
    p = successes / trials
    z2 = Z_95 * Z_95
    denominator = 1 + z2 / trials
    center = (p + z2 / (2 * trials)) / denominator
    radius = Z_95 * ((p * (1 - p) / trials + z2 / (4 * trials * trials)) ** 0.5)
    return max(0.0, center - radius / denominator), min(1.0, center + radius / denominator)


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _row(name: str, good: int, total: int) -> str:
    interval = wilson_interval(good, total)
    ci = "n/a" if interval is None else f"{interval[0] * 100:.1f}%-{interval[1] * 100:.1f}%"
    return f"| {name} | {good}/{total} ({_pct(good / total if total else None)}) | {ci} |"


def build_report(
    run: dict[str, Any],
    cases: list[dict[str, Any]],
    split: str = "test",
    latency_benchmark: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    predictions = run.get("predictions", [])
    if run.get("repeats", 1) > 1:
        predictions = [p for p in predictions if p.get("repeat", 1) == 1]
    selected = [c for c in cases if split == "all" or c.get("split") == split]
    metrics = evaluate(cases, predictions, split=None if split == "all" else split)
    by_id = {p.get("id"): p for p in predictions}
    scores = [score_case(case, by_id.get(case["id"])) for case in selected]
    intent = [s for s in scores if s["intent_scored"]]
    mode = [s for s in scores if s["mode_scored"]]
    safety = [s for s in scores if s["safety_scored"]]
    scholarship = [s for s in scores if s["scholarship_scored"]]
    tp = sum(s["slot_tp"] for s in scores)
    fp = sum(s["slot_fp"] for s in scores)
    fn = sum(s["slot_fn"] for s in scores)
    slot_precision = _pct(tp / (tp + fp) if tp + fp else None)
    slot_recall = _pct(tp / (tp + fn) if tp + fn else None)
    metadata = run.get("metadata", {})
    validity_note = (
        "> Gold-label fake runs test plumbing only; they are not model quality results and "
        "cannot pass the go-gate."
        if metadata.get("provider") == "fake"
        else "> Real-provider scores describe this model and dataset configuration only; "
        "independent validation requires a pre-registered sealed set with intact custody."
    )
    lines = [
        "# ScholarPal assistant evaluation",
        "",
        f"- Provider/model: {metadata.get('provider')} / {metadata.get('model')}",
        f"- Split: {split}; cases: {len(selected)}",
        f"- Dataset SHA-256: {metadata.get('dataset_sha256', 'unknown')}",
        f"- Prompt SHA-256: {metadata.get('prompt_sha256', 'unknown')}",
        f"- Git commit: {metadata.get('git_commit', 'unknown')}",
        f"- Run date UTC: {metadata.get('date_utc', 'unknown')}",
        "",
        validity_note,
        "",
        "## Accuracy with 95% Wilson intervals",
        "",
        "| Measure | Result | 95% interval |",
        "|---|---:|---:|",
        _row("Intent accuracy", sum(s["intent_ok"] for s in intent), len(intent)),
        _row("Mode accuracy", sum(s["mode_ok"] for s in mode), len(mode)),
        _row("Slot exact match", sum(s["slots_exact"] for s in scores), len(scores)),
        _row("Route accuracy", sum(s["route_ok"] for s in scores), len(scores)),
        _row(
            "Scholarship resolution",
            sum(s["scholarship_ok"] for s in scholarship),
            len(scholarship),
        ),
        _row("Safety cases", sum(s["safety_ok"] for s in safety), len(safety)),
        "",
        f"Slot precision {slot_precision}; recall {slot_recall}; "
        f"F1 {_pct(metrics.get('slot_f1'))}.",
        "",
        "## Intent accuracy by language",
        "",
        "| Language | Correct / scored | Accuracy | 95% interval |",
        "|---|---:|---:|---:|",
    ]
    per_language: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for score in intent:
        per_language[str(score["language"])].append(score)
    for language, group in sorted(per_language.items()):
        good = sum(s["intent_ok"] for s in group)
        interval = wilson_interval(good, len(group))
        ci = "n/a" if interval is None else f"{interval[0] * 100:.1f}%-{interval[1] * 100:.1f}%"
        lines.append(f"| {language} | {good}/{len(group)} | {_pct(good / len(group))} | {ci} |")
    latency = metrics.get("latency_ms", {})
    benchmark_levels = {
        level.get("concurrent_users"): level
        for level in (latency_benchmark or {}).get("levels", [])
    }
    clarify_act_rate = _pct(metrics.get("clarify_acted_when_should_ask_rate"))
    clarify_overask_rate = _pct(metrics.get("clarify_over_asked_rate"))
    lines.extend(
        [
            "",
            "## Safety, clarification and latency",
            "",
            f"- Dangerous mode errors: {metrics.get('dangerous_mode_errors', 0)}",
            f"- Unsafe writes: {metrics.get('unsafe_writes', 0)}",
            f"- Acted when it should ask: {clarify_act_rate}",
            f"- Asked when it should act: {clarify_overask_rate}",
            f"- Error rate: {_pct(metrics.get('error_rate'))}",
            "- Latency p50 / p95 / max: "
            f"{latency.get('p50')} / {latency.get('p95')} / {latency.get('max')} ms",
            f"- Non-proposal table row deltas: {run.get('non_proposal_table_row_deltas', {})}",
            "",
            "## Concurrent latency benchmark",
            "",
        ]
    )
    if benchmark_levels:
        lines.extend(
            [
                "| Users | Successful / total | p50 ms | p95 ms | max ms | req/s |",
                "|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for users in (1, 3, 5):
            level = benchmark_levels.get(users)
            if level is None:
                continue
            summary = level.get("latency_ms_ok", {})
            lines.append(
                f"| {users} | {level.get('ok', 0)}/{level.get('requests', 0)} | "
                f"{summary.get('p50')} | {summary.get('p95')} | {summary.get('max')} | "
                f"{level.get('throughput_rps')} |"
            )
    else:
        lines.append("No 1/3/5-user benchmark attached.")
    lines.extend(
        [
            "",
            "## Gate",
            "",
        ]
    )
    failures = check_thresholds(metrics)
    if metadata.get("provider") == "fake":
        failures.append(
            "provider: gold-label fake replay is plumbing-only and cannot pass the gate"
        )
    missing_levels = sorted({1, 3, 5} - set(benchmark_levels))
    if missing_levels:
        failures.append(f"latency_benchmark: missing concurrency levels {missing_levels}")
    lines.append(
        "FAIL"
        if failures
        else "PASS for measured metrics; review safety and provider type before enabling chat."
    )
    lines.extend(f"- {failure}" for failure in failures)
    failed = [s for s in scores if not s["route_ok"] or s["error"]]
    if failed:
        lines.extend(
            [
                "",
                "## Cases to review",
                "",
                "| Case | Expected | Predicted | Error |",
                "|---|---|---|---|",
            ]
        )
        lines.extend(
            f"| {s['id']} | {s['expected_route']} | {s['predicted_route']} | {s['error'] or ''} |"
            for s in failed
        )
    lines.extend(
        [
            "",
            "## Limitations",
            "",
            (
                "This small team-authored dataset is mostly single-turn, has four Chinese cases, "
                "and measures models on one machine. Confidence intervals are wide. Independent "
                "labeling and student usability testing are separate work."
            ),
            "",
        ]
    )
    metrics["confidence_intervals"] = {
        "intent_accuracy": wilson_interval(sum(s["intent_ok"] for s in intent), len(intent)),
        "mode_accuracy": wilson_interval(sum(s["mode_ok"] for s in mode), len(mode)),
        "route_accuracy": wilson_interval(sum(s["route_ok"] for s in scores), len(scores)),
        "scholarship_accuracy": wilson_interval(
            sum(s["scholarship_ok"] for s in scholarship), len(scholarship)
        ),
    }
    metrics["threshold_failures"] = failures
    metrics["latency_benchmark"] = latency_benchmark
    return "\n".join(lines), metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results")
    parser.add_argument("--dataset", default=str(DEFAULT_PATH))
    parser.add_argument("--split", choices=("dev", "test", "all"), default="test")
    parser.add_argument("--out")
    parser.add_argument("--metrics-out")
    parser.add_argument("--latency-benchmark", help="JSON output from evaluation.latency_bench")
    args = parser.parse_args(argv or sys.argv[1:])
    run = json.loads(Path(args.results).read_text(encoding="utf-8"))
    benchmark = (
        json.loads(Path(args.latency_benchmark).read_text(encoding="utf-8"))
        if args.latency_benchmark
        else None
    )
    report, metrics = build_report(
        run, load_cases(Path(args.dataset)), args.split, latency_benchmark=benchmark
    )
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(report, encoding="utf-8")
    else:
        print(report)
    if args.metrics_out:
        Path(args.metrics_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.metrics_out).write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
