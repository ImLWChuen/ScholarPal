"""Deterministic evidence checks for simple numeric requirements."""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, Field

from app.domain.shared_enums import EvidenceLabel


class NumericVerificationResult(BaseModel):
    verdict: EvidenceLabel | None
    confidence: float = Field(ge=0, le=1)
    reason_code: str
    extracted_value: str | None = None
    extracted_operator: str | None = None
    qualifiers: list[str] = Field(default_factory=list)
    explanation: str


_FIELD_MARKERS = {
    "age_max": r"\b(age|aged|years?|umur|usia|tahun)\b",
    "academic_cgpa": r"\b(cgpa|pngk)\b",
    "household_income": r"\b(income|pendapatan|RM|MYR)(?![a-z])",
    "household_income_max": r"\b(income|pendapatan|RM|MYR)(?![a-z])",
    "work_experience_years": r"\b(experience|pengalaman)\b",
}
_OPS = {
    "lte": (
        "not exceeding|not more than|no more than|at most|maximum|max|up to|"
        "tidak melebihi|maksimum|tidak lebih daripada|<="
    ),
    "gte": (
        "at least|minimum|min|not less than|no less than|"
        "sekurang-kurangnya|tidak kurang daripada|>="
    ),
    "lt": "below|less than|under|younger than|kurang daripada|di bawah|<",
    "gt": "above|more than|over|greater than|melebihi|lebih daripada|>",
}
_WORDS = dict(
    zip(
        "one two three four five six seven eight nine ten eleven "
        "twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split(),
        range(1, 21),
        strict=True,
    )
)
_OPERATORS = re.compile(
    "|".join(f"(?P<{key}>(?<![a-z])(?:{phrases})(?![a-z]))" for key, phrases in _OPS.items()), re.I
)
_NUMBERS = re.compile(
    r"(?<![\d.,])\d+(?:,\d{3})*(?:\.\d+)?|\b(?:" + "|".join(_WORDS) + r")\b", re.I
)
_THRESHOLD_PREFIX = re.compile(
    r"[.:]?\s*(?:(?:of|cgpa|pngk|age|income|umur|usia|pendapatan|sebanyak|isi|rumah|rm|myr)"
    r"\b[.:]?\s*)*",
    re.I,
)
_QUALIFIERS = re.compile(
    r"as at the enrolment date|at enrolment|bachelor['’]s degree programme|"
    r"foundation studies|master['’]s programme|doctorate programme|\b(?:SPM|STPM|full-time)\b",
    re.I,
)
_MONTHS = (
    "january/januari february/februari march/mac april may/mei june/jun july/julai "
    "august/ogos september october/oktober november december/disember"
).split()
_MONTH_INDEX = {
    alias: i
    for i, group in enumerate(_MONTHS, 1)
    for name in group.split("/")
    for alias in (name, name[:3])
}
_DATE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|\d{1,2}\s+(?:"
    + "|".join(_MONTH_INDEX)
    + r")\s+\d{4})\b",
    re.I,
)


def _date_value(token: str) -> date:
    if "-" in token:
        return date.fromisoformat(token)
    day, month, year = re.split(r"/|\s+", token.lower())
    return date(int(year), int(month) if month.isdigit() else _MONTH_INDEX[month], int(day))


def _claimed_date_value(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    token = str(value)
    try:
        return datetime.fromisoformat(token.replace("Z", "+00:00")).date()
    except ValueError:
        return _date_value(token)


_ANNUAL_PERIOD = re.compile(
    r"\b(?:per\s+annum|per\s+year|annually|yearly|a\s+year|setahun|tahunan)\b"
    r"|\bp\.a\.(?!\w)|/\s*(?:year|yr|annum)\b",
    re.I,
)


def verify_numeric_claim(
    *,
    req_type: str,
    operator: str,
    value: Any,
    source_excerpt: str | None,
    excerpt_location: dict[str, Any] | None = None,
) -> NumericVerificationResult:
    location = excerpt_location or {}
    text = location.get("matched_text") or source_excerpt or ""
    qualifiers = list(dict.fromkeys(_QUALIFIERS.findall(text)))

    def outcome(reason, explanation, verdict=None, confidence=0.0, observed=None, op=None):
        return NumericVerificationResult(
            verdict=verdict,
            confidence=confidence,
            reason_code=reason,
            extracted_value=observed,
            extracted_operator=op,
            qualifiers=qualifiers,
            explanation=explanation,
        )

    status = location.get("status")
    if status == "not_found":
        warnings = ", ".join(location.get("warnings", []))
        return outcome(
            "excerpt_not_found",
            f"Quote absent from snapshot. {warnings}".strip(),
            EvidenceLabel.UNCLEAR,
        )
    if status == "ambiguous_match":
        return outcome(
            "excerpt_ambiguous", "Multiple source passages match.", EvidenceLabel.UNCLEAR
        )
    if status == "missing_excerpt" or not text.strip():
        return outcome("missing_excerpt", "No quote supplied.", EvidenceLabel.UNCLEAR)

    def defer():
        return outcome("requires_semantic_verification", "The requirement needs contextual review.")

    if req_type in {"household_income", "household_income_max"} and (
        annual := _ANNUAL_PERIOD.search(text)
    ):
        if annual.group() not in qualifiers:
            qualifiers.append(annual.group())
        return outcome(
            "annual_income_unit_requires_review",
            "Income threshold uses an annual period while eligibility evaluates RM/month.",
        )

    if req_type == "deadline":
        dates = _DATE.findall(text)
        if (
            len(dates) != 1
            or operator not in {"eq", "lte"}
            or not re.search(r"deadline|closing date|closes|by|tarikh tutup", text, re.I)
        ):
            return defer()
        try:
            claimed = _claimed_date_value(value)
            observed = _date_value(dates[0])
        except (ValueError, KeyError):
            return defer()
        parsed_op = operator
    elif req_type in _FIELD_MARKERS:
        nums = list(_NUMBERS.finditer(text))
        ops = list(_OPERATORS.finditer(text))
        if not nums:
            return outcome("no_numeric_clause_detected", "No numeric threshold found.")
        if not re.search(_FIELD_MARKERS[req_type], text, re.I):
            return defer()
        if len(nums) != 1 or len(ops) != 1 or ops[0].end() > nums[0].start():
            return defer()
        # Only bind a comparator to its adjacent threshold or a known field label.
        between = text[ops[0].end() : nums[0].start()].strip()
        if not _THRESHOLD_PREFIX.fullmatch(between):
            return defer()
        token = nums[0].group().lower()
        try:
            observed = Decimal(str(_WORDS.get(token, token.replace(",", ""))))
            claimed = Decimal(str(value).replace(",", ""))
        except InvalidOperation:
            return defer()
        if not claimed.is_finite() or operator not in {"eq", "lt", "lte", "gt", "gte"}:
            return defer()
        if req_type == "academic_cgpa" and not (0 <= observed <= 4 and 0 <= claimed <= 4):
            return defer()
        parsed_op = ops[0].lastgroup
    else:
        return defer()
    if parsed_op != operator:
        return outcome(
            "operator_contradiction",
            "Comparison operators differ.",
            EvidenceLabel.CONTRADICTED,
            0.98,
            str(observed),
            parsed_op,
        )
    if claimed != observed:
        return outcome(
            "numeric_value_contradiction",
            "Threshold values differ.",
            EvidenceLabel.CONTRADICTED,
            0.99,
            str(observed),
            parsed_op,
        )
    return outcome(
        "numeric_match",
        "Threshold and operator agree.",
        EvidenceLabel.SUPPORTED,
        0.98,
        str(observed),
        parsed_op,
    )
