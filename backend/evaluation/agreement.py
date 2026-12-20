"""Aggregate agreement between two independent label files.

Usage::

    python -m evaluation.agreement LABELS_A.yaml LABELS_B.yaml
    python -m evaluation.agreement LABELS_A.yaml LABELS_B.yaml --exclude EXCLUDE.txt

Only aggregate counts, percent agreement, and Cohen's kappa are printed by default.
``--details`` prints disagreement case IDs for private custodian review. Keep both
label files and any exclusion list outside the repository and share no per-case data.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

ID_KEY = "id"
FIELDS = ("intent", "mode", "route", "clarify")
KAPPA_TARGET = 0.8
GATED_FIELDS = ("intent", "route")
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _norm(value: Any) -> str:
    """Normalize labels while treating null and blank labels as the same category."""
    return "" if value is None else str(value).strip().casefold()


def percent_agreement(a: list[Any], b: list[Any]) -> float | None:
    """Return observed agreement, or None if no equally-sized observations exist."""
    if not a or len(a) != len(b):
        return None
    return sum(x == y for x, y in zip(a, b, strict=True)) / len(a)


def cohens_kappa(a: list[Any], b: list[Any]) -> float | None:
    """Return Cohen's kappa; it is undefined when expected agreement is 1."""
    if not a or len(a) != len(b):
        return None
    observed = percent_agreement(a, b)
    assert observed is not None
    count_a, count_b = Counter(a), Counter(b)
    n = len(a)
    expected = sum(count_a[label] * count_b[label] for label in count_a) / (n * n)
    if expected == 1.0:
        return None
    return (observed - expected) / (1 - expected)


def _is_outside_repository(path: Path) -> bool:
    try:
        path.resolve().relative_to(REPOSITORY_ROOT.resolve())
        return False
    except ValueError:
        return True


