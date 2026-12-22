"""Durable profile-change proposals and their single confirmation write path."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.eligibility_impact.models import ProfileChangeProposal
from app.domain.eligibility_impact.registry import (
    ATTRIBUTE_REGISTRY,
    ProfileView,
    extract_spm_a_count,
)
from app.domain.eligibility_impact.schemas import (
    EligibilityWhatIfRequest,
    ProfileChangeCancelResponse,
    ProfileChangeConfirmResponse,
    ProfileChangeField,
    ProfileChangeProposalRead,
    ProfileChangeProposalResponse,
    SimulationOverrides,
)
from app.domain.eligibility_impact.whatif import explicit_spm_breakdown
from app.domain.profile_preparation.models import StudentProfile, User
from app.domain.profile_preparation.schemas import StudentProfileUpdate
from app.repositories import profile_repository
from app.repositories.audit_repository import audit_log_repository
from app.services.eligibility_service import what_if
from app.services.reassessment_service import reassess_after_profile_change

logger = logging.getLogger(__name__)
PROPOSAL_TTL = timedelta(minutes=15)
PROFILE_FIELDS = (
    "study_level",
    "education_level",
    "nationality",
    "citizenship",
    "state_of_origin",
    "field_of_study",
    "intended_field",
    "academic_results",
    "cgpa",
    "household_income",
)


class ProfileChangeError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _profile_fingerprint(profile: StudentProfile) -> str:
    view = ProfileView.from_profile(profile)
    payload = {
        "profile_id": profile.id,
        "values": {field: getattr(profile, field) for field in PROFILE_FIELDS},
        "supplementary_eligibility": {
            "spm_a_count": view.supplementary_spm_a_count,
            "spm_grade_breakdown": view.supplementary_spm_grade_breakdown,
            "age": view.age,
            "work_experience_years": view.work_experience_years,
        },
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _normalized_changes(overrides: SimulationOverrides) -> dict[str, Any]:
    return overrides.model_dump(exclude_unset=True)


def _get_profile_field_before(profile: StudentProfile, field: str) -> Any:
    if field == "spm_a_count":
        return extract_spm_a_count(profile.academic_results, profile.supplementary_data)
    return getattr(profile, field)


def _stored_changes(profile: StudentProfile, values: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        field: {"before": _get_profile_field_before(profile, field), "after": after}
        for field, after in values.items()
    }


def _field_changes(profile: StudentProfile, changes: dict[str, Any]) -> list[ProfileChangeField]:
    result: list[ProfileChangeField] = []
    for field, after in changes.items():
        if field == "intended_field":
            label, unit = "Intended field of study", None
        elif field == "spm_a_count":
            label, unit = "SPM A's", "As"
        else:
            spec = ATTRIBUTE_REGISTRY.get(field)
            label, unit = (
                (spec.label, spec.unit) if spec else (field.replace("_", " ").title(), None)
            )
        result.append(
            ProfileChangeField(
                field=field,
                label=label,
                unit=unit,
                before=_get_profile_field_before(profile, field),
                after=after,
            )
        )
    return result


def _merge_profile_update_payload(
    profile: StudentProfile, changes: dict[str, Any]
) -> dict[str, Any]:
    """Fold virtual `spm_a_count` override into `academic_results` for profile persistence."""
    payload = dict(changes)
    if "spm_a_count" in payload:
        spm_val = payload.pop("spm_a_count")
        if "academic_results" in payload:
            raw_override = payload["academic_results"]
            base_results = dict(raw_override) if isinstance(raw_override, dict) else {}
        else:
            base_results = (
                dict(profile.academic_results) if isinstance(profile.academic_results, dict) else {}
            )
        if spm_val is None:
            base_results.pop("spm_grade_breakdown", None)
            without_override = {
                k: v
                for k, v in base_results.items()
                if k not in {"spm_a_count", "spm_a_count_cleared"}
            }
            has_fallback = (
                extract_spm_a_count(
                    without_override,
                    profile.supplementary_data
                    if isinstance(profile.supplementary_data, dict)
                    else None,
                )
                is not None
            )
            if has_fallback:
                base_results["spm_a_count"] = None
                base_results["spm_a_count_cleared"] = True
            else:
                base_results.pop("spm_a_count", None)
                base_results.pop("spm_a_count_cleared", None)
        else:
            tiers = explicit_spm_breakdown(payload.get("academic_results"), spm_val)
            if tiers is None:
                base_results.pop("spm_grade_breakdown", None)
            else:
                base_results["spm_grade_breakdown"] = tiers
            base_results.pop("spm_a_count_cleared", None)
            base_results["spm_a_count"] = int(spm_val)
        payload["academic_results"] = base_results or None
    return payload


async def create_proposal(
    db: AsyncSession,
    *,
    user_id: str,
    overrides: SimulationOverrides,
    now: datetime | None = None,
    include_demo: bool = True,
) -> ProfileChangeProposalResponse:
    at = _as_utc(now or datetime.now(UTC))
    try:
        # Lock the owning user so concurrent proposal creation serializes on PostgreSQL.
        user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
        if user is None:
            raise ProfileChangeError(404, "user_not_found", "User not found")
        profile = await db.scalar(select(StudentProfile).where(StudentProfile.user_id == user_id))
        if profile is None:
            raise ProfileChangeError(404, "profile_not_found", "Profile not found")

        values = _normalized_changes(overrides)
        fields = _field_changes(profile, values)
        if all(item.before == item.after for item in fields):
            raise ProfileChangeError(409, "no_changes", "The proposed values match your profile")

        impact_request = EligibilityWhatIfRequest(
            scope="saved",
            overrides=overrides,
        )
        impact = await what_if(
            db,
            user_id=user_id,
            profile=ProfileView.from_profile(profile),
            request=impact_request,
            now=at,
            include_demo=include_demo,
        )

        await db.execute(
            update(ProfileChangeProposal)
            .where(
                ProfileChangeProposal.user_id == user_id,
                ProfileChangeProposal.status == "pending",
            )
            .values(status="cancelled", resolved_at=at)
        )
        proposal = ProfileChangeProposal(
            id=uuid.uuid4().hex,
            user_id=user_id,
            changes=_stored_changes(profile, values),
            base_fingerprint=_profile_fingerprint(profile),
            status="pending",
            created_at=at,
            expires_at=at + PROPOSAL_TTL,
        )
        db.add(proposal)
        await db.commit()
        return ProfileChangeProposalResponse(
            proposal_id=proposal.id,
            status="pending",
            server_now=at,
            expires_at=proposal.expires_at,
            changes=fields,
            impact=impact,
        )
    except ProfileChangeError:
        await db.rollback()
        raise
    except IntegrityError as exc:
        await db.rollback()
        raise ProfileChangeError(
            409,
            "pending_proposal_exists",
            "A pending proposal already exists; retry to replace it.",
        ) from exc
    except Exception:
        await db.rollback()
        raise


async def get_proposal(
    db: AsyncSession, *, user_id: str, proposal_id: str, now: datetime | None = None
) -> ProfileChangeProposalRead:
    at = _as_utc(now or datetime.now(UTC))
    proposal = await _get_scoped(db, user_id, proposal_id)
    if proposal.status == "pending" and _as_utc(proposal.expires_at) <= at:
        proposal.status = "expired"
        proposal.resolved_at = at
        await db.commit()
        return _proposal_read(proposal)
    else:
        response = _proposal_read(proposal)
        await db.rollback()
        return response


async def cancel_proposal(
    db: AsyncSession, *, user_id: str, proposal_id: str, now: datetime | None = None
) -> ProfileChangeCancelResponse:
    at = _as_utc(now or datetime.now(UTC))
    proposal = await _get_scoped(db, user_id, proposal_id, lock=True)
    if proposal.status == "pending" and _as_utc(proposal.expires_at) <= at:
        proposal.status = "expired"
        proposal.resolved_at = at
        await db.commit()
        raise ProfileChangeError(409, "proposal_expired", "This proposal has expired")
    if proposal.status != "pending":
        proposal_status = proposal.status
        await db.rollback()
        raise ProfileChangeError(
            409, f"proposal_{proposal_status}", "Proposal is no longer pending"
        )
    proposal.status = "cancelled"
    proposal.resolved_at = at
    await db.commit()
    return ProfileChangeCancelResponse(proposal_id=proposal.id, status="cancelled")


async def confirm_proposal(
    db: AsyncSession, *, user_id: str, proposal_id: str, now: datetime | None = None
) -> ProfileChangeConfirmResponse:
    at = _as_utc(now or datetime.now(UTC))
    proposal = await _get_scoped(db, user_id, proposal_id, lock=True)
    if proposal.status == "confirmed" and proposal.result:
        stored_result = dict(proposal.result)
        await db.rollback()
        return ProfileChangeConfirmResponse.model_validate(stored_result)
    if proposal.status != "pending":
        proposal_status = proposal.status
        await db.rollback()
        raise ProfileChangeError(
            409, f"proposal_{proposal_status}", "Proposal is no longer pending"
        )
    if _as_utc(proposal.expires_at) <= at:
        proposal.status = "expired"
        proposal.resolved_at = at
        await db.commit()
        raise ProfileChangeError(409, "proposal_expired", "This proposal has expired")

    claim = await db.execute(
        update(ProfileChangeProposal)
        .where(
            ProfileChangeProposal.id == proposal_id,
            ProfileChangeProposal.user_id == user_id,
            ProfileChangeProposal.status == "pending",
        )
        .values(status="confirmed", resolved_at=at)
        .execution_options(synchronize_session=False)
    )
    if claim.rowcount != 1:
        await db.refresh(proposal)
        if proposal.status == "confirmed" and proposal.result:
            stored_result = dict(proposal.result)
            await db.rollback()
            return ProfileChangeConfirmResponse.model_validate(stored_result)
        await db.rollback()
        raise ProfileChangeError(409, "proposal_claimed", "Another request resolved this proposal")

    try:
        profile = await db.scalar(select(StudentProfile).where(StudentProfile.user_id == user_id))
        if profile is None:
            raise ProfileChangeError(404, "profile_not_found", "Profile not found")
        if _profile_fingerprint(profile) != proposal.base_fingerprint:
            proposal.status = "expired"
            proposal.resolved_at = at
            await db.commit()
            raise ProfileChangeError(
                409, "profile_changed", "Your profile changed; create a new proposal"
            )

        overrides = SimulationOverrides.model_validate(
            {field: values["after"] for field, values in proposal.changes.items()}
        )
        changes = _normalized_changes(overrides)
        fields = _field_changes(profile, changes)
        before_profile = ProfileView.from_profile(profile)
        updated = await profile_repository.update_scoped(
            db,
            id=profile.id,
            user_id=user_id,
            update_data=StudentProfileUpdate.model_validate(
                _merge_profile_update_payload(profile, changes)
            ),
            commit=False,
        )
        if updated is None:
            raise ProfileChangeError(404, "profile_not_found", "Profile not found")
        await audit_log_repository.record_event(
            db,
            actor_id=user_id,
            action="profile_updated",
            entity_type="student_profile",
            entity_id=updated.id,
            changes={
                "before": {item.field: item.before for item in fields},
                "after": {item.field: item.after for item in fields},
                "via": "profile_change_proposal",
            },
            commit=False,
        )
        after_profile = ProfileView.from_profile(updated)
        impact, tasks_created = await reassess_after_profile_change(
            db,
            user_id=user_id,
            proposal_id=proposal.id,
            before_profile=before_profile,
            after_profile=after_profile,
            now=at,
        )
        result = ProfileChangeConfirmResponse(
            proposal_id=proposal.id,
            applied_changes=fields,
            impact=impact,
            tasks_created=tasks_created,
        )
        proposal.status = "confirmed"
        proposal.resolved_at = at
        proposal.result = result.model_dump(mode="json")
        await db.commit()
        return result
    except ProfileChangeError:
        if db.in_transaction():
            await db.rollback()
        raise
    except Exception:
        await db.rollback()
        raise


async def _get_scoped(
    db: AsyncSession, user_id: str, proposal_id: str, *, lock: bool = False
) -> ProfileChangeProposal:
    stmt = select(ProfileChangeProposal).where(
        ProfileChangeProposal.id == proposal_id,
        ProfileChangeProposal.user_id == user_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    proposal = await db.scalar(stmt)
    if proposal is None:
        raise ProfileChangeError(404, "proposal_not_found", "Proposal not found")
    return proposal


def _proposal_read(proposal: ProfileChangeProposal) -> ProfileChangeProposalRead:
    changes = [
        ProfileChangeField(
            field=field,
            label=(
                ATTRIBUTE_REGISTRY[field].label
                if field in ATTRIBUTE_REGISTRY
                else "Intended field of study"
            ),
            unit=ATTRIBUTE_REGISTRY[field].unit if field in ATTRIBUTE_REGISTRY else None,
            before=values.get("before"),
            after=values.get("after"),
        )
        for field, values in proposal.changes.items()
    ]
    return ProfileChangeProposalRead(
        proposal_id=proposal.id,
        status=proposal.status,
        changes=changes,
        created_at=proposal.created_at,
        expires_at=proposal.expires_at,
        resolved_at=proposal.resolved_at,
        result=proposal.result,
    )


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
