"""Pure profile-overlay helpers for ephemeral what-if evaluations."""

from __future__ import annotations

from app.domain.eligibility_impact.registry import ProfileView, extract_spm_a_count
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

    if "academic_results" in updates and "spm_a_count" not in updates:
        updates["spm_a_count"] = extract_spm_a_count(updates["academic_results"])

    return profile.model_copy(update=updates)
