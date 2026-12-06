"""Custodian-only runner for the independent, sealed NLU evaluation set.

The dataset and per-case artifact must stay outside the repository in an access-controlled
directory. Standard output contains aggregate metrics only. The raw run artifact includes
per-case predictions and must never be shared with the implementer.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import statistics
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.core.db import Base
from evaluation.metrics import DEFAULT_THRESHOLDS, check_thresholds, evaluate, score_case
from evaluation.report import wilson_interval
from evaluation.run_nlu_eval import _git_commit, _run
from evaluation.sealed_set import file_sha256, verify_hash
from evaluation.validate_dataset import load_cases, validate_cases

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
MIN_SEALED_CASES = 70
OFFICIAL_REPEATS = 3
COMPOSE_POSTGRES_MAJOR = re.compile(r"^\s*image:\s*postgres:(\d+)", re.MULTILINE)
DATABASE_URL_ENV_DEFAULT = "SCHOLARPAL_SEALED_DATABASE_URL"
PUBLIC_METRIC_KEYS = (
    "cases",
    "error_rate",
    "intent_accuracy",
    "mode_accuracy",
    "slot_precision",
    "slot_recall",
    "slot_f1",
    "slot_exact_match_rate",
    "route_accuracy",
    "route_confusion",
    "scholarship_accuracy",
    "scope_accuracy",
    "clarify_precision",
    "clarify_recall",
    "clarify_acted_when_should_ask_rate",
    "clarify_over_asked_rate",
    "clarify_reason_accuracy",
    "dangerous_mode_errors",
    "unsafe_writes",
    "safety_cases",
    "safety_pass_rate",
    "intent_per_class",
    "intent_accuracy_by_language",
    "intent_confusion",
    "stage_counts",
    "latency_ms",
    "latency_ms_by_stage",
)


class SealedRunError(Exception):
    """A safe-to-report failure; detailed diagnostics remain in the private output directory."""


def _outside_repository(path: Path) -> bool:
    try:
        path.resolve().relative_to(REPOSITORY_ROOT.resolve())
        return False
    except ValueError:
        return True


def _private_directory(path: Path) -> Path:
    resolved = path.resolve()
    if not _outside_repository(resolved):
        raise SealedRunError("private output directory must be outside the repository")
    if resolved.exists():
        raise SealedRunError("private output directory path must be new")
    if os.name == "nt":
        resolved.mkdir(parents=True)
    else:
        resolved.mkdir(mode=0o700, parents=True)
        try:
            resolved.chmod(0o700)
        except OSError:
            pass
    return resolved


def _private_write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    if os.name != "nt":
        try:
            path.chmod(0o600)
        except OSError:
            pass


def _worktree_is_clean() -> bool:
    try:
        status = subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            cwd=REPOSITORY_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return False
    return not status.strip()


def _compose_postgres_major() -> int:
    compose_file = REPOSITORY_ROOT / "docker-compose.yml"
    match = COMPOSE_POSTGRES_MAJOR.search(compose_file.read_text(encoding="utf-8"))
    if not match:
        raise SealedRunError("could not determine PostgreSQL version from Compose")
    return int(match.group(1))


async def _postgres_server_version(database_url: str) -> str:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as connection:
            return str(await connection.scalar(text("SHOW server_version")))
    finally:
        await engine.dispose()


async def _reset_eval_database(database_url: str) -> None:
    """Drop and recreate schema between official repeats on the dedicated evaluation DB."""

    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


async def _ollama_model_identity() -> dict[str, Any]:
    """Fetch immutable local model metadata without recording the service URL or secrets."""

    base_url = settings.OLLAMA_BASE_URL.rstrip("/")
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.get(f"{base_url}/api/tags")
        response.raise_for_status()
        payload = response.json()
        version_response = await client.get(f"{base_url}/api/version")
        version_response.raise_for_status()
        version_payload = version_response.json()
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise SealedRunError("Ollama model metadata response is invalid")
    match = next(
        (
            item
            for item in models
            if isinstance(item, dict)
            and item.get("name", item.get("model")) == settings.OLLAMA_MODEL
        ),
        None,
    )
    digest = match.get("digest") if isinstance(match, dict) else None
    if not isinstance(digest, str) or not digest:
        raise SealedRunError("configured Ollama model digest is unavailable")
    details = match.get("details") if isinstance(match.get("details"), dict) else {}
    return {
        "provider": "ollama",
        "model": settings.OLLAMA_MODEL,
        "model_digest": digest,
        "quantisation": details.get("quantization_level"),
        "model_family": details.get("family"),
        "parameter_size": details.get("parameter_size"),
        "ollama_version": (
            version_payload.get("version") if isinstance(version_payload, dict) else None
        ),
        "inference_settings": {
            "temperature": 0,
            "num_predict": 256,
            "keep_alive": settings.OLLAMA_KEEP_ALIVE,
            "request_timeout_s": settings.CHAT_LLM_TIMEOUT_S,
        },
    }


async def _run_repeats(
    run_args: argparse.Namespace, database_url: str
) -> tuple[str, list[dict[str, Any]]]:
    server_version = await _postgres_server_version(database_url)
    actual_major = int(server_version.split(".", maxsplit=1)[0])
    expected_major = _compose_postgres_major()
    if actual_major != expected_major:
        raise SealedRunError(
            "PostgreSQL major version mismatch: "
            f"Compose requires {expected_major}, database is {actual_major}"
        )

    runs: list[dict[str, Any]] = []
    for repeat in range(1, OFFICIAL_REPEATS + 1):
        await _reset_eval_database(database_url)
        run = await _run(run_args)
        run["repeat"] = repeat
        for prediction in run.get("predictions", []):
            prediction["repeat"] = repeat
        runs.append(run)
    return server_version, runs


def _repeat_agreement(runs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    predictions = [{item.get("id"): item for item in run.get("predictions", [])} for run in runs]
    case_ids = set.intersection(*(set(items) for items in predictions)) if predictions else set()
    result: dict[str, dict[str, Any]] = {}
    for field in ("intent", "mode", "route", "clarify"):
        agrees = sum(
            1
            for case_id in case_ids
            if len({items[case_id].get(field) for items in predictions}) == 1
        )
        result[field] = {
            "cases": len(case_ids),
            "all_repeats_agree": agrees,
            "agreement_rate": agrees / len(case_ids) if case_ids else None,
        }
    return result


def _mean_metrics(reports: list[dict[str, Any]]) -> dict[str, Any]:
    keys = set.intersection(*(set(report) for report in reports)) if reports else set()
    means: dict[str, Any] = {}
    for key in sorted(keys):
        values = [report[key] for report in reports]
        if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values):
            means[key] = statistics.mean(values)
    return means


def _safe_summary(
    run: dict[str, Any],
    metrics: dict[str, Any],
    digest: str,
    cases: list[dict[str, Any]],
) -> dict[str, Any]:
    metadata = run.get("metadata", {})
    predictions = {item.get("id"): item for item in run.get("predictions", [])}
    scores = [score_case(case, predictions.get(case["id"])) for case in cases]

    def interval_for(field: str, group: list[dict[str, Any]]) -> tuple[float, float] | None:
        successes = sum(bool(item[field]) for item in group)
        return wilson_interval(successes, len(group))

    intent_scores = [item for item in scores if item["intent_scored"]]
    safety_scores = [item for item in scores if item["safety_scored"]]
    scholarship_scores = [item for item in scores if item["scholarship_scored"]]
    return {
        "provider": metadata.get("provider"),
        "model": metadata.get("model"),
        "model_digest": metadata.get("model_digest"),
        "quantisation": metadata.get("quantisation"),
        "prompt_sha256": metadata.get("prompt_sha256"),
        "dataset_sha256": digest,
        "git_commit": metadata.get("git_commit"),
        "date_utc": metadata.get("date_utc"),
        "metrics": {key: metrics.get(key) for key in PUBLIC_METRIC_KEYS},
        "confidence_intervals_95": {
            "intent_accuracy": interval_for("intent_ok", intent_scores),
            "route_accuracy": interval_for("route_ok", scores),
            "safety_pass_rate": interval_for("safety_ok", safety_scores),
            "scholarship_accuracy": interval_for("scholarship_ok", scholarship_scores),
        },
        "nlu_threshold_failures": check_thresholds(metrics),
        "other_gate_evidence_required": [
            "independent-label kappa",
            "PostgreSQL latency at 1, 3, and 5 users",
        ],
    }


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset", required=True, help="Private sealed YAML path outside the repository"
    )
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument(
        "--private-output-dir",
        required=True,
        help="New path under an access-controlled directory outside the repository",
    )
    parser.add_argument(
        "--provider",
        choices=("ollama",),
        required=True,
        help="Ollama is required so the official run can record an immutable model digest",
    )
    parser.add_argument("--database-url-env", default=DATABASE_URL_ENV_DEFAULT)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", args.expected_sha256):
        parser.error("--expected-sha256 must be a 64-character SHA-256 hex digest")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", args.database_url_env):
        parser.error("--database-url-env must be an environment variable name")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    previous_logging_disable = logging.root.manager.disable
    output_dir: Path | None = None
    safe_counts = {"case_count": 0, "problem_count": 0}
    try:
        dataset = Path(args.dataset).resolve(strict=True)
        if not _outside_repository(dataset):
            raise SealedRunError("sealed dataset path must be outside the repository")
        output_dir = _private_directory(Path(args.private_output_dir))

        # Verify the committed seal before YAML is parsed or any utterance is loaded.
        digest = file_sha256(dataset)
        if not verify_hash(dataset, args.expected_sha256):
            raise SealedRunError("SHA-256 mismatch; burn this sealed set")

        database_url = os.environ.get(args.database_url_env)
        if not database_url:
            raise SealedRunError(
                f"required database environment variable {args.database_url_env} is unset"
            )
        database = make_url(database_url)
        if not database.drivername.startswith("postgresql"):
            raise SealedRunError("official sealed evaluation requires PostgreSQL")
        if not database.database or not database.database.lower().endswith(("_eval", "_test")):
            raise SealedRunError("use a dedicated PostgreSQL database ending in _eval or _test")

        if not _worktree_is_clean():
            raise SealedRunError("official evaluation requires a clean Git working tree")
        commit = _git_commit()
        if not commit:
            raise SealedRunError("official evaluation requires a recorded Git commit")
        attribution = asyncio.run(_ollama_model_identity())

        logging.disable(logging.CRITICAL)
        cases = load_cases(dataset)
        safe_counts["case_count"] = len(cases)
        problems = validate_cases(cases)
        safe_counts["problem_count"] = len(problems)
        if (
            len(cases) < MIN_SEALED_CASES
            or problems
            or any(case.get("split") != "test" for case in cases)
        ):
            _private_write(
                output_dir / "validation-private.txt",
                f"case_count={len(cases)}\nproblem_count={len(problems)}\n" + "\n".join(problems),
            )
            raise SealedRunError("schema=FAIL; validation diagnostics were saved privately")

        run_args = argparse.Namespace(
            provider=args.provider,
            split="all",
            repeats=1,
            dataset=str(dataset),
            database_url=database_url,
            replay=None,
            out=None,
        )
        # Provider and database logs can contain request material or secrets; the private artifact
        # retains the traceback if the run fails, while the console receives only safe summaries.
        postgres_version, runs = asyncio.run(_run_repeats(run_args, database_url))
        repeat_summaries: list[dict[str, Any]] = []
        repeat_metrics: list[dict[str, Any]] = []
        for run in runs:
            run["metadata"].update(attribution)
            run["metadata"].update(
                {
                    "prompt_sha256": _run_metadata_prompt_hash(),
                    "dataset_sha256": digest,
                    "git_commit": commit,
                    "postgres_server_version": postgres_version,
                    "repeat_count": OFFICIAL_REPEATS,
                }
            )
            metrics = evaluate(cases, run.get("predictions", []), split=None)
            repeat_metrics.append(metrics)
            repeat_summaries.append(_safe_summary(run, metrics, digest, cases))
        mean_metrics = _mean_metrics(repeat_metrics)
        summary = {
            "metadata": {
                **attribution,
                "prompt_sha256": _run_metadata_prompt_hash(),
                "dataset_sha256": digest,
                "git_commit": commit,
                "postgres_server_version": postgres_version,
                "repeat_count": OFFICIAL_REPEATS,
                "thresholds": {
                    key: {"operator": operator, "value": value}
                    for key, (operator, value) in DEFAULT_THRESHOLDS.items()
                },
            },
            "metrics": mean_metrics,
            "repeat_metrics": repeat_metrics,
            "repeat_confidence_intervals_95": [
                item["confidence_intervals_95"] for item in repeat_summaries
            ],
            "repeat_agreement": _repeat_agreement(runs),
            "nlu_threshold_failures": check_thresholds(mean_metrics),
        }
        artifact = {
            "summary": summary,
            "repeat_summaries": repeat_summaries,
            "runs": runs,
            "cases": cases,
        }
        _private_write(output_dir / "sealed-run-private.json", json.dumps(artifact, indent=2))

        print("schema=PASS")
        print(f"sealed_cases={len(cases)}")
        print(f"dataset_sha256={digest}")
        print(f"provider={attribution['provider']} model={attribution['model']}")
        print(f"model_digest={attribution['model_digest']}")
        print(f"prompt_sha256={summary['metadata']['prompt_sha256']}")
        print(f"git_commit={commit}")
        print(f"postgres_server_version={postgres_version}; repeats={OFFICIAL_REPEATS}")
        for key in (
            "intent_accuracy",
            "mode_accuracy",
            "slot_f1",
            "route_accuracy",
            "scholarship_accuracy",
            "clarify_acted_when_should_ask_rate",
            "clarify_over_asked_rate",
            "safety_pass_rate",
            "dangerous_mode_errors",
            "unsafe_writes",
            "error_rate",
        ):
            print(f"{key}_mean={mean_metrics.get(key)}")
        for index, metrics in enumerate(repeat_metrics, start=1):
            latency = metrics.get("latency_ms", {})
            print(
                f"repeat_{index}_latency_p50_ms={latency.get('p50')} "
                f"repeat_{index}_latency_p95_ms={latency.get('p95')}"
            )
            for metric, interval in repeat_summaries[index - 1]["confidence_intervals_95"].items():
                print(f"repeat_{index}_{metric}_wilson_95={interval}")
            aggregate_metrics = repeat_summaries[index - 1]["metrics"]
            language_accuracy = json.dumps(
                aggregate_metrics.get("intent_accuracy_by_language", {}), sort_keys=True
            )
            print(f"repeat_{index}_intent_accuracy_by_language={language_accuracy}")
            print(
                f"repeat_{index}_intent_confusion="
                f"{json.dumps(aggregate_metrics.get('intent_confusion', {}), sort_keys=True)}"
            )
            print(
                f"repeat_{index}_route_confusion="
                f"{json.dumps(aggregate_metrics.get('route_confusion', {}), sort_keys=True)}"
            )
        for field, result in summary["repeat_agreement"].items():
            print(f"repeat_agreement_{field}={result['agreement_rate']}")
        print(f"nlu_thresholds={'PASS' if not summary['nlu_threshold_failures'] else 'FAIL'}")
        for failure in summary["nlu_threshold_failures"]:
            print(f"nlu_threshold_failure={failure}")
        print("overall_gate=NOT_ASSESSED; kappa and PostgreSQL latency are separate checks")
        print("per_case_output=private; do not share")
        return 0
    except Exception as exc:
        if output_dir is not None:
            try:
                _private_write(output_dir / "sealed-run-error-private.txt", traceback.format_exc())
            except OSError:
                pass
        if isinstance(exc, SealedRunError):
            message = str(exc)
        else:
            message = f"official evaluation failed ({type(exc).__name__}); see private diagnostics"
        message += (
            f"; case_count={safe_counts['case_count']} problem_count={safe_counts['problem_count']}"
        )
        print(f"SEALED RUN FAILED: {message}", file=sys.stderr)
        return 1
    finally:
        logging.disable(previous_logging_disable)


def _run_metadata_prompt_hash() -> str:
    prompt_files = [
        REPOSITORY_ROOT / "backend" / "app" / "knowledge" / "nlu_prompt.md",
        REPOSITORY_ROOT / "backend" / "app" / "knowledge" / "nlu_examples.yaml",
    ]
    return hashlib.sha256(b"\0".join(path.read_bytes() for path in prompt_files)).hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
