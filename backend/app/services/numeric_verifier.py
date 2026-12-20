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
    "age_max": r"\b(?:age|aged|years?|umur|usia|tahun)\b|年龄|年齡|岁|歲",
    "academic_cgpa": r"\b(cgpa|pngk)\b",
    "household_income": r"\b(income|pendapatan|RM|MYR)(?![a-z])",
    "household_income_max": r"\b(income|pendapatan|RM|MYR)(?![a-z])",
    "work_experience_years": r"\b(experience|pengalaman)\b",
}
_OPS = {
    "lte": (
        "not exceeding|not more than|no more than|at most|maximum|max|up to|"
        "tidak melebihi|maksimum|tidak lebih daripada|<=|不超过|不超過|最多|或以下"
    ),
    "gte": (
        "at least|minimum|min|not less than|no less than|"
        "sekurang-kurangnya|tidak kurang daripada|>=|至少|不少于|不少於|最低"
    ),
    "lt": "below|less than|under|younger than|kurang daripada|di bawah|<|以下|未满|未滿|低于|低於",
    "gt": "above|more than|over|greater than|melebihi|lebih daripada|>|以上|超过|超過|高于|高於",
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
    r"foundation studies|master['’]s programme|doctorate programme|"
    r"\b(?:SPM|STPM|UEC|Matriculation|full-time)\b|统考|統考",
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
    r"\d{4}年\d{1,2}月\d{1,2}日|\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|\d{1,2}\s+(?:"
    + "|".join(_MONTH_INDEX)
    + r")\s+\d{4})\b",
    re.I,
)


