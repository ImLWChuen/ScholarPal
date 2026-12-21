from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BACKEND_DIR
from app.domain.scholarship_discovery.models import (
    Scholarship,
    published_scholarship_filter,
)

ALIAS_PATH = BACKEND_DIR / "app" / "knowledge" / "aliases.yaml"


@dataclass(frozen=True)
class ScholarshipMatch:
    scholarship: Scholarship | None
    options: list[Scholarship]
    ambiguous: bool


def _normalize(value: str) -> str:
    return " ".join(re.sub(r"[^\w ]", " ", value.casefold()).split())


@lru_cache(maxsize=1)
def _aliases() -> dict[str, list[str]]:
    return yaml.safe_load(ALIAS_PATH.read_text(encoding="utf-8")) or {}


def standalone_name(message: str) -> str | None:
    name = re.sub(
        r"^(?:what about|how about|bagaimana dengan|macam mana dengan) ", "", _normalize(message)
    )
    if name == "yayasan" or any(
        name == _normalize(alias)
        for group, values in _aliases().items()
        for alias in [group, *(values or [])]
    ):
        return name
    return None


def mentioned_names(message: str) -> list[str]:
    """Keep whole aliases, preferring 'JPA PPN' over its two component tokens."""
    names = {
        _normalize(alias)
        for group, values in _aliases().items()
        for alias in [group, *(values or [])]
    }
    names.add("yayasan")
    pattern = r"\b(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + r")\b"
    return list(dict.fromkeys(re.findall(pattern, _normalize(message))))


async def resolve_scholarship(db: AsyncSession, mentions: list[str]) -> ScholarshipMatch:
    if not mentions:
        return ScholarshipMatch(None, [], False)
    rows = list(
        (
            await db.scalars(
                select(Scholarship)
                .where(*published_scholarship_filter(include_demo=False))
                .order_by(Scholarship.id)
                .limit(100)
            )
        ).all()
    )
    if len(mentions) == 1 and _normalize(mentions[0]) == "yayasan":
        options = [
            row for row in rows if "yayasan" in _normalize(f"{row.title} {row.provider}").split()
        ]
        return ScholarshipMatch(None, options[:4], True)
    exact = [row for row in rows if _normalize(row.title) == _normalize(mentions[0])]
    if len(mentions) == 1 and len(exact) == 1:
        return ScholarshipMatch(exact[0], [], False)
    aliases = _aliases()
    scored: dict[str, tuple[float, Scholarship]] = {}
    for scholarship in rows:
        candidates = [scholarship.title, scholarship.provider]
        published_text = _normalize(f"{scholarship.title} {scholarship.provider}")
        known_groups: list[str] = []
        for group, values in aliases.items():
            known_names = [group, *(values or [])]
            if any(f" {_normalize(value)} " in f" {published_text} " for value in known_names):
                candidates.extend(known_names)
                known_groups.append(group)
        score = max(
            SequenceMatcher(None, _normalize(mention), _normalize(candidate)).ratio()
            for mention in mentions
            for candidate in candidates
        )
        for mention in mentions:
            normalized_mention = _normalize(mention)
            for group, values in aliases.items():
                if group not in known_groups:
                    continue
                if any(
                    f" {_normalize(alias)} " in f" {normalized_mention} "
                    for alias in [group, *(values or [])]
                ):
                    score = 1.0
        if score > 0:
            scored[scholarship.id] = (score, scholarship)
    ranked = sorted(scored.values(), key=lambda pair: (-pair[0], pair[1].title))
    if not ranked:
        return ScholarshipMatch(None, [], False)
    if ranked[0][0] >= 0.85 and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
        return ScholarshipMatch(ranked[0][1], [], False)
    return ScholarshipMatch(None, [item[1] for item in ranked[:4]], True)
