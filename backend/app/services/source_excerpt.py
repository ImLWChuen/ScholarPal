"""Locate evidence in the original retrieval using half-open character offsets."""

import re
import unicodedata
from typing import Any

from rapidfuzz.fuzz import partial_ratio_alignment

_PUNCT = str.maketrans(
    dict.fromkeys("‘’‛", "'") | dict.fromkeys("“”„‟", '"') | dict.fromkeys("–—−", "-")
)
_WRAP = re.compile(r"(?<=\w)-[^\S\n]*\n\s*(?=\w)")
_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")


def normalize_with_offsets(text: str, *, unwrap: bool = False, fold: bool = False):
    chars, starts, ends = [], [], []
    skip = set()
    if unwrap:
        for match in _WRAP.finditer(text):
            skip.update(range(*match.span()))
    for index, ch in enumerate(text):
        if index in skip or ch in "\u00ad\u200b\ufeff":
            continue
        units = unicodedata.normalize("NFKC", ch.translate(_PUNCT))
        for unit in units.casefold() if fold else units:
            if unit.isspace():
                if chars and chars[-1] == " ":
                    ends[-1] = index + 1
                    continue
                unit = " "
            chars.append(unit)
            starts.append(index)
            ends.append(index + 1)
    return "".join(chars), starts, ends


def _find_all_positions(haystack: str, needle: str) -> list[int]:
    positions: list[int] = []
    idx = haystack.find(needle)
    while idx >= 0:
        positions.append(idx)
        idx = haystack.find(needle, idx + 1)
    return positions


def _disambiguate_with_section_hint(
    snapshot: str,
    candidate_spans: list[tuple[int, int]],
    section_hint: str | None,
) -> tuple[int, int] | None:
    """
    Resolve multiple candidate quote spans only when `section_hint` matches a
    sub-section heading whose bounded block (up to the next blank-line section
    boundary or next heading) contains strictly one candidate occurrence.
    Never disambiguates using a top-level document title that governs all copies.
    """
    if not section_hint or not section_hint.strip() or len(candidate_spans) < 2:
        return None
    lower_snap = snapshot.casefold()
    hint_clean = " ".join(section_hint.split()).casefold()
    hint_positions = _find_all_positions(lower_snap, hint_clean)
    if not hint_positions:
        for sep in (" - ", " — ", " – ", ": "):
            if sep in hint_clean:
                tail = hint_clean.rsplit(sep, 1)[-1].strip()
                if len(tail) >= 3:
                    hint_positions = _find_all_positions(lower_snap, tail)
                    if hint_positions:
                        break
    if not hint_positions:
        return None

    # Only allow disambiguation against a specific sub-section: find candidates
    # inside the immediate paragraph/section block [hint_pos, next_double_newline)
    # (or when strictly one candidate follows hint_pos and earlier candidates precede it).
    in_section: list[tuple[int, int]] = []
    for hint_pos in hint_positions:
        # Find the end of the line containing hint_pos
        line_end = snapshot.find("\n", hint_pos)
        block_start = hint_pos if line_end == -1 else hint_pos
        # Section ends at the next double newline following content after the heading line
        search_from = (line_end + 1) if line_end != -1 else hint_pos + len(hint_clean)
        while search_from < len(snapshot) and snapshot[search_from] == "\n":
            search_from += 1
        next_break = snapshot.find("\n\n", search_from)
        block_end = len(snapshot) if next_break == -1 else next_break
        matches_in_block = [span for span in candidate_spans if block_start <= span[0] < block_end]
        if len(matches_in_block) == 1:
            in_section.append(matches_in_block[0])

    unique_in_section = list(dict.fromkeys(in_section))
    if len(unique_in_section) == 1:
        # Ensure we didn't merely match a top-of-document title on line 1 when all
        # candidates appear below it: either at least one candidate precedes the matched
        # hint OR the matched hint is not on the very first line of the snapshot.
        chosen = unique_in_section[0]
        governing_hints = [p for p in hint_positions if p <= chosen[0]]
        if governing_hints:
            prefix_lines = [
                ln.strip()
                for ln in snapshot[: governing_hints[-1]].splitlines()
                if ln.strip() and not ln.strip().startswith("<<<SOURCE_DOC ")
            ]
            if any(span[0] < governing_hints[-1] for span in candidate_spans) or bool(prefix_lines):
                return chosen
    return None


