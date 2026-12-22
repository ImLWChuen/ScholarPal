"""Pure deterministic requirement evaluation; this module never accesses a database or LLM."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Any, Literal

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

# ``lt`` / ``gt`` are strict and exist for numeric requirements only. Malaysian income bands
# are defined with an exclusive upper bound (B40 is *below* the threshold), which ``lte``
# cannot express exactly for fractional ringgit amounts.
_NUMERIC_OPERATORS = {"eq", "gte", "lte", "lt", "gt"}
_SUPPORTED_OPERATORS = _NUMERIC_OPERATORS | {"in", "contains"}

# Letters and digits only, any script. Punctuation and underscores split tokens.
_TOKEN_PATTERN = re.compile(r"[^\W_]+")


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
        "study_level_scope": requirement.study_level_scope,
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

    if spec.value_kind == "compound:cgpa_or_spm":
        return _evaluate_cgpa_or_spm(profile, requirement, common)
    if requirement.type == "academic_spm" and isinstance(requirement.value, dict):
        return _evaluate_tiered_spm(profile, requirement, common)

    shape_error = _validate_requirement_shape(
        spec.value_kind, requirement.operator, requirement.value
    )
    if shape_error is not None:
        logger.debug("Malformed eligibility requirement id=%s", requirement.id)
        return _unresolved(common, _reason_text(shape_error), shape_error)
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
        return _unresolved(common, _reason_text(reason_code), reason_code)
    return RequirementEvaluation(
        **common,
        state=RequirementOutcome.SATISFIED if matched else RequirementOutcome.UNMET,
        reason=(
            "Your recorded value meets this condition."
            if matched
            else "Your recorded value does not meet this condition."
        ),
    )


def _requirement_scope_applicability(
    profile: ProfileView, requirement: RequirementView
) -> Literal["applicable", "not_applicable", "unknown"]:
    """
    Determine whether `requirement` applies to the student's study level:
    - Global rules (`study_level_scope` is None or empty) -> "applicable"
    - Scoped rules with missing/unrecognized student study_level -> "unknown" (never dropped)
    - Scoped rules matching student's study level -> "applicable", else "not_applicable"
    """
    if not requirement.study_level_scope:
        return "applicable"
    student_raw = get_profile_value(profile, "study_level")
    if student_raw is None:
        return "unknown"
    student_level = canonical_value("study_level", student_raw)
    if student_level is None:
        return "unknown"
    allowed = {
        canonical_value("study_level", item) for item in requirement.study_level_scope if item
    }
    return "applicable" if student_level in allowed else "not_applicable"


def _field_matches_exclusion(student_field: str, excluded_field: str) -> bool:
    student_tokens = set(_TOKEN_PATTERN.findall(student_field.casefold()))
    excluded_tokens = [tok for tok in _TOKEN_PATTERN.findall(excluded_field.casefold()) if tok]
    if not student_tokens or not excluded_tokens:
        return False
    return all(tok in student_tokens for tok in excluded_tokens)


def _evaluate_field_restrictions(
    profile: ProfileView,
    field_restrictions: dict[str, Any] | None,
) -> RequirementEvaluation | None:
    """
    Deterministically evaluate structured `field_restrictions.excluded_fields` against
    the student's field of study and study level. Returns UNRESOLVED when required
    profile fields (study level or field of study) are missing so exclusions are never
    silently bypassed.
    """
    if not isinstance(field_restrictions, dict):
        return None
    excluded = [
        str(f).strip()
        for f in (field_restrictions.get("excluded_fields") or [])
        if isinstance(f, str) and f.strip()
    ]
    if not excluded:
        return None

    applies_to_raw = [
        str(lvl).strip()
        for lvl in (field_restrictions.get("excluded_applies_to_levels") or [])
        if isinstance(lvl, str) and lvl.strip()
    ]
    if applies_to_raw:
        student_raw_lvl = get_profile_value(profile, "study_level")
        student_lvl = canonical_value("study_level", student_raw_lvl) if student_raw_lvl else None
        applies_canonical = {canonical_value("study_level", lvl) for lvl in applies_to_raw}
        if student_lvl is None:
            return RequirementEvaluation(
                requirement_id="field_restriction_excluded",
                criterion_name="Excluded field of study",
                is_mandatory=True,
                state=RequirementOutcome.UNRESOLVED,
                reason=(
                    "Missing study level to determine whether excluded fields of study "
                    f"({', '.join(excluded)}) apply."
                ),
                reason_code=UnresolvedReason.MISSING_STUDENT_DATA,
                operator="not_in",
                required_value=excluded,
                student_value=None,
                source_excerpt=field_restrictions.get("source_excerpt"),
                is_subjective=False,
                study_level_scope=applies_to_raw,
            )
        if student_lvl not in applies_canonical:
            return None

    student_field = get_profile_value(profile, "field_of_study")
    if not isinstance(student_field, str) or not student_field.strip():
        return RequirementEvaluation(
            requirement_id="field_restriction_excluded",
            criterion_name="Excluded field of study",
            is_mandatory=True,
            state=RequirementOutcome.UNRESOLVED,
            reason=(
                "Missing field of study in profile to verify against excluded fields "
                f"({', '.join(excluded)})."
            ),
            reason_code=UnresolvedReason.MISSING_STUDENT_DATA,
            operator="not_in",
            required_value=excluded,
            student_value=None,
            source_excerpt=field_restrictions.get("source_excerpt"),
            is_subjective=False,
            study_level_scope=applies_to_raw or None,
        )

    matched_excluded = next(
        (ex for ex in excluded if _field_matches_exclusion(student_field, ex)),
        None,
    )
    if matched_excluded is None:
        return None

    exception_note = field_restrictions.get("exception_note")
    reason = f"Your field of study ('{student_field}') is excluded ({matched_excluded})."
    if isinstance(exception_note, str) and exception_note.strip():
        reason = f"{reason} {exception_note.strip()}"

    return RequirementEvaluation(
        requirement_id="field_restriction_excluded",
        criterion_name="Excluded field of study",
        is_mandatory=True,
        state=RequirementOutcome.UNMET,
        reason=reason,
        operator="not_in",
        required_value=excluded,
        student_value=student_field,
        source_excerpt=field_restrictions.get("source_excerpt"),
        is_subjective=False,
        study_level_scope=applies_to_raw or None,
    )


def evaluate_requirements(
    profile: ProfileView,
    requirements: Iterable[RequirementView],
    *,
    field_restrictions: dict[str, Any] | None = None,
) -> tuple[OverallEligibility, list[RequirementEvaluation], str | None, UnresolvedReason | None]:
    """Apply Rule 2 precedence after tier-scoped deterministic per-requirement evaluation."""

    evaluations: list[RequirementEvaluation] = []
    for requirement in requirements:
        applicability = _requirement_scope_applicability(profile, requirement)
        if applicability == "not_applicable":
            continue
        if applicability == "unknown":
            scope_str = ", ".join(requirement.study_level_scope or [])
            evaluations.append(
                RequirementEvaluation(
                    requirement_id=requirement.id,
                    criterion_name=requirement.type,
                    is_mandatory=requirement.is_mandatory,
                    state=RequirementOutcome.UNRESOLVED,
                    reason=(
                        "Missing study level in profile to determine whether this "
                        f"{scope_str}-scoped requirement applies."
                    ),
                    reason_code=UnresolvedReason.MISSING_STUDENT_DATA,
                    operator=requirement.operator,
                    required_value=requirement.value,
                    student_value=None,
                    source_excerpt=requirement.source_excerpt,
                    is_subjective=requirement.is_subjective,
                    study_level_scope=requirement.study_level_scope,
                )
            )
            continue
        evaluations.append(evaluate_requirement(profile, requirement))

    exclusion_eval = _evaluate_field_restrictions(profile, field_restrictions)
    if exclusion_eval is not None:
        evaluations.append(exclusion_eval)

    if not evaluations:
        return (
            OverallEligibility.NEEDS_CLARIFICATION,
            evaluations,
            "No requirements are recorded for the approved version.",
            UnresolvedReason.NO_REQUIREMENTS,
        )

    if any(item.is_mandatory and item.state == RequirementOutcome.UNMET for item in evaluations):
        overall = OverallEligibility.DOES_NOT_MEET
    elif any(item.state == RequirementOutcome.UNRESOLVED for item in evaluations):
        overall = OverallEligibility.NEEDS_CLARIFICATION
    else:
        overall = OverallEligibility.MEETS_REQUIREMENTS
    return overall, evaluations, None, None


def _evaluate_tiered_spm(
    profile: ProfileView,
    requirement: RequirementView,
    common: dict[str, Any],
) -> RequirementEvaluation:
    """Evaluate tiered SPM rule (`{"count": N, "min_grade": "A+" | "A" | "A-"}`)."""
    if requirement.operator not in _NUMERIC_OPERATORS:
        return _unresolved(
            common,
            "The recorded requirement uses an unsupported comparison.",
            UnresolvedReason.UNSUPPORTED_REQUIREMENT,
        )
    req_val = requirement.value
    if not isinstance(req_val, dict):
        return _unresolved(
            common,
            _reason_text(UnresolvedReason.MALFORMED_REQUIREMENT),
            UnresolvedReason.MALFORMED_REQUIREMENT,
        )
    threshold = as_decimal(req_val.get("count"))
    raw_tier = req_val.get("min_grade")
    min_grade = raw_tier.strip().upper() if isinstance(raw_tier, str) else ""
    if threshold is None or threshold < 0 or min_grade not in {"A+", "A", "A-"}:
        return _unresolved(
            common,
            _reason_text(UnresolvedReason.MALFORMED_REQUIREMENT),
            UnresolvedReason.MALFORMED_REQUIREMENT,
        )

    tier_unit = {"A+": "A+", "A": "A+/A", "A-": "As"}[min_grade]
    breakdown = profile.spm_grade_breakdown

    if breakdown is not None:
        if min_grade == "A+":
            qualifying = breakdown.get("a_plus", 0)
        elif min_grade == "A":
            qualifying = breakdown.get("a_plus", 0) + breakdown.get("a", 0)
        else:
            qualifying = (
                breakdown.get("a_plus", 0) + breakdown.get("a", 0) + breakdown.get("a_minus", 0)
            )
        eval_common = {**common, "student_value": qualifying, "unit": tier_unit}
        matched, reason_code = _matches(
            "academic_spm", "decimal", requirement.operator, qualifying, threshold
        )
        if matched is None:
            code = reason_code or UnresolvedReason.NOT_COMPARABLE
            return _unresolved(eval_common, _reason_text(code), code)
        return RequirementEvaluation(
            **eval_common,
            state=RequirementOutcome.SATISFIED if matched else RequirementOutcome.UNMET,
            reason=(
                f"Your recorded SPM {tier_unit} count ({qualifying}) meets this condition."
                if matched
                else (
                    f"Your recorded SPM {tier_unit} count ({qualifying}) "
                    "does not meet this condition."
                )
            ),
        )

    # No A+/A/A- breakdown available; fall back to total spm_a_count only when logically sound.
    total_as = profile.spm_a_count
    if total_as is None:
        return _unresolved(
            {**common, "student_value": None, "unit": tier_unit},
            f"Record your SPM {tier_unit} breakdown in your profile to verify this condition.",
            UnresolvedReason.MISSING_STUDENT_DATA,
        )
    if min_grade == "A-":
        eval_common = {**common, "student_value": total_as, "unit": "As"}
        matched, reason_code = _matches(
            "academic_spm", "decimal", requirement.operator, total_as, threshold
        )
        if matched is None:
            code = reason_code or UnresolvedReason.NOT_COMPARABLE
            return _unresolved(eval_common, _reason_text(code), code)
        return RequirementEvaluation(
            **eval_common,
            state=RequirementOutcome.SATISFIED if matched else RequirementOutcome.UNMET,
            reason=(
                "Your recorded value meets this condition."
                if matched
                else "Your recorded value does not meet this condition."
            ),
        )

    # For A+ or A+/A rules: if total As is already too low to satisfy >= or >, definitely UNMET.
    total_dec = as_decimal(total_as)
    if total_dec is not None and (
        (requirement.operator == "gte" and total_dec < threshold)
        or (requirement.operator == "gt" and total_dec <= threshold)
    ):
        threshold_display = int(threshold) if threshold == int(threshold) else threshold
        return RequirementEvaluation(
            **{**common, "student_value": total_as, "unit": "As (total)"},
            state=RequirementOutcome.UNMET,
            reason=(
                f"Your total SPM A's ({total_as}) cannot meet the required "
                f"{threshold_display} {tier_unit}."
            ),
        )

    # Otherwise cannot determine how many of total_as are A+ / A -> Rule 5: stay unresolved.
    return _unresolved(
        {**common, "student_value": f"{total_as} As (unbroken)", "unit": None},
        (
            "Enter your SPM A+ / A / A- breakdown in your profile "
            f"to verify the {tier_unit} requirement."
        ),
        UnresolvedReason.MISSING_STUDENT_DATA,
    )


def _evaluate_cgpa_or_spm(
    profile: ProfileView,
    requirement: RequirementView,
    common: dict[str, Any],
) -> RequirementEvaluation:
    """Evaluate compound OR academic rule: CGPA meets threshold OR SPM A's meets threshold."""
    if requirement.operator not in _NUMERIC_OPERATORS:
        return _unresolved(
            common,
            "The recorded requirement uses an unsupported comparison.",
            UnresolvedReason.UNSUPPORTED_REQUIREMENT,
        )
    req_val = requirement.value
    if not isinstance(req_val, dict):
        return _unresolved(
            common,
            _reason_text(UnresolvedReason.MALFORMED_REQUIREMENT),
            UnresolvedReason.MALFORMED_REQUIREMENT,
        )

    cgpa_req = req_val.get("cgpa")
    spm_req = req_val.get("spm_a_count")
    has_cgpa_branch = cgpa_req is not None
    has_spm_branch = spm_req is not None
    if not has_cgpa_branch and not has_spm_branch:
        return _unresolved(
            common,
            _reason_text(UnresolvedReason.MALFORMED_REQUIREMENT),
            UnresolvedReason.MALFORMED_REQUIREMENT,
        )
    if (has_cgpa_branch and as_decimal(cgpa_req) is None) or (
        has_spm_branch and as_decimal(spm_req) is None
    ):
        return _unresolved(
            common,
            _reason_text(UnresolvedReason.MALFORMED_REQUIREMENT),
            UnresolvedReason.MALFORMED_REQUIREMENT,
        )

    parts: list[str] = []
    if profile.cgpa is not None:
        parts.append(f"CGPA {profile.cgpa:.2f}")
    if profile.spm_a_count is not None:
        parts.append(f"SPM {profile.spm_a_count} As")
    eval_common = {**common, "student_value": " / ".join(parts) if parts else None, "unit": None}

    branch_outcomes: list[tuple[bool | None, UnresolvedReason | None]] = []
    if has_cgpa_branch:
        if profile.cgpa is None:
            branch_outcomes.append((None, UnresolvedReason.MISSING_STUDENT_DATA))
        else:
            branch_outcomes.append(
                _matches("academic_cgpa", "decimal", requirement.operator, profile.cgpa, cgpa_req)
            )
    if has_spm_branch:
        if profile.spm_a_count is None:
            branch_outcomes.append((None, UnresolvedReason.MISSING_STUDENT_DATA))
        else:
            branch_outcomes.append(
                _matches(
                    "academic_spm", "decimal", requirement.operator, profile.spm_a_count, spm_req
                )
            )

    if any(matched is True for matched, _ in branch_outcomes):
        return RequirementEvaluation(
            **eval_common,
            state=RequirementOutcome.SATISFIED,
            reason="Your recorded academic result meets at least one qualifying pathway.",
        )
    if any(reason == UnresolvedReason.MISSING_STUDENT_DATA for _, reason in branch_outcomes):
        return _unresolved(
            eval_common,
            "Record your CGPA or SPM A's in your profile to verify this condition.",
            UnresolvedReason.MISSING_STUDENT_DATA,
        )
    if any(matched is None for matched, _ in branch_outcomes):
        first_reason = next(
            (r for m, r in branch_outcomes if m is None and r is not None),
            UnresolvedReason.NOT_COMPARABLE,
        )
        return _unresolved(eval_common, _reason_text(first_reason), first_reason)
    return RequirementEvaluation(
        **eval_common,
        state=RequirementOutcome.UNMET,
        reason="Your recorded CGPA and SPM results do not meet this condition.",
    )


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


