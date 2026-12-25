"""Idempotent application reassessment after profile or approved-version changes."""

from __future__ import annotations

import json
import logging
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import AsyncSessionLocal
from app.domain.applications_interviews.models import Application, ApplicationStage, ApplicationTask
from app.domain.audit_notifications.models import AuditLog, Notification
from app.domain.eligibility_impact.engine import evaluate_requirements
from app.domain.eligibility_impact.models import Requirement
from app.domain.eligibility_impact.registry import ProfileView, RequirementView
from app.domain.extraction_review.models import RequiredDocument
from app.domain.profile_preparation.models import StudentProfile
from app.domain.scholarship_discovery.models import Scholarship, ScholarshipVersion, VersionStatus
from app.repositories.audit_repository import audit_log_repository
from app.services.eligibility_service import compare_profiles
from app.services.email_notification_service import enqueue_scholarship_update_email
from app.services.reminder_service import suppress_pending_deadline_reminders

logger = logging.getLogger(__name__)
REASSESSMENT_NOTIFICATION_TYPE = "scholarship_reassessment"


async def reassess_after_profile_change(
    db: AsyncSession,
    *,
    user_id: str,
    proposal_id: str,
    before_profile: ProfileView,
    after_profile: ProfileView,
    now: datetime | None = None,
) -> tuple[Any, int]:
    impact = await compare_profiles(
        db,
        user_id=user_id,
        before_profile=before_profile,
        after_profile=after_profile,
        scope="saved",
        is_simulation=False,
        now=now,
        result_limit=100,
    )
    changed_by_scholarship = {item.scholarship_id: item for item in impact.items if item.changed}
    if not changed_by_scholarship:
        return impact, 0
    apps = list(
        (
            await db.scalars(
                select(Application).where(
                    Application.student_id == user_id,
                    Application.stage != ApplicationStage.WITHDRAWN.value,
                    Application.scholarship_id.in_(changed_by_scholarship),
                )
            )
        ).all()
    )
    created = 0
    task_key = f"reassess:profile:{proposal_id}"
    for app in apps:
        existing = await db.scalar(
            select(ApplicationTask.id).where(
                ApplicationTask.application_id == app.id,
                ApplicationTask.task_key == task_key,
            )
        )
        if existing:
            continue
        item = changed_by_scholarship[app.scholarship_id]
        changes = "; ".join(
            f"{change.requirement_id}: "
            f"{change.state_before.value if change.state_before else 'new'} → "
            f"{change.state_after.value if change.state_after else 'removed'}"
            for change in item.changed_requirements
        )
        if not changes:
            changes = (
                f"Overall result changed from {item.before.overall_result.value} "
                f"to {item.after.overall_result.value}."
            )
        db.add(
            ApplicationTask(
                id=f"task_{uuid.uuid4().hex[:16]}",
                application_id=app.id,
                title="Review updated scholarship eligibility",
                description=f"Your confirmed profile change affected eligibility: {changes}",
                task_key=task_key,
                is_completed=False,
            )
        )
        created += 1
    await db.flush()
    return impact, created


def diff_versions(
    old: ScholarshipVersion | None,
    new: ScholarshipVersion,
    old_requirements: list[Requirement],
    new_requirements: list[Requirement],
    old_documents: list[RequiredDocument],
    new_documents: list[RequiredDocument],
) -> list[str]:
    """Describe relevant requirement, deadline, and required-document changes."""

    changes: list[str] = []
    if old is None:
        return changes
    old_by_key = {_requirement_key(req): req for req in old_requirements}
    new_by_key = {_requirement_key(req): req for req in new_requirements}
    for key in sorted(new_by_key.keys() - old_by_key.keys()):
        req = new_by_key[key]
        changes.append(f"Requirement added: {req.source_excerpt or req.type}.")
    for key in sorted(old_by_key.keys() - new_by_key.keys()):
        req = old_by_key[key]
        changes.append(f"Requirement removed: {req.source_excerpt or req.type}.")
    for key in sorted(old_by_key.keys() & new_by_key.keys()):
        old_excerpt = old_by_key[key].source_excerpt
        new_excerpt = new_by_key[key].source_excerpt
        if old_excerpt != new_excerpt:
            changes.append(f"Requirement wording changed: {new_excerpt or new_by_key[key].type}.")
    if old.deadline != new.deadline:
        changes.append(f"Application deadline changed to {new.deadline or 'unknown'}.")
    if (old.field_restrictions or None) != (new.field_restrictions or None):
        changes.append("Field-of-study restrictions changed.")

    old_docs = {doc.name: doc for doc in old_documents}
    new_docs = {doc.name: doc for doc in new_documents}
    for name in sorted(new_docs.keys() - old_docs.keys()):
        changes.append(f"Required document added: {name}.")
    for name in sorted(old_docs.keys() - new_docs.keys()):
        changes.append(f"Required document removed: {name}.")
    return changes


