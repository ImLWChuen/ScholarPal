"""Published scholarship catalogue hydration and latest-approved-version resolution."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.common_validators import normalize_and_validate_study_level
from app.domain.eligibility_impact.models import Requirement
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    Source,
    published_scholarship_filter,
)
from app.domain.scholarship_discovery.schemas import ScholarshipRead
from app.domain.shared_enums import (
    ApplicationStatus,
    RecordOrigin,
    RetrievalStatus,
    StudyLevel,
    VersionStatus,
)
from app.services.deadline_status import compute_effective_deadline_status

_DISCOVERY_REQUIREMENT_TYPES = ("study_level", "field_of_study", "stem_field")
_MAX_SNAPSHOT_SCAN_CHARS = 50_000
_MAX_STUDY_LEVEL_SCAN_CANDIDATES = 500
_CYCLE_YEAR_RE = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_CANONICAL_COVERAGE_TYPES = frozenset({"full", "partial", "convertible_loan", "bursary"})
_YK_COVERAGE_FIELD_RE = re.compile(
    r"Scholarship\s+Coverage\s*:?\s*(Full|Partial)\b",
    re.IGNORECASE,
)
_JPA_PBU_FIELD_RE = re.compile(
    r"Bentuk\s+penajaan\s*:\s*"
    r"(Pinjaman\s+Boleh\s+Ubah(?:\s*\(\s*PBU\s*\))?(?:\s+Berasaskan\s+Merit\s+Akademik)?)",
    re.IGNORECASE,
)
_JPA_DERMASISWA_FIELD_RE = re.compile(
    r"Bentuk\s+penajaan\s*:\s*(Dermasiswa)\b",
    re.IGNORECASE,
)
_PARTIAL_OR_NEGATED_COVERAGE_RE = re.compile(
    r"\b(?:partial\s+(?:scholarship|funding|sponsorship|tuition|coverage)|"
    r"partially\s+(?:funded|covered)|not\s+fully\s+(?:covered|funded)|"
    r"not\s+full\s+tuition|not\s+100%\s+covered|separa\s+biasiswa)\b",
    re.IGNORECASE,
)
_CONVERTIBLE_LOAN_RE = re.compile(
    r"\b(?:pinjaman\s+boleh\s+ubah|convertible\s+(?:education\s+)?loan)\b",
    re.IGNORECASE,
)
_BURSARY_RE = re.compile(r"\bdermasiswa\b", re.IGNORECASE)
_FULL_COVERAGE_RE = re.compile(
    r"\b(?:full\s+(?:scholarship|sponsorship|tuition|funding|coverage)|"
    r"fully\s+(?:funded|covered)|(?<!\d)100%\s+(?:tuition|fully\s+covered)|"
    r"biasiswa\s+penuh)\b",
    re.IGNORECASE,
)
_COVERAGE_SENTENCE_RE = re.compile(
    r"(?:the\s+scholarship\s+(?:covers|will\s+support|provides\s+for)|"
    r"provides\s+for\s+tuition\s+fees?|"
    r"university\s+and\s+college\s+fees?|"
    r"covers\s+tuition\s+fees?)",
    re.IGNORECASE,
)
_EXCERPT_TUITION_RE = re.compile(
    r"\b(?:tuition\s+fees?|university\s+and\s+college\s+fees?)\b",
    re.IGNORECASE,
)
_EXCERPT_LIVING_RE = re.compile(
    r"\b(?:monthly\s+(?:stipend|living\s+(?:expenses|allowance))|"
    r"living\s+(?:allowance|expenses)|subsistence\s+allowances?)\b",
    re.IGNORECASE,
)
_EXCERPT_BENEFIT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Airfare / travel",
        re.compile(
            r"\b(?:return\s+air\s*(?:passage|fares?)|round[\s-]+trip\s+economy\s+class\s+ticket|"
            r"travel\s+costs?\s+to\s+and\s+from|airfare|flight\s+tickets?)\b",
            re.IGNORECASE,
        ),
    ),
    ("Book allowance", re.compile(r"\bbook\s+allowance\b", re.IGNORECASE)),
    ("Medical insurance", re.compile(r"\bmedical\s+insurance\b", re.IGNORECASE)),
    ("Accommodation", re.compile(r"\baccommodation\b", re.IGNORECASE)),
    (
        "Arrival / establishment allowance",
        re.compile(
            r"\b(?:arrival\s+allowance|departure\s+allowance|establishment(?:\s+and\s+end)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Alumni & network support",
        re.compile(r"\balumni\s*(?:&|and)\s*network\s+support\b", re.IGNORECASE),
    ),
)
_EXPLICIT_TUITION_TRUE_PARTIAL_RE = re.compile(
    r"(?:\b(?:partial|partially|not[ \t]+fully|separa)\b|\bnot[ \t]+100%(?!\w))",
    re.IGNORECASE,
)
_EXPLICIT_TUITION_NEGATION_RE = re.compile(
    r"(?:\b(?:not(?![ \t]+only\b)|no|non|never|cannot|excl\w*|without|unfunded|none|except)\b"
    r"|(?:can|doesn|don|won|isn|aren)'t\b)",
    re.IGNORECASE,
)
_EXPLICIT_TUITION_FULL_RE = re.compile(r"(?:\bfull(?:y)?\b|(?<!\d)100%)", re.IGNORECASE)
_NEGATED_FULL_PREFIX_RE = re.compile(
    r"(?:\b(?:not(?![ \t]+only\b)|no|never|without|cannot|excludes?|excluding|except)\b"
    r"|(?:can|doesn|don|won|isn|aren)'t\b)"
    r"(?:[ \t]+\w+){0,3}[ \t]*$",
    re.IGNORECASE,
)
_EXCLUDED_CLAUSE_STOP_RE = (
    r"(?:,[ \t]*(?:but|however|while|yet|and)\b|[ \t]+(?:but|however|while|yet)\b)"
    r"[ \t]+(?:includes?|covers?|provides?|offers?|supports?)\b"
)
_EXCLUDED_BENEFIT_CLAUSE_RE = re.compile(
    r"\b(?:but[ \t]+)?(?:excludes?|excluding|does[ \t]+not[ \t]+(?:cover|include|provide)|"
    r"do[ \t]+not[ \t]+(?:cover|include|provide)|(?:doesn|don)'t[ \t]+(?:cover|include|provide)|"
    r"not[ \t]+(?:covered|included|covering|including)|"
    r"without|except(?:[ \t]+for)?|tidak[ \t]+termasuk)\b"
    rf"(?:(?!{_EXCLUDED_CLAUSE_STOP_RE})[^.;\n])*",
    re.IGNORECASE,
)
_HORIZONTAL_WS_RE = re.compile(r"[ \t]+")
_OPEN_PAREN_WS_RE = re.compile(r"\([ \t]+")
_CLOSE_PAREN_WS_RE = re.compile(r"[ \t]+\)")
_STUDY_LEVEL_ORDER: tuple[str, ...] = tuple(level.value for level in StudyLevel)
_YK_STUDY_LEVEL_FIELD_RE = re.compile(
    r"(?:^|\n)[ \t]*Study[ \t]+Level[ \t]*(?::[ \t]*\n?[ \t]*|[ \t]+|\n[ \t]*)([^\n]+)",
    re.IGNORECASE,
)
_YK_APPLICATION_CYCLE_BLOCK_RE = re.compile(
    r"(?:^|\n)[ \t]*Application[ \t]+Cycle\s+(.{1,800}?)"
    r"(?=\n[ \t]*(?:Scholarship[ \t]+Coverage|Eligible|Other[ \t]+Scholarship|Disclaimer)\b|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_YK_CYCLE_TRACK_RE = re.compile(r"\([ \t]*for[ \t]+([^)\n]{1,120}?)[ \t]*\)", re.IGNORECASE)
_JPA_STUDY_TARGET_RE = re.compile(
    r"(?:(?:melanjutkan|mengikuti|meneruskan|menyambung)\s+(?:pengajian|kursus)\s+"
    r"(?:di\s+|ke\s+)?peringkat\s+|berfokus\s+kepada\s+pelajar\s+peringkat\s+)"
    r"([^\n.;]{1,240})",
    re.IGNORECASE,
)
_NEGATED_CLAUSE_RE = re.compile(r"\b(?:tidak\s+termasuk|kecuali|bukan)\b", re.IGNORECASE)
_POSTGRAD_DEGREE_PHRASE_RE = re.compile(
    r"\b(?:post-?grad(?:uate)?|master(?:'?s)?|doctoral|doctorate|ph\.?d\.?|graduate|"
    r"higher|advanced|research)\s+degree\b",
    re.IGNORECASE,
)

# Shared single-source-of-truth study-level keyword groups (structured vs broad title fallback).
_SECONDARY_TERMS = (
    r"secondary(?:\s+(?:school|education|level|studies))?|high\s+school|"
    r"sekolah\s+menengah|tingkatan\s+[1-5]|form\s+[1-5]|o-?levels?"
)
_PRE_U_BASE_TERMS = (
    r"pre-?university|pre-?u|foundation|a-?levels?|stpm|matriculation|"
    r"matrikulasi|asasi|persediaan|ib\s+diploma|ausmat|sace|diploma"
)
_PRE_U_FALLBACK_ONLY_TERMS = (
    r"spm\s+leavers?|lepasan\s+(?:sijil\s+pelajaran\s+malaysia|spm)|"
    r"top\s+spm\s+scorers?|pesp|petronas\s+education\s+sponsorship|"
    r"ppn|program\s+penajaan\s+nasional"
)
_UNDERGRAD_BASE_TERMS = (
    r"undergraduate|undergrad|bachelor(?:'?s)?|first\s+degree|"
    r"ijazah\s+(?:pertama|sarjana\s+muda)|sarjana\s+muda"
)
_UNDERGRAD_FALLBACK_ONLY_TERMS = (
    r"degree(?:\s+(?:programme|program|studies|level))?|tertiary\s+education|"
    r"pesp|petronas\s+education\s+sponsorship|pidn|"
    r"program\s+ijazah\s+dalam\s+negara|ppn|program\s+penajaan\s+nasional"
)
_POSTGRAD_BASE_TERMS = (
    r"postgraduate|postgrad|master(?:'?s)?|ph\.?d\.?|doctorate|doctoral|"
    r"ijazah\s+lanjutan|kedoktoran|sarjana(?!\s+muda)"
)
_POSTGRAD_FALLBACK_ONLY_TERMS = r"pil|khazanah\s+lestari|chevening|rhodes|oxbridge|ocis|cambridge"

_STRUCTURED_STUDY_LEVEL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (StudyLevel.SECONDARY.value, re.compile(rf"\b(?:{_SECONDARY_TERMS})\b", re.IGNORECASE)),
    (StudyLevel.PRE_UNIVERSITY.value, re.compile(rf"\b(?:{_PRE_U_BASE_TERMS})\b", re.IGNORECASE)),
    (
        StudyLevel.UNDERGRADUATE.value,
        re.compile(rf"\b(?:{_UNDERGRAD_BASE_TERMS})\b", re.IGNORECASE),
    ),
    (StudyLevel.POSTGRADUATE.value, re.compile(rf"\b(?:{_POSTGRAD_BASE_TERMS})\b", re.IGNORECASE)),
)
_STUDY_LEVEL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (StudyLevel.SECONDARY.value, re.compile(rf"\b(?:{_SECONDARY_TERMS})\b", re.IGNORECASE)),
    (
        StudyLevel.PRE_UNIVERSITY.value,
        re.compile(rf"\b(?:{_PRE_U_BASE_TERMS}|{_PRE_U_FALLBACK_ONLY_TERMS})\b", re.IGNORECASE),
    ),
    (
        StudyLevel.UNDERGRADUATE.value,
        re.compile(
            rf"\b(?:{_UNDERGRAD_BASE_TERMS}|{_UNDERGRAD_FALLBACK_ONLY_TERMS})\b", re.IGNORECASE
        ),
    ),
    (
        StudyLevel.POSTGRADUATE.value,
        re.compile(
            rf"\b(?:{_POSTGRAD_BASE_TERMS}|{_POSTGRAD_FALLBACK_ONLY_TERMS})\b", re.IGNORECASE
        ),
    ),
)


_DESTINATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Malaysia",
        re.compile(
            r"\b(?:malaysia|dalam\s+negara|local\s+(?:public|private)?\s*universit(?:y|ies)|"
            r"malaysian\s+universit(?:y|ies)|ipta|ipts|pidn|utp|universiti\s+teknologi\s+petronas|"
            r"kyuem|kolej\s+yayasan\s+uem|mmu|uniten)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "United Kingdom",
        re.compile(
            r"\b(?:united\s+kingdom|u\.k\.|uk|oxford|cambridge|oxbridge|chevening|london)(?!\w)",
            re.IGNORECASE,
        ),
    ),
    (
        "United States",
        re.compile(
            r"\b(?:united\s+states|u\.s\.a?\.|usa|ivy\s+league|harvard|stanford|mit)(?!\w)",
            re.IGNORECASE,
        ),
    ),
    ("Australia", re.compile(r"\baustralia\b", re.IGNORECASE)),
    ("Singapore", re.compile(r"\bsingapore\b", re.IGNORECASE)),
    ("Japan", re.compile(r"\b(?:japan|jepun)\b", re.IGNORECASE)),
    ("South Korea", re.compile(r"\b(?:south\s+korea|korea)\b", re.IGNORECASE)),
    ("Germany", re.compile(r"\b(?:germany|jerman)\b", re.IGNORECASE)),
    ("France", re.compile(r"\b(?:france|perancis)\b", re.IGNORECASE)),
    ("New Zealand", re.compile(r"\bnew\s+zealand\b", re.IGNORECASE)),
)
_OVERSEAS_HINT_RE = re.compile(
    r"\b(?:overseas|luar\s+negara|abroad|international\s+universit(?:y|ies)|"
    r"global\s+(?:scholarship|universit(?:y|ies))|top\s+universit(?:y|ies)\s+worldwide)\b",
    re.IGNORECASE,
)
_WHERE_TO_STUDY_RE = re.compile(r"Where\s+To\s+Study\s*:?\s*\n+([^\n]{3,140})", re.IGNORECASE)
_STUDY_LOCATION_HEADING_RE = re.compile(
    r"^\s*(?:where\s+to\s+study|study\s+(?:location|destination)s?|location\s+of\s+study|"
    r"tempat\s+pengajian)\s*:?\s*$",
    re.IGNORECASE,
)
_GENERIC_SECTION_HEADING_RE = re.compile(
    r"^\s*(?:eligibility|requirements?|benefits?|coverage|how\s+to\s+apply|deadline|"
    r"application\s+cycle|about|overview|criteria|documents?|disclaimer|faq)\b",
    re.IGNORECASE,
)
_STUDY_LOCATION_LINE_RE = re.compile(
    r"\b(?:where\s+to\s+study|study\s+(?:in|at|abroad|overseas|locally|destination|location)|"
    r"pursue\s+[^\n]{0,40}\b(?:in|at)\b|universit(?:y|ies)|institution|college|campus|"
    r"dalam\s+negara|luar\s+negara|ipta|ipts|overseas|abroad|local\s+universit(?:y|ies))\b",
    re.IGNORECASE,
)
_CITIZENSHIP_ONLY_LINE_RE = re.compile(
    r"\b(?:citizen(?:s|ship)?|warganegara|national(?:s|ity)?|permanent\s+resident)\b",
    re.IGNORECASE,
)
_STUDY_LOCATION_OVERRIDE_RE = re.compile(
    r"\b(?:study|universit(?:y|ies)|institution|college|campus|ipta|ipts|"
    r"dalam\s+negara|luar\s+negara|overseas|abroad)\b",
    re.IGNORECASE,
)
_DESTINATION_ALIASES: dict[str, str] = {
    "malaysia": "Malaysia",
    "local": "Malaysia",
    "local (malaysia)": "Malaysia",
    "dalam negara": "Malaysia",
    "uk": "United Kingdom",
    "u.k.": "United Kingdom",
    "u.k": "United Kingdom",
    "united kingdom": "United Kingdom",
    "us": "United States",
    "u.s.": "United States",
    "u.s": "United States",
    "usa": "United States",
    "u.s.a.": "United States",
    "u.s.a": "United States",
    "united states": "United States",
    "united states (usa)": "United States",
    "australia": "Australia",
    "singapore": "Singapore",
    "japan": "Japan",
    "south korea": "South Korea",
    "korea": "South Korea",
    "germany": "Germany",
    "france": "France",
    "new zealand": "New Zealand",
    "overseas": "Overseas",
    "global": "Overseas",
    "international": "Overseas",
    "luar negara": "Overseas",
}


def _normalize_destination_token(raw: str) -> list[str]:
    collapsed = " ".join(raw.split()).strip(" ,;:-")
    if not collapsed:
        return []
    direct = _DESTINATION_ALIASES.get(collapsed.lower())
    if direct:
        return [direct]
    cleaned = collapsed.strip(" .")
    if not cleaned:
        return []
    direct_stripped = _DESTINATION_ALIASES.get(cleaned.lower())
    if direct_stripped:
        return [direct_stripped]
    matched: list[str] = []
    for label, pattern in _DESTINATION_PATTERNS:
        if pattern.search(collapsed) and label not in matched:
            matched.append(label)
    if matched:
        if matched == ["Malaysia"] and _OVERSEAS_HINT_RE.search(collapsed):
            matched.append("Overseas")
        return matched
    if _OVERSEAS_HINT_RE.search(collapsed):
        return ["Overseas"]
    return [cleaned]


def _resolve_study_destinations(
    explicit_destinations: list[str] | None,
    title: str,
    description: str | None,
    retrieval_snapshot: str | None,
) -> list[str]:
    resolved: list[str] = []

    def _add(label: str) -> None:
        if label and label not in resolved:
            resolved.append(label)

    for raw in explicit_destinations or []:
        if isinstance(raw, str):
            for part in re.split(r"[,;/]", raw):
                for norm in _normalize_destination_token(part):
                    _add(norm)
    if resolved:
        return resolved

    snapshot_excerpt = (retrieval_snapshot or "")[:_MAX_SNAPSHOT_SCAN_CHARS]
    if where_match := _WHERE_TO_STUDY_RE.search(snapshot_excerpt):
        for norm in _normalize_destination_token(where_match.group(1)):
            _add(norm)
        if resolved:
            return resolved

    raw_lines = snapshot_excerpt.splitlines()
    location_lines: list[str] = []
    idx = 0
    while idx < len(raw_lines):
        line = raw_lines[idx]
        if _STUDY_LOCATION_HEADING_RE.match(line):
            location_lines.append(line)
            # Retain the non-empty value line(s) immediately following a study-location heading.
            lookahead = idx + 1
            captured = 0
            while lookahead < len(raw_lines) and captured < 2:
                candidate = raw_lines[lookahead].strip()
                if not candidate:
                    lookahead += 1
                    continue
                if _GENERIC_SECTION_HEADING_RE.match(candidate) or (
                    _CITIZENSHIP_ONLY_LINE_RE.search(candidate)
                    and not _STUDY_LOCATION_OVERRIDE_RE.search(candidate)
                ):
                    break
                # Accept country lists, but stop before unrelated residence or eligibility prose.
                remainder = candidate
                for _, pattern in _DESTINATION_PATTERNS:
                    remainder = pattern.sub(" ", remainder)
                remainder = _OVERSEAS_HINT_RE.sub(" ", remainder)
                remainder = re.sub(r"\b(?:and|or|dan|atau)\b", "", remainder, flags=re.IGNORECASE)
                if re.search(r"\w", remainder) and not _STUDY_LOCATION_LINE_RE.search(candidate):
                    break
                location_lines.append(raw_lines[lookahead])
                captured += 1
                lookahead += 1
            idx = lookahead
            continue
        if _STUDY_LOCATION_LINE_RE.search(line) and not (
            _CITIZENSHIP_ONLY_LINE_RE.search(line) and not _STUDY_LOCATION_OVERRIDE_RE.search(line)
        ):
            location_lines.append(line)
        idx += 1
    combined = "\n".join(
        part for part in (title, description or "", "\n".join(location_lines)) if part
    )
    for label, pattern in _DESTINATION_PATTERNS:
        if pattern.search(combined):
            _add(label)

    has_specific_overseas = any(d != "Malaysia" for d in resolved)
    if not has_specific_overseas and _OVERSEAS_HINT_RE.search(combined):
        _add("Overseas")

    return resolved


def _matches_destination_filter(destinations: list[str], requested: str) -> bool:
    needle = requested.strip().lower()
    if not needle:
        return True
    canonical = _DESTINATION_ALIASES.get(needle, requested.strip()).lower()
    lowered = [d.lower() for d in destinations]
    if canonical == "overseas":
        return any(d != "malaysia" for d in lowered)
    return any(d == canonical or needle in d for d in lowered)


def _cycle_year_sort_key(application_cycle: str | None) -> int:
    match = _CYCLE_YEAR_RE.search(application_cycle or "")
    return int(match.group(1)) if match else 0


def _approved_version_rank(ver: ScholarshipVersion) -> tuple[int, int, float, str]:
    created = ver.created_at
    if created is None:
        created_ts = 0.0
    elif created.tzinfo is None:
        created_ts = created.replace(tzinfo=UTC).timestamp()
    else:
        created_ts = created.timestamp()
    return (
        _cycle_year_sort_key(ver.application_cycle),
        ver.version_number,
        created_ts,
        ver.id,
    )


async def load_latest_approved_versions(
    db: AsyncSession,
    scholarship_ids: Sequence[str],
) -> dict[str, ScholarshipVersion]:
    """Return latest approved version per scholarship ID, ordered by cycle and revision."""
    ids = list(dict.fromkeys(scholarship_ids))
    if not ids:
        return {}

    approved_versions = (
        await db.scalars(
            select(ScholarshipVersion).where(
                ScholarshipVersion.scholarship_id.in_(ids),
                ScholarshipVersion.status == VersionStatus.APPROVED.value,
            )
        )
    ).all()

    latest_by_sch: dict[str, ScholarshipVersion] = {}
    for version in approved_versions:
        existing = latest_by_sch.get(version.scholarship_id)
        if existing is None or _approved_version_rank(version) > _approved_version_rank(existing):
            latest_by_sch[version.scholarship_id] = version
    return latest_by_sch


async def get_latest_approved_version(
    db: AsyncSession, scholarship_id: str
) -> ScholarshipVersion | None:
    """Return latest approved version for a single scholarship ID, or None."""
    return (await load_latest_approved_versions(db, [scholarship_id])).get(scholarship_id)


def resolve_effective_deadline(
    scholarship: Scholarship | None,
    approved_version: ScholarshipVersion | None,
) -> datetime | None:
    """Use selected approved version's deadline (even None); fall back only when unversioned."""
    if approved_version is not None:
        return approved_version.deadline
    return scholarship.deadline if scholarship is not None else None


