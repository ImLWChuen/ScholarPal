"""Database loading and batch orchestration for deterministic eligibility evaluation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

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
    EligibilityUnchangedItem,
    EligibilityWhatIfRequest,
    EligibilityWhatIfResponse,
    RequirementImpactChange,
)
from app.domain.eligibility_impact.whatif import apply_overrides
from app.domain.profile_preparation.models import StudentProfile
from app.domain.scholarship_discovery.models import (
    Scholarship,
    published_scholarship_filter,
)
from app.domain.shared_enums import OverallEligibility, UnresolvedReason
from app.services.deadline_status import compute_effective_deadline_status
from app.services.scholarship_catalogue import (
    load_latest_approved_versions,
    resolve_effective_title,
)

EligibilityScope = Literal["saved", "all"]
WHAT_IF_SCOPE_LIMIT = 100
WHAT_IF_RESULT_LIMIT = 10
WHAT_IF_UNCHANGED_LIMIT = 20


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
    field_restrictions: dict[str, Any] | None = None
    is_active_for_discovery: bool = True


@dataclass(frozen=True)
class VersionDrift:
    """A scholarship whose approved version changed since the student last saw a result."""

    scholarship_id: str
    previous_version_id: str | None
    current_version_id: str | None


async def get_profile_view(db: AsyncSession, user_id: str) -> ProfileView | None:
    profile = await db.scalar(select(StudentProfile).where(StudentProfile.user_id == user_id))
    if profile is None:
        return None
    return ProfileView.from_profile(profile)


async def load_scholarship_contexts(
    db: AsyncSession,
    scholarship_ids: list[str],
    *,
    now: datetime | None = None,
    published_only: bool = False,
) -> dict[str, ScholarshipContext]:
    """Load all scholarship data in three batched queries, independent of batch size.

    Nothing is cached between calls: every request reads the latest approved version, so a
    version approved after a crawler update is picked up on the very next evaluation.
    """

    ids = list(dict.fromkeys(scholarship_ids))
    if not ids:
        return {}

    sch_stmt = select(Scholarship).where(Scholarship.id.in_(ids))
    if published_only:
        sch_stmt = sch_stmt.where(*published_scholarship_filter(include_demo=False))
    scholarships = list((await db.scalars(sch_stmt)).all())
    scholarship_by_id = {row.id: row for row in scholarships}
    latest_version = await load_latest_approved_versions(db, list(scholarship_by_id))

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
        eff = compute_effective_deadline_status(scholarship, version, now=now)
        effective_status = (
            "closed" if eff.application_status.value == "closed" else scholarship.status
        )
        contexts[scholarship_id] = ScholarshipContext(
            scholarship_id=scholarship.id,
            scholarship_title=resolve_effective_title(scholarship, version) or scholarship.title,
            scholarship_status=effective_status,
            freshness=scholarship.freshness,
            last_verified_at=scholarship.last_verified_at,
            deadline=eff.deadline,
            version_id=version.id if version else None,
            requirements=tuple(requirements_by_version.get(version.id, [])) if version else (),
            field_restrictions=version.field_restrictions if version else None,
            is_active_for_discovery=eff.is_active_for_discovery,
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
        profile,
        context.requirements,
        field_restrictions=context.field_restrictions,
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
    published_only: bool = False,
) -> EligibilityEvaluationResult | None:
    """Single-scholarship wrapper around the shared batched loader and pure evaluator."""

    contexts = await load_scholarship_contexts(db, [scholarship_id], published_only=published_only)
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
    *,
    now: datetime | None = None,
    include_demo: bool = False,
    include_closed: bool = False,
) -> EligibilityEvaluationBatch:
    """Evaluate saved or published scholarships with bounded, batched database reads.

    Results are ordered best first (*Meets*, then *Needs clarification*, then *Does not meet*),
    then by soonest non-expired deadline. Pass ``now`` to make the ordering deterministic.
    For ``scope == "all"`` (discovery), closed/expired/historical/past-cycle scholarships are
    excluded unless ``include_closed=True``. For ``scope == "saved"``, saved items are always
    retained even if closed.
    """

    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    fetch_limit = limit if (scope == "saved" or include_closed) else min(max(limit * 3, 100), 500)
    ids, source_truncated = await _resolve_scope_ids(
        db, user_id, scope, fetch_limit, include_demo=include_demo
    )
    at = now or datetime.now(UTC)
    contexts = await load_scholarship_contexts(db, ids, now=at)
    results = [
        evaluate_context(contexts[id_], profile, user_id)
        for id_ in ids
        if id_ in contexts
        and (scope == "saved" or include_closed or contexts[id_].is_active_for_discovery)
    ]
    results.sort(key=lambda item: _evaluation_sort_key(item, at))
    return EligibilityEvaluationBatch(
        scope=scope,
        items=results[:limit],
        evaluated_count=len(results[:limit]),
        truncated=source_truncated or len(results) > limit,
    )


async def what_if(
    db: AsyncSession,
    *,
    user_id: str,
    profile: ProfileView,
    request: EligibilityWhatIfRequest,
    now: datetime | None = None,
    include_demo: bool = False,
    published_only: bool = False,
) -> EligibilityWhatIfResponse:
    """Evaluate before and after using one immutable set of scholarship contexts.

    For ``saved`` and ``all`` scopes, scholarships whose result does not change are not in
    ``items`` but are summarised in ``unchanged`` so a caller can still say "X is unaffected
    and remains Meets". ``evaluated_count == changed_count + unchanged_count`` for those scopes.
    """

    simulated = apply_overrides(profile, request.overrides)
    return await compare_profiles(
        db,
        user_id=user_id,
        before_profile=profile,
        after_profile=simulated,
        scope=request.scope,
        scholarship_ids=request.scholarship_ids if request.scope == "named" else None,
        is_simulation=True,
        now=now,
        include_demo=include_demo,
        published_only=published_only,
    )


async def compare_profiles(
    db: AsyncSession,
    *,
    user_id: str,
    before_profile: ProfileView,
    after_profile: ProfileView,
    scope: Literal["named", "saved", "all"],
    scholarship_ids: list[str] | None = None,
    is_simulation: bool,
    now: datetime | None = None,
    result_limit: int = WHAT_IF_RESULT_LIMIT,
    include_demo: bool = False,
    published_only: bool = False,
) -> EligibilityWhatIfResponse:
    """Compare two profile snapshots using the same loaded scholarship versions."""

    at = now or datetime.now(UTC)
    if scope == "named":
        scholarship_ids = scholarship_ids or []
        source_truncated = False
    else:
        scholarship_ids, source_truncated = await _resolve_scope_ids(
            db, user_id, scope, WHAT_IF_SCOPE_LIMIT, include_demo=include_demo
        )

    contexts = await load_scholarship_contexts(
        db,
        scholarship_ids,
        published_only=published_only and scope == "named",
    )
    if len(contexts) != len(set(scholarship_ids)):
        raise LookupError("Scholarship not found")

    items: list[EligibilityImpactItem] = []
    unchanged: list[EligibilityUnchangedItem] = []
    for scholarship_id in scholarship_ids:
        context = contexts[scholarship_id]
        before = evaluate_context(context, before_profile, user_id)
        after = evaluate_context(context, after_profile, user_id, is_simulation=is_simulation)
        changes = _changed_requirements(before, after)
        changed = before.overall_result != after.overall_result or bool(changes)
        if changed or scope == "named":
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
        else:
            unchanged.append(
                EligibilityUnchangedItem(
                    scholarship_id=scholarship_id,
                    scholarship_title=context.scholarship_title,
                    overall_result=before.overall_result,
                    version_id=before.version_id,
                    freshness=before.freshness,
                    scholarship_status=before.scholarship_status,
                    deadline=before.deadline,
                )
            )

    items.sort(key=lambda item: _impact_sort_key(item, at))
    unchanged.sort(key=lambda item: _unchanged_sort_key(item, at))
    return EligibilityWhatIfResponse(
        scope=scope,
        items=items[:result_limit],
        evaluated_count=len(scholarship_ids),
        truncated=source_truncated or len(items) > result_limit,
        changed_count=sum(1 for item in items if item.changed),
        unchanged=unchanged[:WHAT_IF_UNCHANGED_LIMIT],
        unchanged_count=len(unchanged),
        unchanged_truncated=len(unchanged) > WHAT_IF_UNCHANGED_LIMIT,
        evaluated_at=at,
    )


def detect_version_drift(
    previous_versions: Mapping[str, str | None],
    results: Iterable[EligibilityEvaluationResult],
) -> list[VersionDrift]:
    """Report scholarships whose approved version changed since a result was shown.

    The assistant keeps only ``{scholarship_id: version_id}`` for the cards it displayed (never
    the verdicts), re-evaluates on every turn, and uses this to say "this scholarship was updated
    since you last checked" instead of repeating a stale answer.
    """

    return [
        VersionDrift(
            scholarship_id=result.scholarship_id,
            previous_version_id=previous_versions[result.scholarship_id],
            current_version_id=result.version_id,
        )
        for result in results
        if result.scholarship_id in previous_versions
        and previous_versions[result.scholarship_id] != result.version_id
    ]


async def _resolve_scope_ids(
    db: AsyncSession,
    user_id: str,
    scope: EligibilityScope,
    limit: int,
    *,
    include_demo: bool = False,
) -> tuple[list[str], bool]:
    if scope == "saved":
        stmt = (
            select(Application.scholarship_id)
            .join(Scholarship, Scholarship.id == Application.scholarship_id)
            .where(
                Application.student_id == user_id,
                Application.stage != ApplicationStage.WITHDRAWN.value,
                *([] if include_demo else [Scholarship.is_demo.is_(False)]),
            )
            .distinct()
            .order_by(Application.scholarship_id)
            .limit(limit + 1)
        )
    else:
        stmt = (
            select(Scholarship.id)
            .where(*published_scholarship_filter(include_demo=include_demo))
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
        if old and new and old.state == new.state:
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


def _evaluation_sort_key(item: EligibilityEvaluationResult, now: datetime) -> tuple[object, ...]:
    """Best verdict first, then soonest non-expired deadline."""

    return (
        _verdict_rank(item.overall_result),
        *_deadline_sort_key(item.deadline, now),
        (item.scholarship_title or "").casefold(),
        item.scholarship_id,
    )


def _unchanged_sort_key(item: EligibilityUnchangedItem, now: datetime) -> tuple[object, ...]:
    return (
        _verdict_rank(item.overall_result),
        *_deadline_sort_key(item.deadline, now),
        (item.scholarship_title or "").casefold(),
        item.scholarship_id,
    )


def _verdict_rank(result: OverallEligibility) -> int:
    """Lower is better: Meets 0, Needs clarification 1, Does not meet 2."""

    return {
        OverallEligibility.MEETS_REQUIREMENTS: 0,
        OverallEligibility.NEEDS_CLARIFICATION: 1,
        OverallEligibility.DOES_NOT_MEET: 2,
    }[result]


def _deadline_sort_key(deadline: datetime | None, now: datetime) -> tuple[int, datetime]:
    if deadline is None:
        return 1, datetime.max.replace(tzinfo=UTC)
    normalized_deadline = _as_utc(deadline)
    if normalized_deadline < _as_utc(now):
        return 1, datetime.max.replace(tzinfo=UTC)
    return 0, normalized_deadline


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
