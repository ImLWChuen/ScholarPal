"""Pure profile-overlay helpers for ephemeral what-if evaluations."""

from __future__ import annotations

from app.domain.eligibility_impact.registry import (
    ProfileView,
    extract_spm_a_count,
    extract_spm_grade_breakdown,
)
from app.domain.eligibility_impact.schemas import SimulationOverrides


def apply_overrides(profile: ProfileView, overrides: SimulationOverrides) -> ProfileView:
    """Return a copied profile view; explicit null values clear both canonical and alias fields."""

    updates = overrides.model_dump(exclude_unset=True)
    if "field_of_study" in updates:
        val = updates.pop("field_of_study")
        updates["intended_field"] = val
        updates["field_of_study"] = val
    elif "intended_field" in updates:
        updates["field_of_study"] = updates["intended_field"]

    if "study_level" in updates and "education_level" not in updates:
        updates["education_level"] = updates["study_level"]
    elif "education_level" in updates and "study_level" not in updates:
        updates["study_level"] = updates["education_level"]

    if "nationality" in updates and "citizenship" not in updates:
        updates["citizenship"] = updates["nationality"]
    elif "citizenship" in updates and "nationality" not in updates:
        updates["nationality"] = updates["citizenship"]

    if "spm_a_count" in updates and "academic_results" not in updates:
        # Plain total override clears stale breakdown so tiered checks stay honest.
        updates["spm_grade_breakdown"] = None

    if "academic_results" in updates:
        new_results = updates["academic_results"]
        is_explicit_clear = (
            isinstance(new_results, dict)
            and "spm_a_count" in new_results
            and new_results["spm_a_count"] is None
        )
        if "spm_a_count" not in updates:
            if is_explicit_clear:
                updates["spm_a_count"] = None
            else:
                derived = extract_spm_a_count(new_results)
                updates["spm_a_count"] = (
                    derived if derived is not None else profile.supplementary_spm_a_count
                )
        if is_explicit_clear:
            updates["spm_grade_breakdown"] = None
        else:
            derived_bd = extract_spm_grade_breakdown(new_results)
            updates["spm_grade_breakdown"] = (
                derived_bd if derived_bd is not None else profile.supplementary_spm_grade_breakdown
            )

    return profile.model_copy(update=updates)
