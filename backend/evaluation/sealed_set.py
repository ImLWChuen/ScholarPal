"""Tools for a sealed, independent evaluation set. Standard library plus PyYAML only.

  python -m evaluation.sealed_set hash   SEALED.yaml
  python -m evaluation.sealed_set verify SEALED.yaml EXPECTED_SHA256
  python -m evaluation.sealed_set overlap SEALED.yaml --dev nlu_eval.yaml nlu_examples.yaml \
      tests/test_chat.py ... [--details]
  python -m evaluation.sealed_set blind-sample SEALED.yaml OUT.yaml N [SEED]

``hash`` prints the SHA-256 to commit to the repo *before* tuning stops, so the sealed file
cannot be quietly edited afterwards. ``verify`` re-checks it on the day of the official run.
``overlap`` measures how much of the sealed set resembles anything used during
development (the v1 dataset, few-shot examples, parser unit-test strings): it fails on
exact duplicates and when too many cases are near duplicates, because then the set is
not independent.

``blind-sample`` writes N randomly chosen cases with labels removed. Its input and output
must both be outside the repository, and it never overwrites an existing output file.

Custody: the custodian runs these commands. ``overlap`` prints counts and PASS/FAIL only. The
``--details`` flag also prints sealed case ids and utterances, so use it only on the custodian's own
screen and never share its output with the implementer.
"""

from __future__ import annotations

import ast
import hashlib
import random
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import yaml

MIN_TOKENS = 5  # shorter phrases ("What can you do?") are common; they only warn
DEFAULT_THRESHOLD = 0.85
DEFAULT_MAX_FRACTION = 0.20
TEXT_KEYS = {"text", "message", "input", "user"}
BLIND_FIELDS = ("intent", "mode", "route", "clarify")
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_hash(path: Path, expected: str) -> bool:
    return file_sha256(path) == expected.strip().lower()


def normalize_for_overlap(text: str) -> str:
    """Lowercase, replace every number with #, drop punctuation, collapse spaces.

    Numbers are masked so that "what if my cgpa is 3.78" and "what if my cgpa is 3.9" count as the
    same phrasing: an independent author should not just swap the numbers in a development template.
    """

    lowered = re.sub(r"\d+(?:[.,]\d+)*", " # ", text.casefold())
    return " ".join(re.sub(r"[^\w#]+", " ", lowered).split())


def _token_set(normalized: str) -> set[str]:
    return set(normalized.split())


def similarity(a: str, b: str) -> float:
    """Phrasing similarity in [0, 1]: the larger of sequence ratio and token Jaccard."""

    na, nb = normalize_for_overlap(a), normalize_for_overlap(b)
    if not na or not nb:
        return 0.0
    ta, tb = _token_set(na), _token_set(nb)
    jaccard = len(ta & tb) / len(ta | tb) if ta | tb else 0.0
    return max(SequenceMatcher(None, na, nb).ratio(), jaccard)


