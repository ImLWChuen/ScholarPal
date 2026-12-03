"""Pure deterministic requirement evaluation; this module never accesses a database or LLM."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from app.domain.eligibility_impact.registry import (
    ATTRIBUTE_REGISTRY,
    ProfileView,
    RequirementView,
    as_decimal,
    canonical_value,
    get_profile_value,
)
from app.domain.eligibility_impact.schemas import RequirementEvaluation
from app.domain.shared_enums import OverallEligibility, RequirementOutcome, UnresolvedReason

logger = logging.getLogger(__name__)

_SUPPORTED_OPERATORS = {"eq", "gte", "lte", "in", "contains"}


def evaluate_requirement(
    profile: ProfileView, requirement: RequirementView
) -> RequirementEvaluation:
    """Evaluate one requirement without mutating the profile or requirement."""

    spec = ATTRIBUTE_REGISTRY.get(requirement.type)
    student_value = get_profile_value(profile, requirement.type)
    common = {
        "requirement_id": requirement.id,
        "criterion_name": spec.label if spec else requirement.type.replace("_", " ").title(),
        "is_mandatory": requirement.is_mandatory,
        "operator": requirement.operator,
        "required_value": requirement.value,
        "student_value": student_value,
        "unit": spec.unit if spec else None,
        "source_excerpt": requirement.source_excerpt,
        "is_subjective": requirement.is_subjective,
    }

    if requirement.is_subjective:
        return _unresolved(
            common,
            "This condition requires human review.",
            UnresolvedReason.SUBJECTIVE,
        )

    if spec is None:
        logger.debug(
            "Unsupported eligibility requirement id=%s type=%s",
            requirement.id,
            requirement.type,
        )
        return _unresolved(
            common,
            "The recorded requirement is not supported by the eligibility checker.",
            UnresolvedReason.UNSUPPORTED_REQUIREMENT,
        )
    if requirement.operator not in _SUPPORTED_OPERATORS:
        logger.debug(
            "Unsupported eligibility operator id=%s operator=%s",
            requirement.id,
            requirement.operator,
        )
        return _unresolved(
            common,
            "The recorded requirement uses an unsupported comparison.",
            UnresolvedReason.UNSUPPORTED_REQUIREMENT,
        )

    shape_error = _validate_requirement_shape(
        spec.value_kind, requirement.operator, requirement.value
    )
    if shape_error is not None:
        logger.debug("Malformed eligibility requirement id=%s", requirement.id)
        return _unresolved(
            common,
            _reason_text(shape_error),
            shape_error,
        )
    if student_value is None:
        return _unresolved(
            common,
            "This information is not recorded in your profile.",
            UnresolvedReason.MISSING_STUDENT_DATA,
        )

    matched, unresolved_reason = _matches(
        requirement.type,
        spec.value_kind,
        requirement.operator,
        student_value,
        requirement.value,
    )
    if matched is None:
        reason_code = unresolved_reason or UnresolvedReason.NOT_COMPARABLE
        return _unresolved(
            common,
            _reason_text(reason_code),
            reason_code,
        )
    return RequirementEvaluation(
        **common,
        state=RequirementOutcome.SATISFIED if matched else RequirementOutcome.UNMET,
        reason=(
            "Your recorded value meets this condition."
            if matched
            else "Your recorded value does not meet this condition."
        ),
    )


def evaluate_requirements(
    profile: ProfileView, requirements: Iterable[RequirementView]
) -> tuple[OverallEligibility, list[RequirementEvaluation], str | None, UnresolvedReason | None]:
    """Apply Rule 2 precedence after deterministic per-requirement evaluation."""

    evaluations = [evaluate_requirement(profile, requirement) for requirement in requirements]
    if not evaluations:
        return (
            OverallEligibility.NEEDS_CLARIFICATION,
            evaluations,
            "No requirements are recorded for the approved version.",
            UnresolvedReason.NO_REQUIREMENTS,
        )

    if any(
        item.is_mandatory and item.state == RequirementOutcome.UNMET for item in evaluations
    ):
        overall = OverallEligibility.DOES_NOT_MEET
    elif any(item.state == RequirementOutcome.UNRESOLVED for item in evaluations):
        overall = OverallEligibility.NEEDS_CLARIFICATION
    else:
        overall = OverallEligibility.MEETS_REQUIREMENTS
    return overall, evaluations, None, None


def _unresolved(
    common: dict[str, Any], reason: str, reason_code: UnresolvedReason
) -> RequirementEvaluation:
    return RequirementEvaluation(
        **common,
        state=RequirementOutcome.UNRESOLVED,
        reason=reason,
        reason_code=reason_code,
    )


def _reason_text(reason_code: UnresolvedReason) -> str:
    return {
        UnresolvedReason.UNSUPPORTED_REQUIREMENT: (
            "The recorded requirement is not supported by the eligibility checker."
        ),
        UnresolvedReason.NOT_COMPARABLE: (
            "This value cannot be compared safely with the recorded requirement."
        ),
        UnresolvedReason.MALFORMED_REQUIREMENT: "The recorded requirement value is malformed.",
    }.get(reason_code, "This requirement cannot be decided safely.")


def _validate_requirement_shape(
    value_kind: str, operator: str, required_value: Any
) -> UnresolvedReason | None:
    if required_value is None or isinstance(required_value, (dict, set, tuple)):
        return UnresolvedReason.MALFORMED_REQUIREMENT

    if value_kind == "decimal":
        if operator in {"eq", "gte", "lte"}:
            return (
                None
                if as_decimal(required_value) is not None
                else UnresolvedReason.MALFORMED_REQUIREMENT
            )
        if operator == "in":
            if (
                isinstance(required_value, list)
                and required_value
                and all(as_decimal(item) is not None for item in required_value)
            ):
                return None
            return UnresolvedReason.MALFORMED_REQUIREMENT
        return UnresolvedReason.UNSUPPORTED_REQUIREMENT

    if value_kind.startswith("controlled:"):
        if operator not in {"eq", "in", "contains"}:
            return UnresolvedReason.UNSUPPORTED_REQUIREMENT
        if (
            operator in {"eq", "contains"}
            and isinstance(required_value, str)
            and required_value.strip()
        ):
            return None
        if (
            operator == "in"
            and isinstance(required_value, list)
            and required_value
            and all(isinstance(item, str) and item.strip() for item in required_value)
        ):
            return None
        return UnresolvedReason.MALFORMED_REQUIREMENT

    if value_kind == "free_text":
        if operator not in {"eq", "in", "contains"}:
            return UnresolvedReason.UNSUPPORTED_REQUIREMENT
        if (
            operator in {"eq", "contains"}
            and isinstance(required_value, str)
            and required_value.strip()
        ):
            return None
        if (
            operator == "in"
            and isinstance(required_value, list)
            and required_value
            and all(isinstance(item, str) and item.strip() for item in required_value)
        ):
            return None
        return UnresolvedReason.MALFORMED_REQUIREMENT
    return UnresolvedReason.UNSUPPORTED_REQUIREMENT


def _matches(
    requirement_type: str,
    value_kind: str,
    operator: str,
    student_value: Any,
    required_value: Any,
) -> tuple[bool | None, UnresolvedReason | None]:
    if value_kind == "decimal":
        actual = as_decimal(student_value)
        expected = as_decimal(required_value)
        if actual is None:
            return None, UnresolvedReason.NOT_COMPARABLE
        if operator == "eq":
            return actual == expected, None
        if operator == "gte":
            return actual >= expected, None
        if operator == "lte":
            return actual <= expected, None
        if operator == "in":
            return actual in [as_decimal(item) for item in required_value], None
        return None, UnresolvedReason.UNSUPPORTED_REQUIREMENT

    if value_kind.startswith("controlled:"):
        actual = canonical_value(requirement_type, student_value)
        if actual is None:
            return None, UnresolvedReason.NOT_COMPARABLE
        if operator in {"eq", "contains"}:
            expected = canonical_value(requirement_type, required_value)
            if expected is None:
                return None, UnresolvedReason.NOT_COMPARABLE
            return actual == expected, None
        if operator == "in":
            candidates = [canonical_value(requirement_type, item) for item in required_value]
            if actual in candidates:
                return True, None
            if any(candidate is None for candidate in candidates):
                return None, UnresolvedReason.NOT_COMPARABLE
            return False, None
        return None, UnresolvedReason.UNSUPPORTED_REQUIREMENT

    if value_kind == "free_text":
        if not isinstance(student_value, str) or not student_value.strip():
            return None, UnresolvedReason.NOT_COMPARABLE
        actual = _normalize_free_text(student_value)
        if operator == "eq":
            expected = _normalize_free_text(required_value)
            return (
                (True, None)
                if actual == expected
                else (None, UnresolvedReason.NOT_COMPARABLE)
            )
        if operator == "in":
            expected_values = {_normalize_free_text(item) for item in required_value}
            return (
                (True, None)
                if actual in expected_values
                else (None, UnresolvedReason.NOT_COMPARABLE)
            )
        if operator == "contains":
            expected = _normalize_free_text(required_value)
            return (
                (True, None)
                if expected and expected in actual
                else (None, UnresolvedReason.NOT_COMPARABLE)
            )
        return None, UnresolvedReason.UNSUPPORTED_REQUIREMENT

    return None, UnresolvedReason.UNSUPPORTED_REQUIREMENT


def _normalize_free_text(value: str) -> str:
    return " ".join(value.casefold().split())
