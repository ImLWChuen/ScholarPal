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


def locate_excerpt(
    snapshot: str, excerpt: str | None, *, context_chars: int = 160, fuzzy_cutoff: float = 88.0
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
    start = snapshot.find(excerpt)
    if start >= 0:
        if snapshot.find(excerpt, start + 1) >= 0:
            return result("ambiguous_match", "exact", 100.0, warning="multiple_occurrences")
        return result("located", "exact", 100.0, start, start + len(excerpt))
    for fold in (False, True):
        for unwrap in (False, True):
            hay, starts, ends = normalize_with_offsets(snapshot, unwrap=unwrap, fold=fold)
            needle = normalize_with_offsets(excerpt, unwrap=unwrap, fold=fold)[0].strip()
            if not needle:
                return result("not_found")
            pos = hay.find(needle)
            if pos >= 0:
                if hay.find(needle, pos + 1) >= 0:
                    return result(
                        "ambiguous_match", "normalized_exact", 100.0, warning="multiple_occurrences"
                    )
                return result(
                    "located", "normalized_exact", 100.0, starts[pos], ends[pos + len(needle) - 1]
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
