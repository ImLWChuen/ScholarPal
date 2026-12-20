"""CI tests for the sealed-set tooling and the agreement statistics. Pure."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from evaluation import agreement as agreement_cli
from evaluation import sealed_set as sealed_cli
from evaluation.agreement import cohens_kappa, compare_labelings, percent_agreement
from evaluation.sealed_set import (
    collect_texts,
    file_sha256,
    find_overlaps,
    normalize_for_overlap,
    overlap_gate,
    sealed_cases,
    similarity,
    verify_hash,
)
from evaluation.validate_dataset import DEFAULT_PATH


def test_hash_is_stable_and_detects_any_edit(tmp_path: Path) -> None:
    sealed = tmp_path / "sealed.yaml"
    sealed.write_text("cases: []\n", encoding="utf-8")
    digest = file_sha256(sealed)
    assert verify_hash(sealed, digest) and verify_hash(sealed, digest.upper())
    sealed.write_text("cases: [] \n", encoding="utf-8")
    assert not verify_hash(sealed, digest)


def test_normalization_masks_numbers_and_punctuation() -> None:
    assert normalize_for_overlap("What if my CGPA is 3.78?") == "what if my cgpa is #"
    assert normalize_for_overlap("RM4,500 / month!") == "rm # month"
    assert normalize_for_overlap("RM 4,500 per month") == "rm # per month"


def test_similarity_flags_template_reuse_but_not_independent_phrasing() -> None:
    assert similarity("What if my CGPA is 3.78?", "What if my CGPA is 3.9?") == 1.0
    assert similarity("Am I eligible for JPA PPN?", "Would the JPA scholarship accept me?") < 0.85


def test_overlap_check_finds_exact_and_near_duplicates_and_ignores_short_phrases() -> None:
    development = ["Am I eligible for JPA PPN?", "Update my CGPA to 3.9 please", "What can you do?"]
    sealed = [
        ("s1", "Am I eligible for JPA PPN?"),  # exact (long enough)
        ("s2", "Update my CGPA to 3.5 please"),  # same phrasing, different number
        ("s3", "Could you tell me whether the Khazanah award fits my profile?"),  # independent
        ("s4", "What can you do?"),  # short common phrase: warning only
    ]
    result = find_overlaps(sealed, development)
    assert [item["id"] for item in result["exact_duplicates"]] == ["s1", "s2"]
    assert result["near_duplicates"] == []
    assert [item["id"] for item in result["short_phrase_matches"]] == ["s4"]
    assert any("exact duplicate" in problem for problem in overlap_gate(result))


def test_overlap_gate_limits_the_near_duplicate_fraction() -> None:
    development = ["please change my household income to RM3,200 per month"]
    sealed = [
        ("a", "please change my household income to RM3,200 each month"),
        ("b", "tell me which scholarships suit a postgraduate student in Penang"),
        ("c", "kalau saya tukar bidang kepada sains data, apa jadi?"),
    ]
    result = find_overlaps(sealed, development)
    assert [item["id"] for item in result["near_duplicates"]] == ["a"]
    assert overlap_gate(result, max_fraction=0.5) == []
    assert overlap_gate(result, max_fraction=0.2)


def test_the_development_dataset_is_not_independent_of_itself() -> None:
    development = collect_texts(DEFAULT_PATH)
    assert len(development) >= 87
    result = find_overlaps(sealed_cases(DEFAULT_PATH), development)
    assert len(result["exact_duplicates"]) + len(result["short_phrase_matches"]) >= 80
    assert overlap_gate(result)  # a set must fail when checked against itself


def test_collect_texts_reads_yaml_history_and_python_literals(tmp_path: Path) -> None:
    data = tmp_path / "shots.yaml"
    data.write_text(
        yaml.safe_dump({"examples": [{"user": "Is my income too high for this?", "out": {}}]}),
        encoding="utf-8",
    )
    code = tmp_path / "test_parser.py"
    code.write_text("CASES = ['RM4.5k', 'My household income is RM 4,500 per month']\n")
    assert collect_texts(data) == ["Is my income too high for this?"]
    assert collect_texts(code) == ["My household income is RM 4,500 per month"]


def test_cohens_kappa_matches_a_hand_computed_example() -> None:
    a = ["yes"] * 25 + ["no"] * 25  # both yes 20, A yes/B no 5, A no/B yes 10, both no 15
    b = ["yes"] * 20 + ["no"] * 5 + ["yes"] * 10 + ["no"] * 15
    assert percent_agreement(a, b) == pytest.approx(0.7)
    assert cohens_kappa(a, b) == pytest.approx(0.4)
    assert cohens_kappa(["x", "x"], ["x", "x"]) is None  # undefined with one label only
    assert cohens_kappa(["a", "b"], ["a", "b"]) == pytest.approx(1.0)
    assert cohens_kappa([], []) is None


def test_compare_labelings_reports_each_field_and_aggregate_disagreement_counts() -> None:
    first = [
        {"id": "1", "intent": "what_if", "mode": "hypothetical", "route": "engine"},
        {"id": "2", "intent": "propose_change", "mode": "actual", "route": "proposal"},
        {"id": "3", "intent": "out_of_scope", "route": "refusal"},
        {"id": "4", "intent": "help", "route": "help"},
    ]
    second = [
        {"id": "1", "intent": "what_if", "mode": "hypothetical", "route": "engine"},
        {
            "id": "2",
            "intent": "propose_change",
            "mode": "unclear",
            "route": "clarification",
            "clarify": "mode_unclear",
        },
        {"id": "3", "intent": "out_of_scope", "route": "refusal"},
        {"id": "9", "intent": "help", "route": "help"},  # not in the first set: ignored
    ]
    report = compare_labelings(first, second)
    assert report["compared"] == 3
    assert report["fields"]["intent"]["percent_agreement"] == 1.0
    assert report["fields"]["mode"]["disagreements"] == 1
    assert report["fields"]["route"]["disagreements"] == 1
    assert report["fields"]["clarify"]["disagreements"] == 1


SECRET_TEXT = "Would the Khazanah award accept a student with my particular marks?"


def _write_cases(path: Path, texts: dict[str, str], **extra: object) -> Path:
    cases = [
        {
            "id": case_id,
            "split": "test",
            "language": "en",
            "category": "x",
            "text": text,
            "intent": "check_eligibility",
            "mode": None,
            "route": "engine",
            "clarify": None,
            "scholarship": [],
            "resolves_to": [],
            **extra,
        }
        for case_id, text in texts.items()
    ]
    path.write_text(yaml.safe_dump({"cases": cases}), encoding="utf-8")
    return path


def test_overlap_cli_prints_only_counts_and_result_by_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dev = _write_cases(tmp_path / "dev.yaml", {"d1": "Am I eligible for JPA PPN?"})
    sealed = _write_cases(
        tmp_path / "sealed.yaml",
        {"SECRET-ID-7": SECRET_TEXT, "SECRET-ID-8": "Am I eligible for JPA PPN?"},
    )

    exit_code = sealed_cli.main(["overlap", str(sealed), "--dev", str(dev)])
    output = capsys.readouterr().out

    assert exit_code == 1
    assert "exact duplicates 1" in output and "RESULT: FAIL" in output
    assert "SECRET-ID" not in output and "Khazanah" not in output and "JPA PPN" not in output


def test_overlap_cli_shows_case_details_only_with_the_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dev = _write_cases(tmp_path / "dev.yaml", {"d1": "Am I eligible for JPA PPN?"})
    sealed = _write_cases(tmp_path / "sealed.yaml", {"SECRET-ID-8": "Am I eligible for JPA PPN?"})

    sealed_cli.main(["overlap", str(sealed), "--dev", str(dev), "--details"])

    assert "SECRET-ID-8" in capsys.readouterr().out


def test_overlap_cli_passes_an_independent_set(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dev = _write_cases(tmp_path / "dev.yaml", {"d1": "Am I eligible for JPA PPN?"})
    sealed = _write_cases(tmp_path / "sealed.yaml", {"s1": SECRET_TEXT})

    exit_code = sealed_cli.main(["overlap", str(sealed), "--dev", str(dev)])

    assert exit_code == 0
    assert "RESULT: PASS" in capsys.readouterr().out


def test_verify_cli_needs_the_file_and_the_expected_hash(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sealed = _write_cases(tmp_path / "sealed.yaml", {"s1": SECRET_TEXT})
    digest = file_sha256(sealed)

    assert sealed_cli.main(["verify", str(sealed), digest]) == 0
    assert "OK" in capsys.readouterr().out
    assert sealed_cli.main(["verify", str(sealed), "0" * 64]) == 1
    assert "MISMATCH" in capsys.readouterr().out
    assert sealed_cli.main(["verify", str(sealed)]) == 2  # missing expected hash: usage
    assert "verify" in capsys.readouterr().out
    assert sealed_cli.main(["hash", str(sealed)]) == 0
    assert capsys.readouterr().out.strip() == digest


def test_blind_sample_removes_labels_and_preserves_only_context(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sealed = tmp_path / "private-sealed.yaml"
    output = tmp_path / "blind-sample.yaml"
    secret = "SENTINEL_PRIVATE_GOLD_LABEL"
    sealed.write_text(
        yaml.safe_dump(
            {
                "cases": [
                    {
                        "id": "private-id-1",
                        "text": "private utterance for blind label",
                        "history": ["prior turn"],
                        "state": {"last_proposal": True},
                        "intent": secret,
                        "mode": "actual",
                        "route": "proposal",
                        "clarify": None,
                        "language": "en",
                        "changes": [{"attribute": "cgpa", "value": 3.9}],
                        "resolves_to": ["sch-secret"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    assert sealed_cli.main(["blind-sample", str(sealed), str(output), "1", "42"]) == 0
    console = capsys.readouterr().out
    sampled = yaml.safe_load(output.read_text(encoding="utf-8"))["cases"][0]

    assert set(sampled) == {"id", "text", "history", "state", "intent", "mode", "route", "clarify"}
    assert sampled["history"] == ["prior turn"]
    assert sampled["state"] == {"last_proposal": True}
    assert all(sampled[field] is None for field in ("intent", "mode", "route", "clarify"))
    assert "private-id-1" not in console and "private utterance" not in console
    assert secret not in console and "wrote 1 unlabelled cases" in console


def test_blind_sample_refuses_repo_paths_and_existing_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sealed = tmp_path / "private-sealed.yaml"
    _write_cases(sealed, {"private-id": "private utterance for blind label"})
    repo_target = sealed_cli.REPOSITORY_ROOT / "sealed-sample-must-not-be-created.yaml"
    assert sealed_cli.main(["blind-sample", str(sealed), str(repo_target), "1"]) == 2
    assert "outside the repository" in capsys.readouterr().out

    output = tmp_path / "existing.yaml"
    output.write_text("keep", encoding="utf-8")
    assert sealed_cli.main(["blind-sample", str(sealed), str(output), "1"]) == 2
    assert output.read_text(encoding="utf-8") == "keep"
    assert "already exists" in capsys.readouterr().out

    missing_parent_output = tmp_path / "missing-parent" / "new-sample.yaml"
    assert sealed_cli.main(["blind-sample", str(sealed), str(missing_parent_output), "1"]) == 2
    assert "parent directory must already exist" in capsys.readouterr().out


def test_blind_sample_parser_errors_do_not_echo_sealed_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sealed = tmp_path / "malformed-sealed.yaml"
    output = tmp_path / "blind-sample.yaml"
    sentinel = "SENTINEL_NEVER_PRINT_THIS_SEALED_TEXT"
    sealed.write_text(f"cases: [\n  text: {sentinel}\n    broken: [\n", encoding="utf-8")

    assert sealed_cli.main(["blind-sample", str(sealed), str(output), "1"]) == 2
    captured = capsys.readouterr()
    assert sentinel not in captured.out + captured.err


def test_agreement_cli_hides_case_ids_unless_details_is_given(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _write_cases(tmp_path / "a.yaml", {"SECRET-ID-1": SECRET_TEXT})
    second = tmp_path / "b.yaml"
    second.write_text(
        yaml.safe_dump(
            {
                "cases": [
                    {
                        "id": "SECRET-ID-1",
                        "intent": "help",
                        "mode": None,
                        "route": "help",
                        "clarify": None,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    assert agreement_cli.main([str(first), str(second)]) == 1
    hidden = capsys.readouterr().out
    assert agreement_cli.main([str(first), str(second), "--details"]) == 1
    shown = capsys.readouterr().out

    assert "disagreements 1" in hidden and "SECRET-ID-1" not in hidden
    assert "SECRET-ID-1" in shown
