from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from app.domain.common_validators import normalize_and_validate_study_level

_CJK_CHARACTERS = r"\u3400-\u9fff\uf900-\ufaff"
_NUMBER = re.compile(
    rf"(?:(?<![\w.])|(?<=[{_CJK_CHARACTERS}]))"
    rf"(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?"
    rf"(?:(?![\w.])|(?=[{_CJK_CHARACTERS}]))"
)
_CURRENCY_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_])RM\s*(?P<number>\d{1,3}(?:,\d{3})+|\d+)"
    r"(?:\.(?P<fraction>\d+))?(?P<thousands>\s*k)?(?![A-Za-z0-9_])",
    re.I,
)
_EXPLICIT_UNKNOWN = re.compile(
    r"\b(?:don['’]t know|do not know|unknown|not sure|not known|no idea|"
    r"tak tahu|tidak tahu|tak pasti|tidak pasti|tak diketahui|tidak diketahui)\b",
    re.I,
)
_UNKNOWN_ATTRIBUTE_TERMS = {
    "household_income": re.compile(r"\b(?:household\s+income|income|pendapatan)\b", re.I),
    "cgpa": re.compile(r"\b(?:cgpa|gpa|pngk)\b", re.I),
    "study_level": re.compile(
        r"\b(?:study\s+level|education\s+level|undergraduate|postgraduate|peringkat)\b", re.I
    ),
    "intended_field": re.compile(
        r"\b(?:field(?:\s+of\s+study)?|major|course|bidang|jurusan)\b", re.I
    ),
    "field_of_study": re.compile(
        r"\b(?:field(?:\s+of\s+study)?|major|course|bidang|jurusan)\b", re.I
    ),
}
_AMOUNT = re.compile(r"(?i)(?:rm\s*)?(\d[\d,]*(?:\.\d+)?)\s*(k)?")
_MONTHLY_PERIOD = re.compile(
    r"\b(?:per[ -]month|monthly|a month|each month|every month)\b|/month\b|"
    r"\b(?:sebulan|setiap bulan|bulanan|per bulan)\b|每月|每个月|一个月"
)
_MONTHLY_NEGATION = re.compile(
    r"\b(?:not|isn't|is not|bukan|tidak)\s+"
    r"(?:(?:per|a|each|every)\s+)?(?:monthly|month|sebulan|setiap bulan|bulanan|per bulan)\b|"
    r"(?:不是|并非|不|非)\s*(?:每月|每个月|一个月|月收入)"
)


def parse_amount(raw: str) -> Decimal | None:
    match = _AMOUNT.search(raw.strip())
    if not match:
        return None
    try:
        amount = Decimal(match.group(1).replace(",", ""))
        return amount * 1000 if match.group(2) else amount
    except InvalidOperation:
        return None


def parse_cgpa(raw: str) -> Decimal | None:
    match = _NUMBER.search(raw.strip())
    if not match:
        return None
    try:
        value = Decimal(match.group().replace(",", ""))
    except InvalidOperation:
        return None
    return value if Decimal("0") <= value <= Decimal("4") else None


def normalize_study_level(raw: str) -> str | None:
    try:
        return normalize_and_validate_study_level(raw)
    except ValueError:
        return None


def normalize_grounding_text(value: str) -> str:
    return " ".join(re.sub(r"[^\w.]+", " ", value.casefold()).split())


def numbers_in_text(text: str) -> set[str]:
    values: set[str] = set()
    for match in _NUMBER.finditer(text):
        try:
            number = Decimal(match.group().replace(",", ""))
            values.add(format(number, "f"))
            if text[match.end() : match.end() + 1].casefold() == "k":
                values.add(format(number * 1000, "f"))
        except InvalidOperation:
            continue
    for match in _CURRENCY_NUMBER.finditer(text):
        raw = match.group("number").replace(",", "")
        if match.group("fraction"):
            raw = f"{raw}.{match.group('fraction')}"
        try:
            number = Decimal(raw)
            values.add(format(number, "f"))
            if match.group("thousands"):
                values.add(format(number * 1000, "f"))
        except InvalidOperation:
            continue
    return values


def numbers_are_grounded(message: str, slots: list[str]) -> bool:
    mentioned = numbers_in_text(message)
    for raw in slots:
        parsed = parse_amount(raw)
        cgpa = parse_cgpa(raw)
        candidate = (
            format(parsed, "f")
            if parsed is not None
            else (format(cgpa, "f") if cgpa is not None else None)
        )
        if candidate is not None and candidate not in mentioned:
            return False
    return True


def income_has_monthly_period(message: str) -> bool:
    text = message.casefold()
    if _MONTHLY_NEGATION.search(text):
        return False
    return _MONTHLY_PERIOD.search(text) is not None


def income_is_ambiguous(message: str) -> bool:
    text = message.casefold()
    explicit_unknown_ambiguous = any(token in text for token in ("nothing", "none", "tiada"))
    return explicit_unknown_ambiguous


def has_explicit_unknown_answer(message: str, attribute: str) -> bool:
    attribute_pattern = _UNKNOWN_ATTRIBUTE_TERMS.get(attribute)
    if attribute_pattern is None:
        return False
    boundaries = re.compile(r"[.!?;。！？；\n]")
    for cue in _EXPLICIT_UNKNOWN.finditer(message):
        left_boundary = max(
            (match.end() for match in boundaries.finditer(message, 0, cue.start())),
            default=0,
        )
        right_match = boundaries.search(message, cue.end())
        right_boundary = right_match.start() if right_match else len(message)
        clause = message[left_boundary:right_boundary]
        if attribute_pattern.search(clause):
            return True
    return False
