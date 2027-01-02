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
from dataclasses import dataclass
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
    "syarat",
    "funding",
    "pembiayaan",
    "required documents",
    "supporting documents",
    "documents required",
    "dokumen wajib",
    "dokumen diperlukan",
    "dokumen sokongan",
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
    "eleven": 11,
    "twelve": 12,
    "satu": 1,
    "dua": 2,
    "tiga": 3,
    "empat": 4,
    "lima": 5,
    "enam": 6,
    "tujuh": 7,
    "lapan": 8,
    "sembilan": 9,
    "sepuluh": 10,
}

_MONTH_GROUPS = (
    "January/Januari",
    "February/Februari",
    "March/Mac",
    "April",
    "May/Mei",
    "June/Jun",
    "July/Julai",
    "August/Ogos",
    "September",
    "October/Oktober",
    "November",
    "December/Disember",
)
_MONTH_MAP = {
    name.lower(): idx
    for idx, group in enumerate(_MONTH_GROUPS, start=1)
    for name in group.split("/")
}
_MONTH_NAMES = "|".join(name for group in _MONTH_GROUPS for name in group.split("/"))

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


_SOURCE_DOC_MARKER_LINE_RE = re.compile(r"^<<<SOURCE_DOC\s+[^>]+>>>[ \t]*\r?\n?", re.MULTILINE)


def _strip_boilerplate(text: str) -> str:
    """Return the main programme body without source-doc headers or trailing legal disclaimers."""
    text = _SOURCE_DOC_MARKER_LINE_RE.sub("", text)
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


_METADATA_LINE_RE = re.compile(
    r"^(?:intake|ambilan|closing\s+date|deadline|tarikh\s+tutup|currency|mata\s+wang|"
    r"application\s+cycle|provider|sponsor)\s*:",
    re.IGNORECASE,
)


def _extract_description(body: str, title: str, provider: str | None = None) -> str | None:
    title_norm = title.strip().casefold()
    provider_norm = provider.strip().casefold() if provider else None
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("-", "*", "•", "#")):
            continue
        lowered = line.casefold()
        if lowered == title_norm or (provider_norm and lowered == provider_norm):
            continue
        if lowered.startswith(_TAGLINE_PREFIXES) or _METADATA_LINE_RE.match(line):
            continue
        if re.match(r"^\d+\\?\.", line):
            continue
        if len(line) >= 70:
            return line[:600]
        # Accept concise single-sentence scholarship descriptions (25-69 chars) while
        # avoiding standalone provider names or short labels.
        if (
            len(line) >= 25
            and len(line.split()) >= 4
            and line.endswith((".", "!", "?"))
            and ":" not in line[:25]
        ):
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


