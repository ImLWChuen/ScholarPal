"""Agreement between two independent labellings of the same utterances. Pure Python plus PyYAML.

  python -m evaluation.agreement LABELS_A.yaml LABELS_B.yaml

Both files use the dataset format (a ``cases`` list). Only ids present in both are compared.
Labellers must not see each other's labels. Report percent agreement and Cohen's kappa for
intent, mode, route and clarification reason, and list the ids that disagree so they can be
discussed and resolved.

Custody: by default only aggregate numbers are printed. ``--details`` also lists the disagreeing
case ids; use it only on the custodian's own screen and do not share that output.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

FIELDS = ("intent", "mode", "route", "clarify")


def percent_agreement(a: list[Any], b: list[Any]) -> float | None:
    if not a or len(a) != len(b):
        return None
    return sum(1 for x, y in zip(a, b, strict=True) if x == y) / len(a)


def cohens_kappa(a: list[Any], b: list[Any]) -> float | None:
    """Cohen's kappa for two raters; None when it is undefined (no data, or one label only)."""

    if not a or len(a) != len(b):
        return None
    n = len(a)
    observed = sum(1 for x, y in zip(a, b, strict=True) if x == y) / n
    count_a, count_b = Counter(a), Counter(b)
    expected = sum((count_a[label] / n) * (count_b[label] / n) for label in set(a) | set(b))
    if expected == 1.0:
        return None
    return (observed - expected) / (1 - expected)


def _label(case: dict[str, Any], field: str) -> str:
    value = case.get(field)
    return "none" if value is None else str(value)


def compare_labelings(
    labels_a: list[dict[str, Any]], labels_b: list[dict[str, Any]]
) -> dict[str, Any]:
    by_id_b = {str(case["id"]): case for case in labels_b}
    shared = [(case, by_id_b[str(case["id"])]) for case in labels_a if str(case["id"]) in by_id_b]
    report: dict[str, Any] = {"compared": len(shared), "fields": {}}
    disagreements: dict[str, list[str]] = {}
    for field in FIELDS:
        values_a = [_label(a, field) for a, _ in shared]
        values_b = [_label(b, field) for _, b in shared]
        report["fields"][field] = {
            "percent_agreement": percent_agreement(values_a, values_b),
            "kappa": cohens_kappa(values_a, values_b),
        }
        disagreements[field] = [
            str(a["id"]) for (a, _), x, y in zip(shared, values_a, values_b, strict=True) if x != y
        ]
    report["disagreement_ids"] = disagreements
    return report


def load_cases(path: Path) -> list[dict[str, Any]]:
    return list(yaml.safe_load(path.read_text(encoding="utf-8"))["cases"])


def main(argv: list[str]) -> int:
    args = [item for item in argv if item != "--details"]
    details = "--details" in argv
    if len(args) != 2:
        print(__doc__)
        return 2
    report = compare_labelings(load_cases(Path(args[0])), load_cases(Path(args[1])))
    print(f"compared {report['compared']} cases")
    for field, stats in report["fields"].items():
        agreement, kappa = stats["percent_agreement"], stats["kappa"]
        line = (
            f"  {field:<8} agreement {'-' if agreement is None else f'{agreement:.0%}'}  "
            f"kappa {'-' if kappa is None else f'{kappa:.2f}'}  "
            f"disagreements {len(report['disagreement_ids'][field])}"
        )
        if details:
            line += f"  ids {report['disagreement_ids'][field]}"
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