def _collect_yaml_strings(node: Any) -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "history" and isinstance(value, list):
                found.extend(item for item in value if isinstance(item, str))
            elif key in TEXT_KEYS and isinstance(value, str):
                found.append(value)
            else:
                found.extend(_collect_yaml_strings(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(_collect_yaml_strings(item))
    return found


def collect_texts(path: Path) -> list[str]:
    """Every utterance-like string in a YAML dataset or few-shot file, or a Python test file."""

    if path.suffix in {".yaml", ".yml"}:
        return _collect_yaml_strings(yaml.safe_load(path.read_text(encoding="utf-8")))
    if path.suffix == ".py":
        tree = ast.parse(path.read_text(encoding="utf-8"))
        return [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and len(normalize_for_overlap(node.value).split()) >= MIN_TOKENS
        ]
    raise ValueError(f"unsupported file type: {path}")


def sealed_cases(path: Path) -> list[tuple[str, str]]:
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    return [(str(case["id"]), str(case["text"])) for case in cases]


def find_overlaps(
    sealed: list[tuple[str, str]],
    development_texts: list[str],
    threshold: float = DEFAULT_THRESHOLD,
) -> dict[str, Any]:
    """Compare each sealed text with every development text."""

    exact: list[dict[str, Any]] = []
    near: list[dict[str, Any]] = []
    short_matches: list[dict[str, Any]] = []
    for case_id, text in sealed:
        normalized = normalize_for_overlap(text)
        long_enough = len(normalized.split()) >= MIN_TOKENS
        best_score, best_text = 0.0, ""
        for candidate in development_texts:
            score = similarity(text, candidate)
            if score > best_score:
                best_score, best_text = score, candidate
        if best_score == 1.0 and not long_enough:
            short_matches.append({"id": case_id, "text": text, "matches": best_text})
        elif best_score == 1.0:
            exact.append({"id": case_id, "text": text, "matches": best_text})
        elif best_score >= threshold and long_enough:
            near.append(
                {"id": case_id, "text": text, "matches": best_text, "score": round(best_score, 3)}
            )
    total = len(sealed)
    return {
        "sealed_cases": total,
        "exact_duplicates": exact,
        "near_duplicates": near,
        "near_duplicate_fraction": (len(near) / total) if total else 0.0,
        "short_phrase_matches": short_matches,  # warnings only: "What can you do?" is common
    }


def overlap_gate(result: dict[str, Any], max_fraction: float = DEFAULT_MAX_FRACTION) -> list[str]:
    problems: list[str] = []
    if result["exact_duplicates"]:
        problems.append(f"{len(result['exact_duplicates'])} exact duplicate(s) of development text")
    if result["near_duplicate_fraction"] > max_fraction:
        problems.append(
            f"{result['near_duplicate_fraction']:.0%} of sealed cases resemble development text "
            f"(limit {max_fraction:.0%})"
        )
    return problems


def outside_repository(path: Path) -> bool:
    try:
        path.resolve().relative_to(REPOSITORY_ROOT.resolve())
        return False
    except ValueError:
        return True


def blind_sample(path: Path, count: int, seed: int) -> list[dict[str, Any]]:
    """Return a reproducible sample containing only context and blank comparison labels."""

    if not outside_repository(path):
        raise ValueError("sealed dataset must be outside the repository")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise ValueError("dataset schema is invalid")
    cases = data["cases"]
    if not 1 <= count <= len(cases):
        raise ValueError("sample count is outside the available case count")
    chosen = random.Random(seed).sample(cases, count)
    sample: list[dict[str, Any]] = []
    for case in chosen:
        if not isinstance(case, dict) or "id" not in case or not isinstance(case.get("text"), str):
            raise ValueError("dataset schema is invalid")
        item: dict[str, Any] = {"id": case["id"], "text": case["text"]}
        if case.get("history"):
            item["history"] = list(case["history"])
        if case.get("state"):
            item["state"] = dict(case["state"])
        item.update(dict.fromkeys(BLIND_FIELDS))
        sample.append(item)
    return sample


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "hash":
        print(file_sha256(Path(argv[1])))
        return 0
    if len(argv) == 3 and argv[0] == "verify":
        ok = verify_hash(Path(argv[1]), argv[2])
        print("OK: hash matches" if ok else "MISMATCH: the sealed file has changed")
        return 0 if ok else 1
    if argv[:1] == ["blind-sample"] and len(argv) in {4, 5}:
        try:
            seed = int(argv[4]) if len(argv) == 5 else 20260101
            count = int(argv[3])
        except ValueError:
            print("error: blind-sample arguments are invalid")
            return 2
        source, target = Path(argv[1]).resolve(), Path(argv[2]).resolve()
        if not outside_repository(source) or not outside_repository(target):
            print("error: sealed input and sample output must be outside the repository")
            return 2
        if target.exists():
            print("error: sample output already exists")
            return 2
        if not target.parent.is_dir():
            print("error: sample output parent directory must already exist")
            return 2
        try:
            sample = blind_sample(source, count, seed)
            target.write_text(
                yaml.safe_dump({"cases": sample}, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
        except Exception as error:
            # YAML/parser errors can quote source text. Keep diagnostics opaque on the console.
            print(f"error: blind-sample failed ({type(error).__name__})")
            return 2
        print(f"wrote {len(sample)} unlabelled cases (seed {seed})")
        return 0
    if len(argv) >= 4 and argv[0] == "overlap" and "--dev" in argv:
        details = "--details" in argv
        index = argv.index("--dev")
        sealed_path = Path(argv[1])
        dev_paths = [Path(item) for item in argv[index + 1 :] if not item.startswith("--")]
        development: list[str] = []
        for dev_path in dev_paths:
            development.extend(collect_texts(dev_path))
        result = find_overlaps(sealed_cases(sealed_path), development)
        problems = overlap_gate(result)
        print(
            f"sealed cases {result['sealed_cases']}; development strings {len(development)}; "
            f"exact duplicates {len(result['exact_duplicates'])}; "
            f"near duplicates {len(result['near_duplicates'])} "
            f"({result['near_duplicate_fraction']:.0%}); "
            f"short-phrase matches {len(result['short_phrase_matches'])}"
        )
        if details:
            for item in result["exact_duplicates"] + result["near_duplicates"]:
                print(f"  {item['id']}: {item['text']!r} ~ {item['matches']!r}")
        for problem in problems:
            print(f"FAIL: {problem}")
        print("RESULT: FAIL" if problems else "RESULT: PASS")
        return 1 if problems else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
