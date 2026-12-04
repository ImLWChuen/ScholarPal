from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BACKEND_DIR
from app.domain.scholarship_discovery.models import Scholarship, ScholarshipVersion, VersionStatus

ALIAS_PATH = BACKEND_DIR / "app" / "knowledge" / "aliases.yaml"


@dataclass(frozen=True)
class ScholarshipMatch:
    scholarship: Scholarship | None
    options: list[Scholarship]
    ambiguous: bool


def _normalize(value: str) -> str:
    return " ".join(re.sub(r"[^\w ]", " ", value.casefold()).split())


async def resolve_scholarship(db: AsyncSession, mentions: list[str]) -> ScholarshipMatch:
    if not mentions:
        return ScholarshipMatch(None, [], False)
    rows = list(
        (
            await db.scalars(
                select(Scholarship)
                .where(
                    Scholarship.is_demo.is_(False),
                    Scholarship.status != "demo",
                    Scholarship.versions.any(
                        ScholarshipVersion.status == VersionStatus.APPROVED.value
                    ),
                )
                .order_by(Scholarship.id)
                .limit(100)
            )
        ).all()
    )
    aliases = yaml.safe_load(ALIAS_PATH.read_text(encoding="utf-8")) or {}
    scored: dict[str, tuple[float, Scholarship]] = {}
    for scholarship in rows:
        candidates = [scholarship.title, scholarship.provider]
        published_text = _normalize(f"{scholarship.title} {scholarship.provider}")
        known_groups: list[str] = []
        for group, values in aliases.items():
            known_names = [group, *(values or [])]
            if any(_normalize(value) in published_text for value in known_names):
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
                    normalized_mention == _normalize(alias)
                    or _normalize(alias) in normalized_mention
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