def _published_versions():
    """Retiring a publication does not cancel its outstanding applicant updates."""
    return or_(
        ScholarshipVersion.status == VersionStatus.APPROVED.value,
        and_(
            ScholarshipVersion.status == VersionStatus.ARCHIVED.value,
            ScholarshipVersion.approved_at.is_not(None),
        ),
    )


async def _publication_baseline(db: AsyncSession, version: ScholarshipVersion):
    changes = await db.scalar(
        select(AuditLog.changes)
        .where(
            AuditLog.entity_type == "scholarship_version",
            AuditLog.entity_id == version.id,
            AuditLog.action == "review_approve",
        )
        .order_by(AuditLog.timestamp.desc())
        .limit(1)
    )
    if changes and "previous_live_version_id" in changes:
        previous_id = changes["previous_live_version_id"]
        return await db.get(ScholarshipVersion, previous_id) if previous_id else None

    # Legacy approvals have no snapshot. Prefer recorded supersessions over guessing
    # from archived parents, which may have been manually retired before publication.
    superseded = (changes or {}).get("superseded_version_ids") or []
    effective_ts = func.coalesce(ScholarshipVersion.approved_at, ScholarshipVersion.created_at)
    return await db.scalar(
        select(ScholarshipVersion)
        .where(
            ScholarshipVersion.scholarship_id == version.scholarship_id,
            ScholarshipVersion.id != version.id,
            or_(
                ScholarshipVersion.id.in_(superseded),
                and_(
                    ScholarshipVersion.status == VersionStatus.APPROVED.value,
                    effective_ts < (version.approved_at or version.created_at),
                ),
            ),
        )
        .order_by(effective_ts.desc(), ScholarshipVersion.version_number.desc())
        .limit(1)
    )


async def reassess_after_publish(
    db: AsyncSession,
    *,
    scholarship_id: str,
    new_version_id: str,
    now: datetime | None = None,
) -> bool:
    """Reassess saved applicants after human approval; return false when repair is needed."""

    at = now or datetime.now(UTC)
    existing_marker = await db.scalar(
        select(AuditLog.id).where(
            AuditLog.action == "version_reassessed",
            AuditLog.entity_type == "scholarship_version",
            AuditLog.entity_id == new_version_id,
        )
    )
    if existing_marker is not None:
        return True
    new = await db.get(ScholarshipVersion, new_version_id)
    if new is None or new.scholarship_id != scholarship_id:
        return True
    if new.status != VersionStatus.APPROVED.value and not (
        new.status == VersionStatus.ARCHIVED.value and new.approved_at is not None
    ):
        return True
    scholarship = await db.get(Scholarship, scholarship_id)
    old = await _publication_baseline(db, new)
    version_ids = [version.id for version in (old, new) if version is not None]
    reqs_by_version: dict[str, list[Requirement]] = defaultdict(list)
    docs_by_version: dict[str, list[RequiredDocument]] = defaultdict(list)
    if version_ids:
        req_rows = await db.scalars(
            select(Requirement).where(Requirement.scholarship_version_id.in_(version_ids))
        )
        for row in req_rows.all():
            reqs_by_version[row.scholarship_version_id].append(row)
        doc_rows = await db.scalars(
            select(RequiredDocument).where(RequiredDocument.scholarship_version_id.in_(version_ids))
        )
        for row in doc_rows.all():
            docs_by_version[row.scholarship_version_id].append(row)

    global_changes = diff_versions(
        old,
        new,
        reqs_by_version[old.id] if old else [],
        reqs_by_version[new.id],
        docs_by_version[old.id] if old else [],
        docs_by_version[new.id],
    )
    apps = list(
        (
            await db.scalars(
                select(Application).where(
                    Application.scholarship_id == scholarship_id,
                    Application.stage != ApplicationStage.WITHDRAWN.value,
                )
            )
        ).all()
    )
    profiles = {}
    user_ids = list({app.student_id for app in apps})
    if user_ids:
        profile_rows = await db.scalars(
            select(StudentProfile).where(StudentProfile.user_id.in_(user_ids))
        )
        profiles = {profile.user_id: profile for profile in profile_rows.all()}

    failures = False
    grouped_apps: dict[str, list[Application]] = defaultdict(list)
    for app in apps:
        grouped_apps[app.student_id].append(app)

    for user_id, user_apps in grouped_apps.items():
        try:
            async with db.begin_nested():
                profile = profiles.get(user_id)
                student_changes = list(global_changes)
                if profile is not None and old is not None:
                    old_result = _evaluate_version(
                        ProfileView.from_profile(profile),
                        reqs_by_version[old.id],
                        field_restrictions=old.field_restrictions,
                    )
                    new_result = _evaluate_version(
                        ProfileView.from_profile(profile),
                        reqs_by_version[new.id],
                        field_restrictions=new.field_restrictions,
                    )
                    if old_result[0] != new_result[0] or old_result[1] != new_result[1]:
                        student_changes.append(
                            "Your recorded eligibility changed from "
                            f"{old_result[0]} to {new_result[0]}."
                        )
                if not student_changes:
                    continue

                reference = f"/scholarships/{scholarship_id}?version={new_version_id}"
                notification = await db.scalar(
                    select(Notification).where(
                        Notification.user_id == user_id,
                        Notification.notification_type == REASSESSMENT_NOTIFICATION_TYPE,
                        Notification.reference_url == reference,
                    )
                )
                if notification is None:
                    db.add(
                        Notification(
                            id=f"notif_{uuid.uuid4().hex[:16]}",
                            user_id=user_id,
                            title="Scholarship requirements updated",
                            content="; ".join(student_changes),
                            notification_type=REASSESSMENT_NOTIFICATION_TYPE,
                            reference_url=reference,
                        )
                    )
                    if (
                        scholarship is not None
                        and not scholarship.is_demo
                        and scholarship.status != "demo"
                    ):
                        await enqueue_scholarship_update_email(
                            db,
                            user_id=user_id,
                            scholarship_id=scholarship_id,
                            scholarship_title=new.title or scholarship.title,
                            provider=scholarship.provider,
                            official_portal_url=scholarship.official_portal_url,
                            new_version_id=new_version_id,
                            changes=student_changes,
                        )
                task_key = f"reassess:version:{new_version_id}"
                deadline_changed = old is not None and old.deadline != new.deadline
                published_cutoff = new.approved_at or new.created_at
                for app in user_apps:
                    existing = await db.scalar(
                        select(ApplicationTask.id).where(
                            ApplicationTask.application_id == app.id,
                            ApplicationTask.task_key == task_key,
                        )
                    )
                    if existing is None:
                        if deadline_changed:
                            await suppress_pending_deadline_reminders(
                                db,
                                application_id=app.id,
                                user_id=user_id,
                                reason="deadline_changed",
                                created_at_cutoff=published_cutoff,
                            )
                        db.add(
                            ApplicationTask(
                                id=f"task_{uuid.uuid4().hex[:16]}",
                                application_id=app.id,
                                title="Review updated scholarship requirements",
                                description="; ".join(student_changes),
                                task_key=task_key,
                                is_completed=False,
                            )
                        )
                await db.flush()
        except Exception:
            failures = True
            logger.exception(
                "Scholarship reassessment failed for student_id=%s version_id=%s",
                user_id,
                new_version_id,
            )

    if not failures:
        await audit_log_repository.record_event(
            db,
            actor_id=None,
            action="version_reassessed",
            entity_type="scholarship_version",
            entity_id=new_version_id,
            changes={"scholarship_id": scholarship_id, "version_id": new_version_id},
            timestamp=at,
            commit=False,
        )
    await db.commit()
    return not failures


