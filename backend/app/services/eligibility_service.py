"""Database loading and batch orchestration for deterministic eligibility evaluation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.applications_interviews.models import Application, ApplicationStage
from app.domain.eligibility_impact.engine import evaluate_requirements
from app.domain.eligibility_impact.models import Requirement
from app.domain.eligibility_impact.registry import ProfileView, RequirementView
from app.domain.eligibility_impact.schemas import (
    EligibilityEvaluationBatch,
    EligibilityEvaluationResult,
    EligibilityImpactItem,
    EligibilityWhatIfRequest,
    EligibilityWhatIfResponse,
    RequirementImpactChange,
)
from app.domain.eligibility_impact.whatif import apply_overrides
from app.domain.profile_preparation.models import StudentProfile
from app.domain.scholarship_discovery.models import Scholarship, ScholarshipVersion, VersionStatus
from app.domain.shared_enums import OverallEligibility, UnresolvedReason

EligibilityScope = Literal["saved", "all"]
WHAT_IF_SCOPE_LIMIT = 100
WHAT_IF_RESULT_LIMIT = 10


@dataclass(frozen=True)
class ScholarshipContext:
    scholarship_id: str
    scholarship_title: str
    scholarship_status: str
    freshness: str
    last_verified_at: datetime | None
    deadline: datetime | None
    version_id: str | None
    requirements: tuple[RequirementView, ...]


async def get_profile_view(db: AsyncSession, user_id: str) -> ProfileView | None:
    profile = await db.scalar(select(StudentProfile).where(StudentProfile.user_id == user_id))
    if profile is None:
        return None
    return ProfileView.from_profile(profile)


async def load_scholarship_contexts(
    db: AsyncSession, scholarship_ids: list[str]
) -> dict[str, ScholarshipContext]:
    """Load all scholarship data in three batched queries, independent of batch size."""

    ids = list(dict.fromkeys(scholarship_ids))
    if not ids:
        return {}

    scholarships = list(
        (
            await db.scalars(select(Scholarship).where(Scholarship.id.in_(ids)))
        ).all()
    )
    scholarship_by_id = {row.id: row for row in scholarships}
    versions = list(
        (
            await db.scalars(
                select(ScholarshipVersion)
                .where(
                    ScholarshipVersion.scholarship_id.in_(scholarship_by_id),
                    ScholarshipVersion.status == VersionStatus.APPROVED.value,
                )
                .order_by(
                    ScholarshipVersion.scholarship_id,
                    ScholarshipVersion.version_number.desc(),
                    ScholarshipVersion.created_at.desc(),
                    ScholarshipVersion.id.desc(),
                )
            )
        ).all()
    )
    latest_version: dict[str, ScholarshipVersion] = {}
    for version in versions:
        latest_version.setdefault(version.scholarship_id, version)

    version_ids = [version.id for version in latest_version.values()]
    requirements_by_version: dict[str, list[RequirementView]] = {id_: [] for id_ in version_ids}
    if version_ids:
        requirement_rows = await db.scalars(
            select(Requirement)
            .where(Requirement.scholarship_version_id.in_(version_ids))
            .order_by(Requirement.scholarship_version_id, Requirement.id)
        )
        for row in requirement_rows.all():
            requirements_by_version[row.scholarship_version_id].append(
                RequirementView.model_validate(row)
            )

    contexts: dict[str, ScholarshipContext] = {}
    for scholarship_id in ids:
        scholarship = scholarship_by_id.get(scholarship_id)
        if scholarship is None:
            continue
        version = latest_version.get(scholarship_id)
        contexts[scholarship_id] = ScholarshipContext(
            scholarship_id=scholarship.id,
            scholarship_title=version.title if version else scholarship.title,
            scholarship_status=scholarship.status,
            freshness=scholarship.freshness,
            last_verified_at=scholarship.last_verified_at,
            deadline=(version.deadline or scholarship.deadline)
            if version
            else scholarship.deadline,
            version_id=version.id if version else None,
            requirements=tuple(requirements_by_version.get(version.id, [])) if version else (),
        )
    return contexts


def evaluate_context(
    context: ScholarshipContext,
    profile: ProfileView,
    user_id: str,
    *,
    is_simulation: bool = False,
) -> EligibilityEvaluationResult:
    """Purely evaluate an already-loaded scholarship context against a profile view."""

    overall, evaluations, overall_reason, overall_reason_code = evaluate_requirements(
        profile, context.requirements
    )
    if context.version_id is None:
        overall = OverallEligibility.NEEDS_CLARIFICATION
        overall_reason = "No approved requirements are published for this scholarship."
        overall_reason_code = UnresolvedReason.NO_REQUIREMENTS
    return EligibilityEvaluationResult(
        scholarship_id=context.scholarship_id,
        student_id=user_id,
        scholarship_title=context.scholarship_title,
        version_id=context.version_id,
        overall_result=overall,
        evaluations=evaluations,
        is_simulation=is_simulation,
        evaluated_at=datetime.now(UTC),
        freshness=context.freshness,
        scholarship_status=context.scholarship_status,
        last_verified_at=context.last_verified_at,
        deadline=context.deadline,
        overall_reason=overall_reason,
        overall_reason_code=overall_reason_code,
    )


async def evaluate_scholarship(
    db: AsyncSession,
    *,
    user_id: str,
    profile: ProfileView,
    scholarship_id: str,
) -> EligibilityEvaluationResult | None:
    """Single-scholarship wrapper around the shared batched loader and pure evaluator."""

    contexts = await load_scholarship_contexts(db, [scholarship_id])
    context = contexts.get(scholarship_id)
    if context is None:
        return None
    return evaluate_context(context, profile, user_id)


async def evaluate_many(
    db: AsyncSession,
    user_id: str,
    profile: ProfileView,
    scope: EligibilityScope,
    limit: int = 100,
) -> EligibilityEvaluationBatch:
    """Evaluate saved or published scholarships with bounded, batched database reads."""

    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    ids, source_truncated = await _resolve_scope_ids(db, user_id, scope, limit)
    contexts = await load_scholarship_contexts(db, ids)
    results = [evaluate_context(contexts[id_], profile, user_id) for id_ in ids if id_ in contexts]
    at = datetime.now(UTC)
    results.sort(key=lambda item: _evaluation_sort_key(item, at))
    return EligibilityEvaluationBatch(
        scope=scope,
        items=results[:limit],
        evaluated_count=len(results),
        truncated=source_truncated or len(results) > limit,
    )


async def what_if(
    db: AsyncSession,
    *,
    user_id: str,
    profile: ProfileView,
    request: EligibilityWhatIfRequest,
    now: datetime | None = None,
) -> EligibilityWhatIfResponse:
    """Evaluate before and after using one immutable set of scholarship contexts."""

    if request.scope == "named":
        scholarship_ids = request.scholarship_ids
        source_truncated = False
    else:
        scholarship_ids, source_truncated = await _resolve_scope_ids(
            db, user_id, request.scope, WHAT_IF_SCOPE_LIMIT
        )

    contexts = await load_scholarship_contexts(db, scholarship_ids)
    if len(contexts) != len(set(scholarship_ids)):
        raise LookupError("Scholarship not found")

    simulated = apply_overrides(profile, request.overrides)
    items: list[EligibilityImpactItem] = []
    for scholarship_id in scholarship_ids:
        context = contexts[scholarship_id]
        before = evaluate_context(context, profile, user_id)
        after = evaluate_context(context, simulated, user_id, is_simulation=True)
        changes = _changed_requirements(before, after)
        changed = before.overall_result != after.overall_result or bool(changes)
        if changed or request.scope == "named":
            items.append(
                EligibilityImpactItem(
                    scholarship_id=scholarship_id,
                    scholarship_title=context.scholarship_title,
                    before=before,
                    after=after,
                    changed_requirements=changes,
                    changed=changed,
                )
            )

    at = now or datetime.now(UTC)
    items.sort(key=lambda item: _impact_sort_key(item, at))
    result_truncated = len(items) > WHAT_IF_RESULT_LIMIT
    return EligibilityWhatIfResponse(
        scope=request.scope,
        items=items[:WHAT_IF_RESULT_LIMIT],
        evaluated_count=len(scholarship_ids),
        truncated=source_truncated or result_truncated,
    )


async def _resolve_scope_ids(
    db: AsyncSession,
    user_id: str,
    scope: EligibilityScope,
    limit: int,
) -> tuple[list[str], bool]:
    if scope == "saved":
        stmt = (
            select(Application.scholarship_id)
            .join(Scholarship, Scholarship.id == Application.scholarship_id)
            .where(
                Application.student_id == user_id,
                Application.stage != ApplicationStage.WITHDRAWN.value,
            )
            .distinct()
            .order_by(Application.scholarship_id)
            .limit(limit + 1)
        )
    else:
        stmt = (
            select(Scholarship.id)
            .join(ScholarshipVersion, ScholarshipVersion.scholarship_id == Scholarship.id)
            .where(
                Scholarship.status != "demo",
                ScholarshipVersion.status == VersionStatus.APPROVED.value,
            )
            .distinct()
            .order_by(Scholarship.id)
            .limit(limit + 1)
        )
    ids = list((await db.scalars(stmt)).all())
    return ids[:limit], len(ids) > limit


def _changed_requirements(
    before: EligibilityEvaluationResult, after: EligibilityEvaluationResult
) -> list[RequirementImpactChange]:
    previous = {item.requirement_id: item for item in before.evaluations}
    current = {item.requirement_id: item for item in after.evaluations}
    changes: list[RequirementImpactChange] = []
    for requirement_id in sorted(previous.keys() | current.keys()):
        old = previous.get(requirement_id)
        new = current.get(requirement_id)
        if old and new and old.state == new.state and old.student_value == new.student_value:
            continue
        changes.append(
            RequirementImpactChange(
                requirement_id=requirement_id,
                state_before=old.state if old else None,
                state_after=new.state if new else None,
                student_value_before=old.student_value if old else None,
                student_value_after=new.student_value if new else None,
            )
        )
    return changes


def _impact_sort_key(item: EligibilityImpactItem, now: datetime) -> tuple[object, ...]:
    before_rank = _verdict_rank(item.before.overall_result)
    after_rank = _verdict_rank(item.after.overall_result)
    if after_rank > before_rank:
        category = 0  # regression
    elif after_rank < before_rank:
        category = 1  # improvement
    else:
        category = 2  # requirement-level change without a verdict change
    deadline_key = _deadline_sort_key(item.after.deadline, now)
    title = (item.scholarship_title or "").casefold()
    return category, *deadline_key, title, item.scholarship_id


def _evaluation_sort_key(
    item: EligibilityEvaluationResult, now: datetime
) -> tuple[object, ...]:
    return (
        -_verdict_rank(item.overall_result),
        *_deadline_sort_key(item.deadline, now),
        (item.scholarship_title or "").casefold(),
        item.scholarship_id,
    )


def _verdict_rank(result: OverallEligibility) -> int:
    return {
        OverallEligibility.MEETS_REQUIREMENTS: 0,
        OverallEligibility.NEEDS_CLARIFICATION: 1,
        OverallEligibility.DOES_NOT_MEET: 2,
    }[result]


def _deadline_sort_key(
    deadline: datetime | None, now: datetime
) -> tuple[int, datetime]:
    if deadline is None:
        return 1, datetime.max.replace(tzinfo=UTC)
    normalized_deadline = _as_utc(deadline)
    if normalized_deadline < _as_utc(now):
        return 1, datetime.max.replace(tzinfo=UTC)
    return 0, normalized_deadline


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