def resolve_effective_title(
    scholarship: Scholarship | None,
    approved_version: ScholarshipVersion | None,
) -> str | None:
    """Use the selected approved version's non-empty title, else the parent scholarship title."""
    if approved_version is not None and approved_version.title:
        return approved_version.title
    return scholarship.title if scholarship is not None else None


def _order_canonical_study_levels(levels: set[str]) -> list[str]:
    return [level for level in _STUDY_LEVEL_ORDER if level in levels]


def _match_patterns(
    text: str,
    patterns: tuple[tuple[str, re.Pattern[str]], ...],
) -> list[str]:
    found = {level for level, pattern in patterns if pattern.search(text)}
    return _order_canonical_study_levels(found)


def extract_study_levels_from_text(*texts: str | None) -> list[str]:
    """Deterministically extract canonical StudyLevel tags from scholarship text."""
    combined = " ".join(t.strip() for t in texts if isinstance(t, str) and t.strip())
    if not combined:
        return []
    found: set[str] = set()
    undergrad_text = _POSTGRAD_DEGREE_PHRASE_RE.sub(" ", combined)
    for level, pattern in _STUDY_LEVEL_PATTERNS:
        target = undergrad_text if level == StudyLevel.UNDERGRADUATE.value else combined
        if pattern.search(target):
            found.add(level)
    return _order_canonical_study_levels(found)


