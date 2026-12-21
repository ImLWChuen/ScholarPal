"""Tests for evaluation.custodian_tools. Synthetic data only."""

import pytest
import yaml

from evaluation import agreement as ag
from evaluation import custodian_tools as ct


def _labels(n=10):
    return {
        f"c{i}": {"id": f"c{i}", "text": f"t{i}", "intent": "help", "route": "help"}
        for i in range(n)
    }


def test_fresh_sample_excludes_and_strips_labels():
    rows = ct.fresh_sample(_labels(), {"c0", "c1", "c2"}, 5, seed=1)
    ids = {r["id"] for r in rows}
    assert len(ids) == 5 and not ids & {"c0", "c1", "c2"}
    assert all(set(r) <= {"id", "text", "history"} for r in rows)


def test_fresh_sample_is_seeded():
    a = ct.fresh_sample(_labels(), set(), 4, seed=3)
    assert a == ct.fresh_sample(_labels(), set(), 4, seed=3)


def test_fresh_sample_includes_all_unseen_clarifications_plus_random_cases():
    labels = _labels(12)
    labels["c3"]["clarify"] = "missing_value"
    labels["c4"]["clarify"] = "income_period"
    rows = ct.fresh_sample(labels, {"c0"}, 4, seed=1)
    ids = {row["id"] for row in rows}
    assert {"c3", "c4"} <= ids
    assert len(rows) == 6  # two clarifications plus four random non-clarification cases
    assert all(set(row) <= {"id", "text", "history"} for row in rows)


def test_fresh_sample_too_few():
    with pytest.raises(ValueError):
        ct.fresh_sample(_labels(5), {"c0", "c1"}, 4, seed=1)


def test_refuses_existing_output(tmp_path):
    (tmp_path / "s.yaml").write_text(yaml.safe_dump({"cases": list(_labels().values())}))
    (tmp_path / "x.txt").write_text("c0\n")
    (tmp_path / "out.yaml").write_text("x")
    argv = [
        "fresh-sample",
        str(tmp_path / "s.yaml"),
        str(tmp_path / "x.txt"),
        str(tmp_path / "out.yaml"),
        "--seed",
        "1",
    ]
    assert ct.main(argv) == 2


def test_list_ids_writes_private_ids_and_prints_only_count(tmp_path, capsys):
    sample = tmp_path / "blind-sample.yaml"
    output = tmp_path / "EXCLUDE.txt"
    sentinel = "PRIVATE_UTTERANCE_SENTINEL"
    sample.write_text(
        yaml.safe_dump(
            {
                "cases": [
                    {"id": "sample-b", "text": sentinel},
                    {"id": "sample-a", "text": "another private utterance"},
                ]
            }
        ),
        encoding="utf-8",
    )

    assert ct.main(["list-ids", str(sample), str(output)]) == 0

    assert output.read_text(encoding="utf-8").splitlines() == ["sample-a", "sample-b"]
    printed = capsys.readouterr().out
    assert "wrote 2 case IDs" in printed
    assert "sample-a" not in printed and "sample-b" not in printed and sentinel not in printed


def test_list_ids_refuses_to_overwrite(tmp_path):
    sample = tmp_path / "blind-sample.yaml"
    output = tmp_path / "EXCLUDE.txt"
    sample.write_text(yaml.safe_dump({"cases": [{"id": "sample-a", "text": "private"}]}))
    output.write_text("keep-this\n", encoding="utf-8")

    assert ct.main(["list-ids", str(sample), str(output)]) == 2
    assert output.read_text(encoding="utf-8") == "keep-this\n"


def test_label_changes_counts_without_ids():
    old = {"1": {"clarify": "missing_value"}, "2": {"clarify": None}}
    new = {"1": {"clarify": "mode_unclear"}, "2": {"clarify": ""}}
    r = ct.label_changes(old, new)
    assert r["cases_changed"] == 1 and r["per_field"]["clarify"] == 1


def test_agreement_exclude():
    a = {"1": {"intent": "x"}, "2": {"intent": "y"}, "3": {"intent": "x"}}
    b = {"1": {"intent": "x"}, "2": {"intent": "x"}, "3": {"intent": "x"}}
    r = ag.compare(a, b, fields=("intent",), exclude={"2"})
    assert r["n_compared"] == 2 and r["n_excluded"] == 1
    assert r["fields"]["intent"]["agreement"] == 1.0
