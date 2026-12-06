"""Pure profile-overlay helpers for ephemeral what-if evaluations."""

from __future__ import annotations

from app.domain.eligibility_impact.registry import ProfileView
from app.domain.eligibility_impact.schemas import SimulationOverrides


def apply_overrides(profile: ProfileView, overrides: SimulationOverrides) -> ProfileView:
    """Return a copied profile view; explicit null values clear a known field to unknown."""

    updates = overrides.model_dump(exclude_unset=True)
    if "field_of_study" in updates:
        updates["intended_field"] = updates.pop("field_of_study")
    return profile.model_copy(update=updates)