def _extract_structured_study_levels_from_snapshot(snapshot: str) -> tuple[bool, list[str]]:
    """Extract study levels from explicit portal fields only to avoid prerequisite noise.

    Returns (has_authoritative_field, canonical_levels). When has_authoritative_field is True,
    callers should trust the result (even if empty, e.g. 'Professional Certification') and skip
    broader free-text scanning.
    """
    normalized = snapshot.replace("\r\n", "\n")

    # 1. Yayasan Khazanah explicit "Study Level" field (plus Application Cycle track lines).
    yk_field = _YK_STUDY_LEVEL_FIELD_RE.search(normalized)
    if yk_field is not None:
        field_value = yk_field.group(1).strip()
        field_levels = _match_patterns(field_value, _STRUCTURED_STUDY_LEVEL_PATTERNS)
        if field_levels:
            return True, field_levels

        cycle_block = _YK_APPLICATION_CYCLE_BLOCK_RE.search(normalized)
        if cycle_block is not None:
            tracks = " ".join(_YK_CYCLE_TRACK_RE.findall(cycle_block.group(1)))
            if tracks:
                track_levels = _match_patterns(tracks, _STRUCTURED_STUDY_LEVEL_PATTERNS)
                if track_levels:
                    return True, track_levels

        # Generic "University" without track details is inconclusive; allow title fallback.
        if field_value.lower() == "university":
            return False, []
        # Explicit non-degree label (e.g. "Professional Certification") stays unspecified.
        return True, []

    # 2. JPA / Bahasa Melayu explicit target-study clauses ("pengajian peringkat ...").
    target_clauses: list[str] = []
    for match in _JPA_STUDY_TARGET_RE.finditer(normalized):
        prefix = normalized[max(0, match.start() - 30) : match.start()]
        if _NEGATED_CLAUSE_RE.search(prefix):
            continue
        positive_clause = _NEGATED_CLAUSE_RE.split(match.group(1), maxsplit=1)[0].strip()
        if positive_clause:
            target_clauses.append(positive_clause)
    if target_clauses:
        levels = _match_patterns(" ".join(target_clauses), _STRUCTURED_STUDY_LEVEL_PATTERNS)
        return bool(levels), levels

    return False, []


