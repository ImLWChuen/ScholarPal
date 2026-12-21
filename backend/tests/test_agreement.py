"""Tests for evaluation.agreement. Uses synthetic labels only."""

import pytest
import yaml

from evaluation import agreement as ag


def test_perfect_agreement():
    a = ["x", "y", "x", "y"]
    assert ag.percent_agreement(a, a) == 1.0
    assert ag.cohens_kappa(a, a) == 1.0


def test_known_kappa():
    # po = 0.6, both labellers use x and y half the time -> pe = 0.5
    # kappa = (0.6 - 0.5) / (1 - 0.5) = 0.2
    a = ["x"] * 5 + ["y"] * 5
    b = ["x", "x", "x", "y", "y", "y", "y", "y", "x", "x"]
    assert ag.percent_agreement(a, b) == pytest.approx(0.6)
    assert ag.cohens_kappa(a, b) == pytest.approx(0.2)


def test_single_category_edge_case():
    # Kappa is undefined when both raters use only one category; it must not pass the gate.
    assert ag.cohens_kappa(["x", "x"], ["x", "x"]) is None


def test_blank_and_none_are_equal():
    assert ag._norm(None) == ag._norm("  ") == ""


def test_compare_counts_unmatched_without_ids():
    a = {"1": {"intent": "help"}, "2": {"intent": "explain"}}
    b = {"1": {"intent": "help"}, "3": {"intent": "help"}}
    result = ag.compare(a, b, fields=("intent",))
    assert result["n_compared"] == 1
    assert result["only_in_a"] == 1 and result["only_in_b"] == 1


def test_no_overlap_raises():
    with pytest.raises(ValueError):
        ag.compare({"1": {}}, {"2": {}})


def test_report_has_no_case_ids(tmp_path, capsys):
    cases = [
        {
            "id": f"secret-{i}",
            "intent": "help" if i % 2 == 0 else "explain",
            "route": "help" if i % 2 == 0 else "engine",
            "mode": None,
            "clarify": None,
        }
        for i in range(6)
    ]
    for name in ("a.yaml", "b.yaml"):
        (tmp_path / name).write_text(yaml.safe_dump(cases), encoding="utf-8")
    code = ag.main([str(tmp_path / "a.yaml"), str(tmp_path / "b.yaml")])
    out = capsys.readouterr().out
    assert code == 0
    assert "secret" not in out
    assert "PASS" in out


def test_fails_below_target(tmp_path):
    ids = [f"c{i}" for i in range(10)]
    a = [
        {"id": i, "intent": "x" if n < 5 else "y", "route": "engine", "mode": None, "clarify": None}
        for n, i in enumerate(ids)
    ]
    b = [
        {"id": i, "intent": "x" if n % 2 else "y", "route": "engine", "mode": None, "clarify": None}
        for n, i in enumerate(ids)
    ]
    (tmp_path / "a.yaml").write_text(yaml.safe_dump(a), encoding="utf-8")
    (tmp_path / "b.yaml").write_text(yaml.safe_dump(b), encoding="utf-8")
    assert ag.main([str(tmp_path / "a.yaml"), str(tmp_path / "b.yaml")]) == 1


def test_undefined_kappa_fails_gate():
    result = {
        "fields": {
            "intent": {"kappa": None},
            "route": {"kappa": 1.0},
        }
    }
    assert not ag.verdict(result)


def test_missing_field_key_raises():
    a = {"1": {"intent": "help"}}
    with pytest.raises(ValueError):
        ag.compare(a, a, fields=("clarify",))
