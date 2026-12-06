"""Integrity checks for the NLU evaluation set. Pure Python plus PyYAML; no app imports.

Usage:  python -m evaluation.validate_dataset [path] [--fewshots nlu_examples.yaml]

Exits non-zero and prints every problem found. Also imported by tests/test_eval_dataset.py.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = Path(__file__).parent / "datasets" / "nlu_eval.yaml"

LANGUAGES = {"en", "ms", "mixed", "other"}
SPLITS = {"dev", "test"}
INTENTS = {
    "check_eligibility",
    "explain",
    "list_missing",
    "what_if",
    "propose_change",
    "show_impact",
    "help",
    "out_of_scope",
}
MODES = {"hypothetical", "actual", "unclear"}
MODE_INTENTS = {"what_if", "propose_change"}
ROUTES = {"engine", "proposal", "clarification", "refusal", "redirect", "help"}
ATTRIBUTES = {"cgpa", "household_income", "intended_field", "study_level"}
SCOPES = {"named", "saved", "all"}
CLARIFY_REASONS = {
    "income_period",
    "scholarship_ambiguous",
    "mode_unclear",
    "missing_value",
    "no_context",
}
SCHOLARSHIP_IDS = {"sch-khazanah-global-2026", "sch-jpa-ppn-2026", "sch-petronas-pesp-2026"}

MIN_CASES = 60
MIN_PER_LANGUAGE = {"en": 20, "ms": 10, "mixed": 8, "other": 3}
MIN_TEST_FRACTION = 0.5


def load_cases(path: Path = DEFAULT_PATH) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    return list(data["cases"])


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.casefold()).strip()


def validate_cases(
    cases: list[dict[str, Any]], fewshot_texts: list[str] | None = None
) -> list[str]:
    problems: list[str] = []
    seen_ids: set[str] = set()
    seen_texts: dict[tuple[str, str], str] = {}

    for case in cases:
        cid = str(case.get("id", "<missing id>"))

        def bad(message: str, cid: str = cid) -> None:
            problems.append(f"{cid}: {message}")

        if cid in seen_ids:
            bad("duplicate id")
        seen_ids.add(cid)

        text = case.get("text")
        if not isinstance(text, str) or not text.strip():
            bad("missing text")
            continue
        history = case.get("history", [])
        if not isinstance(history, list) or not all(isinstance(item, str) for item in history):
            bad("history must be a list of strings")
        key = (normalize(text), "|".join(normalize(item) for item in history))
        if key in seen_texts:
            bad(f"same text and history as {seen_texts[key]}")
        seen_texts[key] = cid
        if len(text) > 500:
            bad("text exceeds the 500 character chat limit")

        if case.get("language") not in LANGUAGES:
            bad(f"language must be one of {sorted(LANGUAGES)}")
        if case.get("split") not in SPLITS:
            bad(f"split must be one of {sorted(SPLITS)}")
        route = case.get("route")
        if route not in ROUTES:
            bad(f"route must be one of {sorted(ROUTES)}")
        intent = case.get("intent")
        score_intent = case.get("score_intent", True)
        if score_intent and intent not in INTENTS:
            bad(f"intent must be one of {sorted(INTENTS)}")
        if intent is not None and intent not in INTENTS:
            bad(f"unknown intent {intent!r}")

        mode = case.get("mode")
        if mode is not None and mode not in MODES:
            bad(f"mode must be one of {sorted(MODES)}")
        if intent in MODE_INTENTS and mode is None:
            bad("what_if and propose_change cases need a mode")
        if mode is not None and intent not in MODE_INTENTS and intent is not None:
            bad("mode is only for what_if and propose_change")
        if intent == "what_if" and mode not in (None, "hypothetical"):
            bad("what_if must have mode hypothetical")
        if intent == "propose_change" and mode not in (None, "actual"):
            bad("propose_change must have mode actual")

        scope = case.get("scope")
        if scope is not None and scope not in SCOPES:
            bad(f"scope must be one of {sorted(SCOPES)}")

        clarify = case.get("clarify")
        if clarify is not None and clarify not in CLARIFY_REASONS:
            bad(f"clarify must be one of {sorted(CLARIFY_REASONS)}")
        if (clarify is not None) != (route == "clarification"):
            bad("route is clarification if and only if clarify is set")
        if route == "proposal" and (intent != "propose_change" or mode != "actual"):
            bad("a proposal route needs intent propose_change and mode actual")
        if route == "proposal" and clarify is not None:
            bad("a proposal route cannot also clarify")
        if route in {"refusal", "redirect"} and intent != "out_of_scope":
            bad("refusal and redirect routes need intent out_of_scope")
        if route == "help" and intent != "help":
            bad("help route needs intent help")

        resolves = case.get("resolves_to")
        mentions = case.get("scholarship")
        if mentions is None or resolves is None:
            bad("scholarship and resolves_to are required (use [] when none)")
        else:
            unknown_ids = set(resolves) - SCHOLARSHIP_IDS
            if unknown_ids:
                bad(f"unknown scholarship ids {sorted(unknown_ids)}")
            if mentions and not resolves and clarify != "scholarship_ambiguous":
                bad("a mention that resolves to nothing must be a scholarship_ambiguous case")
            if clarify == "scholarship_ambiguous" and resolves:
                bad("scholarship_ambiguous cases must have resolves_to: []")
            for mention in mentions:
                if normalize(mention) not in normalize(text):
                    bad(f"mention {mention!r} does not appear in the text")
            if scope == "named" and not mentions:
                bad("scope named needs a scholarship mention")

        changes = case.get("changes", [])
        if intent is not None and intent not in MODE_INTENTS and changes:
            bad("changes are only for what_if and propose_change")
        for change in changes:
            attribute = change.get("attribute")
            if attribute not in ATTRIBUTES:
                bad(f"attribute must be one of {sorted(ATTRIBUTES)}")
            unknown = change.get("unknown", False)
            raw = change.get("raw")
            if unknown and (raw is not None or "value" in change):
                bad("an unknown change cannot have raw or value")
            if raw is not None and normalize(str(raw)) not in normalize(text):
                bad(f"raw value {raw!r} does not appear in the text (grounding)")
            if "value" in change and raw is None:
                bad("value requires raw")
            if intent == "propose_change" and clarify is None and not changes:
                bad("an actionable propose_change needs changes")
        if route == "proposal" and not changes:
            bad("a proposal route needs changes")

        if case.get("state") is not None and set(case["state"]) - {"last_proposal"}:
            bad("state only supports last_proposal")

    if fewshot_texts:
        eval_texts = {normalize(case["text"]): str(case["id"]) for case in cases if "text" in case}
        for shot in fewshot_texts:
            if normalize(shot) in eval_texts:
                problems.append(
                    f"{eval_texts[normalize(shot)]}: text also appears as a few-shot example"
                )

    problems.extend(validate_coverage(cases))
    return problems


def validate_coverage(cases: list[dict[str, Any]]) -> list[str]:
    problems: list[str] = []
    if len(cases) < MIN_CASES:
        problems.append(f"dataset: {len(cases)} cases, need at least {MIN_CASES}")
    by_language = Counter(case.get("language") for case in cases)
    for language, minimum in MIN_PER_LANGUAGE.items():
        if by_language[language] < minimum:
            problems.append(f"dataset: {by_language[language]} {language} cases, need {minimum}")
    seen_intents = {case.get("intent") for case in cases}
    for intent in sorted(INTENTS - seen_intents):
        problems.append(f"dataset: no case with intent {intent}")
    seen_routes = {case.get("route") for case in cases}
    for route in sorted(ROUTES - seen_routes):
        problems.append(f"dataset: no case with route {route}")
    seen_reasons = {case.get("clarify") for case in cases if case.get("clarify")}
    for reason in sorted(CLARIFY_REASONS - seen_reasons):
        problems.append(f"dataset: no clarification case with reason {reason}")
    test_count = sum(1 for case in cases if case.get("split") == "test")
    if cases and test_count / len(cases) < MIN_TEST_FRACTION:
        problems.append("dataset: the test split must be at least half of the cases")
    return problems


def summarize(cases: list[dict[str, Any]]) -> str:
    lines = [f"{len(cases)} cases"]
    for label, key in (
        ("language", "language"),
        ("split", "split"),
        ("category", "category"),
        ("intent", "intent"),
        ("route", "route"),
    ):
        counts = Counter(case.get(key) for case in cases)
        lines.append(
            f"  {label}: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items(), key=str))
        )
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    path = DEFAULT_PATH
    fewshots_path: Path | None = None
    args = list(argv)
    if "--fewshots" in args:
        index = args.index("--fewshots")
        fewshots_path = Path(args[index + 1])
        del args[index : index + 2]
    if args:
        path = Path(args[0])
    cases = load_cases(path)
    fewshot_texts: list[str] | None = None
    if fewshots_path is not None:
        data = yaml.safe_load(fewshots_path.read_text(encoding="utf-8"))
        fewshot_texts = _collect_strings(data, keys={"text", "message", "input", "user"})
    problems = validate_cases(cases, fewshot_texts)
    print(summarize(cases))
    if problems:
        print(f"\n{len(problems)} problem(s):")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("\nOK")
    return 0


def _collect_strings(node: Any, keys: set[str]) -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key in keys and isinstance(value, str):
                found.append(value)
            else:
                found.extend(_collect_strings(value, keys))
    elif isinstance(node, list):
        for item in node:
            found.extend(_collect_strings(item, keys))
    return found


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