def _is_text_list(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(item, str) and item.strip() for item in value)
    )


def _validate_requirement_shape(
    value_kind: str, operator: str, required_value: Any
) -> UnresolvedReason | None:
    if required_value is None or isinstance(required_value, (dict, set, tuple)):
        return UnresolvedReason.MALFORMED_REQUIREMENT

    if value_kind == "decimal":
        if operator in _NUMERIC_OPERATORS:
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

    if value_kind.startswith("controlled:") or value_kind == "free_text":
        if operator not in {"eq", "in", "contains"}:
            return UnresolvedReason.UNSUPPORTED_REQUIREMENT
        if operator in {"eq", "contains"}:
            if isinstance(required_value, str) and required_value.strip():
                return None
            return UnresolvedReason.MALFORMED_REQUIREMENT
        return None if _is_text_list(required_value) else UnresolvedReason.MALFORMED_REQUIREMENT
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
        if actual is None:
            return None, UnresolvedReason.NOT_COMPARABLE
        if operator == "in":
            return actual in [as_decimal(item) for item in required_value], None
        expected = as_decimal(required_value)
        if operator == "eq":
            return actual == expected, None
        if operator == "gte":
            return actual >= expected, None
        if operator == "lte":
            return actual <= expected, None
        if operator == "gt":
            return actual > expected, None
        if operator == "lt":
            return actual < expected, None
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
        # Free text can prove a match but never a mismatch: a different wording may still
        # mean the same field, so anything that does not clearly match stays unresolved.
        actual_tokens = _tokens(student_value) if isinstance(student_value, str) else []
        if not actual_tokens:
            return None, UnresolvedReason.NOT_COMPARABLE
        if operator == "eq":
            matched = actual_tokens == _tokens(required_value)
        elif operator == "in":
            matched = any(actual_tokens == _tokens(item) for item in required_value)
        elif operator == "contains":
            matched = _contains_tokens(actual_tokens, _tokens(required_value))
        else:
            return None, UnresolvedReason.UNSUPPORTED_REQUIREMENT
        return (True, None) if matched else (None, UnresolvedReason.NOT_COMPARABLE)

    return None, UnresolvedReason.UNSUPPORTED_REQUIREMENT


def _tokens(value: str) -> list[str]:
    """Split text into lowercase alphanumeric words; punctuation never joins words."""

    return _TOKEN_PATTERN.findall(value.casefold())


def _contains_tokens(actual: list[str], expected: list[str]) -> bool:
    """True when ``expected`` appears as a contiguous run of whole words inside ``actual``.

    Matching whole words (not substrings) prevents false positives such as ``art`` inside
    ``smart systems`` or ``law`` inside ``outlawed studies``.
    """

    if not expected or len(expected) > len(actual):
        return False
    window = len(expected)
    return any(
        actual[start : start + window] == expected for start in range(len(actual) - window + 1)
    )