def load_labels(path: Path, id_key: str = ID_KEY) -> dict[str, dict[str, Any]]:
    """Load a dataset-style ``cases`` mapping or a list of case labels."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    cases = data.get("cases") if isinstance(data, dict) else data
    if not isinstance(cases, list):
        raise ValueError("label file schema is invalid")

    labels: dict[str, dict[str, Any]] = {}
    for case in cases:
        if not isinstance(case, dict) or id_key not in case:
            raise ValueError("label file schema is invalid")
        case_id = str(case[id_key])
        if case_id in labels:
            raise ValueError("duplicate case id in label file")
        labels[case_id] = case
    return labels


def compare(
    labels_a: dict[str, dict[str, Any]],
    labels_b: dict[str, dict[str, Any]],
    fields: tuple[str, ...] = FIELDS,
    exclude: set[str] | frozenset[str] = frozenset(),
    include_details: bool = False,
) -> dict[str, Any]:
    """Return aggregate stats and optionally per-field disagreement IDs."""
    excluded = {str(item) for item in exclude}
    shared_all = set(labels_a) & set(labels_b)
    shared = sorted(shared_all - excluded)
    if not shared:
        raise ValueError("no eligible overlapping cases")

    result: dict[str, Any] = {
        "n_compared": len(shared),
        "n_excluded": len(shared_all & excluded),
        "only_in_a": len(set(labels_a) - set(labels_b)),
        "only_in_b": len(set(labels_b) - set(labels_a)),
        "fields": {},
    }
    for field in fields:
        if not any(field in labels[i] for labels in (labels_a, labels_b) for i in shared):
            raise ValueError(f"required label field {field!r} was not found")
        values_a = [_norm(labels_a[i].get(field)) for i in shared]
        values_b = [_norm(labels_b[i].get(field)) for i in shared]
        disagreements = [
            case_id
            for case_id, value_a, value_b in zip(shared, values_a, values_b, strict=True)
            if value_a != value_b
        ]
        field_result = {
            "agreement": percent_agreement(values_a, values_b),
            "kappa": cohens_kappa(values_a, values_b),
            "disagreements": len(disagreements),
        }
        if include_details:
            field_result["disagreement_ids"] = disagreements
        result["fields"][field] = field_result
    return result


def compare_labelings(
    labels_a: list[dict[str, Any]], labels_b: list[dict[str, Any]]
) -> dict[str, Any]:
    """Backward-compatible in-memory helper that returns aggregate counts only."""
    by_a = {str(case[ID_KEY]): case for case in labels_a}
    by_b = {str(case[ID_KEY]): case for case in labels_b}
    shared_ids = [str(case[ID_KEY]) for case in labels_a if str(case[ID_KEY]) in by_b]
    report: dict[str, Any] = {"compared": len(shared_ids), "fields": {}}
    for field in FIELDS:
        values_a = [_norm(by_a[case_id].get(field)) for case_id in shared_ids]
        values_b = [_norm(by_b[case_id].get(field)) for case_id in shared_ids]
        agreement = percent_agreement(values_a, values_b)
        report["fields"][field] = {
            "percent_agreement": agreement,
            "kappa": cohens_kappa(values_a, values_b),
            "disagreements": sum(
                value_a != value_b for value_a, value_b in zip(values_a, values_b, strict=True)
            ),
        }
    return report


def verdict(result: dict[str, Any], target: float = KAPPA_TARGET) -> bool:
    """Undefined kappa does not satisfy a gated agreement target."""
    return all(
        result["fields"][field]["kappa"] is not None and result["fields"][field]["kappa"] >= target
        for field in GATED_FIELDS
    )


def format_report(result: dict[str, Any], target: float = KAPPA_TARGET) -> str:
    lines = [
        f"cases compared: {result['n_compared']} (excluded: {result['n_excluded']})",
        f"only in A: {result['only_in_a']}, only in B: {result['only_in_b']}",
        f"{'field':<22}{'agreement':>10}{'kappa':>8}",
    ]
    for field, stats in result["fields"].items():
        agreement = stats["agreement"]
        kappa = stats["kappa"]
        agreement_text = "n/a" if agreement is None else f"{agreement:.1%}"
        kappa_text = "n/a" if kappa is None else f"{kappa:.3f}"
        lines.append(
            f"{field}: agreement {agreement_text}, kappa {kappa_text}, "
            f"disagreements {stats['disagreements']}"
        )
        if "disagreement_ids" in stats and stats["disagreement_ids"]:
            lines.append(f"  disagreement IDs: {', '.join(stats['disagreement_ids'])}")
    status = "PASS" if verdict(result, target) else "FAIL"
    lines.append(f"kappa >= {target} for {', '.join(GATED_FIELDS)}: {status}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("labels_a", type=Path)
    parser.add_argument("labels_b", type=Path)
    parser.add_argument("--id-key", default=ID_KEY)
    parser.add_argument("--exclude", type=Path, help="private text file, one case id per line")
    parser.add_argument(
        "--details",
        action="store_true",
        help="print disagreement case IDs for private custodian review only",
    )
    args = parser.parse_args(argv)

    paths = [args.labels_a, args.labels_b]
    if args.exclude is not None:
        paths.append(args.exclude)
    if any(not _is_outside_repository(path) for path in paths):
        print("error: label and exclusion files must be outside the repository", file=sys.stderr)
        return 2

    try:
        exclude: set[str] = set()
        if args.exclude is not None:
            exclude = {
                line.strip()
                for line in args.exclude.read_text(encoding="utf-8").splitlines()
                if line.strip()
            }
        result = compare(
            load_labels(args.labels_a, args.id_key),
            load_labels(args.labels_b, args.id_key),
            exclude=exclude,
            include_details=args.details,
        )
    except Exception as error:
        # Parser/YAML errors may include source excerpts; never echo them to the console.
        print(f"error: agreement failed ({type(error).__name__})", file=sys.stderr)
        return 2

    print(format_report(result))
    return 0 if verdict(result) else 1


if __name__ == "__main__":
    sys.exit(main())