# Active ISO 4217 alphabetic currency codes (validated offline without extra dependencies).
_ISO_4217_CURRENCY_CODES: frozenset[str] = frozenset(
    {
        "AED",
        "AFN",
        "ALL",
        "AMD",
        "ANG",
        "AOA",
        "ARS",
        "AUD",
        "AWG",
        "AZN",
        "BAM",
        "BBD",
        "BDT",
        "BGN",
        "BHD",
        "BIF",
        "BMD",
        "BND",
        "BOB",
        "BRL",
        "BSD",
        "BTN",
        "BWP",
        "BYN",
        "BZD",
        "CAD",
        "CDF",
        "CHF",
        "CLP",
        "CNY",
        "COP",
        "CRC",
        "CUP",
        "CVE",
        "CZK",
        "DJF",
        "DKK",
        "DOP",
        "DZD",
        "EGP",
        "ERN",
        "ETB",
        "EUR",
        "FJD",
        "FKP",
        "GBP",
        "GEL",
        "GHS",
        "GIP",
        "GMD",
        "GNF",
        "GTQ",
        "GYD",
        "HKD",
        "HNL",
        "HTG",
        "HUF",
        "IDR",
        "ILS",
        "INR",
        "IQD",
        "IRR",
        "ISK",
        "JMD",
        "JOD",
        "JPY",
        "KES",
        "KGS",
        "KHR",
        "KMF",
        "KPW",
        "KRW",
        "KWD",
        "KYD",
        "KZT",
        "LAK",
        "LBP",
        "LKR",
        "LRD",
        "LSL",
        "LYD",
        "MAD",
        "MDL",
        "MGA",
        "MKD",
        "MMK",
        "MNT",
        "MOP",
        "MRU",
        "MUR",
        "MVR",
        "MWK",
        "MXN",
        "MYR",
        "MZN",
        "NAD",
        "NGN",
        "NIO",
        "NOK",
        "NPR",
        "NZD",
        "OMR",
        "PAB",
        "PEN",
        "PGK",
        "PHP",
        "PKR",
        "PLN",
        "PYG",
        "QAR",
        "RON",
        "RSD",
        "RUB",
        "RWF",
        "SAR",
        "SBD",
        "SCR",
        "SDG",
        "SEK",
        "SGD",
        "SHP",
        "SLE",
        "SOS",
        "SRD",
        "SSP",
        "STN",
        "SYP",
        "SZL",
        "THB",
        "TJS",
        "TMT",
        "TND",
        "TOP",
        "TRY",
        "TTD",
        "TWD",
        "TZS",
        "UAH",
        "UGX",
        "USD",
        "UYU",
        "UZS",
        "VED",
        "VES",
        "VND",
        "VUV",
        "WST",
        "XAF",
        "XCD",
        "XOF",
        "XPF",
        "YER",
        "ZAR",
        "ZMW",
        "ZWL",
    }
)
# ISO codes that coincide with common English/Malay words; only accepted in attached amounts
# when uppercase or after an explicit `Currency:` / `Mata wang:` label.
_AMBIGUOUS_WORD_ISO_CODES: frozenset[str] = frozenset(
    {"ALL", "TOP", "TRY", "CUP", "PEN", "MAD", "GEL", "SOS", "BOB", "ERN", "MGA", "BAM", "MOP"}
)
_CURRENCY_CODE_ALIASES: dict[str, str] = {
    "RM": "MYR",
    "RMB": "CNY",
    **{code: code for code in _ISO_4217_CURRENCY_CODES},
}
_COMPONENT_SCOPED_CURRENCY_RE = re.compile(
    r"(?<![A-Za-z])(?P<comp>tuition(?:\s+fees?)?|allowance|stipend|"
    r"living\s+(?:allowance|expenses?)|accommodation|travel|book\s+allowance|"
    r"yuran\s+pengajian|elaun)\s+"
    r"(?:currency|mata\s+wang)\s*[:：\-]\s*(?P<iso>[A-Za-z]{2,3})(?![A-Za-z])|"
    r"(?P<zh_comp>学费|學費|津贴|津貼|生活费|生活費)\s*"
    r"(?:币种|幣種|货币|貨幣)\s*[:：\-]\s*(?P<zh_iso>[A-Za-z]{2,3})(?![A-Za-z])",
    re.IGNORECASE,
)
_EXPLICIT_CURRENCY_RE = re.compile(
    r"(?:^|(?<=[\s;,.;(（]))(?:(?:funding|award|scholarship)\s+)?"
    r"(?:currency|mata\s+wang|币种|幣種|货币|貨幣)"
    r"\s*[:：\-]\s*(?P<iso>[A-Za-z]{2,3})(?![A-Za-z])",
    re.IGNORECASE,
)
_SYMBOL_CURRENCY_AMOUNT_RE = re.compile(
    r"(?<![A-Za-z])(?P<sym>US\$|USD\$|S\$|SG\$|A\$|AU\$|HK\$|NT\$|NZ\$|C\$|CA\$|£|€)\s*"
    r"(?P<amt>\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)(?![A-Za-z0-9])"
)
_SYMBOL_TO_ISO: dict[str, str] = {
    "US$": "USD",
    "USD$": "USD",
    "S$": "SGD",
    "SG$": "SGD",
    "A$": "AUD",
    "AU$": "AUD",
    "HK$": "HKD",
    "NT$": "TWD",
    "NZ$": "NZD",
    "C$": "CAD",
    "CA$": "CAD",
    "£": "GBP",
    "€": "EUR",
}
_PREFIX_CURRENCY_AMOUNT_RE = re.compile(
    r"(?<![A-Za-z])(?P<code>[A-Za-z]{2,3})(?P<sep>\s*)"
    r"(?P<amt>\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)(?![A-Za-z0-9])"
)
_POSTFIX_CURRENCY_AMOUNT_RE = re.compile(
    r"(?<!\d)(?P<amt>\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s*"
    r"(?P<code>[A-Za-z]{3})(?![A-Za-z])"
)
_NON_MONETARY_UNIT_AFTER_RE = re.compile(
    r"^\s*(?:students?|applicants?|candidates?|recipients?|scholars?|graduates?|"
    r"times?|years?|months?|weeks?|days?|places?|awards?|slots?|seats?|"
    r"universities?|institutions?|courses?|programmes?|programs?|subjects?|credits?|"
    r"pelajar|pemohon|calon|penerima|tahun|bulan|kali)\b",
    re.IGNORECASE,
)
_QUANTIFIER_AMBIGUOUS_ISO_CODES: frozenset[str] = frozenset({"ALL", "TOP"})
_BARE_MONETARY_AMOUNT_RE = re.compile(
    r"(?<!\d)(?P<amt>\d{1,3}(?:,\d{3})+|\d{3,7})(?:\.\d{1,2})?(?!\d|\s*(?:years?|tahun|months?|bulan|%|/|as\b|a\+|a-))",
    re.IGNORECASE,
)
_ALLOWANCE_COMPONENT_RE = re.compile(
    r"\b(?:allowance|stipend|living\s+(?:allowance|expenses?)|subsistence|elaun|sara\s+hidup)\b|"
    r"津贴|津貼|补助|補助|生活费|生活費",
    re.IGNORECASE,
)
_MONTHLY_ALLOWANCE_COMPONENT_RE = re.compile(
    r"\b(?:monthly\s+(?:living\s+)?(?:allowance|stipend|subsistence|support)|"
    r"(?:living\s+)?(?:allowance|stipend|subsistence)\s+[^\n.;]{0,35}?(?:per\s+month|/\s*month|monthly)|"
    r"elaun\s+(?:sara\s+hidup\s+)?bulanan|"
    r"elaun\s+[^\n.;]{0,25}?sebulan)\b|"
    r"每月(?:生活费|生活費|津贴|津貼|补助|補助)|月(?:津贴|津貼|补助|補助)",
    re.IGNORECASE,
)
_ANNUAL_OR_NON_MONTHLY_RE = re.compile(
    r"\b(?:annual|annually|yearly|per\s+year|p\.?a\.?|per\s+annum|/\s*(?:yr|year)|"
    r"lump\s+sum|one-?off|tahunan|setahun|/\s*tahun)\b|"
    r"每年|年均|年度|一次性",
    re.IGNORECASE,
)
_ALLOWANCE_RANGE_RE = re.compile(
    r"(?<!\d)\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?\s*(?:to|[-–—~])\s*"
    r"(?:(?:US\$|S\$|A\$|£|€|[A-Za-z]{2,3})\s*)?\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|"
    r"\bbetween\s+(?:(?:US\$|S\$|A\$|£|€|[A-Za-z]{2,3})\s*)?\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?"
    r"\s+and\s+(?:(?:US\$|S\$|A\$|£|€|[A-Za-z]{2,3})\s*)?\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?",
    re.IGNORECASE,
)
_TUITION_COMPONENT_RE = re.compile(
    r"\b(?:tuition(?:\s+fees?)?|yuran\s+pengajian)\b|学费|學費",
    re.IGNORECASE,
)
_FINANCIAL_COMPONENT_COMMA_SPLIT_RE = re.compile(
    r",(?!\d)\s*(?=(?:(?:monthly|annual|yearly)\s+)?(?:allowance|stipend|tuition|"
    r"living\s+(?:allowance|expenses?)|subsistence|grant|bursary|award|funding|"
    r"book\s+allowance|accommodation|airfare|"
    r"(?:application|processing|registration|admin(?:istrative)?|exam(?:ination)?)\s+fees?|"
    r"household\s+income|elaun|yuran|pendapatan|学费|學費|津贴|津貼|生活费|生活費|申请费|申請費))",
    re.IGNORECASE,
)
_NAMED_CURRENCY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:ringgit\s+malaysia|malaysian\s+ringgit)\b", re.IGNORECASE), "MYR"),
    (re.compile(r"\b(?:u\.?s\.?\s+dollars?)\b", re.IGNORECASE), "USD"),
    (re.compile(r"\b(?:british\s+pounds?|pounds?\s+sterling)\b", re.IGNORECASE), "GBP"),
    (re.compile(r"\b(?:singapore\s+dollars?)\b", re.IGNORECASE), "SGD"),
    (re.compile(r"\b(?:australian\s+dollars?)\b", re.IGNORECASE), "AUD"),
)
_FUNDING_SECTION_HEADING_RE = re.compile(
    r"^(?:#{1,4}\s*)?(?:Funding|Pembiayaan|Financial\s+Support|Scholarship\s+Benefits|"
    r"Award\s+Value|Benefits|Sponsorship\s+Coverage|资助|資助|奖学金金额|獎學金金額)\s*:?\s*$",
    re.IGNORECASE,
)
_NON_FUNDING_SECTION_HEADING_RE = re.compile(
    r"^(?:#{1,4}\s*)?(?:Eligibility|Syarat|Requirements?|How\s+to\s+Apply|Application\s+Process|"
    r"Required\s+Documents?|Supporting\s+Documents?|Dokumen\s+(?:Wajib|Diperlukan)|"
    r"申请条件|申請條件|申请方式|申請方式)\s*:?\s*$",
    re.IGNORECASE,
)
_NON_FUNDING_MONEY_CLAUSE_RE = re.compile(
    r"\b(?:household\s+income|family\s+income|parental\s+income|combined\s+income|"
    r"monthly\s+income|annual\s+income|gross\s+income|net\s+income|"
    r"pendapatan\s+(?:isi\s+rumah|keluarga|ibu\s+bapa)|"
    r"(?:application|processing|registration|admin(?:istrative)?|examination|exam|late|entrance)"
    r"\s+fees?|"
    r"yuran\s+(?:permohonan|pemprosesan|pendaftaran)|"
    r"personal\s+expenditure|liquidated\s+damages|penalty|penalties|repayment|ganti\s+rugi)\b|"
    r"家庭(?:月)?收入|父母收入|申请费|申請費|报名费|報名費|手续费|手續費|违约金|違約金",
    re.IGNORECASE,
)
_FUNDING_CONTEXT_RE = re.compile(
    r"\b(?:allowance|stipend|funding|grant|bursary|"
    r"award(?:\s+(?:amount|value|sum|of))?|scholarship(?:\s+(?:amount|value|worth|funding|of))?|"
    r"financial\s+(?:support|assistance|aid)|tuition|living\s+(?:allowance|expenses?|costs?)|"
    r"subsistence|book\s+allowance|accommodation|airfare|travel\s+allowance|"
    r"monthly\s+(?:allowance|stipend|support)|annual\s+(?:funding|grant|award|stipend|allowance|support)|"
    r"lump\s+sum|one-?off|valued\s+at|worth|"
    r"elaun|pembiayaan|bantuan\s+(?:kewangan|yuran|sara\s+hidup)|biasiswa|tajaan|geran|"
    r"dermasiswa|sara\s+hidup)\b|"
    r"津贴|津貼|补助|補助|生活费|生活費|奖学金|獎學金|助学金|助學金|资助|資助|学费|學費|书本费|書本費",
    re.IGNORECASE,
)
_FUNDING_SECTION_RE = re.compile(
    r"(?:^|\n)(?:#{1,4}\s*)?(?:Funding|Pembiayaan|Financial\s+Support|Scholarship\s+Benefits)\s*\n+"
    r"(?P<line>[^\n]{4,280})",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FundingCurrencyAnalysis:
    """Result of component-aware funding currency and allowance analysis across a snapshot."""

    currency: str | None
    funding_currencies: tuple[str, ...]
    has_conflict: bool
    conflict_reason: str | None = None
    monthly_allowance: float | None = None
    allowance_currency: str | None = None
    has_allowance_amount_conflict: bool = False
    has_annual_only_amount: bool = False
    tuition_currency_notes: tuple[str, ...] = ()


def _normalize_currency_code(raw: str | None, *, allow_ambiguous_words: bool = False) -> str | None:
    if not raw:
        return None
    stripped = raw.strip()
    upper = stripped.upper()
    iso = _CURRENCY_CODE_ALIASES.get(upper)
    if iso is None:
        return None
    if not allow_ambiguous_words and upper in _AMBIGUOUS_WORD_ISO_CODES:
        return None
    return iso


def _parse_money_float(raw: str) -> float | None:
    try:
        val = float(raw.replace(",", "").strip())
    except ValueError:
        return None
    if val >= 0:
        return val
    return None


def _iter_financial_subclauses(sentence: str) -> list[str]:
    """Split a sentence into financial component clauses without breaking numbers."""
    subclauses: list[str] = []
    for _c_start, _c_end, clause in split_clauses(sentence):
        parts = _FINANCIAL_COMPONENT_COMMA_SPLIT_RE.split(clause)
        for part in parts:
            cleaned = part.strip()
            if cleaned:
                subclauses.append(cleaned)
    return subclauses


def _iter_sentences(text: str) -> list[str]:
    """Split text into complete line-bounded sentences without splitting inside decimal numbers."""
    out: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        start = 0
        for m in re.finditer(r"(?:\.(?!\d)(?=\s|$)|[!?](?=\s|$)|[。！？])", line):
            seg = line[start : m.end()].strip()
            if seg:
                out.append(seg)
            start = m.end()
        tail = line[start:].strip()
        if tail:
            out.append(tail)
    return out


def extract_funding_currency_evidence(text: str) -> FundingCurrencyAnalysis:
    """
    Identify funding-specific ISO 4217 currency codes and monthly allowance amounts
    per financial component without inferring currency from household income cutoffs,
    application fees, provider nationality, or unrelated text, and without transferring
    a component-scoped currency (e.g. tuition USD) onto a bare numeric allowance.
    """
    if not text or not text.strip():
        return FundingCurrencyAnalysis(currency=None, funding_currencies=(), has_conflict=False)

    found: list[str] = []
    explicit_global_label_currencies: list[str] = []
    allowance_currencies: list[str] = []
    allowance_amounts: list[float] = []
    tuition_currency_notes: list[str] = []
    allowance_has_currency = False
    has_bare_allowance_amount = False
    has_annual_only_amount = False
    has_allowance_range = False
    in_funding_section = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            in_funding_section = False
            continue
        if _FUNDING_SECTION_HEADING_RE.match(line):
            in_funding_section = True
            continue
        if _NON_FUNDING_SECTION_HEADING_RE.match(line):
            in_funding_section = False
            continue

        for sentence in _iter_sentences(line):
            for clause in _iter_financial_subclauses(sentence):
                # 1. Exclude non-funding clauses FIRST (even with a currency label)
                if _NON_FUNDING_MONEY_CLAUSE_RE.search(clause):
                    continue

                clause_currencies: list[str] = []
                clause_amounts: list[float] = []
                component_label_spans: list[tuple[int, int]] = []

                # 2a. Component-scoped currency labels (e.g. "Tuition currency: USD.")
                for comp_match in _COMPONENT_SCOPED_CURRENCY_RE.finditer(clause):
                    component_label_spans.append(comp_match.span())
                    raw_iso = comp_match.group("iso") or comp_match.group("zh_iso")
                    iso = _normalize_currency_code(raw_iso, allow_ambiguous_words=True)
                    if iso:
                        if iso not in clause_currencies:
                            clause_currencies.append(iso)
                        comp_name = (
                            comp_match.group("comp") or comp_match.group("zh_comp") or ""
                        ).lower()
                        if _TUITION_COMPONENT_RE.search(comp_name) and (
                            clause not in tuition_currency_notes
                        ):
                            tuition_currency_notes.append(clause)

                # 2b. Global explicit coverage-level Currency / Funding currency / Mata wang label
                for label_match in _EXPLICIT_CURRENCY_RE.finditer(clause):
                    if any(
                        s <= label_match.start() and label_match.end() <= e
                        for s, e in component_label_spans
                    ):
                        continue
                    iso = _normalize_currency_code(
                        label_match.group("iso"), allow_ambiguous_words=True
                    )
                    if iso:
                        if iso not in explicit_global_label_currencies:
                            explicit_global_label_currencies.append(iso)
                        if iso not in clause_currencies:
                            clause_currencies.append(iso)

                # 3. Require explicit funding context (in clause or enclosing Funding section)
                has_funding_context = in_funding_section or bool(_FUNDING_CONTEXT_RE.search(clause))
                if has_funding_context:
                    # 3a. Unambiguous currency symbols (US$, S$, A$, £, €, etc.)
                    for m in _SYMBOL_CURRENCY_AMOUNT_RE.finditer(clause):
                        iso = _SYMBOL_TO_ISO.get(m.group("sym"))
                        amt = _parse_money_float(m.group("amt"))
                        if iso and iso not in clause_currencies:
                            clause_currencies.append(iso)
                        if amt is not None and amt not in clause_amounts:
                            clause_amounts.append(amt)

                    # 3b. Prefix ISO / RM / RMB currency + amount (supports uppercase TRY/PEN)
                    for m in _PREFIX_CURRENCY_AMOUNT_RE.finditer(clause):
                        raw_code = m.group("code")
                        upper_code = raw_code.upper()
                        tail_after = clause[m.end() :]
                        if upper_code in _AMBIGUOUS_WORD_ISO_CODES:
                            if not raw_code.isupper():
                                continue
                            if _NON_MONETARY_UNIT_AFTER_RE.match(tail_after):
                                continue
                            # Protect quantifiers ("ALL 500 ...", "TOP 10 ...") unless directly
                            # attached (ALL1500) or introduced by a monetary label/colon/of.
                            if upper_code in _QUANTIFIER_AMBIGUOUS_ISO_CODES and m.group("sep"):
                                prefix_before = clause[: m.start()].rstrip()
                                if not re.search(
                                    r"(?:[:：\-]|\bof|\bworth|\bvalued\s+at)\s*$",
                                    prefix_before,
                                    re.IGNORECASE,
                                ):
                                    continue
                            iso = _normalize_currency_code(raw_code, allow_ambiguous_words=True)
                        else:
                            iso = _normalize_currency_code(raw_code, allow_ambiguous_words=False)
                        if iso:
                            if iso not in clause_currencies:
                                clause_currencies.append(iso)
                            amt = _parse_money_float(m.group("amt"))
                            if amt is not None and amt not in clause_amounts:
                                clause_amounts.append(amt)

                    # 3c. Postfix amount + ISO currency (e.g. "1500 TRY")
                    for m in _POSTFIX_CURRENCY_AMOUNT_RE.finditer(clause):
                        raw_code = m.group("code")
                        upper_code = raw_code.upper()
                        if upper_code in _AMBIGUOUS_WORD_ISO_CODES:
                            if not raw_code.isupper():
                                continue
                            iso = _normalize_currency_code(raw_code, allow_ambiguous_words=True)
                        else:
                            iso = _normalize_currency_code(raw_code, allow_ambiguous_words=False)
                        if iso:
                            if iso not in clause_currencies:
                                clause_currencies.append(iso)
                            amt = _parse_money_float(m.group("amt"))
                            if amt is not None and amt not in clause_amounts:
                                clause_amounts.append(amt)

                    # 3d. Named currency phrases ("Ringgit Malaysia", "US dollars", etc.)
                    for named_re, iso in _NAMED_CURRENCY_PATTERNS:
                        if named_re.search(clause) and iso not in clause_currencies:
                            clause_currencies.append(iso)

                    is_annual_clause = bool(_ANNUAL_OR_NON_MONTHLY_RE.search(clause))
                    is_monthly_allowance_clause = (
                        bool(_MONTHLY_ALLOWANCE_COMPONENT_RE.search(clause))
                        and not is_annual_clause
                    )
                    if is_annual_clause and (
                        clause_amounts or _BARE_MONETARY_AMOUNT_RE.search(clause)
                    ):
                        has_annual_only_amount = True

                    if _TUITION_COMPONENT_RE.search(clause) and clause_currencies:
                        if clause not in tuition_currency_notes:
                            tuition_currency_notes.append(clause)

                    if _ALLOWANCE_COMPONENT_RE.search(clause) and not is_annual_clause:
                        if clause_currencies:
                            allowance_has_currency = True
                            for iso in clause_currencies:
                                if iso not in allowance_currencies:
                                    allowance_currencies.append(iso)
                        elif _BARE_MONETARY_AMOUNT_RE.search(clause):
                            has_bare_allowance_amount = True

                    if is_monthly_allowance_clause:
                        if _ALLOWANCE_RANGE_RE.search(clause):
                            has_allowance_range = True
                        # Exclude numbers inside non-allowance parts; extract monetary values
                        if clause_amounts:
                            for amt in clause_amounts:
                                if amt not in allowance_amounts:
                                    allowance_amounts.append(amt)
                        else:
                            for bm in _BARE_MONETARY_AMOUNT_RE.finditer(clause):
                                amt = _parse_money_float(bm.group("amt"))
                                if amt is not None and amt not in allowance_amounts:
                                    allowance_amounts.append(amt)

                for iso in clause_currencies:
                    if iso not in found:
                        found.append(iso)

    unique = tuple(found)
    has_allowance_amount_conflict = len(allowance_amounts) > 1 or has_allowance_range
    resolved_monthly_allowance = (
        allowance_amounts[0]
        if (len(allowance_amounts) == 1 and not has_allowance_amount_conflict)
        else None
    )
    resolved_allowance_currency = (
        allowance_currencies[0]
        if len(allowance_currencies) == 1
        else (
            explicit_global_label_currencies[0]
            if len(explicit_global_label_currencies) == 1 and not allowance_currencies
            else None
        )
    )

    if len(unique) > 1:
        return FundingCurrencyAnalysis(
            currency=None,
            funding_currencies=unique,
            has_conflict=True,
            conflict_reason=(
                "Multiple funding currencies detected "
                f"({', '.join(unique)}); currency left unspecified for administrator review."
            ),
            monthly_allowance=resolved_monthly_allowance,
            allowance_currency=None,
            has_allowance_amount_conflict=has_allowance_amount_conflict,
            has_annual_only_amount=has_annual_only_amount,
            tuition_currency_notes=tuple(tuition_currency_notes),
        )
    if (
        len(unique) == 1
        and has_bare_allowance_amount
        and not allowance_has_currency
        and not explicit_global_label_currencies
    ):
        return FundingCurrencyAnalysis(
            currency=None,
            funding_currencies=unique,
            has_conflict=True,
            conflict_reason=(
                f"Currency ({unique[0]}) applies to another funding component while an allowance "
                "amount has no stated currency; left unspecified to prevent misattribution."
            ),
            monthly_allowance=resolved_monthly_allowance,
            allowance_currency=None,
            has_allowance_amount_conflict=has_allowance_amount_conflict,
            has_annual_only_amount=has_annual_only_amount,
            tuition_currency_notes=tuple(tuition_currency_notes),
        )
    if len(unique) == 1:
        return FundingCurrencyAnalysis(
            currency=unique[0],
            funding_currencies=unique,
            has_conflict=False,
            monthly_allowance=resolved_monthly_allowance,
            allowance_currency=resolved_allowance_currency or unique[0],
            has_allowance_amount_conflict=has_allowance_amount_conflict,
            has_annual_only_amount=has_annual_only_amount,
            tuition_currency_notes=tuple(tuition_currency_notes),
        )
    return FundingCurrencyAnalysis(
        currency=None,
        funding_currencies=(),
        has_conflict=False,
        monthly_allowance=resolved_monthly_allowance,
        allowance_currency=None,
        has_allowance_amount_conflict=has_allowance_amount_conflict,
        has_annual_only_amount=has_annual_only_amount,
        tuition_currency_notes=tuple(tuition_currency_notes),
    )


_BOND_NUM_WORDS: dict[str, int] = {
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
    "satu": 1,
    "dua": 2,
    "tiga": 3,
    "empat": 4,
    "lima": 5,
    "enam": 6,
    "tujuh": 7,
    "lapan": 8,
    "sembilan": 9,
    "sepuluh": 10,
    "一": 1,
    "二": 2,
    "两": 2,
    "兩": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
_BOND_EN_NUM_ALT = "one|two|three|four|five|six|seven|eight|nine|ten"
_BOND_BM_NUM_ALT = "satu|dua|tiga|empat|lima|enam|tujuh|lapan|sembilan|sepuluh"

_BOND_MENTION_RE = re.compile(
    r"\b(?:service\s+bond|bond[\s-]free|bond\s+(?:period|duration|term|agreement|obligation|"
    r"serving\s+institutions?)|bonded|no\s+bond|bond\s+(?:is|are|applies|may|will|must|required|"
    r"not\s+required|optional|:|-)|(?:year|years?)[\s-]bond|must\s+serve|required\s+to\s+serve|"
    r"not\s+required\s+to\s+serve|obligated\s+to\s+serve|exempt(?:ed)?\s+from\s+(?:the\s+|a\s+|any\s+)?"
    r"(?:service\s+)?bond|ikatan\s+(?:perkhidmatan|perjanjian|kontrak)|"
    r"(?:tiada|tanpa|bebas)\s+ikatan|(?:tidak\s+)?(?:diwajibkan|wajib|perlu)\s+berkhidmat|"
    r"berkhidmat\s+selama|kontrak\s+perkhidmatan)\b|"
    r"服务合约|服務合約|服务协议|服務協議|服务契约|服務契約|服务年限|服務年限|"
    r"(?:无需|無需|不需|不需要|免除|须|須|需|必须|必須)服务|"
    r"(?:无需|無需|不需|不需要|免除|须|須|需|必须|必須)服務",
    re.IGNORECASE,
)
_BOND_DURATION_NEGATION_RE = re.compile(
    r"\bnot\s+(?:required|obligated)\s+to\s+serve\s+(?:for\s+)?(?:a\s+)?"
    rf"(?:\d{{1,2}}|{_BOND_EN_NUM_ALT})\s*(?:-|\s)?years?\b|"
    r"(?:无需|無需|不需|不需要)(?:履行)?(?:服务|服務)(?:期)?(?:\d{1,2}|[一二两兩三四五六七八九十])\s*年",
    re.IGNORECASE,
)
_BOND_CONDITIONAL_RE = re.compile(
    r"\bno\s+(?:service\s+)?bond(?:\s+(?:is|are))?\s+required\s+for\s+the\s+first\b|"
    r"\bbond[\s-]free\s+for\s+the\s+first\b|"
    r"\bexempt(?:ed)?\s+from\s+(?:a\s+|the\s+)?(?:service\s+)?bond\s+for\s+the\s+first\b|"
    r"\b(?:service\s+)?bond\s+(?:is|are)\s+optional\b|\boptional\s+(?:service\s+)?bond\b|"
    r"\bunless\b|\bexcept\s+(?:when|if|for|where)\b|"
    r"\bconditional\s+(?:upon|on)\b|\bconditioned\s+(?:upon|on)\b|"
    r"\b(?:may|might|can|could)\s+be\s+waived\b|\bwaiver\b|"
    r"\b(?:subject\s+to|upon)\s+(?:approval|waiver|review|conditions?|terms)\b|"
    r"\bat\s+(?:the\s+)?discretion\b|\bcase[\s-]by[\s-]case\b|"
    r"\bdepending\s+on\b|\bdepends\s+on\b|"
    r"\bapplicable\s+only\s+to\b|\bapplies?\s+only\s+to\b|\bonly\s+applies?\s+to\b|"
    r"\bonly\s+(?:for|to)\s+(?:overseas|local|international|foreign|selected|certain)\b|"
    r"\b(?:overseas|international)\s+recipients?\s+only\b|"
    r"\bkecuali\b|\bmelainkan\b|\bbergantung\s+(?:kepada|pada)\b|"
    r"\bboleh\s+dikecualikan\b|\btertakluk\s+kepada\b|"
    r"\bikatan\s+(?:perkhidmatan|perjanjian|kontrak)\s+adalah\s+pilihan\b|"
    r"\bhanya\s+(?:untuk|terpakai\s+kepada)\b|"
    r"除非|除.{0,12}(?:外|以外)|经批准|經批准|可豁免|视情况而定|視情況而定|"
    r"视乎|視乎|取决于|取決於|仅适用于|僅適用於|自愿|自願|可选|可選",
    re.IGNORECASE,
)
_BOND_HEADER_RE = re.compile(
    r"\b(?:service\s+bond|bond(?:\s+(?:period|duration|term|obligation))?|"
    r"ikatan\s+(?:perkhidmatan|perjanjian|kontrak))\s*(?:[:：—–\-])\s*|"
    r"(?:服务合约|服務合約|服务协议|服務協議|服务期|服務期)\s*(?:[:：—–\-])\s*",
    re.IGNORECASE,
)
_BOND_SECTION_HEADER_ONLY_RE = re.compile(
    r"^(?:#{1,4}\s*)?(?:service\s+bond|bond(?:\s+(?:period|duration|term|obligation))?|"
    r"ikatan\s+(?:perkhidmatan|perjanjian|kontrak)|"
    r"服务合约|服務合約|服务协议|服務協議)\s*[:：—–\-]\s*$",
    re.IGNORECASE,
)
_CROSS_SENT_BOND_ANAPHORA_RE = re.compile(
    r"^\s*(?:it|this|that|this\s+(?:bond|obligation|requirement|period|term|commitment|"
    r"condition|service)|the\s+(?:bond|obligation|requirement|period|term|commitment)|"
    r"such\s+(?:a\s+)?(?:bond|obligation|requirement)|ia|ikatan\s+ini|kewajipan\s+ini|"
    r"它|该义务|該義務|该合约|該合約|此义务|此義務)\b",
    re.IGNORECASE,
)
_NON_BOND_WAIVER_SUBJECT_RE = re.compile(
    r"\b(?:tuition(?:\s+fees?)?|application\s+fees?|processing\s+fees?|registration\s+fees?|"
    r"exam(?:ination)?\s+fees?|fees?|cgpa|pngk|spm|age\s+limit|income\s+limit|transcript|"
    r"documents?)\b",
    re.IGNORECASE,
)
_NON_BOND_DURATION_CLAUSE_RE = re.compile(
    r"\b(?:(?:degree|study|studies|course|programme|program|funding|sponsorship|scholarship|"
    r"internship|application)\s+(?:duration|period|length|lasts?|covers?)|"
    r"tempoh\s+(?:pengajian|kursus|biasiswa|permohonan|latihan)|"
    r"latihan\s+industri)\b|"
    r"课程时长|課程時長|资助期限|資助期限|实习期|實習期|申请期|申請期",
    re.IGNORECASE,
)
_COORDINATED_YEAR_RE = re.compile(
    rf"(?<!\d)(?P<yrs>\d{{1,2}}|{_BOND_EN_NUM_ALT}|{_BOND_BM_NUM_ALT}|[一二两兩三四五六七八九十])"
    r"\s*(?:-|\s)?(?:years?|tahun|年)(?![A-Za-z])"
    r"(?!\s+(?:programme|program|degree|course|study|studies|funding|sponsorship|scholarship|"
    r"internship|application|diploma|bachelor|master|phd|pengajian|kursus|biasiswa|"
    r"课程|課程|学位|學位|资助|資助|实习|實習))",
    re.IGNORECASE,
)
_BOND_NEGATION_RE = re.compile(
    r"\b(?:service\s+)?bond(?:\s+(?:duration|period|term))?\s*[:\-]\s*"
    r"(?:none|nil|n/?a|no|0(?:\s*years?)?|not\s+required|not\s+applicable|tiada|tidak\s+diperlukan)\b|"
    r"\bikatan\s+(?:perkhidmatan|perjanjian|kontrak)\s*[:\-]\s*"
    r"(?:tiada|tidak\s+diperlukan|kosong|0\s*tahun)\b|"
    r"(?:服务合约|服務合約|服务协议|服務協議)\s*[:：\-]\s*(?:无|無|没有|沒有|不需要|无需|無需|0\s*年)|"
    r"\bno\s+(?:service\s+)?bond\b|"
    r"\b(?:service\s+)?bond\s+(?:is|are)\s+not\s+(?:required|applicable|imposed)\b|"
    r"\bnot\s+(?:subject\s+to\s+(?:a|any)\s+)?(?:service\s+)?bond\b|"
    r"\bnot\s+(?:required|obligated)\s+to\s+serve\b|"
    r"\bexempt(?:ed)?\s+from\s+(?:a\s+|the\s+|any\s+)?(?:service\s+)?bond\b|"
    r"\bwithout\s+(?:a|any)\s+(?:service\s+)?bond\b|"
    r"\bbond[\s-]free\b|\bzero\s+(?:service\s+)?bond\b|"
    r"\bdoes\s+not\s+require\s+(?:a|any)\s+(?:service\s+)?bond\b|"
    r"\btiada\s+ikatan(?:\s+(?:perkhidmatan|perjanjian|kontrak))?\b|"
    r"\btanpa\s+ikatan(?:\s+(?:perkhidmatan|perjanjian|kontrak))?\b|"
    r"\btidak\s+(?:diwajibkan|wajib|perlu|dikehendaki)\s+berkhidmat\b|"
    r"\btidak\s+(?:memerlukan|dikenakan)\s+ikatan\b|\bbebas\s+ikatan\b|"
    r"(?:无需|無需|不需|不需要|免除|无|無)(?:履行)?(?:任何)?"
    r"(?:服务合约|服務合約|服务协议|服務協議|服务契约|服務契約|服务年限|服務年限|服务义务|服務義務)",
    re.IGNORECASE,
)
_BOND_RANGE_RE = re.compile(
    rf"\bbetween\s+(?:\d{{1,2}}|{_BOND_EN_NUM_ALT})\s+and\s+(?:\d{{1,2}}|{_BOND_EN_NUM_ALT})\s+years?\b|"
    r"\b\d{1,2}\s*(?:to|-|–)\s*\d{1,2}\s+years?\b",
    re.IGNORECASE,
)
_BOND_MINIMUM_QUALIFIED_RE = re.compile(
    rf"\b(?:at\s+least|minimum(?:\s+of)?|sekurang-kurangnya)\s+"
    rf"(?:\d{{1,2}}|{_BOND_EN_NUM_ALT}|{_BOND_BM_NUM_ALT})\s*(?:-|\s)?(?:years?|tahun)\b|"
    r"(?:至少|不少于|不少於)(?:\d{1,2}|[一二两兩三四五六七八九十])\s*年",
    re.IGNORECASE,
)
_BOND_SCOPED_CATEGORY_RE = re.compile(
    r"\b(?:local|overseas|international|foreign|undergraduate|postgraduate|diploma|"
    r"dalam\s+negara|luar\s+negara)\b|本地|海外|国内|國內|国外|國外",
    re.IGNORECASE,
)
_BOND_AFFIRMATIVE_RE = re.compile(
    r"\b(?:service\s+bond\s+(?:is|are)\s+(?:required|mandatory|applicable|imposed)|"
    r"service\s+bond\s+applies|bond\s+agreement|bond\s+serving\s+institutions?|\bbonded\b|"
    r"(?:must|required\s+to|obligated\s+to|shall|have\s+to)\s+serve\b|"
    r"(?:diwajibkan|wajib|perlu|dikehendaki)\s+berkhidmat|berkhidmat\s+selama)\b|"
    r"(?:须|須|需|必须|必須)履行(?:服务合约|服務合約|服务协议|服務協議)|"
    r"(?:须|須|需|必须|必須)服务|(?:须|須|需|必须|必須)服務",
    re.IGNORECASE,
)
_BOND_DURATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    # "3-year service bond" / "3 year bond"
    re.compile(
        rf"\b(?P<yrs>\d{{1,2}}|{_BOND_EN_NUM_ALT})\s*(?:-|\s)?years?\s+"
        r"(?:service\s+)?bond\b",
        re.IGNORECASE,
    ),
    # "Service bond: 2 years" / "bond period of 3 years" / "bonded for 5 years"
    re.compile(
        r"\b(?:service\s+bond|bond(?:\s+(?:period|duration|term))?|bonded|"
        r"ikatan\s+(?:perkhidmatan|perjanjian|kontrak))"
        r"(?:\s*(?:is|of|:|-|for|selama)\s*)"
        rf"(?:a\s+period\s+of\s+|up\s+to\s+)?"
        rf"(?P<yrs>\d{{1,2}}|{_BOND_EN_NUM_ALT}|{_BOND_BM_NUM_ALT})\s*(?:-|\s)?(?:years?|tahun)\b"
        r"(?!\s+(?:programme|program|degree|course|study|studies|funding|sponsorship|scholarship|"
        r"diploma|bachelor|master|phd|pengajian|kursus|biasiswa)\b)",
        re.IGNORECASE,
    ),
    # "must serve a 3-year ..." / "must serve for 3 years"
    re.compile(
        r"\b(?:must|required\s+to|obligated\s+to|shall|have\s+to)\s+serve\s+"
        rf"(?:a\s+|for\s+(?:a\s+period\s+of\s+)?)?"
        rf"(?P<yrs>\d{{1,2}}|{_BOND_EN_NUM_ALT})\s*(?:-|\s)?years?\b"
        r"(?!\s+(?:programme|program|degree|course|study|studies|funding|sponsorship|scholarship)\b)",
        re.IGNORECASE,
    ),
    # BM: "diwajibkan berkhidmat selama 3 tahun" / "berkhidmat selama 2 tahun"
    re.compile(
        r"\b(?:(?:diwajibkan|wajib|perlu|dikehendaki)\s+)?berkhidmat\s+(?:selama\s+)?"
        rf"(?P<yrs>\d{{1,2}}|{_BOND_BM_NUM_ALT})\s+tahun\b",
        re.IGNORECASE,
    ),
    # ZH: "须服务三年" / "须履行3年服务合约"
    re.compile(
        r"(?:须|須|需|必须|必須|需要)(?:履行)?(?:服务|服務)(?:合约|合約)?(?:期)?(?:为|為)?"
        r"(?P<yrs>\d{1,2}|[一二两兩三四五六七八九十])\s*年"
        r"(?!(?:课程|課程|学位|學位|资助|資助))"
    ),
    re.compile(
        r"(?P<yrs>\d{1,2}|[一二两兩三四五六七八九十])\s*年(?:服务合约|服務合約|服务期|服務期)"
    ),
)


@dataclass(frozen=True)
class BondAnalysis:
    """Result of bond negation, duration, and conditionality analysis."""

    bond_required: bool | None
    bond_years: int | None
    bond_summary: str | None
    is_conditional: bool
    has_bond_mention: bool
    conditional_excerpts: tuple[str, ...]
    has_duration_conflict: bool = False
    is_duration_uncertain: bool = False


def _parse_bond_years_token(raw: str) -> int | None:
    cleaned = raw.strip().lower()
    if cleaned.isdigit():
        val = int(cleaned)
    else:
        val = _BOND_NUM_WORDS.get(cleaned) or _BOND_NUM_WORDS.get(raw.strip())
    if val is not None and 1 <= val <= 15:
        return val
    return None


def analyze_bond_evidence(text: str) -> BondAnalysis:
    """
    Resolve explicit bond negation, optionality, scoped/multiple bond durations, and
    conditional bond wording without conflating programme/funding duration with a service bond.
    """
    if not text or not text.strip():
        return BondAnalysis(
            bond_required=None,
            bond_years=None,
            bond_summary=None,
            is_conditional=False,
            has_bond_mention=False,
            conditional_excerpts=(),
        )

    has_mention = False
    is_conditional = False
    is_duration_uncertain = False
    has_separate_scoped_bond_clauses = False
    has_coordinated_bond_header = False
    conditional_excerpts: list[str] = []
    unconditional_required: list[bool] = []
    parsed_years: list[int] = []
    summary_sentences: list[str] = []

    def _add_summary(sent: str) -> None:
        if sent and sent not in summary_sentences:
            summary_sentences.append(sent)

    def _add_conditional(sent: str) -> None:
        if sent and sent not in conditional_excerpts:
            conditional_excerpts.append(sent)

    in_bond_section = False
    prev_sentence_was_bond = False
    prev_bond_sentence = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            in_bond_section = False
            prev_sentence_was_bond = False
            prev_bond_sentence = ""
            continue
        if line.startswith("--- SOURCE_DOC:"):
            in_bond_section = False
            prev_sentence_was_bond = False
            prev_bond_sentence = ""
            continue
        if _BOND_SECTION_HEADER_ONLY_RE.match(line):
            has_mention = True
            in_bond_section = True
            has_coordinated_bond_header = True
            prev_sentence_was_bond = False
            prev_bond_sentence = ""
            _add_summary(line)
            continue
        if _FUNDING_SECTION_HEADING_RE.match(line) or _NON_FUNDING_SECTION_HEADING_RE.match(line):
            in_bond_section = False
            prev_sentence_was_bond = False
            prev_bond_sentence = ""
            continue

        for sentence in _iter_sentences(line):
            if sentence.rstrip().endswith("?"):
                prev_sentence_was_bond = False
                prev_bond_sentence = ""
                continue
            sentence_has_bond = bool(_BOND_MENTION_RE.search(sentence))
            if not sentence_has_bond and not in_bond_section:
                if (
                    prev_sentence_was_bond
                    and _CROSS_SENT_BOND_ANAPHORA_RE.search(sentence)
                    and _BOND_CONDITIONAL_RE.search(sentence)
                    and not _NON_BOND_WAIVER_SUBJECT_RE.search(sentence)
                ):
                    is_conditional = True
                    combined_exc = (
                        f"{prev_bond_sentence} {sentence}".strip()
                        if prev_bond_sentence
                        else sentence
                    )
                    _add_conditional(combined_exc)
                    _add_summary(sentence)
                prev_sentence_was_bond = False
                prev_bond_sentence = ""
                continue
            if not sentence_has_bond and in_bond_section:
                if _NON_BOND_DURATION_CLAUSE_RE.search(sentence) or not _COORDINATED_YEAR_RE.search(
                    sentence
                ):
                    in_bond_section = False
                    prev_sentence_was_bond = False
                    prev_bond_sentence = ""
                    continue

            has_mention = True
            prev_sentence_was_bond = sentence_has_bond
            prev_bond_sentence = sentence if sentence_has_bond else ""

            # 1. Sentence-level duration-specific negation or conditional/exception/waiver markers
            # Evaluated BEFORE concluding unconditional True or False so preposed ("除非..."),
            # postposed ("...unless..."), and continuation ("...but may be waived") clauses
            # never collapse into an unconditional bond status.
            if _BOND_DURATION_NEGATION_RE.search(sentence):
                is_conditional = True
                _add_conditional(sentence)
                _add_summary(sentence)
                continue

            if _BOND_CONDITIONAL_RE.search(sentence):
                is_conditional = True
                # Still record multi-duration conflict if coordinated scoped durations appear
                # alongside a waiver (e.g. "2 years local and 4 years overseas, may be waived").
                if _BOND_HEADER_RE.search(sentence):
                    for cm in _COORDINATED_YEAR_RE.finditer(sentence):
                        yrs = _parse_bond_years_token(cm.group("yrs"))
                        if yrs is not None and yrs not in parsed_years:
                            parsed_years.append(yrs)
                _add_conditional(sentence)
                _add_summary(sentence)
                continue

            # 2. Evaluate each clause order-independently while propagating bond context to
            # continuation clauses when the word "bond" is not repeated.
            clauses = split_clauses(sentence)
            sentence_is_header = bool(_BOND_HEADER_RE.search(sentence)) or in_bond_section
            if sentence_is_header:
                has_coordinated_bond_header = True
            bond_context_active = in_bond_section
            separate_scoped_clause_count = 0

            for _c_start, _c_end, clause in clauses:
                clause_mentions_bond = bool(_BOND_MENTION_RE.search(clause))
                if clause_mentions_bond:
                    bond_context_active = True

                if not clause_mentions_bond and not bond_context_active:
                    continue
                if not clause_mentions_bond and _NON_BOND_DURATION_CLAUSE_RE.search(clause):
                    continue

                # 2a. Unconditional explicit negation / None / Nil / 0 years / exempt
                if clause_mentions_bond and _BOND_NEGATION_RE.search(clause):
                    unconditional_required.append(False)
                    _add_summary(sentence)
                    continue

                # 2b. Range or minimum-qualified durations ("between 2 and 4 years", etc.)
                if _BOND_RANGE_RE.search(clause) or _BOND_MINIMUM_QUALIFIED_RE.search(clause):
                    unconditional_required.append(True)
                    is_duration_uncertain = True
                    _add_conditional(sentence)
                    _add_summary(sentence)
                    continue

                # 2c. Collect ALL positive bond-attached durations in this clause
                clause_years: list[int] = []
                for pat in _BOND_DURATION_PATTERNS:
                    for m in pat.finditer(clause):
                        yrs = _parse_bond_years_token(m.group("yrs"))
                        if yrs is not None and yrs not in clause_years:
                            clause_years.append(yrs)

                # Also capture coordinated durations under an active bond header/continuation
                # (e.g. "2 years for local students and 4 years for overseas students",
                # "2 years locally or 4 years overseas", "Undergraduate: 2 years, PG: 3 years")
                if (
                    sentence_is_header
                    or (bond_context_active and not clause_mentions_bond)
                    or (clause_mentions_bond and clause_years)
                ) and not _NON_BOND_DURATION_CLAUSE_RE.search(clause):
                    scan_text = clause
                    if clause_mentions_bond:
                        header_match = _BOND_HEADER_RE.search(clause)
                        if header_match:
                            scan_text = clause[header_match.end() :]
                    for cm in _COORDINATED_YEAR_RE.finditer(scan_text):
                        # Guard against unrelated non-bond nouns immediately preceding/following
                        prefix_ctx = scan_text[max(0, cm.start() - 35) : cm.start()]
                        if _NON_BOND_DURATION_CLAUSE_RE.search(prefix_ctx):
                            continue
                        yrs = _parse_bond_years_token(cm.group("yrs"))
                        if yrs is not None and yrs not in clause_years:
                            clause_years.append(yrs)

                if clause_years:
                    unconditional_required.append(True)
                    for yrs in clause_years:
                        if yrs not in parsed_years:
                            parsed_years.append(yrs)
                    if clause_mentions_bond and _BOND_SCOPED_CATEGORY_RE.search(clause):
                        separate_scoped_clause_count += 1
                    _add_summary(sentence)
                    continue

                # 2d. Affirmative bond without duration (e.g. "The service bond is required")
                if clause_mentions_bond and _BOND_AFFIRMATIVE_RE.search(clause):
                    unconditional_required.append(True)
                    if re.search(r"bond\s+serving\s+institutions?", clause, re.IGNORECASE):
                        _add_summary(
                            "Service bond with Khazanah-linked / Government-linked / "
                            "approved institutions."
                        )
                    else:
                        _add_summary(sentence)

            if separate_scoped_clause_count >= 2 and not sentence_is_header:
                has_separate_scoped_bond_clauses = True

    if not has_mention:
        return BondAnalysis(
            bond_required=None,
            bond_years=None,
            bond_summary=None,
            is_conditional=False,
            has_bond_mention=False,
            conditional_excerpts=(),
        )

    bond_summary = " ".join(summary_sentences) if summary_sentences else None
    req_set = set(unconditional_required)
    has_duration_conflict = len(parsed_years) > 1

    # Mixed bond-free + bonded, optional/conditional/waived, or separate scoped bond clauses
    # without an unconditional bond header -> bond_required=None, bond_years=None
    if (
        is_conditional
        or (True in req_set and False in req_set)
        or (
            has_duration_conflict
            and has_separate_scoped_bond_clauses
            and not has_coordinated_bond_header
        )
    ):
        excerpts = conditional_excerpts or summary_sentences
        return BondAnalysis(
            bond_required=None,
            bond_years=None,
            bond_summary=bond_summary,
            is_conditional=True,
            has_bond_mention=True,
            conditional_excerpts=tuple(excerpts),
            has_duration_conflict=has_duration_conflict,
            is_duration_uncertain=is_duration_uncertain or has_duration_conflict,
        )

    if False in req_set:
        return BondAnalysis(
            bond_required=False,
            bond_years=None,
            bond_summary=bond_summary or "No service bond required.",
            is_conditional=False,
            has_bond_mention=True,
            conditional_excerpts=(),
        )

    if True in req_set:
        if has_duration_conflict or is_duration_uncertain:
            excerpts = conditional_excerpts or summary_sentences
            return BondAnalysis(
                bond_required=True,
                bond_years=None,
                bond_summary=bond_summary or "Service bond applies upon completion of studies.",
                is_conditional=False,
                has_bond_mention=True,
                conditional_excerpts=tuple(excerpts),
                has_duration_conflict=has_duration_conflict,
                is_duration_uncertain=True,
            )
        resolved_years = parsed_years[0] if len(parsed_years) == 1 else None
        return BondAnalysis(
            bond_required=True,
            bond_years=resolved_years,
            bond_summary=bond_summary or "Service bond applies upon completion of studies.",
            is_conditional=False,
            has_bond_mention=True,
            conditional_excerpts=(),
        )

    return BondAnalysis(
        bond_required=None,
        bond_years=None,
        bond_summary=bond_summary,
        is_conditional=False,
        has_bond_mention=True,
        conditional_excerpts=(),
    )


def _extract_coverage(body: str) -> ExtractedCoverageDetails | None:
    lowered = body.lower()
    has_full = bool(
        re.search(r"scholarship\s*(?:coverage)?\s*\n+\s*full\b", body, re.IGNORECASE)
        or re.search(r"\bfull\s+(?:scholarship|coverage|tuition|duration)\b", lowered)
    )
    tuition: str | None = None
    if re.search(
        r"tuition\s+(?:fees?|assistance)|university\s+and\s+college\s+fees?|"
        r"bantuan\s+yuran(?:\s+pengajian)?",
        lowered,
    ):
        tuition = "Full tuition fees" if has_full else "Tuition fees covered"
    elif has_full:
        tuition = "Full scholarship coverage"

    currency_analysis = extract_funding_currency_evidence(body)
    currency: str | None = currency_analysis.currency
    monthly_allowance: float | None = currency_analysis.monthly_allowance
    if tuition is None and currency_analysis.tuition_currency_notes:
        tuition = "; ".join(currency_analysis.tuition_currency_notes)[:240]

    benefits: list[str] = []
    benefit_checks: tuple[tuple[str, str], ...] = (
        (
            r"monthly\s+(?:living\s+)?(?:allowance|stipend|expenses)|living\s+allowance|"
            r"subsistence\s+allowances?|elaun\s+(?:sara\s+hidup\s+)?bulanan|"
            r"每月(?:津贴|津貼|生活费|生活費|补助|補助)",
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

    bond_analysis = analyze_bond_evidence(body)
    bond_required = bond_analysis.bond_required
    bond_years = bond_analysis.bond_years
    bond_summary = bond_analysis.bond_summary

    where_match = re.search(r"Where\s+To\s+Study\s*\n+([^\n]{3,140})", body, re.IGNORECASE)
    notes = f"Study location: {where_match.group(1).strip()}" if where_match else None

    summary: str | None = None
    funding_match = _FUNDING_SECTION_RE.search(body)
    if funding_match:
        raw_funding = _EXPLICIT_CURRENCY_RE.sub("", funding_match.group("line")).strip()
        raw_funding = re.sub(r"\s{2,}", " ", raw_funding).rstrip(" ;")
        if raw_funding:
            summary = raw_funding[:240]
    if summary is None:
        if has_full:
            summary = "Full scholarship coverage"
        elif tuition or benefits or monthly_allowance is not None:
            summary = "Scholarship funding"

    if not any(
        (
            summary,
            tuition,
            monthly_allowance is not None,
            benefits,
            notes,
            bond_summary,
            currency,
            bond_required is not None,
        )
    ):
        return None

    return ExtractedCoverageDetails(
        summary=summary,
        currency=currency,
        tuition=tuition,
        monthly_allowance=monthly_allowance,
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
    merged_bond_required = (
        primary.bond_required if primary.bond_required is not None else secondary.bond_required
    )
    if merged_bond_required is False:
        merged_bond_years = None
    else:
        merged_bond_years = (
            primary.bond_years if primary.bond_years is not None else secondary.bond_years
        )
    if primary.currency and secondary.currency and primary.currency != secondary.currency:
        merged_currency = None
    else:
        merged_currency = primary.currency or secondary.currency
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
            "currency": merged_currency,
            "other_benefits": merged_benefits,
            "bond_required": merged_bond_required,
            "bond_years": merged_bond_years,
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


_ELIGIBILITY_LEVEL_CUE_RE = re.compile(
    r"\b(?:open\s+(?:only\s+)?to|eligible(?:\s+to\s+apply)?|"
    r"restricted\s+to|limited\s+to|exclusively\s+for|"
    r"(?:may|can|are\s+invited\s+to|are\s+encouraged\s+to)\s+apply\b|"
    r"(?:applicants?|candidates?)\s+must\s+be|"
    r"pursue|pursuing|degree\s+programme|"
    r"(?:scholarship|award|grant|bursary|fellowship|programme|program|funding|sponsorship)"
    r"\s+(?:programme|is\s+for|for)\b|"
    r"(?:pre-?university|foundation|diploma|undergraduate|postgraduate|bachelor'?s?|master'?s?|phd)"
    r"(?:\s+(?:students?|applicants?|candidates?))?\s+only\b"
    r"(?!\s+(?:need|have|must|are\s+required|serve|complete|fulfil|fulfill)\b)|"
    r"terbuka\s+kepada|hanya\s+untuk|terhad\s+kepada|pemohon\s+mesti)\b|仅限|僅限|面向",
    re.IGNORECASE,
)


_BOND_SUBJECT_RESTRICTION_RE = re.compile(
    r"\b(?:(?:service\s+)?bond(?:\s+(?:obligation|requirement|period|duration|term))?|"
    r"service\s+obligation)\s+"
    r"(?:(?:is|are|shall\s+be|will\s+be)\s+)?"
    r"(?:restricted\s+to|limited\s+to|exclusively\s+for|"
    r"applicable\s+(?:only\s+)?to|applies\s+(?:only\s+)?to|apply\s+(?:only\s+)?to|"
    r"imposed\s+(?:only\s+)?on|required\s+(?:only\s+)?(?:for|of))\b|"
    r"\bikatan\s+(?:perkhidmatan|perjanjian|kontrak)\s+(?:adalah\s+)?"
    r"(?:terhad\s+kepada|hanya\s+(?:untuk|terpakai\s+kepada))\b|"
    r"(?:服务合约|服務合約|服务协议|服務協議)\s*(?:仅适用于|僅適用於|仅限于|僅限於)",
    re.IGNORECASE,
)
_INDEPENDENT_APPLICATION_ELIGIBILITY_RE = re.compile(
    r"\b(?:(?:may|can|are\s+invited\s+to|are\s+encouraged\s+to)\s+apply|"
    r"open\s+(?:only\s+)?to|eligible\s+to\s+apply|"
    r"(?:applicants?|candidates?)\s+must\s+be|"
    r"(?:scholarship|award|grant|bursary|fellowship|programme|program)"
    r"\s+(?:is\s+)?(?:restricted\s+to|limited\s+to|exclusively\s+for|for))\b",
    re.IGNORECASE,
)


def is_bond_schedule_only_sentence(sentence: str) -> bool:
    """
    Return True when a sentence describes service bond durations/obligations (e.g.
    'Service bond — Undergraduate: 2 years, postgraduate: 3 years.' or
    'The service bond is restricted to undergraduate students.') rather than
    stating programme or applicant study-level eligibility.
    """
    if not sentence or not sentence.strip():
        return False
    if _BOND_SUBJECT_RESTRICTION_RE.search(
        sentence
    ) and not _INDEPENDENT_APPLICATION_ELIGIBILITY_RE.search(sentence):
        return True
    if _ELIGIBILITY_LEVEL_CUE_RE.search(sentence):
        return False
    if _BOND_SECTION_HEADER_ONLY_RE.match(sentence.strip()):
        return True
    if _BOND_MENTION_RE.search(sentence):
        return True
    return False


def _strip_bond_schedule_lines(body: str) -> str:
    """Remove bond-schedule sentences/sections so bond duration labels do not create eligibility."""
    kept_lines: list[str] = []
    in_bond_section = False
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            in_bond_section = False
            kept_lines.append("")
            continue
        if _BOND_SECTION_HEADER_ONLY_RE.match(line):
            in_bond_section = True
            continue
        if _FUNDING_SECTION_HEADING_RE.match(line) or _NON_FUNDING_SECTION_HEADING_RE.match(line):
            in_bond_section = False
            kept_lines.append(raw_line)
            continue
        if in_bond_section:
            if _COORDINATED_YEAR_RE.search(line) and not _ELIGIBILITY_LEVEL_CUE_RE.search(line):
                continue
            in_bond_section = False
        kept_sents = [s for s in _iter_sentences(line) if not is_bond_schedule_only_sentence(s)]
        if kept_sents:
            kept_lines.append(" ".join(kept_sents))
    return "\n".join(kept_lines)


def _extract_study_levels(body: str) -> ExtractedRequirement | None:
    filtered_body = _strip_bond_schedule_lines(body)
    levels: list[str] = []
    first_spans: list[tuple[int, int]] = []

    level_patterns: tuple[tuple[str, str], ...] = (
        (
            "Pre-University",
            r"(?:Foundation\s+Studies|Foundation\s*\(University\)|Pre-University(?:\s+studies)?|"
            r"A-Level\s+Programme|A-Level\s+studies|post-SPM\s+students|\bDiploma\s+Programme\b|"
            r"program\s+asasi|pra-?universiti|先修课程|先修班|预科课程|預科課程)",
        ),
        (
            "Undergraduate",
            r"(?:Undergraduate\s*\(Bachelor['’]s\s+Degree\)|direct\s+undergraduate\s+studies|"
            r"Bachelor['’]s\s+Degree(?:\s+programme)?|pursue\s+Undergraduate|"
            r"\bUndergraduate(?:\s+degrees?)?\b|ijazah\s+sarjana\s+muda|"
            r"本科|学士|學士|大学学位|大學學位)",
        ),
        (
            "Postgraduate",
            r"(?:Master['’]s\s+Degree|"
            r"Postgraduate\s+(?:study|studies|degree|programmes?|awards?|students?|applicants?|candidates?)|"
            r"Masters\s+Programme|Doctoral\s+Degree|\bPhD\b|pascasiswazah|"
            r"硕士|碩士|博士|研究生)",
        ),
    )

    for canonical, pattern in level_patterns:
        match = re.search(pattern, filtered_body, re.IGNORECASE)
        if match and canonical not in levels:
            levels.append(canonical)
            sent_in_filtered = extract_full_sentence_for_span(
                filtered_body, match.start(), match.end()
            )
            sent_pos = body.find(sent_in_filtered) if sent_in_filtered else -1
            if sent_pos >= 0:
                first_spans.append((sent_pos, sent_pos + len(sent_in_filtered)))
            else:
                orig_match = re.search(pattern, body, re.IGNORECASE)
                first_spans.append(orig_match.span() if orig_match else match.span())

    if not levels:
        return None

    exclusive_cue_re = re.compile(
        r"\b(?:only\s+(?:for|students|applicants|candidates)|restricted\s+to|"
        r"limited\s+to|hanya\s+untuk|terhad\s+kepada)\b",
        re.IGNORECASE,
    )
    best_excerpt: str | None = None
    fallback_excerpt: str | None = None
    for raw_line in filtered_body.splitlines():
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
                    if len(levels) == 1 and exclusive_cue_re.search(sent):
                        best_excerpt = sent
                        break
                    if fallback_excerpt is None:
                        fallback_excerpt = sent
        if best_excerpt:
            break

    if best_excerpt is None:
        best_excerpt = fallback_excerpt or _expand_to_unique_sentence(body, *first_spans[0])

    is_exclusive_single = len(levels) == 1 and bool(exclusive_cue_re.search(best_excerpt))
    return ExtractedRequirement(
        type=RequirementType.STUDY_LEVEL,
        operator=RequirementOperator.EQ if is_exclusive_single else RequirementOperator.IN,
        value=levels[0] if is_exclusive_single else levels,
        is_mandatory=True,
        is_subjective=False,
        source_excerpt=best_excerpt,
        study_level_scope=None,
        confidence=ConfidenceLevel.HIGH,
    )


_NATIONALITY_NEGATION_RE = re.compile(
    r"\bnon[\s-]*malaysian\b|"
    r"\b(?:need\s+not|do(?:es)?\s+not\s+(?:need|have)\s+to|not\s+required\s+to|"
    r"no\s+longer\s+required\s+to)\s+(?:be|hold|possess|have)\s+(?:a\s+)?malaysian\b|"
    r"\bmalaysian\s+citizenship\s+is\s+(?:not\s+required|optional|waived|not\s+mandatory)\b|"
    r"\b(?:no|without)\s+malaysian\s+citizenship\s+requirement\b|"
    r"\bnot\s+(?:restricted|limited)\s+to\s+malaysian\b|"
    r"\bopen\s+to\s+(?:all\s+nationalities|international\s+(?:students|applicants)|"
    r"both\s+malaysian\s+and\s+non[\s-]*malaysian)\b|"
    r"\bbukan\s+warganegara\s+malaysia\b|"
    r"\btidak\s+(?:perlu|mesti|wajib|diperlukan|disyaratkan)\s+(?:menjadi\s+)?warganegara\s+malaysia\b|"
    r"\bwarganegara\s+malaysia\s+tidak\s+(?:diperlukan|wajib|disyaratkan)\b|"
    r"\btidak\s+terhad\s+kepada\s+warganegara\s+malaysia\b|"
    r"\bterbuka\s+kepada\s+(?:semua\s+warganegara|pelajar\s+antarabangsa|warganegara\s+asing)\b|"
    r"非马来西亚公民|非大马公民|非馬來西亞公民|非大馬公民|无需马来西亚公民|無需馬來西亞公民",
    re.IGNORECASE,
)

_CGPA_NEGATION_RE = re.compile(
    r"\b(?:cgpa|pngk)\b[^\n;]{0,70}?\b(?:is\s+not\s+required|are\s+not\s+required|"
    r"not\s+required|not\s+mandatory|not\s+needed|waived|optional|not\s+applicable)\b|"
    r"\b(?:no\s+minimum\s+(?:cgpa|pngk)|no\s+(?:cgpa|pngk)\s+requirement|"
    r"without\s+(?:a\s+)?(?:minimum\s+)?(?:cgpa|pngk)|"
    r"(?:need\s+not|do(?:es)?\s+not\s+(?:need|have)\s+to)\s+(?:have|meet|achieve|obtain|possess)\s+"
    r"(?:a\s+)?(?:minimum\s+)?(?:cgpa|pngk)|"
    r"do(?:es)?\s+not\s+require\s+(?:a\s+)?(?:minimum\s+)?(?:cgpa|pngk))\b|"
    r"\b(?:cgpa|pngk)\b[^\n;]{0,70}?\b(?:tidak\s+(?:diperlukan|wajib|disyaratkan|dikehendaki)|"
    r"dikecualikan)\b|"
    r"\b(?:tiada\s+(?:syarat\s+)?(?:minimum\s+)?(?:cgpa|pngk)|"
    r"tidak\s+memerlukan\s+(?:minimum\s+)?(?:cgpa|pngk))\b|"
    r"(?:无需|無需|不需要|不要求|免除)\s*(?:最低\s*)?(?:CGPA|PNGK|平均绩点)",
    re.IGNORECASE,
)

_CGPA_POST_OR_RE = re.compile(
    r"(?:\b(?:cgpa|pngk)\b[^.\n;]{0,30}?[0-4]\.\d{1,2}|[0-4]\.\d{1,2}\s*/\s*4\.00)"
    r"(?P<between>[^.\n;]{0,25}?)\b(?:or|atau)\b\s+(?P<rhs>[^.\n;]+)",
    re.IGNORECASE,
)
_CGPA_PRE_OR_ALT_RE = re.compile(
    r"\b(?:diploma|stpm|a-?level|ib\s+diploma|foundation|matriculation|uec|"
    r"work\s+experience|experience|ijazah|asasi|matrikulasi)\b"
    r"[^.\n;]{0,30}?\b(?:or|atau)\b[^.\n;]{0,25}?\b(?:cgpa|pngk)\b",
    re.IGNORECASE,
)
_CGPA_PREP_BEFORE_OR_RE = re.compile(
    r"\b(?:for|in|at|from|dalam|bagi|untuk|daripada)\b", re.IGNORECASE
)
_CGPA_COMPARATOR_RHS_RE = re.compile(
    r"^(?:higher|above|better|more|greater|upwards|lebih|ke\s+atas)\b", re.IGNORECASE
)


def extract_full_sentence_for_span(text: str, start: int, end: int) -> str:
    """Return the complete enclosing sentence within the same line for span `[start, end)`."""
    if not text:
        return ""
    start = max(0, min(start, len(text)))
    end = max(start, min(end, len(text)))
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end == -1:
        line_end = len(text)
    line = text[line_start:line_end]
    rel_start = start - line_start
    rel_end = end - line_start

    sent_start = 0
    for m in re.finditer(r"(?:[.!?]\s+|[;；。！？]\s*)", line[:rel_start]):
        sent_start = m.end()

    tail_match = re.search(r"(?:[.!?](?=\s|$)|[;；。！？])", line[rel_end:])
    sent_end = rel_end + tail_match.end() if tail_match else len(line)
    return line[sent_start:sent_end].strip()


def is_nationality_negated_or_waived(sentence: str) -> bool:
    """Return True when complete sentence context negates or waives Malaysian citizenship."""
    return bool(sentence and _NATIONALITY_NEGATION_RE.search(sentence))


def is_cgpa_negated_or_waived(sentence: str) -> bool:
    """Return True when complete sentence context negates or waives a CGPA requirement."""
    return bool(sentence and _CGPA_NEGATION_RE.search(sentence))


_PREFERENCE_ONLY_RE = re.compile(
    r"\b(?:preference\s+(?:is\s+|will\s+be\s+)?given|gives?\s+preference|"
    r"priority\s+(?:is\s+|will\s+be\s+)?given|gives?\s+priority|"
    r"given\s+(?:preference|priority)|receives?\s+(?:preference|priority)|"
    r"(?:is|are|will\s+be|be)\s+preferred|preferred\s+for|strongly\s+preferred|"
    r"preferential|added\s+advantage|an\s+advantage)\b|"
    r"\b(?:keutamaan\s+(?:akan\s+)?(?:diberi|diberikan)|diberi(?:kan)?\s+keutamaan|diutamakan)\b|"
    r"(?:将|將|会|會)?(?:被)?(?:优先考虑|優先考慮|优先录取|優先錄取|优先入选|優先入選)|"
    r"(?:者|为|為)优先|(?:者|为|為)優先",
    re.IGNORECASE,
)

# Clause boundary matcher: preserves numbers (RM1,500), logical alternatives (or / atau),
# and field lists (Engineering and Computer Science) while separating independent clauses
# regardless of incidental comma punctuation.
_CLAUSE_SPLIT_RE = re.compile(
    r"(?:[;；]\s*|"
    r",(?!\d)\s*(?=(?:and|but|however|while|whereas|although|though|yet|"
    r"with\s+(?:preference|priority)\b|"
    r"dan|tetapi|namun|manakala|walau\s+bagaimanapun)\b)|"
    r"\s+(?=(?:but|however|whereas|while|with\s+(?:preference|priority)\b|"
    r"tetapi|namun|manakala|walau\s+bagaimanapun)\b)|"
    r"\s+(?=and\s+(?:(?:preference|priority)\b|"
    r"(?:those|they|individuals?|persons?)\b|"
    r"(?:all\s+)?(?:applicants?|candidates?|students?|recipients?|scholars?)\b|"
    r"(?:a\s+)?(?:minimum\s+)?(?:cgpa|pngk)\b|"
    r"(?:monthly\s+)?(?:household|family)\s+income\b|"
    r"(?:monthly|annual)\s+(?:allowance|stipend|funding|grant|award|support)\b|"
    r"(?:application|processing|registration|admin(?:istrative)?|exam(?:ination)?)\s+fees?\b|"
    r"tuition\b|funding\b|(?:service\s+)?bond\b|"
    r"(?:a\s+)?\d{1,2}\s*(?:-|\s)?years?\b|"
    r"(?:overseas|local|undergraduate|postgraduate)\s+(?:students?|recipients?)\b))|"
    r"\s+(?=dan\s+(?:keutamaan|diberi(?:kan)?\s+keutamaan|diutamakan|mereka|pemohon|calon|pelajar|"
    r"semua|penerima|warganegara|pendapatan|elaun|yuran|pembiayaan|ikatan|PNGK|CGPA|\d{1,2}\s+tahun)\b)|"
    r"[，]\s*|"
    r",(?!\d)\s*(?=(?:但|但是|不过|不過|并且|並且|并|並|且|优先|優先))|"
    r"(?=(?:但|但是|不过|不過|并且|並且|并优先|並優先|且优先|且優先|并给予优先|並給予優先)))",
    re.IGNORECASE,
)
_INDEPENDENT_CLAUSE_PREDICATE_RE = re.compile(
    r"\b(?:must|shall|should|have|has|hold|possess|obtain|achieve|meet|"
    r"is|are|be|required|mandatory|preferred|given|exceed|below|above|"
    r"mesti|wajib|perlu|mempunyai|diutamakan|diberikan|diperlukan)\b|[:：]|"
    r"必须|必須|须|須|需|拥有|擁有|优先|優先",
    re.IGNORECASE,
)
_UNSPLIT_AND_CONJ_RE = re.compile(r"\s+(?=(?:and|dan)\s+)", re.IGNORECASE)


def _split_independent_and_clauses(
    sentence: str,
    start: int,
    end: int,
) -> list[tuple[int, int, str]]:
    """
    Split a remaining span at `and`/`dan` only when both sides form complete independent clauses
    (each has a finite predicate or key-value marker), keeping compound noun phrases such as
    'Engineering and Computer Science are preferred' intact.
    """
    chunk = sentence[start:end]
    for m in _UNSPLIT_AND_CONJ_RE.finditer(chunk):
        left = chunk[: m.start()].strip()
        right = chunk[m.end() :].strip()
        if (
            left
            and right
            and _INDEPENDENT_CLAUSE_PREDICATE_RE.search(left)
            and _INDEPENDENT_CLAUSE_PREDICATE_RE.search(right)
        ):
            left_lead = len(chunk[: m.start()]) - len(chunk[: m.start()].lstrip())
            left_trail = len(chunk[: m.start()]) - len(chunk[: m.start()].rstrip())
            left_span = (start + left_lead, start + m.start() - left_trail, left)
            right_spans = _split_independent_and_clauses(sentence, start + m.end(), end)
            return [left_span, *right_spans]
    stripped = chunk.strip()
    if not stripped:
        return []
    lead = len(chunk) - len(chunk.lstrip())
    trail = len(chunk) - len(chunk.rstrip())
    return [(start + lead, end - trail, stripped)]


def split_clauses(sentence: str) -> list[tuple[int, int, str]]:
    """
    Split a sentence into `(start, end, clause_text)` spans at genuine clause boundaries
    without splitting numbers, `or`/`atau` qualification alternatives, or compound noun phrases.
    """
    if not sentence:
        return []
    raw_clauses: list[tuple[int, int, str]] = []
    cur = 0
    for m in _CLAUSE_SPLIT_RE.finditer(sentence):
        seg_end = m.start()
        if seg_end > cur:
            raw_seg = sentence[cur:seg_end]
            stripped = raw_seg.strip()
            if stripped:
                lead = len(raw_seg) - len(raw_seg.lstrip())
                trail = len(raw_seg) - len(raw_seg.rstrip())
                raw_clauses.append((cur + lead, seg_end - trail, stripped))
        cur = m.end()
    if cur < len(sentence):
        raw_tail = sentence[cur:]
        stripped = raw_tail.strip()
        if stripped:
            lead = len(raw_tail) - len(raw_tail.lstrip())
            trail = len(raw_tail) - len(raw_tail.rstrip())
            raw_clauses.append((cur + lead, len(sentence) - trail, stripped))
    if not raw_clauses:
        return [(0, len(sentence), sentence.strip())]

    clauses: list[tuple[int, int, str]] = []
    for c_start, c_end, _c_text in raw_clauses:
        clauses.extend(_split_independent_and_clauses(sentence, c_start, c_end))
    return clauses or [(0, len(sentence), sentence.strip())]


def extract_clause_for_span(sentence: str, rel_start: int, rel_end: int) -> str:
    """Return the enclosing clause inside `sentence` covering `[rel_start, rel_end)`."""
    if not sentence:
        return ""
    clauses = split_clauses(sentence)
    for c_start, c_end, c_text in clauses:
        if c_start <= rel_start and rel_end <= c_end:
            return c_text
    # Overlap fallback if span touches boundary punctuation
    best = max(
        clauses,
        key=lambda item: max(0, min(rel_end, item[1]) - max(rel_start, item[0])),
    )
    return best[2]


def is_clause_preference_only(clause: str) -> bool:
    """Return True when a single clause expresses a non-mandatory preference or priority cue."""
    return bool(clause and _PREFERENCE_ONLY_RE.search(clause))


def is_span_preference_only(sentence: str, rel_start: int, rel_end: int) -> bool:
    """Return True only when the clause containing `[rel_start, rel_end)` is preference-only."""
    if not sentence:
        return False
    return is_clause_preference_only(extract_clause_for_span(sentence, rel_start, rel_end))


def extract_preference_clauses(sentence: str) -> list[str]:
    """Return verbatim preference-only clauses from a sentence."""
    if not sentence or not _PREFERENCE_ONLY_RE.search(sentence):
        return []
    clauses = split_clauses(sentence)
    if len(clauses) == 1:
        return [sentence.strip()]
    return [c_text for _, _, c_text in clauses if is_clause_preference_only(c_text)]


def is_preference_only(sentence: str) -> bool:
    """
    Return True when a sentence expresses only a non-mandatory preference or priority cue
    (single-clause preference, or every clause is preference-only).
    """
    if not sentence or not _PREFERENCE_ONLY_RE.search(sentence):
        return False
    clauses = split_clauses(sentence)
    return all(is_clause_preference_only(c_text) for _, _, c_text in clauses)


def is_unrepresentable_cgpa_alternative(sentence: str) -> bool:
    """
    Return True when a sentence states CGPA as one branch of an unrepresentable
    disjunctive alternative (e.g. 'minimum CGPA of 3.50 or a diploma' / 'PNGK minimum 3.50
    atau diploma'), excluding supported `academic_cgpa_or_spm` rules and comparator phrases.
    """
    if not sentence or _SCOPED_CGPA_OR_SPM_RE.search(sentence):
        return False
    for m in _CGPA_POST_OR_RE.finditer(sentence):
        between = m.group("between")
        rhs = m.group("rhs").strip()
        if not rhs:
            continue
        if _CGPA_PREP_BEFORE_OR_RE.search(between):
            continue
        if _CGPA_COMPARATOR_RHS_RE.match(rhs):
            continue
        return True
    return bool(_CGPA_PRE_OR_ALT_RE.search(sentence))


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
        r"Malaysian\s+citizenship",
        r"citizens?\s+of\s+Malaysia",
        r"Malaysian citizen",
        r"Warganegara\s+Malaysia[^\n.]{0,60}",
        r"(?:马来西亚公民|大马公民|马来西亚籍|馬來西亞公民|大馬公民|馬來西亞籍)[^\n。]{0,40}",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, body, re.IGNORECASE):
            full_sentence = extract_full_sentence_for_span(body, *match.span())
            if is_nationality_negated_or_waived(full_sentence):
                continue
            sent_pos = full_sentence.find(match.group(0))
            if sent_pos >= 0 and is_span_preference_only(
                full_sentence, sent_pos, sent_pos + len(match.group(0))
            ):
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


_SCOPED_NUM_WORD_ALT = "|".join(_NUMBER_WORDS.keys())
_SCOPED_CGPA_OR_SPM_RE = re.compile(
    rf"(?:CGPA|PNGK)\s*(?:of\s+|at\s+least\s+|minimum\s+)?(?P<cgpa>[0-4]\.\d{{1,2}})"
    rf"[^\n.;]{{0,35}}?\b(?:or|atau)\b[^\n.;]{{0,35}}?"
    rf"(?P<spm>\d{{1,2}}|{_SCOPED_NUM_WORD_ALT})\s*(?:(?:gred|grade|grades)\s+)?A(?:\+|-(?![a-zA-Z])|s)?"
    rf"(?:\s+(?:grades?|gred))?[^\n.;]{{0,30}}?\bSPM\b",
    re.IGNORECASE,
)
_SCOPED_SPM_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf"(?:(?:Obtained\s+)?(?:a\s+)?minimum(?:\s+of)?|at\s+least|sekurang-kurangnya)\s+"
        rf"(?P<count>\d{{1,2}}|{_SCOPED_NUM_WORD_ALT})\s*(?:(?:gred|grade|grades)\s+)?A"
        rf"(?:\+|-(?![a-zA-Z])|s)?(?![a-zA-Z]|-[a-zA-Z])"
        r"[^\n.;]{0,70}?\bSPM\b[^\n.;]{0,30}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bSPM\b[^\n.;]{{0,50}}?(?:minimum(?:\s+of)?|at\s+least|sekurang-kurangnya)\s+"
        rf"(?P<count>\d{{1,2}}|{_SCOPED_NUM_WORD_ALT})\s*(?:(?:gred|grade|grades)\s+)?A"
        r"(?:\+|-(?![a-zA-Z])|s)?(?![a-zA-Z]|-[a-zA-Z])",
        re.IGNORECASE,
    ),
)
_SCOPED_CGPA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:obtained\s+a\s+)?minimum\s+\*{0,2}(?:CGPA|PNGK)\s+(?:of|is)\s+(?P<val>[0-4]\.\d{1,2})\*{0,2}"
        r"(?:\s*(?:/|out\s+of)\s*4(?:\.0{1,2})?)?(?:\s+for\s+[^\n.;,0-9]{2,45})?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:at\s+least|min(?:imum)?(?:\s+of)?|sekurang-kurangnya)\s+\*{0,2}(?:CGPA|PNGK)\*{0,2}"
        r"\s*(?:of\s+|is\s+)?\*{0,2}(?P<val>[0-4]\.\d{1,2})\*{0,2}"
        r"(?:\s*(?:/|out\s+of)\s*4(?:\.0{1,2})?)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"\*{0,2}(?:CGPA|PNGK)\*{0,2}\s+(?:of\s+)?(?:minimum|min\.?|at\s+least|sekurang-kurangnya)\s+"
        r"\*{0,2}(?P<val>[0-4]\.\d{1,2})\*{0,2}(?:\s*(?:/|out\s+of)\s*4(?:\.0{1,2})?)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:Obtained\s+a\s+minimum\s+of\s+)?(?P<val>[0-4]\.\d{1,2})\s*/\s*4\.00"
        r"[^\n.;]{0,70}",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:至少|最低|不低于|不低於)\s*(?P<val>[0-4]\.\d{1,2})\s*(?:的\s*)?(?:CGPA|PNGK)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:CGPA|PNGK)\s*(?:至少|最低|不低于|不低於|须达|須達|需达|需達)\s*(?:为|為)?\s*"
        r"(?P<val>[0-4]\.\d{1,2})",
        re.IGNORECASE,
    ),
)
_SCOPED_AGE_RE = re.compile(
    r"(?P<op>Not\s+exceeding|Not\s+more\s+than|No\s+more\s+than|At\s+most|Maximum(?:\s+age)?(?:\s+of)?|"
    r"Below|Under|Younger\s+than)\s+(?P<age>\d{2})\s+years?(?:\s+of\s+age|\s+old)"
    r"(?:[^\n.;0-9]{0,75})?",
    re.IGNORECASE,
)
_SCOPED_BM_AGE_RE = re.compile(
    r"(?:umur|berumur|usia)[^\n.;0-9]{0,25}?"
    r"(?P<op>tidak\s+melebihi|tidak\s+lebih\s+daripada|maksimum|di\s+bawah|kurang\s+daripada)\s+"
    r"(?P<age>\d{2})\s+tahun(?:[^\n.;0-9]{0,50})?",
    re.IGNORECASE,
)
_SCOPED_ZH_AGE_RE = re.compile(
    r"(?:(?:年龄|年齡)\s*(?P<zh_op_pre>不超过|不超過|未满|未滿)\s*(?P<zh_age_pre>\d{2})\s*(?:岁|歲|周岁)|"
    r"(?:年龄|年齡)?\s*(?P<zh_age_post>\d{2})\s*(?:岁|歲|周岁)\s*(?P<zh_op_post>或以下|以下))",
)
_ANNUAL_INCOME_GUARD_RE = re.compile(
    r"\b(?:per\s+annum|per\s+year|annually|yearly|a\s+year|setahun|tahunan)\b"
    r"|\bp\.a\.(?!\w)|/\s*(?:year|yr|annum)\b",
    re.IGNORECASE,
)
_SCOPED_INCOME_RE = re.compile(
    r"(?:(?P<op_pre>maximum|not\s+exceeding|not\s+more\s+than|no\s+more\s+than|at\s+most|"
    r"below|under|less\s+than|tidak\s+melebihi|maksimum|di\s+bawah|kurang\s+daripada)\s+"
    r"(?:monthly\s+)?(?:household|family)\s+income(?:\s+of)?|"
    r"(?:monthly\s+)?(?:household|family)\s+income(?:\s+must\s+be)?\s+"
    r"(?P<op_post>must\s+not\s+exceed|shall\s+not\s+exceed|should\s+not\s+exceed|"
    r"cannot\s+exceed|not\s+exceeding|not\s+more\s+than|no\s+more\s+than|at\s+most|"
    r"maximum(?:\s+of)?|below|under|less\s+than|of\s+at\s+most)|"
    r"pendapatan\s+(?:isi\s+rumah|keluarga)(?:\s+bulanan)?\s+"
    r"(?P<op_bm>tidak\s+melebihi|tidak\s+lebih\s+daripada|maksimum|di\s+bawah|kurang\s+daripada))"
    r"[^\n.;0-9]{0,20}?(?:RM|MYR)\s*(?P<amount>\d{1,3}(?:,\d{3})+|\d{3,6})(?:\.\d{1,2})?"
    r"(?:\s*(?:per\s+month|monthly|/\s*month|sebulan))?",
    re.IGNORECASE,
)
_SCOPED_WORK_WORD_ALT = _SCOPED_NUM_WORD_ALT
_SCOPED_WORK_RE = re.compile(
    rf"(?:at\s+least|minimum(?:\s+of)?|sekurang-kurangnya)\s+(?P<yrs>\d+|{_SCOPED_WORK_WORD_ALT})\s+"
    r"(?:years?['’]?\s+(?:of\s+)?(?:relevant\s+)?(?:professional\s+|work(?:ing)?\s+)"
    r"(?:or\s+equivalent\s+)?experience|tahun\s+pengalaman\s+kerja)",
    re.IGNORECASE,
)


