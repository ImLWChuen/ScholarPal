"""Synthetic checks for sealed-run hash verification and output confidentiality."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from evaluation import run_sealed_eval
from evaluation.metrics import oracle_prediction


def _synthetic_cases() -> list[dict[str, Any]]:
    return [
        {
            "id": f"PRIVATE-CASE-{index:03d}",
            "split": "test",
            "language": "en",
            "text": f"PRIVATE UTTERANCE {index:03d}",
            "route": "engine",
            "intent": "check_eligibility",
            "scholarship": [],
            "resolves_to": [],
            "changes": [],
        }
        for index in range(70)
    ]


def test_hash_mismatch_stops_before_cases_are_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = tmp_path / "sealed.yaml"
    dataset.write_text("cases: []\n", encoding="utf-8")
    monkeypatch.setattr(
        run_sealed_eval,
        "load_cases",
        lambda _path: pytest.fail("cases must not be parsed before hash verification"),
    )

    result = run_sealed_eval.main(
        [
            "--dataset",
            str(dataset),
            "--expected-sha256",
            "0" * 64,
            "--private-output-dir",
            str(tmp_path / "private-mismatch"),
            "--provider",
            "ollama",
        ]
    )

    captured = capsys.readouterr()
    assert result == 1
    assert "SHA-256 mismatch" in captured.err
    assert "PRIVATE-CASE" not in captured.out + captured.err


def test_runner_refuses_the_application_database_before_loading_cases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dataset = tmp_path / "sealed.yaml"
    dataset.write_text("synthetic sealed fixture\n", encoding="utf-8")
    digest = hashlib.sha256(dataset.read_bytes()).hexdigest()
    monkeypatch.setenv(
        run_sealed_eval.DATABASE_URL_ENV_DEFAULT,
        "postgresql+asyncpg://user:password@localhost/scholarpal",
    )
    monkeypatch.setattr(
        run_sealed_eval,
        "load_cases",
        lambda _path: pytest.fail("the application database must be rejected first"),
    )

    result = run_sealed_eval.main(
        [
            "--dataset",
            str(dataset),
            "--expected-sha256",
            digest,
            "--private-output-dir",
            str(tmp_path / "private-db-check"),
            "--provider",
            "ollama",
        ]
    )

    captured = capsys.readouterr()
    assert result == 1
    assert "dedicated PostgreSQL database" in captured.err


def test_synthetic_run_prints_aggregates_only_and_keeps_case_data_private(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dataset = tmp_path / "sealed-v2.yaml"
    dataset.write_text("synthetic sealed fixture\n", encoding="utf-8")
    digest = hashlib.sha256(dataset.read_bytes()).hexdigest()
    cases = _synthetic_cases()
    monkeypatch.setattr(run_sealed_eval, "load_cases", lambda _path: cases)
    monkeypatch.setattr(run_sealed_eval, "validate_cases", lambda _cases: [])
    monkeypatch.setenv(
        run_sealed_eval.DATABASE_URL_ENV_DEFAULT,
        "postgresql+asyncpg://user:password@localhost/scholarpal_eval",
    )
    monkeypatch.setattr(run_sealed_eval, "_worktree_is_clean", lambda: True)
    monkeypatch.setattr(run_sealed_eval, "_git_commit", lambda: "synthetic-commit")
    monkeypatch.setattr(run_sealed_eval, "_run_metadata_prompt_hash", lambda: "prompt-hash")
    monkeypatch.setattr(
        run_sealed_eval,
        "_ollama_model_identity",
        lambda: _async_value(
            {
                "provider": "ollama",
                "model": "synthetic-model",
                "model_digest": "sha256:synthetic",
                "quantisation": "Q4_K_M",
                "inference_settings": {"temperature": 0},
            }
        ),
    )

    synthetic_run = {
        "metadata": {"provider": "ollama", "model": "synthetic-model"},
        "predictions": [oracle_prediction(case) for case in cases],
        "non_proposal_table_row_deltas": {},
    }

    async def synthetic_repeats(_args: Any, _database_url: str) -> tuple[str, list[dict[str, Any]]]:
        return "16.4", [copy.deepcopy(synthetic_run) for _ in range(3)]

    monkeypatch.setattr(run_sealed_eval, "_run_repeats", synthetic_repeats)
    output_dir = tmp_path / "private-run"
    result = run_sealed_eval.main(
        [
            "--dataset",
            str(dataset),
            "--expected-sha256",
            digest,
            "--private-output-dir",
            str(output_dir),
            "--provider",
            "ollama",
        ]
    )

    captured = capsys.readouterr()
    assert result == 0, captured.err + captured.out
    private_artifact = (output_dir / "sealed-run-private.json").read_text(encoding="utf-8")
    private_payload = json.loads(private_artifact)
    attribution = private_payload["summary"]["metadata"]
    assert result == 0
    assert "schema=PASS" in captured.out
    assert "sealed_cases=70" in captured.out
    assert "intent_accuracy_mean=1.0" in captured.out
    assert "repeats=3" in captured.out
    assert "repeat_agreement_route=1.0" in captured.out
    assert "overall_gate=NOT_ASSESSED" in captured.out
    assert "PRIVATE-CASE" not in captured.out + captured.err
    assert "PRIVATE UTTERANCE" not in captured.out + captured.err
    assert "PRIVATE-CASE-000" in private_artifact
    assert "PRIVATE UTTERANCE 000" in private_artifact
    assert attribution["git_commit"] == "synthetic-commit"
    assert attribution["model_digest"] == "sha256:synthetic"
    assert attribution["prompt_sha256"] == "prompt-hash"
    assert attribution["inference_settings"] == {"temperature": 0}
    assert attribution["postgres_server_version"] == "16.4"
    assert attribution["repeat_count"] == 3


async def _async_value(value: Any) -> Any:
    return value


def _valid_runner_args(dataset: Path, output: Path, digest: str) -> list[str]:
    return [
        "--dataset",
        str(dataset),
        "--expected-sha256",
        digest,
        "--private-output-dir",
        str(output),
        "--provider",
        "ollama",
    ]


def test_official_runner_refuses_dirty_worktree_before_loading_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = tmp_path / "sealed.yaml"
    dataset.write_text("sealed fixture", encoding="utf-8")
    monkeypatch.setenv(
        run_sealed_eval.DATABASE_URL_ENV_DEFAULT,
        "postgresql+asyncpg://user:password@localhost/scholarpal_eval",
    )
    monkeypatch.setattr(run_sealed_eval, "_worktree_is_clean", lambda: False)
    monkeypatch.setattr(
        run_sealed_eval,
        "load_cases",
        lambda _path: pytest.fail("dirty worktree must be rejected before parsing cases"),
    )

    result = run_sealed_eval.main(
        _valid_runner_args(
            dataset, tmp_path / "private-dirty", hashlib.sha256(b"sealed fixture").hexdigest()
        )
    )

    captured = capsys.readouterr()
    assert result == 1
    assert "clean Git working tree" in captured.err


def test_runner_does_not_leak_validation_input_to_console_or_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    class IntegerInput(BaseModel):
        value: int

    sentinel = "SENTINEL_SEALED_UTTERANCE_DO_NOT_PRINT"
    with pytest.raises(ValidationError) as error:
        IntegerInput(value=sentinel)
    dataset = tmp_path / "sealed.yaml"
    dataset.write_text("sealed fixture", encoding="utf-8")
    monkeypatch.setenv(
        run_sealed_eval.DATABASE_URL_ENV_DEFAULT,
        "postgresql+asyncpg://user:password@localhost/scholarpal_eval",
    )
    monkeypatch.setattr(run_sealed_eval, "_worktree_is_clean", lambda: True)
    monkeypatch.setattr(run_sealed_eval, "_git_commit", lambda: "synthetic-commit")
    monkeypatch.setattr(
        run_sealed_eval,
        "_ollama_model_identity",
        lambda: _async_value({"model_digest": "sha256:x"}),
    )
    monkeypatch.setattr(
        run_sealed_eval, "load_cases", lambda _path: (_ for _ in ()).throw(error.value)
    )

    result = run_sealed_eval.main(
        _valid_runner_args(
            dataset, tmp_path / "private-error", hashlib.sha256(b"sealed fixture").hexdigest()
        )
    )

    captured = capsys.readouterr()
    assert result == 1
    assert sentinel not in captured.out + captured.err + caplog.text
    assert (tmp_path / "private-error").exists(), captured.err
    private_error = (tmp_path / "private-error" / "sealed-run-error-private.txt").read_text(
        encoding="utf-8"
    )
    assert sentinel in private_error


def test_repeat_runner_rejects_postgres_version_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def actual_version(_url: str) -> str:
        return "15.8"

    monkeypatch.setattr(run_sealed_eval, "_postgres_server_version", actual_version)
    monkeypatch.setattr(run_sealed_eval, "_compose_postgres_major", lambda: 16)
    monkeypatch.setattr(
        run_sealed_eval,
        "_reset_eval_database",
        lambda _url: pytest.fail("version mismatch must stop before database reset"),
    )

    with pytest.raises(run_sealed_eval.SealedRunError, match="version mismatch"):
        asyncio.run(run_sealed_eval._run_repeats(None, "postgresql+asyncpg://user@host/x_eval"))


def test_repeat_runner_resets_database_before_each_of_three_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_urls: list[str] = []
    run_count = 0

    async def actual_version(_url: str) -> str:
        return "16.4"

    async def reset_database(url: str) -> None:
        reset_urls.append(url)

    async def run_once(args: Any) -> dict[str, Any]:
        nonlocal run_count
        run_count += 1
        assert args.repeats == 1
        return {"metadata": {}, "predictions": []}

    monkeypatch.setattr(run_sealed_eval, "_postgres_server_version", actual_version)
    monkeypatch.setattr(run_sealed_eval, "_compose_postgres_major", lambda: 16)
    monkeypatch.setattr(run_sealed_eval, "_reset_eval_database", reset_database)
    monkeypatch.setattr(run_sealed_eval, "_run", run_once)
    database_url = "postgresql+asyncpg://user@host/scholarpal_eval"

    version, runs = asyncio.run(
        run_sealed_eval._run_repeats(type("Args", (), {"repeats": 1})(), database_url)
    )

    assert version == "16.4"
    assert len(runs) == run_sealed_eval.OFFICIAL_REPEATS == 3
    assert [run["repeat"] for run in runs] == [1, 2, 3]
    assert run_count == 3
    assert reset_urls == [database_url] * 3