def _normalize_study_level_requirement(value: Any) -> list[str]:
    raw_items: list[str] = []
    _append_unique_strings(raw_items, value)
    found: set[str] = set()
    for item in raw_items:
        try:
            normalized = normalize_and_validate_study_level(item)
            if normalized:
                found.add(normalized)
                continue
        except ValueError:
            pass
        found.update(extract_study_levels_from_text(item))
    return _order_canonical_study_levels(found)


def _append_unique_strings(target: list[str], value: Any) -> None:
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned and cleaned not in target:
            target.append(cleaned)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                cleaned = item.strip()
                if cleaned and cleaned not in target:
                    target.append(cleaned)


def _normalize_inline_ws(text: str) -> str:
    collapsed = _HORIZONTAL_WS_RE.sub(" ", text).strip()
    collapsed = _OPEN_PAREN_WS_RE.sub("(", collapsed)
    return _CLOSE_PAREN_WS_RE.sub(")", collapsed)


def _extract_verbatim_sentence(
    text: str,
    match_start: int,
    match_end: int,
    max_chars: int = 320,
) -> str:
    """Slice the verbatim sentence/line around a regex match without inventing text."""
    line_start = text.rfind("\n", 0, match_start)
    line_start = 0 if line_start == -1 else line_start + 1
    line_end = text.find("\n", match_end)
    line_end = len(text) if line_end == -1 else line_end

    # Narrow to sentence boundaries within the same line when present.
    search_left_floor = max(line_start, match_start - 160)
    sent_start = line_start
    for sep in (". ", "! ", "? "):
        idx = text.rfind(sep, search_left_floor, match_start)
        if idx != -1:
            sent_start = max(sent_start, idx + len(sep))

    sent_end = line_end
    for sep in (". ", "! ", "? "):
        idx = text.find(sep, match_end, line_end)
        if idx != -1:
            sent_end = min(sent_end, idx + 1)

    snippet = _normalize_inline_ws(text[sent_start:sent_end])
    if len(snippet) > max_chars:
        cutoff = snippet.rfind(" ", 0, max_chars - 1)
        snippet = (snippet[:cutoff] if cutoff > 40 else snippet[: max_chars - 1]).rstrip(" ,;:")
        snippet = f"{snippet}…"
    return snippet