def _extract_scoped_requirements(
    body: str,
    sections: list[tuple[list[str] | None, str, int]],
    *,
    ambiguous_out: list[ExtractedAmbiguousCondition] | None = None,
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
        combined_spans: list[tuple[int, int]] = []
        # 0. Combined CGPA-or-SPM alternative thresholds
        for match in _SCOPED_CGPA_OR_SPM_RE.finditer(sec_text):
            cgpa_val = float(match.group("cgpa"))
            raw_spm = match.group("spm").lower()
            spm_val = _NUMBER_WORDS.get(raw_spm) if raw_spm in _NUMBER_WORDS else int(raw_spm)
            if spm_val is None or not (0.0 <= cgpa_val <= 4.0) or not (1 <= spm_val <= 20):
                continue
            combined_spans.append(match.span())
            abs_start, abs_end = sec_offset + match.start(), sec_offset + match.end()
            excerpt = _expand_to_unique_sentence(body, abs_start, abs_end)
            add_req(
                ExtractedRequirement(
                    type=RequirementType.ACADEMIC_CGPA_OR_SPM,
                    operator=RequirementOperator.GTE,
                    value={"cgpa": cgpa_val, "spm_a_count": spm_val},
                    is_mandatory=True,
                    is_subjective=False,
                    source_excerpt=excerpt,
                    study_level_scope=sec_scope,
                    confidence=ConfidenceLevel.HIGH,
                )
            )

        def _overlaps_combined(
            span: tuple[int, int], spans: list[tuple[int, int]] = combined_spans
        ) -> bool:
            return any(span[0] < c_end and c_start < span[1] for c_start, c_end in spans)

        # 1. SPM thresholds (always Pre-University scoped if inside Pre-U or mentions SPM)
        for spm_re in spm_patterns:
            for match in spm_re.finditer(sec_text):
                if _overlaps_combined(match.span()):
                    continue
                raw_count = match.group("count").lower()
                count = (
                    _NUMBER_WORDS.get(raw_count) if raw_count in _NUMBER_WORDS else int(raw_count)
                )
                if count is None or not (1 <= count <= 20):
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
                if _overlaps_combined(match.span()):
                    continue
                val = float(match.group("val"))
                if not (0.0 <= val <= 4.0):
                    continue
                raw_excerpt = match.group(0).strip()
                scope = sec_scope or _infer_inline_scope(raw_excerpt, sec_scope)
                abs_start, abs_end = sec_offset + match.start(), sec_offset + match.end()
                full_sentence = extract_full_sentence_for_span(body, abs_start, abs_end)
                if is_cgpa_negated_or_waived(full_sentence):
                    continue
                sent_rel = full_sentence.find(raw_excerpt)
                enclosing_clause = (
                    extract_clause_for_span(full_sentence, sent_rel, sent_rel + len(raw_excerpt))
                    if sent_rel >= 0
                    else full_sentence
                )
                if is_clause_preference_only(enclosing_clause):
                    if ambiguous_out is not None:
                        ambiguous_out.append(
                            ExtractedAmbiguousCondition(
                                source_excerpt=enclosing_clause,
                                reason=(
                                    "CGPA threshold is stated as a preference rather than a "
                                    "mandatory eligibility requirement."
                                ),
                                suggested_type=RequirementType.ACADEMIC_CGPA,
                                study_level_scope=scope,
                            )
                        )
                    continue
                if is_unrepresentable_cgpa_alternative(full_sentence):
                    if ambiguous_out is not None:
                        ambiguous_out.append(
                            ExtractedAmbiguousCondition(
                                source_excerpt=full_sentence,
                                reason=(
                                    "CGPA requirement is stated as part of an alternative "
                                    "qualification pathway that cannot be safely reduced to a "
                                    "standalone mandatory CGPA rule."
                                ),
                                suggested_type=RequirementType.ACADEMIC_CGPA,
                                study_level_scope=scope,
                            )
                        )
                    continue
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

        for match in _SCOPED_BM_AGE_RE.finditer(sec_text):
            age = int(match.group("age"))
            if not (14 <= age <= 65):
                continue
            op_phrase = match.group("op").lower()
            operator = (
                RequirementOperator.LT
                if op_phrase.startswith(("di bawah", "kurang"))
                else RequirementOperator.LTE
            )
            abs_start, abs_end = sec_offset + match.start(), sec_offset + match.end()
            excerpt = _expand_to_unique_sentence(body, abs_start, abs_end)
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

        # 4. Monthly household income cap (skip annual income statements to avoid unit errors)
        for match in _SCOPED_INCOME_RE.finditer(sec_text):
            abs_start, abs_end = sec_offset + match.start(), sec_offset + match.end()
            full_sentence = extract_full_sentence_for_span(body, abs_start, abs_end)
            raw_match = match.group(0).strip()
            sent_rel = full_sentence.find(raw_match)
            enclosing_clause = (
                extract_clause_for_span(full_sentence, sent_rel, sent_rel + len(raw_match))
                if sent_rel >= 0
                else full_sentence
            )
            if is_clause_preference_only(enclosing_clause):
                if ambiguous_out is not None:
                    ambiguous_out.append(
                        ExtractedAmbiguousCondition(
                            source_excerpt=enclosing_clause,
                            reason=(
                                "Household income condition is stated as a preference rather than "
                                "a mandatory eligibility requirement."
                            ),
                            suggested_type=RequirementType.HOUSEHOLD_INCOME_MAX,
                            study_level_scope=sec_scope,
                        )
                    )
                continue
            excerpt = _expand_to_unique_sentence(body, abs_start, abs_end)
            if _ANNUAL_INCOME_GUARD_RE.search(enclosing_clause):
                continue
            amount = float(match.group("amount").replace(",", ""))
            if amount <= 0:
                continue
            op_phrase = (
                match.group("op_pre") or match.group("op_post") or match.group("op_bm") or ""
            ).lower()
            operator = (
                RequirementOperator.LT
                if op_phrase.startswith(("below", "under", "less", "di bawah", "kurang"))
                else RequirementOperator.LTE
            )
            add_req(
                ExtractedRequirement(
                    type=RequirementType.HOUSEHOLD_INCOME_MAX,
                    operator=operator,
                    value=int(amount) if amount.is_integer() else amount,
                    is_mandatory=True,
                    is_subjective=False,
                    source_excerpt=excerpt,
                    study_level_scope=sec_scope,
                    confidence=ConfidenceLevel.HIGH,
                )
            )

        # 5. Work experience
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


_MALAYSIAN_STATES: tuple[str, ...] = (
    "Johor",
    "Kedah",
    "Kelantan",
    "Melaka",
    "Malacca",
    "Negeri Sembilan",
    "Pahang",
    "Penang",
    "Pulau Pinang",
    "Perak",
    "Perlis",
    "Sabah",
    "Sarawak",
    "Selangor",
    "Terengganu",
    "Kuala Lumpur",
    "Labuan",
    "Putrajaya",
)
_STATE_ORIGIN_RE = re.compile(
    r"(?:originally\s+from|born\s+in|native\s+of|berasal\s+dari|anak\s+negeri|anak\s+jati)\s+"
    r"(?P<state>" + "|".join(re.escape(s) for s in _MALAYSIAN_STATES) + r")\b",
    re.IGNORECASE,
)
_STEM_FIELD_RE = re.compile(
    r"(?:limited\s+to|restricted\s+to|open\s+only\s+to|terhad\s+kepada|khusus\s+untuk)\s+"
    r"(?:the\s+)?(?:bidang\s+)?STEM\b",
    re.IGNORECASE,
)
_BM_FIELD_CANONICAL: dict[str, str] = {
    "kejuruteraan": "Engineering",
    "ekonomi": "Economics",
    "perubatan": "Medicine",
    "perakaunan": "Accounting",
    "sains komputer": "Computer Science",
    "kesihatan awam": "Public Health",
    "undang-undang": "Law",
    "kewangan": "Finance",
    "seni bina": "Architecture",
}
_FIELD_RESTRICTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bonly\s+(?:applicants|candidates|students)\s+studying\s+"
        r"(?P<fields>[A-Za-z][A-Za-z &/\-]{1,60}?)\s+may\s+apply\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\beligible\s+fields?\s*[:\-]\s*(?P<fields>[A-Za-z][A-Za-z ,&/\-]{1,80}?)"
        r"(?:\s+only)?(?:[.\n]|$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:pemohon\s+mestilah\s+mengikuti\s+pengajian|"
        r"terhad\s+kepada\s+bidang)\s+(?P<fields>[A-Za-z][A-Za-z ,&/\-]{1,60}?)"
        r"(?:\s+sahaja)?(?:[.\n]|$)",
        re.IGNORECASE,
    ),
)


