"""Published scholarship catalogue hydration and latest-approved-version resolution."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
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
from app.domain.shared_enums import RetrievalStatus, StudyLevel, VersionStatus

_DISCOVERY_REQUIREMENT_TYPES = ("study_level", "field_of_study", "stem_field")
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
_EXPLICIT_TUITION_PARTIAL_RE = re.compile(
    r"\b(?:not|no|non|partial|partially|excl\w*|without|unfunded|none|except)\b",
    re.IGNORECASE,
)
_EXPLICIT_TUITION_FULL_RE = re.compile(r"(?:\bfull(?:y)?\b|(?<!\d)100%)", re.IGNORECASE)
_HORIZONTAL_WS_RE = re.compile(r"[ \t]+")
_PAREN_SPACE_RE = re.compile(r"\(\s*([^)]*?)\s*\)")
_STUDY_LEVEL_ORDER: tuple[str, ...] = tuple(level.value for level in StudyLevel)
_YK_STUDY_LEVEL_FIELD_RE = re.compile(r"(?:^|\n)\s*Study\s+Level\s+([^\n]+)", re.IGNORECASE)
_YK_APPLICATION_CYCLE_BLOCK_RE = re.compile(
    r"(?:^|\n)\s*Application\s+Cycle\s+(.*?)(?=\n\s*(?:Scholarship\s+Coverage|Eligible|"
    r"Other\s+Scholarship|Disclaimer)\b|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_YK_CYCLE_TRACK_RE = re.compile(r"\(\s*for\s+([^)]+?)\s*\)", re.IGNORECASE)
_JPA_STUDY_TARGET_RE = re.compile(
    r"(?:(?:melanjutkan|mengikuti|meneruskan|menyambung)\s+(?:pengajian|kursus)\s+"
    r"(?:di\s+|ke\s+)?peringkat\s+|berfokus\s+kepada\s+pelajar\s+peringkat\s+)"
    r"([^\n.;]+)",
    re.IGNORECASE,
)
_NEGATED_CLAUSE_RE = re.compile(r"\btidak\s+termasuk\b", re.IGNORECASE)
_STRUCTURED_STUDY_LEVEL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        StudyLevel.SECONDARY.value,
        re.compile(
            r"\b(?:secondary(?:\s+(?:school|education|level|studies))?|high\s+school|"
            r"sekolah\s+menengah|tingkatan\s+[1-5]|form\s+[1-5]|o-?levels?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        StudyLevel.PRE_UNIVERSITY.value,
        re.compile(
            r"\b(?:pre-?university|pre-?u|foundation|a-?levels?|stpm|matriculation|"
            r"matrikulasi|asasi|persediaan|ib\s+diploma|ausmat|sace|diploma)\b",
            re.IGNORECASE,
        ),
    ),
    (
        StudyLevel.UNDERGRADUATE.value,
        re.compile(
            r"\b(?:undergraduate|undergrad|bachelor(?:'?s)?|first\s+degree|"
            r"ijazah\s+(?:pertama|sarjana\s+muda)|sarjana\s+muda)\b",
            re.IGNORECASE,
        ),
    ),
    (
        StudyLevel.POSTGRADUATE.value,
        re.compile(
            r"\b(?:postgraduate|postgrad|master(?:'?s)?|ph\.?d\.?|doctorate|doctoral|"
            r"ijazah\s+lanjutan|kedoktoran|sarjana(?!\s+muda))\b",
            re.IGNORECASE,
        ),
    ),
)
_STUDY_LEVEL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        StudyLevel.SECONDARY.value,
        re.compile(
            r"\b(?:secondary(?:\s+(?:school|education|level|studies))?|high\s+school|"
            r"sekolah\s+menengah|tingkatan\s+[1-5]|form\s+[1-5]|o-?levels?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        StudyLevel.PRE_UNIVERSITY.value,
        re.compile(
            r"\b(?:pre-?university|pre-?u|foundation|a-?levels?|stpm|matriculation|"
            r"matrikulasi|asasi|persediaan|ib\s+diploma|ausmat|sace|diploma|"
            r"spm\s+leavers?|lepasan\s+(?:sijil\s+pelajaran\s+malaysia|spm)|"
            r"top\s+spm\s+scorers?|pesp|petronas\s+education\s+sponsorship|"
            r"ppn|program\s+penajaan\s+nasional)\b",
            re.IGNORECASE,
        ),
    ),
    (
        StudyLevel.UNDERGRADUATE.value,
        re.compile(
            r"\b(?:undergraduate|undergrad|bachelor(?:'?s)?|first\s+degree|"
            r"degree(?:\s+(?:programme|program|studies|level))?|"
            r"ijazah\s+(?:pertama|sarjana\s+muda)|sarjana\s+muda|tertiary\s+education|"
            r"pesp|petronas\s+education\s+sponsorship|pidn|"
            r"program\s+ijazah\s+dalam\s+negara|ppn|program\s+penajaan\s+nasional)\b",
            re.IGNORECASE,
        ),
    ),
    (
        StudyLevel.POSTGRADUATE.value,
        re.compile(
            r"\b(?:postgraduate|postgrad|master(?:'?s)?|ph\.?d\.?|doctorate|doctoral|"
            r"ijazah\s+lanjutan|pil|kedoktoran|sarjana(?!\s+muda)|"
            r"khazanah\s+lestari|chevening|rhodes|oxbridge|ocis|cambridge)\b",
            re.IGNORECASE,
        ),
    ),
)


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
    return _match_patterns(combined, _STUDY_LEVEL_PATTERNS)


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
        target_clauses.append(match.group(1))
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
    return _PAREN_SPACE_RE.sub(r"(\1)", collapsed)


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


def _classify_coverage_type_from_text(text: str) -> tuple[str | None, re.Match[str] | None]:
    """Conservatively classify coverage_type from verbatim text (partial checked before full)."""
    for cov_type, pattern in (
        ("partial", _PARTIAL_OR_NEGATED_COVERAGE_RE),
        ("convertible_loan", _CONVERTIBLE_LOAN_RE),
        ("bursary", _BURSARY_RE),
        ("full", _FULL_COVERAGE_RE),
    ):
        match = pattern.search(text)
        if match is not None:
            return cov_type, match
    return None, None


def _extract_verbatim_coverage_from_sources(
    *texts: str | None,
) -> tuple[str | None, str | None, bool]:
    """Return (coverage_type, source_excerpt, is_structured_yk_full) from verbatim crawled text."""
    prepared = [t.replace("\r\n", "\n") for t in texts if isinstance(t, str) and t.strip()]
    if not prepared:
        return None, None, False

    # 1. Explicit portal-structured fields take precedence (Yayasan Khazanah & JPA).
    for text in prepared:
        yk_match = _YK_COVERAGE_FIELD_RE.search(text)
        if yk_match is not None:
            val = yk_match.group(1).strip().capitalize()
            cov_type = "full" if val.lower() == "full" else "partial"
            return cov_type, f"Scholarship Coverage: {val}", cov_type == "full"

        pbu_match = _JPA_PBU_FIELD_RE.search(text)
        if pbu_match is not None:
            val = _normalize_inline_ws(pbu_match.group(1))
            return "convertible_loan", f"Bentuk penajaan: {val}", False

        derm_match = _JPA_DERMASISWA_FIELD_RE.search(text)
        if derm_match is not None:
            return "bursary", "Bentuk penajaan: Dermasiswa", False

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
            if _EXPLICIT_TUITION_PARTIAL_RE.search(tuition_val):
                return "partial"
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

    if not has_tuition and _EXCERPT_TUITION_RE.search(source_excerpt):
        if not _PARTIAL_OR_NEGATED_COVERAGE_RE.search(source_excerpt):
            enriched["tuition"] = "Tuition fees included"

    has_allowance = any(
        enriched.get(k) is not None and enriched.get(k) != ""
        for k in ("monthly_allowance", "monthly_stipend", "stipend", "living_allowance")
    )
    if not has_allowance and _EXCERPT_LIVING_RE.search(source_excerpt):
        enriched["living_allowance"] = True

    has_other_benefits = (
        isinstance(enriched.get("other_benefits"), list) and len(enriched["other_benefits"]) > 0
    )
    if not has_other_benefits:
        literal_benefits = [
            label for label, pattern in _EXCERPT_BENEFIT_PATTERNS if pattern.search(source_excerpt)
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
    if (needs_type or needs_excerpt) and cleaned_snapshot:
        cov_type, source_excerpt, is_yk_full = _extract_verbatim_coverage_from_sources(
            cleaned_snapshot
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

    if retrieval_snapshot:
        has_authoritative, structured_levels = _extract_structured_study_levels_from_snapshot(
            retrieval_snapshot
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
    if not resolved and retrieval_snapshot:
        resolved = extract_study_levels_from_text(retrieval_snapshot)
    return resolved


async def _load_url_fallback_retrievals(
    db: AsyncSession,
    candidate_urls: Sequence[str],
) -> dict[str, tuple[datetime | None, str]]:
    """Load latest successful snapshot for 1-to-1 portal URLs, skipping multi-programme hubs."""
    unique_urls = list(dict.fromkeys(u for u in candidate_urls if u))
    if not unique_urls:
        return {}

    # Guard against cross-contamination on shared hub pages (e.g. BNM careers/scholarships).
    url_rows = (
        await db.execute(
            select(Scholarship.official_portal_url, Scholarship.programme_key).where(
                Scholarship.official_portal_url.in_(unique_urls),
                *published_scholarship_filter(include_demo=False),
            )
        )
    ).all()
    keys_by_url: dict[str, set[str]] = {}
    counts_by_url: dict[str, int] = {}
    for url, prog_key in url_rows:
        counts_by_url[url] = counts_by_url.get(url, 0) + 1
        if prog_key:
            keys_by_url.setdefault(url, set()).add(prog_key)

    safe_urls = [
        url
        for url in unique_urls
        if len(keys_by_url.get(url, set())) <= 1
        and not (len(keys_by_url.get(url, set())) == 0 and counts_by_url.get(url, 0) > 1)
    ]
    if not safe_urls:
        return {}

    ret_rows = (
        await db.execute(
            select(Retrieval.url, Retrieval.retrieved_at, Retrieval.cleaned_snapshot)
            .where(
                Retrieval.url.in_(safe_urls),
                Retrieval.status == RetrievalStatus.SUCCESS.value,
                Retrieval.cleaned_snapshot.is_not(None),
            )
            .order_by(Retrieval.url, Retrieval.retrieved_at.desc(), Retrieval.id.desc())
        )
    ).all()
    latest_by_url: dict[str, tuple[datetime | None, str]] = {}
    for url, ret_at, snapshot in ret_rows:
        if url not in latest_by_url and snapshot:
            latest_by_url[url] = (ret_at, snapshot)
    return latest_by_url


async def _hydrate_published_scholarships(
    db: AsyncSession, scholarships: list[Scholarship]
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
    if retrieval_ids:
        ret_rows = (
            await db.execute(
                select(Retrieval.id, Retrieval.retrieved_at, Retrieval.cleaned_snapshot).where(
                    Retrieval.id.in_(retrieval_ids)
                )
            )
        ).all()
        for ret_id, ret_at, snapshot in ret_rows:
            if ret_at is not None:
                retrieval_at_by_id[ret_id] = ret_at
            if snapshot:
                retrieval_snapshot_by_id[ret_id] = snapshot

    # Fallback: for unlinked scholarships, read latest successful snapshot by 1-to-1 portal URL.
    urls_needing_snapshot = [
        sch.official_portal_url
        for sch in scholarships
        if sch.official_portal_url
        and (
            (ver := latest_version_by_sch.get(sch.id)) is None
            or not ver.retrieval_id
            or ver.retrieval_id not in retrieval_snapshot_by_id
        )
    ]
    fallback_by_url = await _load_url_fallback_retrievals(db, urls_needing_snapshot)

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
        linked_snapshot = (
            retrieval_snapshot_by_id.get(ver.retrieval_id) if ver and ver.retrieval_id else None
        )
        fallback_ret = fallback_by_url.get(sch.official_portal_url)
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
        last_checked = (
            (retrieval_at_by_id.get(ver.retrieval_id) if ver and ver.retrieval_id else None)
            or (fallback_ret[0] if fallback_ret else None)
            or (source_at_by_id.get(sch.source_id) if sch.source_id else None)
            or sch.last_verified_at
        )
        last_reviewed = (ver.approved_at if ver else None) or sch.last_verified_at
        hydrated.append(
            ScholarshipRead(
                id=sch.id,
                source_id=sch.source_id,
                title=effective_title,
                provider=sch.provider,
                programme_key=sch.programme_key,
                official_portal_url=sch.official_portal_url,
                deadline=resolve_effective_deadline(sch, ver),
                status=sch.status,
                freshness=sch.freshness,
                last_verified_at=sch.last_verified_at,
                created_at=sch.created_at,
                updated_at=sch.updated_at,
                approved_version_id=ver.id if ver else None,
                application_cycle=ver.application_cycle if ver else None,
                description=ver.description if ver else None,
                coverage_details=enriched_coverage,
                study_levels=resolved_study_levels,
                fields_of_study=fields_by_ver.get(ver.id, []) if ver else [],
                last_checked_at=last_checked,
                last_reviewed_at=last_reviewed,
            )
        )
    return hydrated


async def list_published_catalogue(
    db: AsyncSession,
    *,
    limit: int = 100,
    study_level: str | None = None,
) -> list[ScholarshipRead]:
    """List published, non-demo scholarships with their latest approved specification."""
    normalized_level = normalize_and_validate_study_level(study_level) if study_level else None
    stmt = (
        select(Scholarship)
        .where(*published_scholarship_filter(include_demo=False))
        .order_by(Scholarship.title, Scholarship.id)
    )
    if normalized_level is None:
        stmt = stmt.limit(limit)
    else:
        stmt = stmt.limit(max(limit, 500))

    result = await db.scalars(stmt)
    hydrated = await _hydrate_published_scholarships(db, list(result.all()))
    if normalized_level is not None:
        hydrated = [item for item in hydrated if normalized_level in item.study_levels][:limit]
    return hydrated


async def get_published_catalogue_item(
    db: AsyncSession, scholarship_id: str
) -> ScholarshipRead | None:
    """Retrieve a single published, non-demo scholarship with its latest approved specification."""
    scholarship = await db.scalar(
        select(Scholarship).where(
            Scholarship.id == scholarship_id,
            *published_scholarship_filter(include_demo=False),
        )
    )
    if scholarship is None:
        return None
    hydrated = await _hydrate_published_scholarships(db, [scholarship])
    return hydrated[0]