def _strip_excluded_clauses(text: str) -> str:
    """Remove negative/exclusion subclauses before checking affirmative benefit inclusions."""
    return _EXCLUDED_BENEFIT_CLAUSE_RE.sub(" ", text)


def _classify_coverage_type_from_text(text: str) -> tuple[str | None, re.Match[str] | None]:
    """Conservatively classify coverage_type from verbatim text (partial checked before full)."""
    for cov_type, pattern in (
        ("partial", _PARTIAL_OR_NEGATED_COVERAGE_RE),
        ("convertible_loan", _CONVERTIBLE_LOAN_RE),
        ("bursary", _BURSARY_RE),
    ):
        match = pattern.search(text)
        if match is not None:
            return cov_type, match

    affirmative_match: re.Match[str] | None = None
    for match in _FULL_COVERAGE_RE.finditer(text):
        prefix = text[max(0, match.start() - 40) : match.start()]
        if _NEGATED_FULL_PREFIX_RE.search(prefix):
            return None, None
        if affirmative_match is None:
            affirmative_match = match
    if affirmative_match is not None:
        return "full", affirmative_match
    return None, None


def _extract_verbatim_coverage_from_sources(
    *texts: str | None,
) -> tuple[str | None, str | None, bool]:
    """Return (coverage_type, source_excerpt, is_structured_yk_full) from verbatim crawled text."""
    prepared = [t.replace("\r\n", "\n") for t in texts if isinstance(t, str) and t.strip()]
    if not prepared:
        return None, None, False

    # 1. Explicit portal-structured fields take precedence (preserve exact source span).
    for text in prepared:
        yk_match = _YK_COVERAGE_FIELD_RE.search(text)
        if yk_match is not None:
            val = yk_match.group(1).strip().lower()
            cov_type = "full" if val == "full" else "partial"
            return cov_type, _normalize_inline_ws(yk_match.group(0)), cov_type == "full"

        pbu_match = _JPA_PBU_FIELD_RE.search(text)
        if pbu_match is not None:
            return "convertible_loan", _normalize_inline_ws(pbu_match.group(0)), False

        derm_match = _JPA_DERMASISWA_FIELD_RE.search(text)
        if derm_match is not None:
            return "bursary", _normalize_inline_ws(derm_match.group(0)), False

    # 2. General verbatim coverage phrases (conservative order: partial, loan, bursary, full).
    for text in prepared:
        cov_type, match = _classify_coverage_type_from_text(text)
        if cov_type is not None and match is not None:
            excerpt = _extract_verbatim_sentence(text, match.start(), match.end())
            return cov_type, excerpt or None, False

    # 3. Verbatim coverage sentences listing literal covered items (without assuming Full/Partial).
    for text in prepared:
        sent_match = _COVERAGE_SENTENCE_RE.search(text)
        if sent_match is not None:
            excerpt = _extract_verbatim_sentence(text, sent_match.start(), sent_match.end())
            if excerpt:
                return None, excerpt, False

    return None, None, False


def _infer_coverage_type_from_existing(enriched: dict[str, Any]) -> str | None:
    """Derive canonical coverage_type from existing admin/LLM coverage fields."""
    existing_type = enriched.get("coverage_type")
    if isinstance(existing_type, str):
        normalized = existing_type.strip().lower()
        if normalized in _CANONICAL_COVERAGE_TYPES:
            return normalized

    existing_texts = [
        enriched.get("tuition"),
        enriched.get("summary"),
        enriched.get("source_excerpt"),
    ]
    existing_combined = " ".join(
        t.strip() for t in existing_texts if isinstance(t, str) and t.strip()
    )
    if existing_combined:
        inferred_type, _ = _classify_coverage_type_from_text(existing_combined)
        if inferred_type is not None:
            return inferred_type

    if isinstance(enriched.get("tuition"), str):
        tuition_val = enriched["tuition"].strip()
        if tuition_val:
            if _EXPLICIT_TUITION_TRUE_PARTIAL_RE.search(tuition_val):
                return "partial"
            if _EXPLICIT_TUITION_NEGATION_RE.search(tuition_val):
                return None
            if _EXPLICIT_TUITION_FULL_RE.search(tuition_val):
                return "full"
    return None


