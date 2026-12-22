"""Pure profile-overlay helpers for ephemeral what-if evaluations."""

from __future__ import annotations

from app.domain.eligibility_impact.registry import (
    ProfileView,
    extract_spm_a_count,
    extract_spm_grade_breakdown,
)
from app.domain.eligibility_impact.schemas import SimulationOverrides


def explicit_spm_breakdown(results: object, total: int | None) -> dict[str, int] | None:
    """A total override can only retain matching tiers supplied in the same edit."""
    if total is None or not isinstance(results, dict):
        return None
    tiers = extract_spm_grade_breakdown({"spm_grade_breakdown": results.get("spm_grade_breakdown")})
    return tiers if tiers is not None and sum(tiers.values()) == total else None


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

    if "spm_a_count" in updates:
        total = updates["spm_a_count"]
        results = updates.get("academic_results")
        breakdown = explicit_spm_breakdown(results, total)
        updates["spm_grade_breakdown"] = breakdown
    elif "academic_results" in updates:
        results = updates["academic_results"]
        supplementary = {
            "spm_a_count": profile.supplementary_spm_a_count,
            "spm_grade_breakdown": profile.supplementary_spm_grade_breakdown,
        }
        updates["spm_a_count"] = extract_spm_a_count(results, supplementary)
        updates["spm_grade_breakdown"] = extract_spm_grade_breakdown(results, supplementary)

    return profile.model_copy(update=updates)
