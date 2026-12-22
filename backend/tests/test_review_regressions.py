"""Regression cases for profile overrides, tier validation and extraction."""

import pytest
from pydantic import ValidationError

from app.domain.eligibility_impact.registry import ProfileView
from app.domain.eligibility_impact.schemas import SimulationOverrides
from app.domain.eligibility_impact.whatif import apply_overrides
from app.domain.extraction_review.schemas import (
    ExtractedRequirement,
    StructuredScholarshipExtraction,
)
from app.domain.profile_preparation.models import StudentProfile
from app.services.extraction_review import _review_requirements
from app.services.profile_change_service import _merge_profile_update_payload
from app.services.scholarship_catalogue import _resolve_study_destinations


def test_spm_total_override_suppresses_inherited_tiers():
    profile = ProfileView(
        supplementary_spm_a_count=9,
        supplementary_spm_grade_breakdown={"a_plus": 9, "a": 0, "a_minus": 0},
    )
    result = apply_overrides(profile, SimulationOverrides(academic_results={"spm_a_count": 6}))
    assert result.spm_a_count == 6
    assert result.spm_grade_breakdown is None


def test_spm_new_tiers_survive_confirmation():
    tiers = {"a_plus": 8, "a": 0, "a_minus": 0}
    changes = {"spm_a_count": 8, "academic_results": {"spm_grade_breakdown": tiers}}
    preview = apply_overrides(ProfileView(), SimulationOverrides(**changes))
    saved = _merge_profile_update_payload(StudentProfile(), changes)
    assert saved["academic_results"]["spm_grade_breakdown"] == preview.spm_grade_breakdown == tiers
    profile = StudentProfile(academic_results=saved["academic_results"])
    updated = _merge_profile_update_payload(profile, {"spm_a_count": 6})
    assert updated["academic_results"] == {"spm_a_count": 6}


def test_spm_rejects_extra_keys_before_union_coercion():
    with pytest.raises(ValidationError, match="Unsupported keys"):
        ExtractedRequirement.model_validate(
            {
                "type": "academic_spm",
                "operator": "gte",
                "value": {"count": 8, "min_grade": "A+", "other": 9},
            }
        )


def test_ambiguous_conditions_use_set_scopes_and_keep_global_separate():
    condition = {"reason": "Leadership", "source_excerpt": "Demonstrate leadership"}
    scopes = [["Undergraduate", "Postgraduate"], ["Postgraduate", "Undergraduate"], None]
    extraction = StructuredScholarshipExtraction.model_validate(
        {
            "title": "Test",
            "provider": "Foundation",
            "ambiguous_conditions": [{**condition, "study_level_scope": scope} for scope in scopes],
        }
    )
    rows = _review_requirements(extraction)
    assert len(rows) == 2
    assert all(row.is_mandatory and row.is_subjective for row in rows)
    assert extraction.requirements == []


def test_study_location_excludes_residence_prose():
    heading = "Study location\nAustralia\n"
    assert _resolve_study_destinations(
        None, "Award", None, heading + "Applicants must be based in Malaysia."
    ) == ["Australia"]
    assert set(_resolve_study_destinations(None, "Award", None, heading + "Malaysia")) == {
        "Australia",
        "Malaysia",
    }