def _apply_excerpt_fields(
    enriched: dict[str, Any],
    source_excerpt: str | None,
    *,
    is_yk_full: bool,
) -> None:
    """Populate missing literal coverage fields strictly from a crawled portal excerpt."""
    has_tuition = isinstance(enriched.get("tuition"), bool) or (
        isinstance(enriched.get("tuition"), str) and bool(enriched["tuition"].strip())
    )
    if is_yk_full and not has_tuition:
        enriched["tuition"] = "Full"
        has_tuition = True

    if not source_excerpt:
        return

    affirmative_excerpt = _strip_excluded_clauses(source_excerpt)

    if not has_tuition and _EXCERPT_TUITION_RE.search(affirmative_excerpt):
        if not _PARTIAL_OR_NEGATED_COVERAGE_RE.search(affirmative_excerpt):
            enriched["tuition"] = "Tuition fees included"

    has_allowance = any(
        enriched.get(k) is not None and enriched.get(k) != ""
        for k in ("monthly_allowance", "monthly_stipend", "stipend", "living_allowance")
    )
    if not has_allowance and _EXCERPT_LIVING_RE.search(affirmative_excerpt):
        enriched["living_allowance"] = True

    has_other_benefits = (
        isinstance(enriched.get("other_benefits"), list) and len(enriched["other_benefits"]) > 0
    )
    if not has_other_benefits:
        literal_benefits = [
            label
            for label, pattern in _EXCERPT_BENEFIT_PATTERNS
            if pattern.search(affirmative_excerpt)
        ]
        if literal_benefits:
            enriched["other_benefits"] = literal_benefits


def _enrich_coverage_details(
    existing_coverage: dict[str, Any] | None,
    description: str | None,
    cleaned_snapshot: str | None,
) -> dict[str, Any] | None:
    """Attach verbatim coverage fields and source excerpt without overwriting existing values."""
    enriched: dict[str, Any] = (
        dict(existing_coverage) if isinstance(existing_coverage, dict) else {}
    )

    inferred_existing_type = _infer_coverage_type_from_existing(enriched)
    if inferred_existing_type is not None:
        enriched["coverage_type"] = inferred_existing_type
    else:
        enriched.pop("coverage_type", None)

    needs_type = "coverage_type" not in enriched
    needs_excerpt = not (
        isinstance(enriched.get("source_excerpt"), str) and enriched["source_excerpt"].strip()
    )

    # Extract verbatim portal quote and literal benefit items strictly from crawled snapshot.
    bounded_snapshot = cleaned_snapshot[:_MAX_SNAPSHOT_SCAN_CHARS] if cleaned_snapshot else None
    if (needs_type or needs_excerpt) and bounded_snapshot:
        cov_type, source_excerpt, is_yk_full = _extract_verbatim_coverage_from_sources(
            bounded_snapshot
        )
        if needs_type and cov_type is not None:
            enriched["coverage_type"] = cov_type
            needs_type = False
        if needs_excerpt and source_excerpt:
            enriched["source_excerpt"] = source_excerpt
        _apply_excerpt_fields(enriched, source_excerpt, is_yk_full=is_yk_full)

    # Fall back to description only for coverage_type classification (never as a portal quote).
    if needs_type and description:
        desc_type, _, _ = _extract_verbatim_coverage_from_sources(description)
        if desc_type is not None:
            enriched["coverage_type"] = desc_type

    return enriched if enriched else existing_coverage


def _resolve_study_levels(
    explicit_levels: list[str],
    effective_title: str,
    ver: ScholarshipVersion | None,
    enriched_coverage: dict[str, Any] | None,
    retrieval_snapshot: str | None,
) -> list[str]:
    """Resolve canonical study levels: admin requirements > portal field > title/metadata."""
    if explicit_levels:
        return explicit_levels

    bounded_snapshot = retrieval_snapshot[:_MAX_SNAPSHOT_SCAN_CHARS] if retrieval_snapshot else None
    if bounded_snapshot:
        has_authoritative, structured_levels = _extract_structured_study_levels_from_snapshot(
            bounded_snapshot
        )
        if has_authoritative:
            return structured_levels

    coverage = enriched_coverage if isinstance(enriched_coverage, dict) else {}
    resolved = extract_study_levels_from_text(
        effective_title,
        ver.description if ver else None,
        coverage.get("summary") if isinstance(coverage.get("summary"), str) else None,
        coverage.get("notes") if isinstance(coverage.get("notes"), str) else None,
    )
    if not resolved and bounded_snapshot:
        resolved = extract_study_levels_from_text(bounded_snapshot)
    return resolved


async def _load_url_fallback_retrievals(
    db: AsyncSession,
    candidate_pairs: Sequence[tuple[str | None, str]],
) -> dict[tuple[str, str], tuple[datetime | None, str]]:
    """Load latest non-empty snapshot in SQL for unique 1-to-1 (source_id, portal_url) records."""
    unique_pairs = list(
        dict.fromkeys((src_id, url) for src_id, url in candidate_pairs if src_id and url)
    )
    if not unique_pairs:
        return {}

    unique_urls = list(dict.fromkeys(url for _, url in unique_pairs))
    # Require a single published scholarship per URL to prevent cross-programme leakage.
    url_counts = await db.execute(
        select(Scholarship.official_portal_url, func.count(Scholarship.id))
        .where(
            Scholarship.official_portal_url.in_(unique_urls),
            *published_scholarship_filter(include_demo=False),
        )
        .group_by(Scholarship.official_portal_url)
    )
    counts_by_url: dict[str, int] = dict(url_counts.all())
    safe_pairs = [(src_id, url) for src_id, url in unique_pairs if counts_by_url.get(url, 0) == 1]
    if not safe_pairs:
        return {}

    safe_source_ids = list(dict.fromkeys(src_id for src_id, _ in safe_pairs))
    safe_urls = list(dict.fromkeys(url for _, url in safe_pairs))
    ranked = (
        select(
            Retrieval.source_id.label("source_id"),
            Retrieval.url.label("url"),
            Retrieval.retrieved_at.label("retrieved_at"),
            func.substr(Retrieval.cleaned_snapshot, 1, _MAX_SNAPSHOT_SCAN_CHARS).label(
                "cleaned_snapshot"
            ),
            func.row_number()
            .over(
                partition_by=(Retrieval.source_id, Retrieval.url),
                order_by=(Retrieval.retrieved_at.desc(), Retrieval.id.desc()),
            )
            .label("rn"),
        )
        .where(
            Retrieval.source_id.in_(safe_source_ids),
            Retrieval.url.in_(safe_urls),
            tuple_(Retrieval.source_id, Retrieval.url).in_(safe_pairs),
            Retrieval.status == RetrievalStatus.SUCCESS.value,
            (Retrieval.retrieval_origin.is_(None))
            | (Retrieval.retrieval_origin != "admin_file_upload"),
            Retrieval.cleaned_snapshot.is_not(None),
            func.substr(func.ltrim(Retrieval.cleaned_snapshot), 1, 1) != "",
        )
        .subquery()
    )
    ret_rows = (
        await db.execute(
            select(
                ranked.c.source_id,
                ranked.c.url,
                ranked.c.retrieved_at,
                ranked.c.cleaned_snapshot,
            ).where(ranked.c.rn == 1)
        )
    ).all()
    return {
        (src_id, url): (ret_at, snapshot) for src_id, url, ret_at, snapshot in ret_rows if snapshot
    }


