"""Custodian-only aggregate tools for updating and sampling private labels.

Examples (run locally, with all files outside the repository)::

    python -m evaluation.custodian_tools label-diff SEALED_old.yaml SEALED.yaml
    python -m evaluation.custodian_tools list-ids BLIND_SAMPLE.yaml EXCLUDE.txt
    python -m evaluation.custodian_tools fresh-sample SEALED.yaml EXCLUDE.txt \
        FRESH.yaml --n 20 --seed 7

EXCLUDE.txt contains ids already seen or discussed by the blind labeler. The fresh
sample includes every unseen clarification case plus ``--n`` random unseen cases.
Keep the source, exclusion list, output, and label files private.
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path
from typing import Any

import yaml

from evaluation.agreement import FIELDS, _norm, load_labels

KEEP = ("id", "text", "history")
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


class InsufficientFreshCases(ValueError):
    def __init__(self, available: int, requested: int) -> None:
        self.available = available
        self.requested = requested
        super().__init__("insufficient fresh cases")


def _outside_repository(path: Path) -> bool:
    try:
        path.resolve().relative_to(REPOSITORY_ROOT.resolve())
        return False
    except ValueError:
        return True


def fresh_sample(
    labels: dict[str, dict[str, Any]], exclude: set[str], n: int, seed: int
) -> list[dict[str, Any]]:
    """Select unseen clarification cases plus ``n`` seeded random non-clarification cases."""
    if n < 1:
        raise ValueError("random sample size must be positive")
    excluded = {str(item) for item in exclude}
    unseen = sorted(set(labels) - excluded)
    clarification = [case_id for case_id in unseen if _norm(labels[case_id].get("clarify"))]
    clarification_set = set(clarification)
    random_pool = [case_id for case_id in unseen if case_id not in clarification_set]
    if len(random_pool) < n:
        raise InsufficientFreshCases(len(random_pool), n)

    selected = clarification + random.Random(seed).sample(random_pool, n)
    rows: list[dict[str, Any]] = []
    for case_id in selected:
        source = labels[case_id]
        if not isinstance(source.get("text"), str):
            raise ValueError("a selected case has invalid text")
        history = source.get("history", [])
        if not isinstance(history, list) or not all(isinstance(item, str) for item in history):
            raise ValueError("a selected case has invalid history")
        row = {key: source[key] for key in KEEP if key in source}
        rows.append(row)
    return rows


def label_changes(old: dict[str, dict[str, Any]], new: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Count label changes on shared ids without returning any ids."""
    shared = set(old) & set(new)
    per_field = {
        field: sum(
            _norm(old[case_id].get(field)) != _norm(new[case_id].get(field)) for case_id in shared
        )
        for field in FIELDS
    }
    changed = sum(
        any(_norm(old[case_id].get(field)) != _norm(new[case_id].get(field)) for field in FIELDS)
        for case_id in shared
    )
    return {
        "compared": len(shared),
        "cases_changed": changed,
        "only_in_old": len(set(old) - set(new)),
        "only_in_new": len(set(new) - set(old)),
        "per_field": per_field,
    }


def _read_exclude(path: Path) -> set[str]:
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)

    fresh = sub.add_parser("fresh-sample")
    fresh.add_argument("sealed", type=Path)
    fresh.add_argument("exclude", type=Path)
    fresh.add_argument("out", type=Path)
    fresh.add_argument(
        "--n",
        type=int,
        default=20,
        help="random unseen cases, in addition to unseen clarification cases",
    )
    fresh.add_argument("--seed", type=int, required=True)

    list_ids = sub.add_parser("list-ids", help="write sample case IDs to a private exclusion file")
    list_ids.add_argument("sample", type=Path)
    list_ids.add_argument("out", type=Path)

    diff = sub.add_parser("label-diff")
    diff.add_argument("old", type=Path)
    diff.add_argument("new", type=Path)

    args = parser.parse_args(argv)
    if args.cmd == "fresh-sample":
        paths = [args.sealed, args.exclude, args.out]
    elif args.cmd == "list-ids":
        paths = [args.sample, args.out]
    else:
        paths = [args.old, args.new]
    if any(not _outside_repository(path) for path in paths):
        print("error: sealed and private files must be outside the repository", file=sys.stderr)
        return 2

    if args.cmd == "list-ids":
        if args.out.exists():
            print("error: refusing to overwrite an existing output file")
            return 2
        if not args.out.parent.is_dir():
            print("error: output parent directory must already exist")
            return 2
        try:
            labels = load_labels(args.sample)
            with args.out.open("x", encoding="utf-8", newline="\n") as handle:
                handle.writelines(f"{case_id}\n" for case_id in sorted(labels))
        except Exception as error:
            # YAML parser exceptions may include excerpts from private input.
            print(f"error: list-ids failed ({type(error).__name__})", file=sys.stderr)
            return 2
        print(f"wrote {len(labels)} case IDs to the private exclusion file")
        return 0

    if args.cmd == "fresh-sample":
        if args.out.exists():
            print("error: refusing to overwrite an existing output file")
            return 2
        if not args.out.parent.is_dir():
            print("error: output parent directory must already exist")
            return 2
        try:
            labels = load_labels(args.sealed)
            exclude = _read_exclude(args.exclude)
            rows = fresh_sample(labels, exclude, args.n, args.seed)
            payload = yaml.safe_dump({"cases": rows}, allow_unicode=True, sort_keys=False)
            with args.out.open("x", encoding="utf-8") as handle:
                handle.write(payload)
        except InsufficientFreshCases as error:
            print(
                f"error: only {error.available} unseen random cases available; "
                f"need {error.requested}"
            )
            return 1
        except Exception as error:
            # YAML parser exceptions may include excerpts from sealed input.
            print(f"error: fresh-sample failed ({type(error).__name__})", file=sys.stderr)
            return 2
        random_count = args.n
        total_unseen = len(labels) - len(exclude & set(labels))
        print(
            f"unseen available: {total_unseen}; clarification cases included: "
            f"{len(rows) - random_count}; random cases: {random_count}; total written: {len(rows)}"
        )
        return 0

    try:
        result = label_changes(load_labels(args.old), load_labels(args.new))
    except Exception as error:
        # Do not echo parser details or source content.
        print(f"error: label-diff failed ({type(error).__name__})", file=sys.stderr)
        return 2
    print(
        f"compared: {result['compared']}; cases with any label change: {result['cases_changed']}; "
        f"only in old: {result['only_in_old']}; only in new: {result['only_in_new']}"
    )
    for field, count in result["per_field"].items():
        print(f"  {field}: {count} changed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
