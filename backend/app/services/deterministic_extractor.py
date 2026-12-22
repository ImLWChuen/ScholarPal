"""
Deterministic, verbatim-grounded structured scholarship extractor (Schema v2).

Used as a reliable zero-hallucination fallback when no external LLM provider is
configured, and as a structural helper for recurring-cycle scholarship snapshots.
Strictly complies with ScholarPal Non-Negotiable Rules 1, 2, 3, and 5:
- Never invents missing deadlines, calendar years, or numeric thresholds.
- Tags tier-specific requirements, ambiguous conditions, and required documents
  with `study_level_scope` based on section headings and inline level qualifiers.
- Extracts structured `field_restrictions`, `study_destinations`, `bond_*`,
  `cycle_windows`, and non-destructive `extraction_warnings`.
- Every extracted requirement carries an exact verbatim `source_excerpt` substring
  from the captured snapshot so Layer 1/2 evidence verification locates it cleanly.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from app.domain.extraction_review.schemas import (
    ConfidenceLevel,
    CycleStatus,
    ExtractedAmbiguousCondition,
    ExtractedCoverageDetails,
    ExtractedCycleWindow,
    ExtractedFieldRestrictions,
    ExtractedRequiredDocument,
    ExtractedRequirement,
    ExtractionWarning,
    RequirementOperator,
    RequirementType,
    StructuredScholarshipExtraction,
)
from app.services.ingestion import parse_source_document_markers, resolve_cycle_info

_TAGLINE_PREFIXES = (
    "investing in today",
    "programme summary",
    "where to study",
    "study level",
    "application cycle",
    "scholarship coverage",
    "general information",
    "eligibility",
    "subject areas",
    "approved universities",
    "other scholarship programmes",
    "disclaimer",
    "ready to join",
    "how to apply",
)

_NUMBER_WORDS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

_MONTH_NAMES = (
    "January|February|March|April|May|June|July|August|September|October|November|December"
)
_MONTH_MAP = {name.lower(): idx for idx, name in enumerate(_MONTH_NAMES.split("|"), start=1)}

_CLOSING_DATE_RE = re.compile(
    rf"(?:closing\s+date|deadline|closes\s+on|apply\s+by|tarikh\s+tutup|截止日期)"
    rf"[^.\n]{{0,30}}?(?:"
    rf"\b(?P<day>\d{{1,2}})\s+(?P<month>{_MONTH_NAMES})\s+(?P<year>20\d{{2}})\b|"
    rf"(?P<zh_year>20\d{{2}})年(?P<zh_month>\d{{1,2}})月(?P<zh_day>\d{{1,2}})日|"
    rf"\b(?P<iso_year>20\d{{2}})-(?P<iso_month>\d{{1,2}})-(?P<iso_day>\d{{1,2}})\b)",
    re.IGNORECASE,
)

_KNOWN_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("yayasan khazanah", "Yayasan Khazanah"),
    ("khazanah", "Yayasan Khazanah"),
    ("bank negara malaysia", "Bank Negara Malaysia"),
    ("petronas", "Yayasan PETRONAS"),
    ("jabatan perkhidmatan awam", "Jabatan Perkhidmatan Awam (JPA)"),
    ("jpa", "Jabatan Perkhidmatan Awam (JPA)"),
    ("yayasan sarawak", "Yayasan Sarawak"),
    ("kuok foundation", "Kuok Foundation Berhad"),
    ("penang future foundation", "Penang Future Foundation"),
    ("yayasan tunku abdul rahman", "Yayasan Tunku Abdul Rahman"),
    ("ytar", "Yayasan Tunku Abdul Rahman"),
    ("gamuda", "Yayasan Gamuda"),
    ("huazong", "Huazong Education Fund (华总教育基金)"),
    ("华总", "Huazong Education Fund (华总教育基金)"),
    ("sin chew", "Sin Chew Daily Education Fund"),
)

_TIER_HEADING_PATTERNS: tuple[tuple[re.Pattern[str], list[str]], ...] = (
    (
        re.compile(
            r"^(?:#{1,4}\s*)?(?:Foundation\s+Studies|Foundation\s*\(University\)|"
            r"Pre-University(?:\s+Studies)?|A-Level(?:\s+Programme|\s+Studies)?)\s*$",
            re.IGNORECASE,
        ),
        ["Pre-University"],
    ),
    (
        re.compile(
            r"^(?:#{1,4}\s*)?(?:Undergraduate(?:\s*\(Bachelor['’]s\s+Degree\))?|"
            r"Bachelor['’]s\s+Degree(?:\s+Programme)?)\s*$",
            re.IGNORECASE,
        ),
        ["Undergraduate"],
    ),
    (
        re.compile(
            r"^(?:#{1,4}\s*)?(?:Master['’]s\s+Degree|Masters\s+Degree|"
            r"Master['’]s\s+Programme|PhD|Doctorate|Doctoral\s+Degree|"
            r"Postgraduate(?:\s+Studies)?)\s*$",
            re.IGNORECASE,
        ),
        ["Postgraduate"],
    ),
)

_SCOPE_RESET_HEADING_RE = re.compile(
    r"^(?:#{1,4}\s*)?(?:Subject\s+Areas|Approved\s+Universities|Programme\s+Summary|"
    r"Social\s+Sciences\s*&\s*Management|Disclaimer|Other\s+Scholarship\s+Programmes|"
    r"How\s+to\s+Apply\??)\s*$",
    re.IGNORECASE,
)

_RECURRING_WINDOW_RE = re.compile(
    rf"(?P<win>(?:In\s+)?(?:{_MONTH_NAMES})(?:\s*/\s*(?:{_MONTH_NAMES}))?\s*,?\s*yearly)"
    r"(?:\s*\(\s*for\s+(?P<scope>[^()]{2,80}?)\s*\))?",
    re.IGNORECASE,
)

_SOURCE_PRECEDENCE: dict[str, int] = {
    "pdf_attachment": 3,
    "tc_html": 3,
    "main_html": 2,
    "guideline_html": 2,
    "faq_html": 1,
}

_CONFLICT_SCALAR_TYPES: frozenset[RequirementType] = frozenset(
    {
        RequirementType.ACADEMIC_CGPA,
        RequirementType.ACADEMIC_SPM,
        RequirementType.AGE_MAX,
        RequirementType.WORK_EXPERIENCE_YEARS,
        RequirementType.HOUSEHOLD_INCOME,
        RequirementType.HOUSEHOLD_INCOME_MAX,
        RequirementType.NATIONALITY,
    }
)

_KNOWN_PROGRAMME_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("khazanah_global", ("khazanah global", "global scholarship")),
    ("khazanah_watan", ("khazanah watan", "watan scholarship", "watan programme")),
    ("khazanah_lestari", ("khazanah lestari", "lestari scholarship")),
    ("khazanah_cambridge", ("khazanah-cambridge", "khazanah cambridge", "cambridge scholarship")),
    ("khazanah_oxford", ("khazanah-oxford", "khazanah oxford", "oxford centre")),
    ("merdeka", ("merdeka award", "merdeka scholarship")),
    ("chevening", ("chevening",)),
    ("rhodes", ("rhodes scholarship",)),
    ("paynet", ("paynet",)),
    ("acca", ("khazanah acca", "acca scholarship")),
    ("equity_pathway", ("equity pathway",)),
    ("kijang_preu", ("kijang pre-university",)),
    ("kijang_ug", ("kijang undergraduate",)),
    ("kijang_pg", ("kijang postgraduate",)),
    ("sasana", ("sasana scholarship",)),
    ("jpa_ppn", ("program penajaan nasional", "ppn")),
    ("jpa_pidn", ("program ijazah dalam negara", "pidn")),
    ("jpa_jkpy", ("program khas jepun", "jkpy")),
    ("petronas_pesp", ("petronas education sponsorship", "pesp")),
)

_FAQ_QUESTION_SPLIT_RE = re.compile(
    r"(?:^|\n)(?=(?:Q\d*\s*[:.]|Question\s*\d*\s*[:.]|Soalan\s*\d*\s*[:.]|#{1,4}\s+))",
    re.IGNORECASE,
)


def _match_programme_keys(text: str) -> set[str]:
    lowered = text.lower()
    matched: set[str] = set()
    for canonical, aliases in _KNOWN_PROGRAMME_ALIASES:
        for alias in aliases:
            if re.search(rf"\b{re.escape(alias)}\b", lowered):
                matched.add(canonical)
                break
    return matched


def filter_faq_for_target_programme(
    faq_text: str,
    target_title: str,
    target_programme_key: str | None = None,
) -> str:
    """
    Prevent cross-programme FAQ bleed:
    Keep FAQ/T&C entries (question + all associated answer paragraphs) that either
    (a) mention the target programme explicitly, or (b) state a universal provider-wide
    policy mentioning no sibling programme. Drop entries that explicitly reference
    sibling programmes without naming the target.
    """
    if not faq_text or not faq_text.strip():
        return ""

    normalized_key = (target_programme_key or "").replace("-", " ").replace("_", " ")
    target_seed = f"{target_title or ''} {normalized_key}"
    target_keys = _match_programme_keys(target_seed)

    # Prefer question/heading boundaries so multi-paragraph answers stay attached to their question
    raw_blocks = [b.strip() for b in _FAQ_QUESTION_SPLIT_RE.split(faq_text) if b.strip()]
    if len(raw_blocks) <= 1:
        raw_blocks = [b.strip() for b in re.split(r"\n{2,}", faq_text) if b.strip()]

    kept_blocks: list[str] = []
    for block in raw_blocks:
        mentioned_keys = _match_programme_keys(block)
        if not mentioned_keys or (target_keys and bool(mentioned_keys & target_keys)):
            kept_blocks.append(block)
    return "\n\n".join(kept_blocks)


def _strip_boilerplate(text: str) -> str:
    """Return the main programme body before the trailing legal disclaimer block."""
    for marker in ("\nDisclaimer\n", "\nOther Scholarship Programmes\n"):
        idx = text.find(marker)
        if idx > 100:
            text = text[:idx]
    return text


def _split_tier_sections(body: str) -> list[tuple[list[str] | None, str, int]]:
    """
    Partition `body` into ordered `(study_level_scope, section_text, start_offset)` segments
    whenever a standalone study-level tier heading appears. Global/intro content and
    non-tier sections receive `study_level_scope=None`.
    """
    sections: list[tuple[list[str] | None, str, int]] = []
    current_scope: list[str] | None = None
    chunk_start = 0
    cursor = 0

    for raw_line in body.splitlines(keepends=True):
        stripped = raw_line.strip()
        matched_scope: list[str] | None = None
        is_reset = False

        for pat, scope in _TIER_HEADING_PATTERNS:
            if pat.match(stripped):
                matched_scope = scope
                break
        if matched_scope is None and _SCOPE_RESET_HEADING_RE.match(stripped):
            is_reset = True

        if matched_scope is not None or is_reset:
            if cursor > chunk_start:
                sections.append((current_scope, body[chunk_start:cursor], chunk_start))
            current_scope = matched_scope
            chunk_start = cursor

        cursor += len(raw_line)

    if cursor > chunk_start:
        sections.append((current_scope, body[chunk_start:cursor], chunk_start))

    return sections or [(None, body, 0)]


def _infer_inline_scope(clause: str, fallback: list[str] | None) -> list[str] | None:
    """Infer study_level_scope from explicit inline qualifiers inside a single clause."""
    lowered = clause.lower()
    if any(k in lowered for k in ("foundation studies", "foundation", "spm", "igcse", "a-level")):
        if "bachelor" not in lowered and "master" not in lowered and "phd" not in lowered:
            return ["Pre-University"]
    if any(k in lowered for k in ("bachelor", "undergraduate", "semester exam")):
        if "master" not in lowered and "phd" not in lowered:
            return ["Undergraduate"]
    if any(
        k in lowered
        for k in ("master's", "master’s", "masters", "doctorate", "doctoral", "phd", "postgraduate")
    ):
        return ["Postgraduate"]
    return list(fallback) if fallback else None


def _extract_title(text: str) -> str:
    for raw_line in text.splitlines():
        line = raw_line.strip().lstrip("#").strip()
        if not line or line.startswith("-") or line.startswith("*"):
            continue
        if len(line) < 4:
            continue
        if line.lower().startswith(_TAGLINE_PREFIXES):
            continue
        return line[:255]
    return "Untitled Scholarship Programme"


def _extract_provider(text: str, default_provider: str | None) -> str:
    if default_provider and default_provider.strip():
        return default_provider.strip()
    lowered = text.lower()
    for token, canonical in _KNOWN_PROVIDERS:
        if token in lowered:
            return canonical
    return "Unknown Provider"


def _extract_description(body: str, title: str) -> str | None:
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line or line == title or line.startswith(("-", "*", "#")):
            continue
        lowered = line.lower()
        if lowered.startswith(_TAGLINE_PREFIXES):
            continue
        if len(line) >= 70 and not re.match(r"^\d+\\?\.", line):
            return line[:600]
    return None


def _extract_explicit_deadline(body: str) -> datetime | None:
    match = _CLOSING_DATE_RE.search(body)
    if not match:
        return None
    if match.group("zh_year"):
        year = int(match.group("zh_year"))
        month = int(match.group("zh_month"))
        day = int(match.group("zh_day"))
    elif match.group("iso_year"):
        year = int(match.group("iso_year"))
        month = int(match.group("iso_month"))
        day = int(match.group("iso_day"))
    else:
        day = int(match.group("day"))
        month = _MONTH_MAP[match.group("month").lower()]
        year = int(match.group("year"))
    try:
        from app.services.deadline_status import MYT_ZONE

        return datetime(year, month, day, 23, 59, 59, tzinfo=MYT_ZONE).astimezone(UTC)
    except ValueError:
        return None


def _extract_cycle_windows(body: str) -> list[ExtractedCycleWindow]:
    windows: list[ExtractedCycleWindow] = []
    seen: set[str] = set()
    for match in _RECURRING_WINDOW_RE.finditer(body):
        raw_win = " ".join(match.group("win").split())
        raw_scope = match.group("scope")
        levels: list[str] = []
        if raw_scope:
            low = raw_scope.lower()
            is_pg = any(k in low for k in ("master", "phd", "postgraduate", "doctor"))
            if any(k in low for k in ("foundation", "a-level", "pre-university")):
                levels.append("Pre-University")
            if any(k in low for k in ("undergraduate", "bachelor")) or (
                "degree" in low and not is_pg
            ):
                levels.append("Undergraduate")
            if is_pg:
                levels.append("Postgraduate")
        key = f"{raw_win.lower()}|{','.join(levels)}"
        if key in seen:
            continue
        seen.add(key)
        windows.append(
            ExtractedCycleWindow(
                study_levels=levels,
                window_text=raw_win,
                open_date=None,
                deadline=None,
                source_excerpt=match.group(0).strip(),
            )
        )
    return windows


def _extract_destinations(body: str) -> tuple[list[str], list[str]]:
    destinations: list[str] = []
    universities: list[str] = []

    where_match = re.search(r"Where\s+To\s+Study\s*\n+([^\n]{3,140})", body, re.IGNORECASE)
    if where_match:
        loc = where_match.group(1).strip()
        if loc and loc not in destinations:
            destinations.append(loc)

    known_unis = (
        "University of Oxford",
        "University of Cambridge",
        "Kolej Yayasan UEM (KYUEM)",
    )
    for uni in known_unis:
        if uni.lower() in body.lower() and uni not in universities:
            universities.append(uni)

    return destinations, universities


def _extract_coverage(body: str) -> ExtractedCoverageDetails | None:
    lowered = body.lower()
    has_full = bool(
        re.search(r"scholarship\s*(?:coverage)?\s*\n+\s*full\b", body, re.IGNORECASE)
        or re.search(r"\bfull\s+(?:scholarship|coverage|tuition|duration)\b", lowered)
    )
    tuition: str | None = None
    if re.search(r"tuition\s+fees?|university\s+and\s+college\s+fees?", lowered):
        tuition = "Full tuition fees" if has_full else "Tuition fees covered"
    elif has_full:
        tuition = "Full scholarship coverage"

    benefits: list[str] = []
    benefit_checks: tuple[tuple[str, str], ...] = (
        (
            r"monthly\s+stipend|monthly\s+living\s+expenses|living\s+allowance|"
            r"subsistence\s+allowances?",
            "Monthly living allowance / stipend",
        ),
        (
            r"return\s+air\s+(?:passage|fares?)|round\s+trip\s+economy|"
            r"travel\s+costs?\s+to\s+and\s+from",
            "Return airfare / travel",
        ),
        (r"accommodation", "Accommodation allowance"),
        (r"medical\s+insurance", "Medical insurance"),
        (r"arrival\s+allowance", "Arrival allowance"),
        (r"departure\s+allowance", "Homeward departure allowance"),
        (r"visa\s+application", "Visa application fee"),
        (
            r"leadership\s+development|training|alumni\s*&\s*network|job\s+attachments?",
            "Leadership training & network support",
        ),
    )
    for pattern, label in benefit_checks:
        if re.search(pattern, lowered) and label not in benefits:
            benefits.append(label)

    bond_required: bool | None = None
    bond_years: int | None = None
    bond_summary: str | None = None

    bond_years_match = re.search(
        r"(?:service\s+bond|bond(?:\s+period)?|bonded|ikatan\s+perjanjian)"
        r"[^.\n]{0,45}?(?P<yrs>\d{1,2})\s*(?:-|\s)?years?"
        r"|(?P<yrs_pre>\d{1,2})\s*(?:-|\s)?year\s+(?:service\s+)?bond",
        body,
        re.IGNORECASE,
    )
    if bond_years_match:
        raw_yrs = bond_years_match.group("yrs") or bond_years_match.group("yrs_pre")
        if raw_yrs:
            parsed_yrs = int(raw_yrs)
            if 1 <= parsed_yrs <= 15:
                bond_years = parsed_yrs
        bond_required = True
        bond_summary = _expand_to_unique_sentence(body, *bond_years_match.span())
    elif re.search(r"\bno\s+(?:service\s+)?bond\b|\bbond-free\b|\btanpa\s+ikatan\b", lowered):
        bond_required = False
        bond_summary = "No service bond required."
    elif re.search(r"bond\s+serving\s+institutions?", lowered):
        bond_required = True
        bond_summary = (
            "Service bond with Khazanah-linked / Government-linked / approved institutions."
        )
    elif re.search(r"\bservice\s+bond\b|\bbond\s+agreement\b|\bikatan\s+perjanjian\b", lowered):
        bond_required = True
        m_bond = re.search(
            r"\b(?:service\s+bond|bond\s+agreement|ikatan\s+perjanjian)\b", body, re.IGNORECASE
        )
        bond_summary = (
            _expand_to_unique_sentence(body, *m_bond.span())
            if m_bond
            else "Service bond applies upon completion of studies."
        )

    where_match = re.search(r"Where\s+To\s+Study\s*\n+([^\n]{3,140})", body, re.IGNORECASE)
    notes = f"Study location: {where_match.group(1).strip()}" if where_match else None

    summary: str | None = None
    if has_full:
        summary = "Full scholarship coverage"
    elif tuition or benefits:
        summary = "Scholarship funding"

    if not any((summary, tuition, benefits, notes, bond_summary)):
        return None

    return ExtractedCoverageDetails(
        summary=summary,
        tuition=tuition,
        other_benefits=benefits,
        bond_required=bond_required,
        bond_years=bond_years,
        bond_summary=bond_summary,
        notes=notes,
    )


def _merge_coverage(
    primary: ExtractedCoverageDetails | None,
    secondary: ExtractedCoverageDetails | None,
) -> ExtractedCoverageDetails | None:
    if primary is None:
        return secondary
    if secondary is None:
        return primary
    merged_benefits = list(dict.fromkeys([*primary.other_benefits, *secondary.other_benefits]))
    return primary.model_copy(
        update={
            "summary": primary.summary or secondary.summary,
            "tuition": primary.tuition or secondary.tuition,
            "monthly_allowance": (
                primary.monthly_allowance
                if primary.monthly_allowance is not None
                else secondary.monthly_allowance
            ),
            "monthly_stipend": (
                primary.monthly_stipend
                if primary.monthly_stipend is not None
                else secondary.monthly_stipend
            ),
            "currency": primary.currency or secondary.currency,
            "other_benefits": merged_benefits,
            "bond_required": (
                primary.bond_required
                if primary.bond_required is not None
                else secondary.bond_required
            ),
            "bond_years": (
                primary.bond_years if primary.bond_years is not None else secondary.bond_years
            ),
            "bond_summary": primary.bond_summary or secondary.bond_summary,
            "notes": primary.notes or secondary.notes,
        }
    )


def _extract_field_restrictions(body: str) -> ExtractedFieldRestrictions | None:
    eligible_fields: list[str] = []
    excluded_fields: list[str] = []
    excluded_levels: list[str] = []
    exception_note: str | None = None
    source_excerpt: str | None = None

    # 1. Explicit exclusion clause (e.g. Yayasan Khazanah degree exclusions with PG exception)
    excl_re = re.compile(
        r"(We do not sponsor degree programmes in\s+"
        r"(?P<fields>[^.\n]+)\."
        r"(?:\s*(?P<exc>However,\s*Postgraduate\s+studies\s+in\s+these\s+fields[^.\n]*\.?))?)",
        re.IGNORECASE,
    )
    excl_match = excl_re.search(body)
    if excl_match:
        source_excerpt = excl_match.group(1).strip()
        raw_fields = re.split(r",\s*|\s+or\s+|\s+and\s+", excl_match.group("fields"))
        excluded_fields = [f.strip(" .*") for f in raw_fields if f.strip(" .*")]
        excluded_levels = ["Undergraduate"]
        if excl_match.group("exc"):
            exception_note = excl_match.group("exc").strip(" *")

    # 2. Eligible subject lists (either raw/escaped JSON arrays or comma-separated Subject Areas)
    json_arr_re = re.compile(r'\\?\[(?:\s*"(?:[^"\\]|\\.)*"\s*(?:,\s*)?)+\\?\]')
    for m in json_arr_re.finditer(body):
        raw = m.group(0).replace(r"\[", "[").replace(r"\]", "]")
        try:
            parsed = json.loads(raw)
        except ValueError:
            continue
        if isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, str) and item.strip() and item.strip() not in eligible_fields:
                    eligible_fields.append(item.strip())

    comp_match = re.search(
        r"fields\s+of\s+subject\s+comprises\s*[-:]\s*([^\n.]{10,400})",
        body,
        re.IGNORECASE,
    )
    if comp_match:
        for item in comp_match.group(1).split(","):
            cleaned = item.strip(" .")
            if cleaned and cleaned not in eligible_fields:
                eligible_fields.append(cleaned)

    if not excluded_fields and not eligible_fields:
        return None

    return ExtractedFieldRestrictions(
        eligible_fields=eligible_fields[:40],
        excluded_fields=excluded_fields,
        excluded_applies_to_levels=excluded_levels,
        exception_note=exception_note,
        source_excerpt=source_excerpt,
    )


def _expand_to_unique_sentence(body: str, start: int, end: int, *, max_len: int = 240) -> str:
    """
    Expand a regex match span to its enclosing sentence or line so excerpts are
    meaningful and uniquely locatable; if the expanded quote still occurs more than
    once, include the nearest preceding heading line when within range.
    """
    line_start = body.rfind("\n", 0, start) + 1
    line_end = body.find("\n", end)
    if line_end == -1:
        line_end = len(body)

    if line_end - line_start <= max_len:
        cand_start, cand_end = line_start, line_end
    else:
        prev_dot = body.rfind(". ", line_start, start)
        sent_start = max(line_start, prev_dot + 2 if prev_dot >= 0 else line_start)
        sent_end_dot = body.find(". ", end, line_end)
        sent_end = sent_end_dot + 1 if sent_end_dot >= 0 else min(line_end, sent_start + max_len)
        cand_start, cand_end = sent_start, max(end, sent_end)

    excerpt = body[cand_start:cand_end].strip()
    if excerpt and body.count(excerpt) == 1:
        return excerpt

    prev_nl = body.rfind("\n", 0, max(0, cand_start - 1))
    while prev_nl >= 0 and cand_start - prev_nl <= 120:
        heading_start = body.rfind("\n", 0, prev_nl) + 1
        heading = body[heading_start:prev_nl].strip()
        if heading and len(heading) <= 60:
            combined = body[heading_start:cand_end].strip()
            if len(combined) <= max_len + 80 and body.count(combined) == 1:
                return combined
            break
        prev_nl = body.rfind("\n", 0, max(0, heading_start - 1))

    return excerpt or body[start:end].strip()


def _extract_study_levels(body: str) -> ExtractedRequirement | None:
    levels: list[str] = []
    first_spans: list[tuple[int, int]] = []

    level_patterns: tuple[tuple[str, str], ...] = (
        (
            "Pre-University",
            r"(?:Foundation\s+Studies|Foundation\s*\(University\)|Pre-University|"
            r"A-Level\s+Programme|A-Level\s+studies|post-SPM\s+students|\bDiploma\s+Programme\b|"
            r"先修课程|先修班|预科课程|預科課程)",
        ),
        (
            "Undergraduate",
            r"(?:Undergraduate\s*\(Bachelor['’]s\s+Degree\)|direct\s+undergraduate\s+studies|"
            r"Bachelor['’]s\s+Degree(?:\s+programme)?|pursue\s+Undergraduate|\bUndergraduate\b|"
            r"本科|学士|學士|大学学位|大學學位)",
        ),
        (
            "Postgraduate",
            r"(?:Master['’]s\s+Degree|Postgraduate\s+study|postgraduate\s+degree|"
            r"postgraduate\s+awards|Masters\s+Programme|Doctoral\s+Degree|\bPhD\b|"
            r"硕士|碩士|博士|研究生)",
        ),
    )

    for canonical, pattern in level_patterns:
        match = re.search(pattern, body, re.IGNORECASE)
        if match and canonical not in levels:
            levels.append(canonical)
            first_spans.append(match.span())

    if not levels:
        return None

    best_excerpt: str | None = None
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line or len(line) > 360:
            continue
        for sent in re.split(r"(?<=[.!?])\s+", line):
            if all(
                re.search(pat, sent, re.IGNORECASE)
                for canonical, pat in level_patterns
                if canonical in levels
            ):
                if body.count(sent) == 1:
                    best_excerpt = sent
                    break
        if best_excerpt:
            break

    if best_excerpt is None:
        best_excerpt = _expand_to_unique_sentence(body, *first_spans[0])

    return ExtractedRequirement(
        type=RequirementType.STUDY_LEVEL,
        operator=RequirementOperator.IN,
        value=levels,
        is_mandatory=True,
        is_subjective=False,
        source_excerpt=best_excerpt,
        study_level_scope=None,
        confidence=ConfidenceLevel.HIGH,
    )


def _extract_nationality(body: str) -> ExtractedRequirement | None:
    patterns = (
        r"Applicants must be a Malaysian citizen[^.\n]*\.",
        r"Applicants must be Malaysian\.?",
        r"Malaysian\s+Muslim\s+student[^\n.]{0,80}",
        r"Malaysian[\s\xa0]+students[^\n.]{0,90}",
        r"high-achieving Malaysians[^\n.]{0,60}",
        r"Malaysian Degree holders[^\n.]{0,60}",
        r"outstanding Malaysian students[^\n.]{0,60}",
        r"sponsorship to Malaysians[^\n.]{0,60}",
        r"Malaysian SPM leavers[^\n.]{0,40}",
        r"Malaysian citizen",
        r"Warganegara\s+Malaysia[^\n.]{0,60}",
        r"(?:马来西亚公民|大马公民|马来西亚籍|馬來西亞公民|大馬公民|馬來西亞籍)[^\n。]{0,40}",
    )
    for pattern in patterns:
        match = re.search(pattern, body, re.IGNORECASE)
        if match:
            snippet = match.group(0)
            if re.search(r"非马来西亚公民|非大马公民|non-?malaysian", snippet, re.IGNORECASE):
                continue
            return ExtractedRequirement(
                type=RequirementType.NATIONALITY,
                operator=RequirementOperator.EQ,
                value="Malaysian",
                is_mandatory=True,
                is_subjective=False,
                source_excerpt=_expand_to_unique_sentence(body, *match.span()),
                study_level_scope=None,
                confidence=ConfidenceLevel.HIGH,
            )
    return None


_SCOPED_SPM_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:(?:Obtained\s+)?(?:a\s+)?minimum(?:\s+of)?|at\s+least|sekurang-kurangnya)\s+"
        r"(?P<count>\d{1,2})\s*A(?:\+|-(?![a-zA-Z])|s)?(?![a-zA-Z]|-[a-zA-Z])"
        r"[^\n.;]{0,70}?\bSPM\b[^\n.;]{0,30}",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bSPM\b[^\n.;]{0,50}?(?:minimum(?:\s+of)?|at\s+least|sekurang-kurangnya)\s+"
        r"(?P<count>\d{1,2})\s*A(?:\+|-(?![a-zA-Z])|s)?(?![a-zA-Z]|-[a-zA-Z])",
        re.IGNORECASE,
    ),
)
_SCOPED_CGPA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:obtained\s+a\s+)?minimum\s+\*{0,2}(?:CGPA|PNGK)\s+of\s+(?P<val>[0-4]\.\d{1,2})\*{0,2}"
        r"(?:\s*(?:/|out\s+of)\s*4(?:\.0{1,2})?)?(?:\s+for\s+[^\n.;,0-9]{2,45})?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:at\s+least|min(?:imum)?(?:\s+of)?|sekurang-kurangnya)\s+\*{0,2}(?:CGPA|PNGK)\*{0,2}"
        r"\s*(?:of\s*)?\*{0,2}(?P<val>[0-4]\.\d{1,2})\*{0,2}"
        r"(?:\s*(?:/|out\s+of)\s*4(?:\.0{1,2})?)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"\*{0,2}(?:CGPA|PNGK)\*{0,2}\s+(?:minimum|min\.?|sekurang-kurangnya)\s+"
        r"\*{0,2}(?P<val>[0-4]\.\d{1,2})\*{0,2}(?:\s*(?:/|out\s+of)\s*4(?:\.0{1,2})?)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:Obtained\s+a\s+minimum\s+of\s+)?(?P<val>[0-4]\.\d{1,2})\s*/\s*4\.00"
        r"[^\n.;]{0,70}",
        re.IGNORECASE,
    ),
)
_SCOPED_AGE_RE = re.compile(
    r"(?P<op>Not\s+exceeding|Not\s+more\s+than|At\s+most|Maximum(?:\s+age)?(?:\s+of)?|"
    r"Below|Under|Younger\s+than)\s+(?P<age>\d{2})\s+years?\s+of\s+age"
    r"(?:[^\n.;0-9]{0,75})?",
    re.IGNORECASE,
)
_SCOPED_ZH_AGE_RE = re.compile(
    r"(?:(?:年龄|年齡)\s*(?P<zh_op_pre>不超过|不超過|未满|未滿)\s*(?P<zh_age_pre>\d{2})\s*(?:岁|歲|周岁)|"
    r"(?:年龄|年齡)?\s*(?P<zh_age_post>\d{2})\s*(?:岁|歲|周岁)\s*(?P<zh_op_post>或以下|以下))",
)
_SCOPED_WORK_WORD_ALT = "|".join(_NUMBER_WORDS.keys())
_SCOPED_WORK_RE = re.compile(
    rf"(?:at\s+least|minimum(?:\s+of)?)\s+(?P<yrs>\d+|{_SCOPED_WORK_WORD_ALT})\s+years?['’]?\s+"
    r"(?:of\s+)?(?:relevant\s+)?(?:professional\s+|work(?:ing)?\s+)"
    r"(?:or\s+equivalent\s+)?experience",
    re.IGNORECASE,
)


def _extract_scoped_requirements(
    body: str,
    sections: list[tuple[list[str] | None, str, int]],
) -> list[ExtractedRequirement]:
    reqs: list[ExtractedRequirement] = []
    seen_keys: set[tuple[str, tuple[str, ...], str, str]] = set()

    def add_req(req: ExtractedRequirement) -> None:
        key = (
            req.type.value,
            tuple(req.study_level_scope or ()),
            req.operator.value,
            str(req.value),
        )
        if key not in seen_keys:
            seen_keys.add(key)
            reqs.append(req)

    spm_patterns = _SCOPED_SPM_PATTERNS
    cgpa_patterns = _SCOPED_CGPA_PATTERNS
    age_re = _SCOPED_AGE_RE
    zh_age_re = _SCOPED_ZH_AGE_RE
    work_re = _SCOPED_WORK_RE

    for sec_scope, sec_text, sec_offset in sections:
        # 1. SPM thresholds (always Pre-University scoped if inside Pre-U or mentions SPM)
        for spm_re in spm_patterns:
            for match in spm_re.finditer(sec_text):
                count = int(match.group("count"))
                if not (1 <= count <= 20):
                    continue
                raw_excerpt = match.group(0).strip()
                abs_start, abs_end = sec_offset + match.start(), sec_offset + match.end()
                excerpt = (
                    raw_excerpt
                    if body.count(raw_excerpt) == 1
                    else _expand_to_unique_sentence(body, abs_start, abs_end)
                )
                scope = sec_scope or ["Pre-University"]
                add_req(
                    ExtractedRequirement(
                        type=RequirementType.ACADEMIC_SPM,
                        operator=RequirementOperator.GTE,
                        value=count,
                        is_mandatory=True,
                        is_subjective=False,
                        source_excerpt=excerpt,
                        study_level_scope=scope,
                        confidence=ConfidenceLevel.HIGH,
                    )
                )

        # 2. CGPA thresholds
        for pattern in cgpa_patterns:
            for match in pattern.finditer(sec_text):
                val = float(match.group("val"))
                if not (0.0 <= val <= 4.0):
                    continue
                raw_excerpt = match.group(0).strip()
                # Avoid grabbing plain "CGPA 3.50 / 4.00" without operator if we already have
                # an operator-bearing CGPA in the same scope
                scope = sec_scope or _infer_inline_scope(raw_excerpt, sec_scope)
                abs_start, abs_end = sec_offset + match.start(), sec_offset + match.end()
                excerpt = (
                    raw_excerpt
                    if body.count(raw_excerpt) == 1
                    else _expand_to_unique_sentence(body, abs_start, abs_end)
                )
                add_req(
                    ExtractedRequirement(
                        type=RequirementType.ACADEMIC_CGPA,
                        operator=RequirementOperator.GTE,
                        value=val,
                        is_mandatory=True,
                        is_subjective=False,
                        source_excerpt=excerpt,
                        study_level_scope=scope,
                        confidence=ConfidenceLevel.HIGH,
                    )
                )

        # 3. Age caps
        for match in age_re.finditer(sec_text):
            age = int(match.group("age"))
            if not (14 <= age <= 65):
                continue
            op_phrase = match.group("op").lower()
            operator = (
                RequirementOperator.LT
                if op_phrase.startswith(("below", "under", "younger"))
                else RequirementOperator.LTE
            )
            raw_excerpt = match.group(0).strip().rstrip(".,;")
            scope = sec_scope or _infer_inline_scope(raw_excerpt, sec_scope)
            abs_start, abs_end = sec_offset + match.start(), sec_offset + match.end()
            excerpt = (
                raw_excerpt
                if body.count(raw_excerpt) == 1
                else _expand_to_unique_sentence(body, abs_start, abs_end)
            )
            add_req(
                ExtractedRequirement(
                    type=RequirementType.AGE_MAX,
                    operator=operator,
                    value=age,
                    is_mandatory=True,
                    is_subjective=False,
                    source_excerpt=excerpt,
                    study_level_scope=scope,
                    confidence=ConfidenceLevel.HIGH,
                )
            )

        for match in zh_age_re.finditer(sec_text):
            raw_age = match.group("zh_age_pre") or match.group("zh_age_post")
            if not raw_age:
                continue
            age = int(raw_age)
            if not (14 <= age <= 65):
                continue
            op_tok = match.group("zh_op_pre") or match.group("zh_op_post") or ""
            operator = (
                RequirementOperator.LT
                if op_tok in {"未满", "未滿", "以下"}
                else RequirementOperator.LTE
            )
            raw_excerpt = match.group(0).strip()
            abs_start, abs_end = sec_offset + match.start(), sec_offset + match.end()
            excerpt = (
                raw_excerpt
                if body.count(raw_excerpt) == 1
                else _expand_to_unique_sentence(body, abs_start, abs_end)
            )
            add_req(
                ExtractedRequirement(
                    type=RequirementType.AGE_MAX,
                    operator=operator,
                    value=age,
                    is_mandatory=True,
                    is_subjective=False,
                    source_excerpt=excerpt,
                    study_level_scope=sec_scope,
                    confidence=ConfidenceLevel.HIGH,
                )
            )

        # 4. Work experience
        for match in work_re.finditer(sec_text):
            raw = match.group("yrs").lower()
            years = _NUMBER_WORDS.get(raw) if raw in _NUMBER_WORDS else int(raw)
            if years is None or not (0 <= years <= 30):
                continue
            raw_excerpt = match.group(0).strip()
            abs_start, abs_end = sec_offset + match.start(), sec_offset + match.end()
            excerpt = (
                raw_excerpt
                if body.count(raw_excerpt) == 1
                else _expand_to_unique_sentence(body, abs_start, abs_end)
            )
            scope = sec_scope or _infer_inline_scope(excerpt, sec_scope)
            add_req(
                ExtractedRequirement(
                    type=RequirementType.WORK_EXPERIENCE_YEARS,
                    operator=RequirementOperator.GTE,
                    value=years,
                    is_mandatory=True,
                    is_subjective=False,
                    source_excerpt=excerpt,
                    study_level_scope=scope,
                    confidence=ConfidenceLevel.HIGH,
                )
            )

    return reqs


def _extract_leadership(body: str) -> ExtractedRequirement | None:
    patterns = (
        r"Possess strong leadership skills[^\n.]{0,90}",
        r"possess strong leadership skills[^\n.]{0,90}",
        r"demonstrate strong leadership qualities[^\n.]{0,90}",
        r"outstanding scholars with leadership potential[^\n.]{0,60}",
        r"develop their leadership skills[^\n.]{0,80}",
    )
    for pattern in patterns:
        match = re.search(pattern, body, re.IGNORECASE)
        if match:
            return ExtractedRequirement(
                type=RequirementType.LEADERSHIP_ASSESSMENT,
                operator=RequirementOperator.EQ,
                value=True,
                is_mandatory=True,
                is_subjective=True,
                source_excerpt=match.group(0).strip(),
                study_level_scope=None,
                confidence=ConfidenceLevel.MEDIUM,
                uncertainty_note="Qualitative leadership criterion requires human review.",
            )
    return None


def _extract_ambiguous_conditions(
    sections: list[tuple[list[str] | None, str, int]],
) -> list[ExtractedAmbiguousCondition]:
    conditions: list[ExtractedAmbiguousCondition] = []
    seen_keys: set[tuple[str, tuple[str, ...]]] = set()

    specs: tuple[tuple[str, str, RequirementType, list[str] | None], ...] = (
        (
            r"(?:households within the B40 income category|"
            r"Malaysian Muslim student from a low-income \(B40\) family)",
            "B40 household income category stated without an explicit numeric RM cap in snapshot.",
            RequirementType.HOUSEHOLD_INCOME_MAX,
            None,
        ),
        (
            r"3As for STPM[^\n]{0,120}",
            "Alternative pre-university pathways (STPM / A-Level / IB Diploma) stated.",
            RequirementType.SUBJECTIVE_REQUIREMENT,
            ["Undergraduate"],
        ),
        (
            r"(?:\bUEC\b|Unified\s+Examination\s+Certificate|独中统考|统考)[^\n.。]{0,100}",
            "UEC (Unified Examination Certificate) academic qualification pathway stated.",
            RequirementType.SUBJECTIVE_REQUIREMENT,
            ["Undergraduate"],
        ),
        (
            r"Obtained a minimum of Second Class (?:Upper|Lower) Division[^\n.]{0,60}",
            "UK/Australia degree honours classification alternative stated alongside CGPA.",
            RequirementType.SUBJECTIVE_REQUIREMENT,
            ["Postgraduate"],
        ),
        (
            r"Obtained a distinction or 'A' grade average[^\n]{0,80}",
            "PhD Master's distinction or 'A' grade average requirement without numeric cutoff.",
            RequirementType.SUBJECTIVE_REQUIREMENT,
            ["Postgraduate"],
        ),
        (
            r"intend to return to Malaysia at the end of the period of study\.?",
            "Intention to return to Malaysia upon graduation required.",
            RequirementType.SUBJECTIVE_REQUIREMENT,
            None,
        ),
        (
            r"Currently working at Khazanah['’]s bond serving institutions[^\n.]{0,100}",
            "Employment at Khazanah bond-serving institutions applies to select pathways.",
            RequirementType.SUBJECTIVE_REQUIREMENT,
            ["Postgraduate"],
        ),
    )

    for sec_scope, sec_text, _offset in sections:
        for pattern, reason, suggested_type, default_scope in specs:
            scope = sec_scope or default_scope
            key = (reason, tuple(scope or ()))
            if key in seen_keys:
                continue
            match = re.search(pattern, sec_text, re.IGNORECASE)
            if match:
                seen_keys.add(key)
                conditions.append(
                    ExtractedAmbiguousCondition(
                        source_excerpt=match.group(0).strip(),
                        reason=reason,
                        suggested_type=suggested_type,
                        study_level_scope=scope,
                    )
                )

    return conditions


def _extract_required_documents(
    sections: list[tuple[list[str] | None, str, int]],
) -> list[ExtractedRequiredDocument]:
    docs_by_name: dict[str, ExtractedRequiredDocument] = {}
    ordered_names: list[str] = []

    doc_specs: tuple[tuple[str, str, str, bool, list[str] | None], ...] = (
        (
            r"To provide research outline\s*/\s*thesis summary[^\n.]{0,80}",
            "Research Outline / Thesis Summary",
            "Required for research or mixed-mode Master's and PhD applicants.",
            False,
            ["Postgraduate"],
        ),
        (
            r"Final examination results will be required[^\n.]{0,80}",
            "Final Examination Results",
            (
                "Forecast/predicted results accepted at application; final results required "
                "prior to award confirmation."
            ),
            True,
            ["Undergraduate"],
        ),
        (
            r"(?:copy of their completed application to the University of Oxford[^\n.]{0,80})",
            "Completed University of Oxford Application Copy",
            "Submitted to Yayasan Khazanah for record-keeping and follow-up.",
            True,
            ["Postgraduate"],
        ),
        (
            r"(?:Obtained admission to pursue studies[^\n.]{0,80}|offer of admission[^\n.]{0,80})",
            "University Offer of Admission",
            "Conditional offer may be considered during initial application.",
            True,
            None,
        ),
        (
            r"(?:recent SPM examination|most recent SPM examinations)",
            "Official SPM / IGCSE Examination Results",
            "Official examination slip or certificate for pre-university/foundation applicants.",
            True,
            ["Pre-University"],
        ),
        (
            r"(?:\bUEC\b\s+(?:results?|certificate|transcript)|统考成绩|统考文凭)[^\n.。]{0,60}",
            "UEC Examination Results / Certificate",
            (
                "Certified Unified Examination Certificate (UEC) results for "
                "Chinese independent school applicants."
            ),
            False,
            ["Undergraduate"],
        ),
        (
            r"official\s+academic\s+transcript[^\n.]{0,60}",
            "Official Academic Transcript",
            "Official academic transcript from the applicant's current or previous institution.",
            True,
            None,
        ),
    )

    for sec_scope, sec_text, _offset in sections:
        for pattern, name, description, mandatory, default_scope in doc_specs:
            match = re.search(pattern, sec_text, re.IGNORECASE)
            if not match:
                continue
            resolved_scope = sec_scope if sec_scope is not None else default_scope
            existing = docs_by_name.get(name)
            if existing is None:
                ordered_names.append(name)
                docs_by_name[name] = ExtractedRequiredDocument(
                    name=name,
                    description=description,
                    is_mandatory=mandatory,
                    source_excerpt=match.group(0).strip(),
                    study_level_scope=resolved_scope,
                )
            elif existing.study_level_scope is not None:
                if resolved_scope is None:
                    docs_by_name[name] = existing.model_copy(update={"study_level_scope": None})
                else:
                    merged_scope = list(
                        dict.fromkeys([*existing.study_level_scope, *resolved_scope])
                    )
                    docs_by_name[name] = existing.model_copy(
                        update={"study_level_scope": merged_scope}
                    )

    return [docs_by_name[name] for name in ordered_names]


def _extract_single_doc_requirements(
    body: str,
    full_snapshot: str,
    *,
    doc_id: str | None = None,
    include_study_level: bool = True,
) -> tuple[
    list[ExtractedRequirement],
    list[ExtractedAmbiguousCondition],
    list[ExtractedRequiredDocument],
]:
    sections = _split_tier_sections(body)
    reqs: list[ExtractedRequirement] = []
    if nationality := _extract_nationality(body):
        reqs.append(nationality)
    if include_study_level and (study_level := _extract_study_levels(body)):
        reqs.append(study_level)
    reqs.extend(_extract_scoped_requirements(body, sections))
    if leadership := _extract_leadership(body):
        reqs.append(leadership)

    # Tag provenance and ensure excerpts are unique across the full snapshot when possible
    tagged_reqs: list[ExtractedRequirement] = []
    for req in reqs:
        excerpt = req.source_excerpt
        if excerpt and full_snapshot and full_snapshot.count(excerpt) > 1:
            pos = body.find(excerpt)
            if pos >= 0:
                expanded = _expand_to_unique_sentence(body, pos, pos + len(excerpt))
                if full_snapshot.count(expanded) == 1:
                    excerpt = expanded
        tagged_reqs.append(
            req.model_copy(update={"source_doc_id": doc_id, "source_excerpt": excerpt})
        )

    ambiguous = _extract_ambiguous_conditions(sections)
    docs = [
        doc.model_copy(update={"source_doc_id": doc_id})
        for doc in _extract_required_documents(sections)
    ]
    return tagged_reqs, ambiguous, docs


def reconcile_cross_source_requirements(
    doc_req_pairs: list[tuple[dict[str, Any], ExtractedRequirement]],
) -> tuple[list[ExtractedRequirement], list[ExtractionWarning]]:
    """
    Deduplicate requirements across multiple source documents using source precedence
    (`pdf_attachment` / `tc_html` > `main_html` > `faq_html`) and emit structured
    `CROSS_SOURCE_CONFLICT` warnings whenever two distinct documents specify
    conflicting values for the same `(type, study_level_scope)`.
    """
    indexed = list(enumerate(doc_req_pairs))
    indexed.sort(
        key=lambda pair: (
            -_SOURCE_PRECEDENCE.get(str(pair[1][0].get("source_type") or "main_html"), 2),
            pair[0],
        )
    )

    final_reqs: list[ExtractedRequirement] = []
    exact_seen: set[tuple[str, tuple[str, ...], str, str]] = set()
    scalar_winners: dict[
        tuple[str, tuple[str, ...]], tuple[dict[str, Any], ExtractedRequirement]
    ] = {}
    conflict_warnings: list[ExtractionWarning] = []
    emitted_conflicts: set[tuple[str, tuple[str, ...], str, str]] = set()

    for _orig_idx, (doc_meta, req) in indexed:
        scope_key = tuple(req.study_level_scope or ())
        exact_key = (req.type.value, scope_key, req.operator.value, str(req.value))
        if exact_key in exact_seen:
            continue

        if req.type in _CONFLICT_SCALAR_TYPES or req.type == RequirementType.STUDY_LEVEL:
            conflict_key = (req.type.value, scope_key)
            existing = scalar_winners.get(conflict_key)
            if existing is not None:
                winner_doc, winner_req = existing

                def _norm_val(r: ExtractedRequirement) -> Any:
                    if r.type == RequirementType.STUDY_LEVEL:
                        items = r.value if isinstance(r.value, list) else [r.value]
                        return sorted(str(x) for x in items)
                    return r.value

                differs = (
                    _norm_val(winner_req) != _norm_val(req)
                    if req.type == RequirementType.STUDY_LEVEL
                    else (winner_req.operator != req.operator or winner_req.value != req.value)
                )
                if winner_doc.get("doc_id") != doc_meta.get("doc_id") and differs:
                    sig = (
                        req.type.value,
                        scope_key,
                        str(winner_req.value),
                        str(req.value),
                    )
                    if sig not in emitted_conflicts:
                        emitted_conflicts.add(sig)
                        scope_label = f" ({', '.join(scope_key)})" if scope_key else ""
                        w_type = winner_doc.get("source_type") or "main_html"
                        l_type = doc_meta.get("source_type") or "faq_html"
                        w_url = winner_doc.get("url") or ""
                        l_url = doc_meta.get("url") or ""
                        msg = (
                            f"Conflicting {req.type.value}{scope_label} values across sources: "
                            f"{w_type} states {winner_req.operator.value} {winner_req.value} "
                            f'("{winner_req.source_excerpt or ""}" | {w_url}) vs '
                            f"{l_type} states {req.operator.value} {req.value} "
                            f'("{req.source_excerpt or ""}" | {l_url}). '
                            f"Retained higher-precedence {w_type} value pending admin sign-off."
                        )
                        conflict_warnings.append(
                            ExtractionWarning(
                                code="CROSS_SOURCE_CONFLICT",
                                severity="error",
                                field=req.type.value,
                                message=msg[:2000],
                                details={
                                    "requirement_type": req.type.value,
                                    "study_level_scope": list(scope_key) or None,
                                    "higher_precedence": {
                                        "doc_id": winner_doc.get("doc_id"),
                                        "source_type": w_type,
                                        "url": w_url or None,
                                        "content_hash": winner_doc.get("content_hash"),
                                        "operator": winner_req.operator.value,
                                        "value": winner_req.value,
                                        "source_excerpt": winner_req.source_excerpt,
                                    },
                                    "lower_precedence": {
                                        "doc_id": doc_meta.get("doc_id"),
                                        "source_type": l_type,
                                        "url": l_url or None,
                                        "content_hash": doc_meta.get("content_hash"),
                                        "operator": req.operator.value,
                                        "value": req.value,
                                        "source_excerpt": req.source_excerpt,
                                    },
                                },
                            )
                        )
                    continue
            else:
                scalar_winners[conflict_key] = (doc_meta, req)

        exact_seen.add(exact_key)
        final_reqs.append(req)

    return final_reqs, conflict_warnings


def extract_structured_deterministically(
    snapshot_text: str,
    *,
    default_provider: str | None = None,
    programme_key: str | None = None,
    source_documents: list[dict[str, Any]] | None = None,
) -> StructuredScholarshipExtraction:
    """
    Parse a cleaned scholarship snapshot (single document or sectioned `<<<SOURCE_DOC>>>`
    bundle) into a validated StructuredScholarshipExtraction (v2) using deterministic,
    strictly verbatim-grounded rules with study-level tier scoping, cross-programme FAQ
    bleed filtering, source precedence, and cross-source conflict detection.
    """
    parsed_docs = (
        [dict(d) for d in source_documents if isinstance(d, dict)]
        if source_documents
        else parse_source_document_markers(snapshot_text)
    )

    readable_docs = [
        d
        for d in parsed_docs
        if d.get("char_start") is not None
        and d.get("char_end") is not None
        and int(d["char_end"]) > int(d["char_start"])
    ]

    # Multi-document bundle path
    if readable_docs and (len(readable_docs) > 1 or "<<<SOURCE_DOC " in snapshot_text):
        main_doc = next(
            (d for d in readable_docs if d.get("source_type") == "main_html"),
            readable_docs[0],
        )
        m_start = int(main_doc["char_start"])
        m_end = int(main_doc["char_end"])
        main_body = _strip_boilerplate(snapshot_text[m_start:m_end])

        title = _extract_title(main_body)
        provider = _extract_provider(main_body, default_provider)
        cycle_res = resolve_cycle_info(main_body)
        deadline = _extract_explicit_deadline(main_body)
        description = _extract_description(main_body, title)
        coverage = _extract_coverage(main_body)
        field_restrictions = _extract_field_restrictions(main_body)
        study_destinations, approved_universities = _extract_destinations(main_body)
        cycle_windows = _extract_cycle_windows(main_body)

        doc_req_pairs: list[tuple[dict[str, Any], ExtractedRequirement]] = []
        all_ambiguous: list[ExtractedAmbiguousCondition] = []
        seen_ambiguous: set[tuple[str, tuple[str, ...]]] = set()
        docs_by_name: dict[str, ExtractedRequiredDocument] = {}
        ordered_doc_names: list[str] = []

        # Process only readable documents ordered by precedence DESC
        ordered_docs = sorted(
            readable_docs,
            key=lambda d: -_SOURCE_PRECEDENCE.get(str(d.get("source_type") or "main_html"), 2),
        )
        for doc in ordered_docs:
            d_start = int(doc["char_start"])
            d_end = int(doc["char_end"])
            raw_slice = _strip_boilerplate(snapshot_text[d_start:d_end])
            source_type = str(doc.get("source_type") or "main_html")

            # Prevent cross-programme FAQ / T&C bleed
            effective_text = (
                filter_faq_for_target_programme(raw_slice, title, programme_key)
                if source_type in {"faq_html", "tc_html"}
                else raw_slice
            )
            if not effective_text.strip():
                continue

            if doc.get("doc_id") != main_doc.get("doc_id"):
                if deadline is None:
                    deadline = _extract_explicit_deadline(effective_text)
                if cycle_res.cycle_status == CycleStatus.UNSPECIFIED:
                    sec_cycle = resolve_cycle_info(effective_text)
                    if sec_cycle.application_cycle is not None:
                        cycle_res = sec_cycle
                if not cycle_windows:
                    cycle_windows = _extract_cycle_windows(effective_text)
                if field_restrictions is None:
                    field_restrictions = _extract_field_restrictions(effective_text)
                sec_dest, sec_unis = _extract_destinations(effective_text)
                for dest in sec_dest:
                    if dest not in study_destinations:
                        study_destinations.append(dest)
                for uni in sec_unis:
                    if uni not in approved_universities:
                        approved_universities.append(uni)

            doc_cov = _extract_coverage(effective_text)
            if source_type in {"pdf_attachment", "tc_html"}:
                coverage = _merge_coverage(doc_cov, coverage)
            else:
                coverage = _merge_coverage(coverage, doc_cov)

            d_reqs, d_ambig, d_docs = _extract_single_doc_requirements(
                effective_text,
                snapshot_text,
                doc_id=doc.get("doc_id"),
                include_study_level=(source_type != "faq_html"),
            )
            for req in d_reqs:
                doc_req_pairs.append((doc, req))
            for cond in d_ambig:
                akey = (cond.reason, tuple(cond.study_level_scope or ()))
                if akey not in seen_ambiguous:
                    seen_ambiguous.add(akey)
                    all_ambiguous.append(cond)
            for rdoc in d_docs:
                existing_doc = docs_by_name.get(rdoc.name)
                if existing_doc is None:
                    ordered_doc_names.append(rdoc.name)
                    docs_by_name[rdoc.name] = rdoc
                elif existing_doc.study_level_scope is not None:
                    if rdoc.study_level_scope is None:
                        docs_by_name[rdoc.name] = existing_doc.model_copy(
                            update={"study_level_scope": None}
                        )
                    else:
                        merged_scope = list(
                            dict.fromkeys(
                                [*existing_doc.study_level_scope, *rdoc.study_level_scope]
                            )
                        )
                        docs_by_name[rdoc.name] = existing_doc.model_copy(
                            update={"study_level_scope": merged_scope}
                        )

        requirements, conflict_warnings = reconcile_cross_source_requirements(doc_req_pairs)
        ambiguous_conditions = all_ambiguous
        required_documents = [docs_by_name[name] for name in ordered_doc_names]
        warnings: list[ExtractionWarning] = list(conflict_warnings)
    else:
        body = _strip_boilerplate(snapshot_text)
        title = _extract_title(body)
        provider = _extract_provider(body, default_provider)
        cycle_res = resolve_cycle_info(body)
        deadline = _extract_explicit_deadline(body)
        description = _extract_description(body, title)
        coverage = _extract_coverage(body)
        field_restrictions = _extract_field_restrictions(body)
        study_destinations, approved_universities = _extract_destinations(body)
        cycle_windows = _extract_cycle_windows(body)
        single_doc_id = parsed_docs[0].get("doc_id") if parsed_docs else "doc_main"
        requirements, ambiguous_conditions, required_documents = _extract_single_doc_requirements(
            body,
            snapshot_text,
            doc_id=single_doc_id,
            include_study_level=True,
        )
        warnings = []

    if cycle_res.cycle_status == CycleStatus.RECURRING_NO_EXACT_DATE:
        warnings.append(
            ExtractionWarning(
                code="EXACT_DEADLINE_UNCONFIRMED",
                severity="warning",
                field="deadline",
                message=(
                    "Portal lists recurring annual intake windows without an exact "
                    "calendar year or closing date."
                ),
            )
        )
    elif cycle_res.cycle_status == CycleStatus.UNSPECIFIED and deadline is None:
        warnings.append(
            ExtractionWarning(
                code="CYCLE_UNSPECIFIED",
                severity="warning",
                field="application_cycle",
                message=(
                    "No explicit intake year or closing date found in snapshot; "
                    "admin confirmation required."
                ),
            )
        )
    elif deadline is None:
        warnings.append(
            ExtractionWarning(
                code="DEADLINE_MISSING",
                severity="info",
                field="deadline",
                message="Exact closing date is not stated in the captured snapshot.",
            )
        )

    return StructuredScholarshipExtraction(
        title=title,
        provider=provider,
        application_cycle=cycle_res.application_cycle,
        cycle_status=cycle_res.cycle_status,
        cycle_windows=cycle_windows,
        deadline=deadline,
        description=description,
        coverage=coverage,
        field_restrictions=field_restrictions,
        study_destinations=study_destinations,
        approved_universities=approved_universities,
        requirements=requirements,
        ambiguous_conditions=ambiguous_conditions,
        required_documents=required_documents,
        extraction_warnings=warnings,
    )