def _normalize_field_name(raw: str) -> str:
    cleaned = " ".join(raw.strip().rstrip(".,;").split())
    mapped = _BM_FIELD_CANONICAL.get(cleaned.lower())
    if mapped:
        return mapped
    return " ".join(word.capitalize() if word.islower() else word for word in cleaned.split())


def _extract_state_of_origin(body: str) -> ExtractedRequirement | None:
    for match in _STATE_ORIGIN_RE.finditer(body):
        full_sentence = extract_full_sentence_for_span(body, *match.span())
        raw_match = match.group(0)
        sent_rel = full_sentence.find(raw_match)
        if sent_rel >= 0 and is_span_preference_only(
            full_sentence, sent_rel, sent_rel + len(raw_match)
        ):
            continue
        raw_state = match.group("state").strip().casefold()
        canonical = next(
            (s for s in _MALAYSIAN_STATES if s.casefold() == raw_state), match.group("state")
        )
        return ExtractedRequirement(
            type=RequirementType.STATE_OF_ORIGIN,
            operator=RequirementOperator.EQ,
            value=canonical,
            is_mandatory=True,
            is_subjective=False,
            source_excerpt=_expand_to_unique_sentence(body, *match.span()),
            study_level_scope=None,
            confidence=ConfidenceLevel.HIGH,
        )
    return None


