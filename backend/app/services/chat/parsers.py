from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from app.domain.common_validators import normalize_and_validate_study_level

_NUMBER = re.compile(r"(?<![\w.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w.])")
_AMOUNT = re.compile(r"(?i)(?:rm\s*)?(\d[\d,]*(?:\.\d+)?)\s*(k)?")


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
    return any(token in text for token in ("per month", "monthly", "/month", "a month", "sebulan"))


def income_is_ambiguous(message: str) -> bool:
    text = message.casefold()
    explicit_unknown_ambiguous = any(token in text for token in ("nothing", "none", "tiada"))
    return explicit_unknown_ambiguous