async def _hydrate_published_scholarships(
    db: AsyncSession,
    scholarships: list[Scholarship],
    *,
    now: datetime | None = None,
) -> list[ScholarshipRead]:
    """Attach latest approved version specification, timestamps, and discovery facets."""
    if not scholarships:
        return []

    scholarship_ids = [item.id for item in scholarships]
    latest_version_by_sch = await load_latest_approved_versions(db, scholarship_ids)

    version_ids = [ver.id for ver in latest_version_by_sch.values()]
    study_levels_by_ver: dict[str, list[str]] = {vid: [] for vid in version_ids}
    fields_by_ver: dict[str, list[str]] = {vid: [] for vid in version_ids}
    if version_ids:
        req_rows = (
            await db.scalars(
                select(Requirement)
                .where(
                    Requirement.scholarship_version_id.in_(version_ids),
                    Requirement.type.in_(_DISCOVERY_REQUIREMENT_TYPES),
                )
                .order_by(Requirement.scholarship_version_id, Requirement.id)
            )
        ).all()
        for req in req_rows:
            if req.type == "study_level":
                for level in _normalize_study_level_requirement(req.value):
                    _append_unique_strings(study_levels_by_ver[req.scholarship_version_id], level)
            elif req.type == "field_of_study":
                _append_unique_strings(fields_by_ver[req.scholarship_version_id], req.value)
            elif req.type == "stem_field" and req.value is True:
                _append_unique_strings(fields_by_ver[req.scholarship_version_id], "STEM")

    retrieval_ids = list(
        {ver.retrieval_id for ver in latest_version_by_sch.values() if ver.retrieval_id}
    )
    retrieval_at_by_id: dict[str, datetime] = {}
    retrieval_snapshot_by_id: dict[str, str] = {}
    shared_retrieval_ids: set[str] = set()
    if retrieval_ids:
        # Shared hub snapshots cannot supply programme-specific coverage.
        shared_ids = (
            select(ScholarshipVersion.retrieval_id)
            .where(ScholarshipVersion.retrieval_id.in_(retrieval_ids))
            .group_by(ScholarshipVersion.retrieval_id)
            .having(func.count(func.distinct(ScholarshipVersion.scholarship_id)) > 1)
        )
        ret_rows = (
            await db.execute(
                select(
                    Retrieval.id,
                    Retrieval.retrieved_at,
                    func.substr(Retrieval.cleaned_snapshot, 1, _MAX_SNAPSHOT_SCAN_CHARS),
                    Retrieval.id.in_(shared_ids),
                ).where(Retrieval.id.in_(retrieval_ids))
            )
        ).all()
        for ret_id, ret_at, snapshot, shared in ret_rows:
            if ret_at is not None:
                retrieval_at_by_id[ret_id] = ret_at
            if shared:
                shared_retrieval_ids.add(ret_id)
            elif snapshot and snapshot.strip():
                retrieval_snapshot_by_id[ret_id] = snapshot

    # Fallback: for unlinked scholarships, read latest successful snapshot by 1-to-1 (source, URL).
    pairs_needing_snapshot = [
        (sch.source_id, sch.official_portal_url)
        for sch in scholarships
        if sch.source_id
        and sch.official_portal_url
        and (
            (ver := latest_version_by_sch.get(sch.id)) is None
            or not ver.retrieval_id
            or (
                ver.retrieval_id not in retrieval_snapshot_by_id
                and ver.retrieval_id not in shared_retrieval_ids
            )
        )
    ]
    fallback_by_pair = await _load_url_fallback_retrievals(db, pairs_needing_snapshot)

    source_ids = list({sch.source_id for sch in scholarships if sch.source_id})
    source_at_by_id: dict[str, datetime] = {}
    if source_ids:
        src_rows = (
            await db.execute(
                select(Source.id, Source.last_retrieved_at).where(Source.id.in_(source_ids))
            )
        ).all()
        source_at_by_id = {row[0]: row[1] for row in src_rows if row[1] is not None}

    hydrated: list[ScholarshipRead] = []
    for sch in scholarships:
        ver = latest_version_by_sch.get(sch.id)
        effective_title = resolve_effective_title(sch, ver) or sch.title
        is_shared_linked = bool(
            ver and ver.retrieval_id and ver.retrieval_id in shared_retrieval_ids
        )
        linked_snapshot = (
            retrieval_snapshot_by_id.get(ver.retrieval_id)
            if ver and ver.retrieval_id and not is_shared_linked
            else None
        )
        fallback_ret = (
            fallback_by_pair.get((sch.source_id, sch.official_portal_url))
            if sch.source_id and sch.official_portal_url and not is_shared_linked
            else None
        )
        retrieval_snapshot = linked_snapshot or (fallback_ret[1] if fallback_ret else None)
        enriched_coverage = _enrich_coverage_details(
            ver.coverage_details if ver else None,
            ver.description if ver else None,
            retrieval_snapshot,
        )
        explicit_levels = (
            _order_canonical_study_levels(set(study_levels_by_ver.get(ver.id, []))) if ver else []
        )
        resolved_study_levels = _resolve_study_levels(
            explicit_levels, effective_title, ver, enriched_coverage, retrieval_snapshot
        )
        resolved_destinations = _resolve_study_destinations(
            ver.study_destinations if ver else None,
            effective_title,
            ver.description if ver else None,
            retrieval_snapshot,
        )
        last_checked = (
            (retrieval_at_by_id.get(ver.retrieval_id) if ver and ver.retrieval_id else None)
            or (fallback_ret[0] if fallback_ret else None)
            or (source_at_by_id.get(sch.source_id) if sch.source_id else None)
            or sch.last_successful_check_at
            or sch.last_verified_at
        )
        last_reviewed = (
            (ver.approved_at if ver else None) or sch.last_reviewed_at or sch.last_verified_at
        )
        last_reviewed_by = (ver.approved_by if ver else None) or sch.last_reviewed_by
        eff = compute_effective_deadline_status(sch, ver, now=now)
        origin = (
            RecordOrigin(sch.record_origin)
            if sch.record_origin in {r.value for r in RecordOrigin}
            else RecordOrigin.LIVE_CRAWL
        )
        hydrated.append(
            ScholarshipRead(
                id=sch.id,
                source_id=sch.source_id,
                title=effective_title,
                provider=sch.provider,
                programme_key=sch.programme_key,
                official_portal_url=sch.official_portal_url,
                deadline=eff.deadline,
                deadline_type=eff.deadline_type,
                status=sch.status,
                application_status=eff.application_status,
                record_origin=origin,
                freshness=sch.freshness,
                freshness_status=eff.freshness_status,
                deadline_passed=eff.deadline_passed,
                is_past_cycle=eff.is_past_cycle,
                deadline_missing=eff.deadline_missing,
                last_verified_at=sch.last_verified_at,
                last_successful_check_at=sch.last_successful_check_at or last_checked,
                last_attempted_check_at=sch.last_attempted_check_at or last_checked,
                created_at=sch.created_at,
                updated_at=sch.updated_at,
                approved_version_id=ver.id if ver else None,
                application_cycle=ver.application_cycle if ver else None,
                description=ver.description if ver else None,
                coverage_details=enriched_coverage,
                study_levels=resolved_study_levels,
                study_destinations=resolved_destinations,
                fields_of_study=fields_by_ver.get(ver.id, []) if ver else [],
                last_checked_at=last_checked,
                last_reviewed_at=last_reviewed,
                last_reviewed_by=last_reviewed_by,
            )
        )
    return hydrated