def locate_excerpt(
    snapshot: str,
    excerpt: str | None,
    *,
    context_chars: int = 160,
    fuzzy_cutoff: float = 88.0,
    section_hint: str | None = None,
) -> dict[str, Any]:
    def result(status, kind=None, score=None, start=None, end=None, warning=None):
        return {
            "status": status,
            "match_type": kind,
            "score": score,
            "start": start,
            "end": end,
            "matched_text": snapshot[start:end] if start is not None else None,
            "context": snapshot[max(0, start - context_chars) : end + context_chars]
            if start is not None
            else None,
            "warnings": [warning] if warning else [],
        }

    if not excerpt or not excerpt.strip():
        return result("missing_excerpt")
    exact_positions = _find_all_positions(snapshot, excerpt)
    if exact_positions:
        if len(exact_positions) == 1:
            start = exact_positions[0]
            return result("located", "exact", 100.0, start, start + len(excerpt))
        spans = [(pos, pos + len(excerpt)) for pos in exact_positions]
        chosen = _disambiguate_with_section_hint(snapshot, spans, section_hint)
        if chosen is not None:
            return result(
                "located",
                "exact",
                100.0,
                chosen[0],
                chosen[1],
                warning="disambiguated_by_section_hint",
            )
        return result("ambiguous_match", "exact", 100.0, warning="multiple_occurrences")
    for fold in (False, True):
        for unwrap in (False, True):
            hay, starts, ends = normalize_with_offsets(snapshot, unwrap=unwrap, fold=fold)
            needle = normalize_with_offsets(excerpt, unwrap=unwrap, fold=fold)[0].strip()
            if not needle:
                return result("not_found")
            norm_positions = _find_all_positions(hay, needle)
            if norm_positions:
                if len(norm_positions) == 1:
                    pos = norm_positions[0]
                    return result(
                        "located",
                        "normalized_exact",
                        100.0,
                        starts[pos],
                        ends[pos + len(needle) - 1],
                    )
                spans = [(starts[p], ends[p + len(needle) - 1]) for p in norm_positions]
                chosen = _disambiguate_with_section_hint(snapshot, spans, section_hint)
                if chosen is not None:
                    return result(
                        "located",
                        "normalized_exact",
                        100.0,
                        chosen[0],
                        chosen[1],
                        warning="disambiguated_by_section_hint",
                    )
                return result(
                    "ambiguous_match", "normalized_exact", 100.0, warning="multiple_occurrences"
                )

    def align(text, cutoff):
        hit = partial_ratio_alignment(needle, text, processor=None, score_cutoff=cutoff)
        if (
            hit
            and hit.dest_end > hit.dest_start
            and hit.src_end - hit.src_start >= 0.85 * len(needle)
        ):
            return hit
        return None

    # Preserve a hyphen explicitly supplied in the quote during fuzzy alignment.
    if "-" in needle:
        hay, starts, ends = normalize_with_offsets(snapshot, fold=True)
    hit = align(hay, fuzzy_cutoff)
    if not hit:
        return result("not_found")
    left, right = hit.dest_start, hit.dest_end
    score = round(hit.score, 2)
    while left and hay[left - 1].isalnum() and hay[left].isalnum():
        left -= 1
    while right < len(hay) and hay[right - 1].isalnum() and hay[right].isalnum():
        right += 1

    def numbers(text):
        return {token.replace(",", "") for token in _NUMBER.findall(text)}

    if numbers(needle) != numbers(hay[left:right]):
        return result("not_found", score=score, warning="numeric_mismatch")
    cutoff = max(fuzzy_cutoff, hit.score - 2)
    if align(hay[: hit.dest_start], cutoff) or align(hay[hit.dest_end :], cutoff):
        return result("ambiguous_match", "fuzzy", score, warning="multiple_occurrences")
    return result("located", "fuzzy", score, starts[left], ends[right - 1])