def _date_value(token: str) -> date:
    zh = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日", token.strip())
    if zh:
        return date(int(zh.group(1)), int(zh.group(2)), int(zh.group(3)))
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
_CGPA_SCALE_SUFFIX = re.compile(
    r"\s*(?:/|out\s+of|daripada)\s*4(?:\.0{1,2})?\b",
    re.I,
)
_SPM_GRADE_TOKEN = re.compile(
    r"\b(?P<count>\d{1,2})\s*A(?:\+|(?<!\w)\-|s)?(?![a-z0-9])",
    re.I,
)
_SPM_CONTEXT = re.compile(r"\bSPM\b", re.I)
_SPM_PREFIX = re.compile(
    r"[.:]?\s*(?:(?:of|a|an|the|spm|grade|grades|scored|obtained|with|in)\b[.:]?\s*)*",
    re.I,
)
_EXCLUSION_GUARD = re.compile(
    r"\b(?:not\s+(?:eligible|open|sponsor(?:ed)?|applicable|required|for)|"
    r"do(?:es)?\s+not\s+(?:sponsor|cover|apply|include)|"
    r"exclud(?:e|es|ing|ed)|except|other\s+than|"
    r"tidak\s+(?:layak|dibuka|menaja|termasuk|diperlukan)|"
    r"bukan\s+(?:untuk|terbuka)|kecuali)\b|"
    r"不接受|不开放|不開放|不适用|不適用|不符合|不资助|不資助|不涵盖|不涵蓋|不包括|除外|仅限非|僅限非",
    re.I,
)
_NON_MALAYSIAN_GUARD = re.compile(
    r"\b(?:non-?malaysian|bukan\s+warganegara|foreign(?:er)?s?|"
    r"international\s+(?:students?|applicants?)|permanent\s+residents?|"
    r"dual\s+nationality|other\s+nationalities)\b|"
    r"非马来西亚公民|非大马公民|非馬來西亞公民|非大馬公民|外籍",
    re.I,
)
_MALAYSIAN_MARKER = re.compile(
    r"\b(?:malaysian\s+(?:citizens?|students?|nationals?|applicants?|degree\s+holders?|"
    r"spm\s+leavers?|muslim)|citizens?\s+of\s+malaysia|warganegara\s+malaysia|"
    r"must\s+be\s+(?:a\s+)?malaysian|high-?achieving\s+malaysians|"
    r"sponsorship\s+to\s+malaysians|for\s+malaysians)\b|"
    r"马来西亚公民|大马公民|马来西亚籍|馬來西亞公民|大馬公民|馬來西亞籍",
    re.I,
)
_STUDY_LEVEL_PATTERNS: dict[str, re.Pattern[str]] = {
    "Pre-University": re.compile(
        r"\b(?:pre-?university|foundation|a-?levels?|matriculation|matrikulasi|"
        r"stpm|asasi|diploma|post-?spm|"
        r"pra-?universiti)\b|先修|预科|預科|文凭|文憑",
        re.I,
    ),
    "Undergraduate": re.compile(
        r"\b(?:undergraduate|bachelor['’]?s?(?:\s+degree)?|first\s+degree|"
        r"ijazah\s+sarjana\s+muda|sarjana\s+muda)\b|本科|学士|學士|大学学位|大學學位",
        re.I,
    ),
    "Postgraduate": re.compile(
        r"\b(?:postgraduate|master['’]?s?(?:\s+degree|\s+programme)?|"
        r"phd|ph\.d\.|doctorate|doctoral|sarjana(?!\s+muda)|kedoktoran|"
        r"pascasiswazah)\b|硕士|碩士|博士|研究生",
        re.I,
    ),
}
_STUDY_LEVEL_ALIASES: dict[str, str] = {
    "pre-university": "Pre-University",
    "pre university": "Pre-University",
    "foundation": "Pre-University",
    "a-level": "Pre-University",
    "a-levels": "Pre-University",
    "stpm": "Pre-University",
    "uec": "Pre-University",
    "统考": "Pre-University",
    "matriculation": "Pre-University",
    "diploma": "Pre-University",
    "undergraduate": "Undergraduate",
    "degree": "Undergraduate",
    "bachelor": "Undergraduate",
    "bachelors": "Undergraduate",
    "本科": "Undergraduate",
    "学士": "Undergraduate",
    "postgraduate": "Postgraduate",
    "master": "Postgraduate",
    "masters": "Postgraduate",
    "phd": "Postgraduate",
    "doctorate": "Postgraduate",
    "硕士": "Postgraduate",
    "博士": "Postgraduate",
}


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

    if req_type == "academic_spm":
        if _EXCLUSION_GUARD.search(text) or not _SPM_CONTEXT.search(text):
            return defer()
        grade_matches = list(_SPM_GRADE_TOKEN.finditer(text))
        ops = list(_OPERATORS.finditer(text))
        if not grade_matches or not ops:
            return defer()
        distinct_counts = {int(m.group("count")) for m in grade_matches}
        distinct_ops = {m.lastgroup for m in ops}
        if len(distinct_counts) != 1 or len(distinct_ops) != 1:
            return defer()
        first_grade = grade_matches[0]
        if ops[0].end() > first_grade.start():
            return defer()
        between = text[ops[0].end() : first_grade.start()].strip()
        if not _SPM_PREFIX.fullmatch(between):
            return defer()
        try:
            claimed = Decimal(str(value).strip())
        except InvalidOperation:
            return defer()
        if not claimed.is_finite() or operator not in {"eq", "lt", "lte", "gt", "gte"}:
            return defer()
        observed = Decimal(next(iter(distinct_counts)))
        parsed_op = ops[0].lastgroup
    elif req_type == "nationality":
        if operator != "eq" or not isinstance(value, str):
            return defer()
        claimed_nat = value.strip().lower()
        if claimed_nat not in {"malaysian", "malaysia", "warganegara malaysia"}:
            return defer()
        if _EXCLUSION_GUARD.search(text) or _NON_MALAYSIAN_GUARD.search(text):
            return defer()
        if _MALAYSIAN_MARKER.search(text):
            return outcome(
                "nationality_match",
                "Malaysian citizenship requirement matches source excerpt.",
                EvidenceLabel.SUPPORTED,
                0.96,
                "Malaysian",
                "eq",
            )
        return defer()
    elif req_type == "study_level":
        if operator not in {"eq", "in"} or _EXCLUSION_GUARD.search(text):
            return defer()
        if isinstance(value, str):
            raw_levels = [value]
        elif isinstance(value, list):
            raw_levels = list(value)
        else:
            raw_levels = []
        claimed_levels: list[str] = []
        for item in raw_levels:
            canonical = _STUDY_LEVEL_ALIASES.get(str(item).strip().lower())
            if not canonical:
                return defer()
            if canonical not in claimed_levels:
                claimed_levels.append(canonical)
        if not claimed_levels:
            return defer()
        observed_levels = [
            lvl for lvl, pattern in _STUDY_LEVEL_PATTERNS.items() if pattern.search(text)
        ]
        if not observed_levels:
            return defer()
        # If the excerpt mentions additional study levels beyond the claimed set
        # (e.g. "undergraduate is separate; this award is solely for master's"),
        # defer to Layer 3 semantic review so contrast/scope clauses are never false-supported.
        if len(observed_levels) > len(claimed_levels) and any(
            lvl in observed_levels for lvl in claimed_levels
        ):
            return defer()
        if all(lvl in observed_levels for lvl in claimed_levels):
            return outcome(
                "study_level_match",
                "Claimed study level(s) match source excerpt.",
                EvidenceLabel.SUPPORTED,
                0.95,
                ", ".join(observed_levels),
                operator,
            )
        if not any(lvl in observed_levels for lvl in claimed_levels):
            return outcome(
                "study_level_contradiction",
                "Source excerpt specifies a different study level.",
                EvidenceLabel.CONTRADICTED,
                0.92,
                ", ".join(observed_levels),
                operator,
            )
        return defer()
    elif req_type == "deadline":
        dates = _DATE.findall(text)
        if (
            len(dates) != 1
            or operator not in {"eq", "lte"}
            or not re.search(r"deadline|closing date|closes|by|tarikh tutup|截止日期", text, re.I)
        ):
            return defer()
        try:
            claimed = _claimed_date_value(value)
            observed = _date_value(dates[0])
        except (ValueError, KeyError):
            return defer()
        parsed_op = operator
    elif req_type in _FIELD_MARKERS:
        scan_text = text
        has_cgpa_scale = False
        if req_type == "academic_cgpa":
            has_cgpa_scale = bool(_CGPA_SCALE_SUFFIX.search(scan_text))
            if has_cgpa_scale:
                scan_text = _CGPA_SCALE_SUFFIX.sub("", scan_text)
        nums = list(_NUMBERS.finditer(scan_text))
        ops = list(_OPERATORS.finditer(scan_text))
        if not nums:
            return outcome("no_numeric_clause_detected", "No numeric threshold found.")
        if not (re.search(_FIELD_MARKERS[req_type], scan_text, re.I) or has_cgpa_scale):
            return defer()
        if len(nums) != 1 or len(ops) != 1:
            return defer()
        if ops[0].end() <= nums[0].start():
            # Only bind a prefix comparator to its adjacent threshold or a known field label.
            between = scan_text[ops[0].end() : nums[0].start()].strip()
            if not _THRESHOLD_PREFIX.fullmatch(between):
                return defer()
        elif req_type == "age_max" and nums[0].end() <= ops[0].start():
            # Allow Chinese post-positional age phrasing such as "25岁以下" / "年龄25岁或以下".
            between = scan_text[nums[0].end() : ops[0].start()].strip()
            if not re.fullmatch(r"(?:岁|歲|周岁|週歲)?", between):
                return defer()
        else:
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