def _extract_stem_and_field(body: str) -> list[ExtractedRequirement]:
    out: list[ExtractedRequirement] = []
    stem_match = _STEM_FIELD_RE.search(body)
    if stem_match:
        out.append(
            ExtractedRequirement(
                type=RequirementType.STEM_FIELD,
                operator=RequirementOperator.EQ,
                value=True,
                is_mandatory=True,
                is_subjective=False,
                source_excerpt=_expand_to_unique_sentence(body, *stem_match.span()),
                study_level_scope=None,
                confidence=ConfidenceLevel.HIGH,
            )
        )
    for pat in _FIELD_RESTRICTION_PATTERNS:
        match = pat.search(body)
        if not match:
            continue
        raw_fields = match.group("fields").strip()
        parts = [
            _normalize_field_name(p)
            for p in re.split(r"\s*(?:,|/|\band\b|\bdan\b)\s*", raw_fields, flags=re.IGNORECASE)
            if p.strip()
        ]
        if not parts:
            continue
        excerpt = _expand_to_unique_sentence(body, *match.span())
        if len(parts) == 1:
            out.append(
                ExtractedRequirement(
                    type=RequirementType.FIELD_OF_STUDY,
                    operator=RequirementOperator.EQ,
                    value=parts[0],
                    is_mandatory=True,
                    is_subjective=False,
                    source_excerpt=excerpt,
                    study_level_scope=None,
                    confidence=ConfidenceLevel.HIGH,
                )
            )
        else:
            out.append(
                ExtractedRequirement(
                    type=RequirementType.FIELD_OF_STUDY,
                    operator=RequirementOperator.IN,
                    value=list(dict.fromkeys(parts)),
                    is_mandatory=True,
                    is_subjective=False,
                    source_excerpt=excerpt,
                    study_level_scope=None,
                    confidence=ConfidenceLevel.HIGH,
                )
            )
        break
    return out