async def reconcile_unreassessed_versions_job(
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    limit: int = 100,
) -> list[str]:
    """Repair incomplete reassessments, including those for retired publications."""

    async with session_factory() as db:
        versions = list(
            (
                await db.scalars(
                    select(ScholarshipVersion)
                    .outerjoin(
                        AuditLog,
                        (AuditLog.entity_type == "scholarship_version")
                        & (AuditLog.entity_id == ScholarshipVersion.id)
                        & (AuditLog.action == "version_reassessed"),
                    )
                    .where(
                        _published_versions(),
                        AuditLog.id.is_(None),
                    )
                    .order_by(ScholarshipVersion.created_at, ScholarshipVersion.id)
                    .limit(limit)
                )
            ).all()
        )
        version_pairs = [(version.id, version.scholarship_id) for version in versions]
    completed: list[str] = []
    for version_id, scholarship_id in version_pairs:
        async with session_factory() as db:
            if await reassess_after_publish(
                db, scholarship_id=scholarship_id, new_version_id=version_id
            ):
                completed.append(version_id)
    return completed


def _requirement_key(req: Requirement) -> tuple[str, str, str, bool]:
    return (
        req.type,
        req.operator,
        json.dumps(req.value, sort_keys=True, separators=(",", ":"), default=str),
        req.is_mandatory,
    )


def _evaluate_version(
    profile: ProfileView,
    requirements: list[Requirement],
    *,
    field_restrictions: dict[str, Any] | None = None,
) -> tuple[str, Counter[tuple[tuple[str, str, str, bool], str]]]:
    overall, evaluations, _, _ = evaluate_requirements(
        profile,
        [RequirementView.model_validate(requirement) for requirement in requirements],
        field_restrictions=field_restrictions,
    )
    reqs_by_id = {requirement.id: requirement for requirement in requirements}
    states: Counter[tuple[tuple[str, str, str, bool], str]] = Counter()
    for evaluation in evaluations:
        req = reqs_by_id.get(evaluation.requirement_id)
        if req is not None:
            key = _requirement_key(req)
        else:
            key = (
                evaluation.criterion_name,
                evaluation.operator or "not_in",
                json.dumps(
                    evaluation.required_value, sort_keys=True, separators=(",", ":"), default=str
                ),
                evaluation.is_mandatory,
            )
        states[(key, evaluation.state.value)] += 1
    return overall.value, states