@dataclass(frozen=True)
class CataloguePage:
    """Published catalogue slice paired with explicit candidate-scan continuation state."""

    items: list[ScholarshipRead]
    next_offset: int | None
    exhausted: bool


async def list_published_catalogue_page(
    db: AsyncSession,
    *,
    limit: int = 100,
    offset: int = 0,
    study_level: str | None = None,
    destination: str | None = None,
    include_closed: bool = False,
    now: datetime | None = None,
) -> CataloguePage:
    """List published, non-demo scholarships with an explicit continuation cursor."""
    normalized_level = normalize_and_validate_study_level(study_level) if study_level else None
    normalized_dest = destination.strip() if destination and destination.strip() else None
    base_stmt = (
        select(Scholarship)
        .where(*published_scholarship_filter(include_demo=False))
        .order_by(Scholarship.title, Scholarship.id)
    )
    if normalized_level is None and normalized_dest is None and include_closed:
        raw_rows = list((await db.scalars(base_stmt.offset(offset).limit(limit + 1))).all())
        has_more = len(raw_rows) > limit
        page_rows = raw_rows[:limit]
        items = await _hydrate_published_scholarships(db, page_rows, now=now)
        return CataloguePage(
            items=items,
            next_offset=(offset + len(page_rows)) if has_more else None,
            exhausted=not has_more,
        )

    # Scan ordered DB candidates up to the per-request budget and return the exact candidate
    # cursor (`next_offset`) + `exhausted` flag so callers never miss or duplicate matches.
    matched: list[ScholarshipRead] = []
    scan_budget = max(_MAX_STUDY_LEVEL_SCAN_CANDIDATES, limit)
    # Start small for unfiltered pages. Widen the scan if closed listings are common.
    max_batch_size = max(limit * 2, 100)
    batch_size = max_batch_size if normalized_level or normalized_dest else limit * 2
    db_offset = offset
    scanned = 0
    exhausted = False
    while len(matched) < limit and scanned < scan_budget:
        fetch_size = min(batch_size, scan_budget - scanned)
        batch = list((await db.scalars(base_stmt.offset(db_offset).limit(fetch_size))).all())
        if not batch:
            exhausted = True
            break
        hydrated_batch = await _hydrate_published_scholarships(db, batch, now=now)
        consumed_in_batch = 0
        for item in hydrated_batch:
            consumed_in_batch += 1
            if not include_closed:
                if (
                    item.application_status == ApplicationStatus.CLOSED
                    or item.deadline_passed
                    or item.is_past_cycle
                    or item.record_origin in {RecordOrigin.HISTORICAL, RecordOrigin.DEMO}
                ):
                    continue
            if normalized_level is not None and normalized_level not in item.study_levels:
                continue
            if normalized_dest is not None and not _matches_destination_filter(
                item.study_destinations, normalized_dest
            ):
                continue
            matched.append(item)
            if len(matched) >= limit:
                break
        scanned += consumed_in_batch
        db_offset += consumed_in_batch
        batch_size = max_batch_size
        if consumed_in_batch == len(batch) and len(batch) < fetch_size:
            exhausted = True
            break
    return CataloguePage(
        items=matched,
        next_offset=None if exhausted else db_offset,
        exhausted=exhausted,
    )


async def list_published_catalogue(
    db: AsyncSession,
    *,
    limit: int = 100,
    offset: int = 0,
    study_level: str | None = None,
    destination: str | None = None,
    include_closed: bool = False,
    now: datetime | None = None,
) -> list[ScholarshipRead]:
    """List published, non-demo scholarships with their latest approved specification."""
    page = await list_published_catalogue_page(
        db,
        limit=limit,
        offset=offset,
        study_level=study_level,
        destination=destination,
        include_closed=include_closed,
        now=now,
    )
    return page.items


async def get_published_catalogue_item(
    db: AsyncSession, scholarship_id: str, *, now: datetime | None = None
) -> ScholarshipRead | None:
    """Retrieve a single published, non-demo scholarship (open or closed/historical)."""
    scholarship = await db.scalar(
        select(Scholarship).where(
            Scholarship.id == scholarship_id,
            *published_scholarship_filter(include_demo=False),
        )
    )
    if scholarship is None:
        return None
    hydrated = await _hydrate_published_scholarships(db, [scholarship], now=now)
    return hydrated[0]