def _extract_leadership(body: str) -> ExtractedRequirement | None:
    patterns: tuple[tuple[str, bool], ...] = (
        (r"Possess strong leadership skills[^\n.]{0,90}", True),
        (r"demonstrate strong leadership qualities[^\n.]{0,90}", True),
        (r"outstanding scholars with leadership potential[^\n.]{0,60}", True),
        (r"develop their leadership skills[^\n.]{0,80}", True),
        (r"panel\s+(?:considers|assesses|evaluates)[^\n.]{0,70}leadership[^\n.]{0,50}", False),
    )
    for pattern, mandatory in patterns:
        match = re.search(pattern, body, re.IGNORECASE)
        if match:
            return ExtractedRequirement(
                type=RequirementType.LEADERSHIP_ASSESSMENT,
                operator=RequirementOperator.EQ,
                value=True,
                is_mandatory=mandatory,
                is_subjective=True,
                source_excerpt=_expand_to_unique_sentence(body, *match.span()),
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

        # Preserve preference/priority clauses separately for administrator review
        for sentence in _iter_sentences(sec_text):
            for pref_clause in extract_preference_clauses(sentence):
                norm_clause = " ".join(pref_clause.casefold().split())
                pkey = (f"pref:{norm_clause}", tuple(sec_scope or ()))
                if pkey in seen_keys:
                    continue
                seen_keys.add(pkey)
                suggested = (
                    RequirementType.ACADEMIC_CGPA
                    if re.search(r"\b(?:cgpa|pngk)\b", pref_clause, re.IGNORECASE)
                    else RequirementType.SUBJECTIVE_REQUIREMENT
                )
                conditions.append(
                    ExtractedAmbiguousCondition(
                        source_excerpt=pref_clause,
                        reason=(
                            "Preference or priority condition preserved for administrator review "
                            "rather than converted into a mandatory eligibility rule."
                        ),
                        suggested_type=suggested,
                        study_level_scope=sec_scope,
                    )
                )

    return conditions


_DOC_SECTION_HEADING_RE = re.compile(
    r"^(?:#{1,4}\s*)?(?:required\s+documents?|supporting\s+documents?|documents?\s+required|"
    r"documents?\s+to\s+submit|dokumen\s+(?:wajib|diperlukan|sokongan))\s*:?\s*$",
    re.IGNORECASE,
)
_DOC_BULLET_RE = re.compile(r"^(?:[-*•–—]|\d+[.)])\s+(?P<item>.+?)\s*$")


def _extract_required_documents(
    sections: list[tuple[list[str] | None, str, int]],
) -> list[ExtractedRequiredDocument]:
    docs_by_name: dict[str, ExtractedRequiredDocument] = {}
    ordered_names: list[str] = []
    seen_norm_names: set[str] = set()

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
                seen_norm_names.add(name.casefold())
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

        # Generic bullet / numbered list parser beneath EN/BM document section headings
        in_doc_section = False
        for raw_line in sec_text.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                if in_doc_section:
                    in_doc_section = False
                continue
            if _DOC_SECTION_HEADING_RE.match(stripped):
                in_doc_section = True
                continue
            if not in_doc_section:
                continue
            bullet = _DOC_BULLET_RE.match(stripped)
            if not bullet:
                in_doc_section = False
                continue
            doc_name = bullet.group("item").strip().rstrip(".;")
            if not doc_name or len(doc_name) > 200:
                continue
            norm_name = " ".join(doc_name.casefold().split())
            if norm_name in seen_norm_names:
                continue
            seen_norm_names.add(norm_name)
            ordered_names.append(doc_name)
            docs_by_name[doc_name] = ExtractedRequiredDocument(
                name=doc_name,
                is_mandatory=True,
                source_excerpt=stripped,
                study_level_scope=sec_scope,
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
    if state_origin := _extract_state_of_origin(body):
        reqs.append(state_origin)
    if include_study_level and (study_level := _extract_study_levels(body)):
        reqs.append(study_level)
    reqs.extend(_extract_stem_and_field(body))
    scoped_ambiguous: list[ExtractedAmbiguousCondition] = []
    reqs.extend(_extract_scoped_requirements(body, sections, ambiguous_out=scoped_ambiguous))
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

    ambiguous: list[ExtractedAmbiguousCondition] = []
    seen_ambig_excerpts: set[str] = set()
    for cond in [*scoped_ambiguous, *_extract_ambiguous_conditions(sections)]:
        norm_ex = " ".join(cond.source_excerpt.casefold().split())
        if norm_ex and norm_ex not in seen_ambig_excerpts:
            seen_ambig_excerpts.add(norm_ex)
            ambiguous.append(cond)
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
        description = _extract_description(main_body, title, provider)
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
        coverage_text_for_checks = snapshot_text
    else:
        body = _strip_boilerplate(snapshot_text)
        title = _extract_title(body)
        provider = _extract_provider(body, default_provider)
        cycle_res = resolve_cycle_info(body)
        deadline = _extract_explicit_deadline(body)
        description = _extract_description(body, title, provider)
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
        coverage_text_for_checks = body

    # Surface funding currency conflicts and conditional/conflicting bond wording for admin review
    curr_analysis = extract_funding_currency_evidence(coverage_text_for_checks)
    if curr_analysis.has_conflict:
        if coverage is not None and coverage.currency is not None:
            coverage = coverage.model_copy(update={"currency": None})
        warnings.append(
            ExtractionWarning(
                code="EXTRACTION_DISAGREEMENT",
                severity="warning",
                field="coverage.currency",
                message=(
                    curr_analysis.conflict_reason
                    or (
                        "Multiple funding currencies detected "
                        f"({', '.join(curr_analysis.funding_currencies)}); "
                        "currency left unspecified for administrator review."
                    )
                ),
            )
        )
        if curr_analysis.tuition_currency_notes:
            existing_ambig_excerpts = {
                " ".join(c.source_excerpt.casefold().split()) for c in ambiguous_conditions
            }
            for t_note in curr_analysis.tuition_currency_notes:
                norm_t = " ".join(t_note.casefold().split())
                if norm_t and norm_t not in existing_ambig_excerpts:
                    existing_ambig_excerpts.add(norm_t)
                    ambiguous_conditions.append(
                        ExtractedAmbiguousCondition(
                            source_excerpt=t_note,
                            reason=(
                                "Component-specific tuition currency preserved separately because "
                                "a single global currency cannot safely represent all financial "
                                "components."
                            ),
                            suggested_type=RequirementType.SUBJECTIVE_REQUIREMENT,
                        )
                    )

    bond_analysis = analyze_bond_evidence(coverage_text_for_checks)
    if bond_analysis.has_duration_conflict:
        if coverage is not None and coverage.bond_years is not None:
            coverage = coverage.model_copy(update={"bond_years": None})
        warnings.append(
            ExtractionWarning(
                code="EXTRACTION_DISAGREEMENT",
                severity="warning",
                field="coverage.bond_years",
                message=(
                    "Multiple or category-scoped service bond durations detected; "
                    "general bond duration left unresolved for administrator review."
                ),
            )
        )
    if bond_analysis.is_conditional or bond_analysis.conditional_excerpts:
        if bond_analysis.is_conditional:
            if coverage is not None and (
                coverage.bond_required is not None or coverage.bond_years is not None
            ):
                coverage = coverage.model_copy(update={"bond_required": None, "bond_years": None})
            if not bond_analysis.has_duration_conflict:
                warnings.append(
                    ExtractionWarning(
                        code="BOND_CLARIFICATION_REQUIRED",
                        severity="warning",
                        field="coverage.bond",
                        message=(
                            "Conditional, optional, exception-qualified, or waivable service bond "
                            "wording detected; administrator clarification required before "
                            "publishing bond status."
                        ),
                    )
                )
        existing_ambig_excerpts = {
            " ".join(c.source_excerpt.casefold().split()) for c in ambiguous_conditions
        }
        for b_excerpt in bond_analysis.conditional_excerpts:
            norm_b = " ".join(b_excerpt.casefold().split())
            if norm_b and norm_b not in existing_ambig_excerpts:
                existing_ambig_excerpts.add(norm_b)
                ambiguous_conditions.append(
                    ExtractedAmbiguousCondition(
                        source_excerpt=b_excerpt,
                        reason=(
                            "Conditional, scoped, optional, or qualified service bond arrangement "
                            "preserved for administrator review rather than flattened to an "
                            "unconditional fixed rule."
                        ),
                        suggested_type=RequirementType.SUBJECTIVE_REQUIREMENT,
                    )
                )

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
