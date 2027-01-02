"""Phase 1 regression tests for M3-01 (preferences), M3-02 (bond), and M3-03 (currency)."""

from __future__ import annotations

import pytest

from app.domain.extraction_review.schemas import (
    RequirementOperator,
    RequirementType,
    StructuredScholarshipExtraction,
)
from app.services.deterministic_extractor import extract_structured_deterministically
from app.services.hybrid_extractor import merge_deterministic_and_llm_extraction


def _snap(eligibility: str = "", funding: str = "") -> str:
    parts = [
        "Phase 1 Regression Scholarship",
        "Merit Foundation",
        "Scholarship programme for higher education students.",
        "",
        "Intake: 2026.",
    ]
    if eligibility:
        parts.extend(["", "Eligibility", eligibility])
    if funding:
        parts.extend(["", "Funding", funding])
    return "\n".join(parts) + "\n"


def _llm_base(
    *,
    requirements: list[dict] | None = None,
    coverage: dict | None = None,
    ambiguous_conditions: list[dict] | None = None,
) -> StructuredScholarshipExtraction:
    payload: dict = {
        "title": "Phase 1 Regression Scholarship",
        "provider": "Merit Foundation",
        "requirements": requirements or [],
        "ambiguous_conditions": ambiguous_conditions or [],
    }
    if coverage is not None:
        payload["coverage"] = coverage
    return StructuredScholarshipExtraction.model_validate(payload)


# =============================================================================
# M3-01: Mandatory Requirements and Preference Separation
# =============================================================================


class TestM301MandatoryPreferenceSeparation:
    def test_01_plain_mandatory_cgpa_preserved(self):
        snap = _snap(eligibility="Applicants must have a minimum CGPA of 3.50.")
        det = extract_structured_deterministically(snap)
        cgpa_reqs = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpa_reqs) == 1
        assert cgpa_reqs[0].operator == RequirementOperator.GTE
        assert cgpa_reqs[0].value == pytest.approx(3.5)
        assert cgpa_reqs[0].is_mandatory is True

    def test_02_mandatory_cgpa_with_rural_preference_det_and_hybrid(self):
        sent = (
            "Applicants must have a minimum CGPA of 3.50, and preference is given "
            "to rural applicants."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)

        cgpa_reqs = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpa_reqs) == 1
        assert cgpa_reqs[0].operator == RequirementOperator.GTE
        assert cgpa_reqs[0].value == pytest.approx(3.5)
        assert cgpa_reqs[0].is_mandatory is True
        assert any("rural" in c.source_excerpt.lower() for c in det.ambiguous_conditions)
        assert not any(r.is_mandatory and "rural" in str(r.value).lower() for r in det.requirements)

        # Hybrid: mocked LLM cites full sentence for CGPA 3.50 and tries to make rural mandatory
        llm = _llm_base(
            requirements=[
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
                {
                    "type": "subjective_requirement",
                    "operator": "eq",
                    "value": True,
                    "is_mandatory": True,
                    "is_subjective": True,
                    "source_excerpt": "preference is given to rural applicants.",
                },
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        merged_cgpa = [r for r in merged.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(merged_cgpa) == 1
        assert merged_cgpa[0].value == pytest.approx(3.5)
        assert merged_cgpa[0].is_mandatory is True
        assert not any(
            r.type == RequirementType.SUBJECTIVE_REQUIREMENT for r in merged.requirements
        )
        assert any("rural" in c.source_excerpt.lower() for c in merged.ambiguous_conditions)

    def test_03_mandatory_cgpa_350_but_380_preferred_det_and_hybrid(self):
        sent = "Applicants must have a minimum CGPA of 3.50, but a CGPA of 3.80 is preferred."
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)

        cgpa_reqs = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpa_reqs) == 1
        assert cgpa_reqs[0].value == pytest.approx(3.5)
        assert cgpa_reqs[0].is_mandatory is True
        assert any("3.80" in c.source_excerpt for c in det.ambiguous_conditions)

        # Hybrid: LLM proposes BOTH 3.50 and preferred 3.80 (citing full sentence or clause)
        llm = _llm_base(
            requirements=[
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.8,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        merged_cgpa = [r for r in merged.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(merged_cgpa) == 1
        assert merged_cgpa[0].value == pytest.approx(3.5)
        assert any("3.80" in c.source_excerpt for c in merged.ambiguous_conditions)

    def test_04_preferred_only_cgpa_not_mandatory_det_and_hybrid(self):
        sent = "A CGPA of 3.80 is preferred."
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)

        assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in det.requirements)
        assert any("3.80" in c.source_excerpt for c in det.ambiguous_conditions)

        llm = _llm_base(
            requirements=[
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.8,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                }
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in merged.requirements)
        assert any("3.80" in c.source_excerpt for c in merged.ambiguous_conditions)

    def test_05_preference_first_then_mandatory_cgpa_order_independent(self):
        sent = (
            "Preference is given to rural applicants, but all applicants must have a "
            "minimum CGPA of 3.50."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)

        cgpa_reqs = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpa_reqs) == 1
        assert cgpa_reqs[0].value == pytest.approx(3.5)
        assert any("rural" in c.source_excerpt.lower() for c in det.ambiguous_conditions)

        llm = _llm_base(
            requirements=[
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                }
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        merged_cgpa = [r for r in merged.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(merged_cgpa) == 1
        assert merged_cgpa[0].value == pytest.approx(3.5)

    def test_06_malay_mandatory_pngk_with_b40_preference(self):
        sent = (
            "Pemohon mesti mempunyai PNGK minimum 3.50 dan keutamaan diberikan "
            "kepada pelajar daripada keluarga B40."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)

        cgpa_reqs = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpa_reqs) == 1
        assert cgpa_reqs[0].value == pytest.approx(3.5)
        assert not any(
            r.type in {RequirementType.HOUSEHOLD_INCOME, RequirementType.HOUSEHOLD_INCOME_MAX}
            for r in det.requirements
        )
        assert any("b40" in c.source_excerpt.lower() for c in det.ambiguous_conditions)

        llm = _llm_base(
            requirements=[
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
                {
                    "type": "household_income_max",
                    "operator": "lte",
                    "value": 4850,
                    "is_mandatory": True,
                    "source_excerpt": "keutamaan diberikan kepada pelajar daripada keluarga B40.",
                },
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        merged_cgpa = [r for r in merged.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(merged_cgpa) == 1
        assert merged_cgpa[0].value == pytest.approx(3.5)
        assert not any(r.type == RequirementType.HOUSEHOLD_INCOME_MAX for r in merged.requirements)

    def test_07_chinese_mixed_mandatory_and_preferred_requirements(self):
        sent = "申请者必须拥有至少3.50的CGPA，但优先考虑来自B40家庭的学生。"
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)

        cgpa_reqs = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpa_reqs) == 1
        assert cgpa_reqs[0].value == pytest.approx(3.5)
        assert any("优先考虑" in c.source_excerpt for c in det.ambiguous_conditions)

        # Also test Chinese mandatory CGPA + higher preferred CGPA
        sent2 = "申请者必须具备最低3.50的CGPA，但CGPA达到3.80者优先。"
        snap2 = _snap(eligibility=sent2)
        det2 = extract_structured_deterministically(snap2)
        cgpa_reqs2 = [r for r in det2.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpa_reqs2) == 1
        assert cgpa_reqs2[0].value == pytest.approx(3.5)
        assert any("3.80" in c.source_excerpt for c in det2.ambiguous_conditions)

        llm2 = _llm_base(
            requirements=[
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sent2,
                },
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.8,
                    "is_mandatory": True,
                    "source_excerpt": sent2,
                },
            ]
        )
        merged2 = merge_deterministic_and_llm_extraction(det2, llm2, snap2)
        merged_cgpa2 = [r for r in merged2.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(merged_cgpa2) == 1
        assert merged_cgpa2[0].value == pytest.approx(3.5)

    def test_08_waived_negated_and_cgpa_or_spm_preserved(self):
        # Waived / negated CGPA must still not emit mandatory CGPA
        for text in (
            "No minimum CGPA of 3.50 is required.",
            "The minimum CGPA of 3.50 is waived for vocational applicants.",
        ):
            snap = _snap(eligibility=text)
            det = extract_structured_deterministically(snap)
            assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in det.requirements)

        # Genuine CGPA-or-SPM alternative must still emit academic_cgpa_or_spm
        alt_snap = _snap(eligibility="Applicants must have a CGPA of 3.50 or at least 8As in SPM.")
        det_alt = extract_structured_deterministically(alt_snap)
        alt_reqs = [
            r for r in det_alt.requirements if r.type == RequirementType.ACADEMIC_CGPA_OR_SPM
        ]
        assert len(alt_reqs) == 1
        assert alt_reqs[0].value == {"cgpa": 3.5, "spm_a_count": 8}

    def test_09_mandatory_income_with_unrelated_preference(self):
        sent = (
            "Monthly household income must not exceed RM5,000, and preference is given "
            "to rural applicants."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)

        inc_reqs = [r for r in det.requirements if r.type == RequirementType.HOUSEHOLD_INCOME_MAX]
        assert len(inc_reqs) == 1
        assert inc_reqs[0].operator == RequirementOperator.LTE
        assert inc_reqs[0].value == 5000
        assert any("rural" in c.source_excerpt.lower() for c in det.ambiguous_conditions)

        llm = _llm_base(
            requirements=[
                {
                    "type": "household_income_max",
                    "operator": "lte",
                    "value": 5000,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                }
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        merged_inc = [
            r for r in merged.requirements if r.type == RequirementType.HOUSEHOLD_INCOME_MAX
        ]
        assert len(merged_inc) == 1
        assert merged_inc[0].value == 5000

    def test_10_mandatory_citizenship_with_geographical_preference(self):
        sent = (
            "Applicants must be Malaysian citizens, and preference is given to "
            "applicants originally from Sarawak."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)

        nat_reqs = [r for r in det.requirements if r.type == RequirementType.NATIONALITY]
        assert len(nat_reqs) == 1
        assert nat_reqs[0].value == "Malaysian"
        # Sarawak preference must NOT become a mandatory state_of_origin rule!
        assert not any(r.type == RequirementType.STATE_OF_ORIGIN for r in det.requirements)
        assert any("sarawak" in c.source_excerpt.lower() for c in det.ambiguous_conditions)

        llm = _llm_base(
            requirements=[
                {
                    "type": "nationality",
                    "operator": "eq",
                    "value": "Malaysian",
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
                {
                    "type": "state_of_origin",
                    "operator": "eq",
                    "value": "Sarawak",
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert any(r.type == RequirementType.NATIONALITY for r in merged.requirements)
        assert not any(r.type == RequirementType.STATE_OF_ORIGIN for r in merged.requirements)


# =============================================================================
# M3-02: Service Bond Negation and Duration Interpretation
# =============================================================================


class TestM302ServiceBondInterpretation:
    @pytest.mark.parametrize(
        ("funding_text", "expected_required", "expected_years"),
        [
            ("No service bond required.", False, None),
            ("A service bond is not required.", False, None),
            ("No service bond is required for this 3-year programme.", False, None),
            ("This scholarship is bond-free.", False, None),
            ("Successful applicants must serve a 3-year service bond.", True, 3),
            ("A service bond is required upon graduation.", True, None),
            ("The scholarship covers a four-year degree programme.", None, None),
            ("Funding duration: 4 years. Service bond: 2 years.", True, 2),
            ("Tiada ikatan perkhidmatan diperlukan.", False, None),
            ("Tanpa ikatan kontrak.", False, None),
            (
                "Penerima diwajibkan berkhidmat selama 3 tahun selepas tamat pengajian.",
                True,
                3,
            ),
            ("无需履行服务合约。", False, None),
            ("毕业后须服务三年。", True, 3),
        ],
    )
    def test_deterministic_bond_matrix(
        self,
        funding_text: str,
        expected_required: bool | None,
        expected_years: int | None,
    ):
        snap = _snap(funding=funding_text)
        det = extract_structured_deterministically(snap)
        actual_required = det.coverage.bond_required if det.coverage else None
        actual_years = det.coverage.bond_years if det.coverage else None
        assert actual_required is expected_required
        assert actual_years == expected_years

    @pytest.mark.parametrize(
        "conditional_text",
        [
            "No service bond is required for the first 2 years.",
            "The service bond may be waived subject to approval.",
            "A 3-year bond applies only to overseas recipients.",
            (
                "No bond is required for local recipients, but overseas recipients "
                "must serve for 3 years."
            ),
        ],
    )
    def test_conditional_bond_preserved_as_uncertain_det_and_hybrid(self, conditional_text: str):
        snap = _snap(funding=conditional_text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is None
        assert det.coverage.bond_years is None
        assert det.coverage.bond_summary is not None
        assert any(
            conditional_text.rstrip(".").lower() in c.source_excerpt.lower()
            or "bond" in c.reason.lower()
            for c in det.ambiguous_conditions
        )

        # LLM must not collapse conditional bond into unconditional True/False
        llm = _llm_base(
            coverage={
                "summary": "Scholarship funding",
                "bond_required": True,
                "bond_years": 3,
            }
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.bond_required is None
        assert merged.coverage.bond_years is None
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged.extraction_warnings)

    def test_hybrid_bond_disagreement_and_unsupported_llm_guard(self):
        # 1. Source is explicitly bond-free for 3-year programme; LLM erroneously claims 3-year bond
        snap = _snap(funding="No service bond is required for this 3-year programme.")
        det = extract_structured_deterministically(snap)
        llm = _llm_base(
            coverage={
                "summary": "Scholarship funding",
                "bond_required": True,
                "bond_years": 3,
            }
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.bond_required is False
        assert merged.coverage.bond_years is None
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged.extraction_warnings)

        # 2. Missing bond info must not become confirmed bond-free (False) or bonded (True)
        snap_missing = _snap(funding="The scholarship covers a four-year degree programme.")
        det_missing = extract_structured_deterministically(snap_missing)
        llm_fabricate = _llm_base(
            coverage={
                "summary": "Four-year degree funding",
                "bond_required": False,
                "bond_years": None,
            }
        )
        merged_missing = merge_deterministic_and_llm_extraction(
            det_missing, llm_fabricate, snap_missing
        )
        assert merged_missing.coverage is not None
        assert merged_missing.coverage.bond_required is None
        assert merged_missing.coverage.bond_years is None

        # 3. Unrelated numbers near bond wording do not fabricate bond_years
        snap_unrelated = _snap(
            funding=(
                "Up to 50 scholars in Batch 2026 will receive funding. "
                "A service bond is required upon graduation."
            )
        )
        det_unrelated = extract_structured_deterministically(snap_unrelated)
        assert det_unrelated.coverage is not None
        assert det_unrelated.coverage.bond_required is True
        assert det_unrelated.coverage.bond_years is None


# =============================================================================
# M3-03: Context-Aware Funding Currency Identification
# =============================================================================


class TestM303FundingCurrencyIdentification:
    @pytest.mark.parametrize(
        ("eligibility", "funding", "expected_currency"),
        [
            ("", "Monthly allowance: RM1,500", "MYR"),
            ("", "Monthly allowance: RM 1,500", "MYR"),
            ("", "Monthly allowance: MYR1500", "MYR"),
            ("", "Monthly stipend of USD500", "USD"),
            ("", "Monthly stipend of USD 500", "USD"),
            ("", "Annual funding of GBP8000", "GBP"),
            ("", "Elaun bulanan sebanyak RM800", "MYR"),
            ("", "每月津贴为RM1,500。", "MYR"),
            ("", "Currency: MYR", "MYR"),
            ("", "Mata wang: MYR", "MYR"),
            ("Household income below RM5,000.", "", None),
            ("Household income below MYR 5000.", "Tuition fully covered.", None),
            ("Household income below USD 5000.", "Monthly allowance: 1500.", None),
            ("", "Monthly allowance: 1500.", None),
            ("", "Tuition fees fully covered.", None),
            ("", "Application processing fee: RM50.", None),
            ("Household income below RM5,000.", "Monthly stipend of USD500.", "USD"),
        ],
    )
    def test_deterministic_currency_matrix(
        self, eligibility: str, funding: str, expected_currency: str | None
    ):
        snap = _snap(eligibility=eligibility, funding=funding)
        det = extract_structured_deterministically(snap)
        actual = det.coverage.currency if det.coverage else None
        assert actual == expected_currency

    def test_hybrid_currency_accepts_attached_and_rejects_non_funding_currency(self):
        # Attached currency (USD500) with RM5,000 household income -> must resolve USD, not MYR
        snap = _snap(
            eligibility="Household income below RM5,000.",
            funding="Monthly stipend of USD500.",
        )
        det = extract_structured_deterministically(snap)
        llm_wrong = _llm_base(
            coverage={"summary": "Monthly stipend", "currency": "MYR", "monthly_allowance": 500}
        )
        merged = merge_deterministic_and_llm_extraction(det, llm_wrong, snap)
        assert merged.coverage is not None
        assert merged.coverage.currency == "USD"
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged.extraction_warnings)

        # Household income in USD + bare allowance 1500 -> LLM claiming USD must be rejected
        snap_none = _snap(
            eligibility="Household income below USD 5000.",
            funding="Monthly allowance: 1500.",
        )
        det_none = extract_structured_deterministically(snap_none)
        llm_guess = _llm_base(
            coverage={"summary": "Monthly allowance", "currency": "USD", "monthly_allowance": 1500}
        )
        merged_none = merge_deterministic_and_llm_extraction(det_none, llm_guess, snap_none)
        assert merged_none.coverage is not None
        assert merged_none.coverage.currency is None

    def test_multiple_conflicting_funding_currencies_preserve_uncertainty_and_warn(self):
        snap = _snap(funding="Tuition grant: GBP8,000. Monthly living allowance: MYR1,500.")
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.currency is None
        assert any(
            w.field == "coverage.currency" or "currency" in w.message.lower()
            for w in det.extraction_warnings
        )

        # Even if LLM picks one of the two currencies, hybrid must not arbitrarily choose one
        llm = _llm_base(coverage={"summary": "Tuition and allowance", "currency": "GBP"})
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.currency is None
        assert any("currency" in w.message.lower() for w in merged.extraction_warnings)

    def test_currency_punctuation_case_and_unrelated_paragraphs(self):
        # Mixed case + punctuation
        snap_case = _snap(funding="Monthly allowance (myr 1,200) and book grant.")
        det_case = extract_structured_deterministically(snap_case)
        assert det_case.coverage is not None and det_case.coverage.currency == "MYR"

        # Unrelated paragraph with monetary value (application fee) must not supply currency
        snap_fee = (
            "Merit Scholarship\nMerit Foundation\n\nIntake: 2026.\n\n"
            "How to Apply\nAn application processing fee of RM50 applies.\n\n"
            "Funding\nTuition fees fully covered.\n"
        )
        det_fee = extract_structured_deterministically(snap_fee)
        assert det_fee.coverage is not None and det_fee.coverage.currency is None


# =============================================================================
# Phase 1 Revision Regression Tests: R1, R2, R3, R4, R6, R7
# =============================================================================


class TestR1PunctuationIndependentPreferenceSeparation:
    def test_r1_01_no_comma_and_preference_det_and_hybrid_no_dup_ambig(self):
        sent = (
            "Applicants must have a minimum CGPA of 3.50 and preference is given "
            "to rural applicants."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)

        cgpas = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpas) == 1
        assert cgpas[0].operator == RequirementOperator.GTE
        assert cgpas[0].value == pytest.approx(3.5)
        assert cgpas[0].is_mandatory is True
        rural_ambig = [c for c in det.ambiguous_conditions if "rural" in c.source_excerpt.lower()]
        assert len(rural_ambig) == 1

        # Hybrid: LLM cites full sentence for CGPA and also emits a duplicate preference condition
        llm = _llm_base(
            requirements=[
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
                {
                    "type": "subjective_requirement",
                    "operator": "eq",
                    "value": True,
                    "is_mandatory": True,
                    "is_subjective": True,
                    "source_excerpt": "preference is given to rural applicants.",
                },
            ],
            ambiguous_conditions=[
                {
                    "source_excerpt": "Preference is given to rural applicants.",
                    "reason": "Non-mandatory rural preference.",
                }
            ],
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        merged_cgpas = [r for r in merged.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(merged_cgpas) == 1
        assert merged_cgpas[0].value == pytest.approx(3.5)
        assert merged_cgpas[0].is_mandatory is True
        assert not any(
            r.type == RequirementType.SUBJECTIVE_REQUIREMENT for r in merged.requirements
        )
        merged_rural = [
            c for c in merged.ambiguous_conditions if "rural" in c.source_excerpt.lower()
        ]
        assert len(merged_rural) == 1

    def test_r1_02_with_preference_given_clause(self):
        sent = (
            "Applicants must have a minimum CGPA of 3.50, with preference given "
            "to rural applicants."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)
        cgpas = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpas) == 1
        assert cgpas[0].value == pytest.approx(3.5)
        assert any("rural" in c.source_excerpt.lower() for c in det.ambiguous_conditions)

        llm = _llm_base(
            requirements=[
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                }
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert [
            r.value for r in merged.requirements if r.type == RequirementType.ACADEMIC_CGPA
        ] == [pytest.approx(3.5)]

    def test_r1_03_required_and_preferred_cgpa_without_comma(self):
        sent = "A minimum CGPA of 3.50 is required and a CGPA of 3.80 is preferred."
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)
        cgpas = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpas) == 1
        assert cgpas[0].value == pytest.approx(3.5)
        assert any("3.80" in c.source_excerpt for c in det.ambiguous_conditions)

        llm = _llm_base(
            requirements=[
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.8,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        merged_cgpas = [r for r in merged.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(merged_cgpas) == 1
        assert merged_cgpas[0].value == pytest.approx(3.5)

    def test_r1_04_preference_first_no_comma_and_all_applicants_must(self):
        sent = (
            "Preference is given to rural applicants and all applicants must have "
            "a minimum CGPA of 3.50."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)
        cgpas = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpas) == 1
        assert cgpas[0].value == pytest.approx(3.5)
        assert any("rural" in c.source_excerpt.lower() for c in det.ambiguous_conditions)

    def test_r1_06_citizenship_and_johor_preference_no_comma(self):
        sent = (
            "Applicants must be Malaysian citizens and preference is given to "
            "applicants from Johor."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)
        assert any(
            r.type == RequirementType.NATIONALITY and r.value == "Malaysian"
            for r in det.requirements
        )
        assert not any(r.type == RequirementType.STATE_OF_ORIGIN for r in det.requirements)
        assert any("johor" in c.source_excerpt.lower() for c in det.ambiguous_conditions)

        llm = _llm_base(
            requirements=[
                {
                    "type": "nationality",
                    "operator": "eq",
                    "value": "Malaysian",
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
                {
                    "type": "state_of_origin",
                    "operator": "eq",
                    "value": "Johor",
                    "is_mandatory": True,
                    "source_excerpt": sent,
                },
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert any(r.type == RequirementType.NATIONALITY for r in merged.requirements)
        assert not any(r.type == RequirementType.STATE_OF_ORIGIN for r in merged.requirements)

    def test_r1_07_income_and_single_parent_preference_no_comma(self):
        sent = (
            "Household income must not exceed RM5,000 and preference is given "
            "to applicants from single-parent families."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)
        incomes = [r for r in det.requirements if r.type == RequirementType.HOUSEHOLD_INCOME_MAX]
        assert len(incomes) == 1
        assert incomes[0].operator == RequirementOperator.LTE
        assert incomes[0].value == 5000
        assert any("single-parent" in c.source_excerpt.lower() for c in det.ambiguous_conditions)

    def test_r1_09_chinese_no_punctuation_mixed_mandatory_and_preference(self):
        sent = "申请者必须拥有至少3.50的CGPA并优先考虑来自农村地区的学生。"
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)
        cgpas = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpas) == 1
        assert cgpas[0].value == pytest.approx(3.5)
        assert any("优先考虑" in c.source_excerpt for c in det.ambiguous_conditions)

    def test_r1_11_field_of_study_conjunction_not_corrupted(self):
        snap = _snap(
            eligibility="Only applicants studying Engineering and Computer Science may apply."
        )
        det = extract_structured_deterministically(snap)
        fields = [r for r in det.requirements if r.type == RequirementType.FIELD_OF_STUDY]
        assert len(fields) == 1
        assert fields[0].value == ["Engineering", "Computer Science"]

    def test_r1_12_punctuation_variants_logically_equivalent(self):
        variants = (
            (
                "Applicants must have a minimum CGPA of 3.50 and preference is given "
                "to rural applicants."
            ),
            (
                "Applicants must have a minimum CGPA of 3.50, and preference is given "
                "to rural applicants."
            ),
            "Applicants must have a minimum CGPA of 3.50; preference is given to rural applicants.",
            (
                "Applicants must have a minimum CGPA of 3.50, with preference given "
                "to rural applicants."
            ),
        )
        results = []
        for variant in variants:
            det = extract_structured_deterministically(_snap(eligibility=variant))
            mandatory = [
                (r.type.value, r.operator.value, r.value)
                for r in det.requirements
                if r.is_mandatory
            ]
            results.append(mandatory)
        for res in results:
            assert res == [("academic_cgpa", "gte", 3.5)]


class TestR2CompleteBondNegationAndOptionality:
    @pytest.mark.parametrize(
        ("funding_text", "expected_required", "expected_years"),
        [
            ("Service bond: None.", False, None),
            ("Service bond: not required.", False, None),
            ("Service bond: 0 years.", False, None),
            ("Bond duration: Nil.", False, None),
            ("No service bond is imposed.", False, None),
            ("The service bond is optional.", None, None),
            ("Applicants are not required to serve for 3 years.", None, None),
            ("Recipients are not required to serve the sponsoring organisation.", False, None),
            ("A service bond may be waived subject to approval.", None, None),
            ("Recipients are exempt from the service bond.", False, None),
            ("Applicants must serve for 3 years upon graduation.", True, 3),
            ("The service bond is required, but the duration has not been determined.", True, None),
            ("Ikatan perkhidmatan: Tiada.", False, None),
            ("Penerima tidak diwajibkan berkhidmat selepas tamat pengajian.", False, None),
            ("无需服务三年。", None, None),
            ("服务合约：无。", False, None),
            ("Funding duration: 4 years. Service bond: 2 years.", True, 2),
            ("The scholarship covers a four-year programme.", None, None),
        ],
    )
    def test_r2_bond_negation_optional_and_affirmative_matrix(
        self,
        funding_text: str,
        expected_required: bool | None,
        expected_years: int | None,
    ):
        snap = _snap(funding=funding_text)
        det = extract_structured_deterministically(snap)
        actual_required = det.coverage.bond_required if det.coverage else None
        actual_years = det.coverage.bond_years if det.coverage else None
        assert actual_required is expected_required
        assert actual_years == expected_years

        # Hybrid: unsupported LLM claiming 3-year bond must not override negation or uncertainty
        if expected_required in (False, None):
            llm = _llm_base(
                coverage={
                    "summary": "Scholarship funding",
                    "bond_required": True,
                    "bond_years": 3,
                }
            )
            merged = merge_deterministic_and_llm_extraction(det, llm, snap)
            assert merged.coverage is not None
            assert merged.coverage.bond_required is expected_required
            assert merged.coverage.bond_years is None
            assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged.extraction_warnings)

    @pytest.mark.parametrize(
        "uncertain_text",
        [
            "The service bond is optional.",
            "Applicants are not required to serve for 3 years.",
            "A service bond may be waived subject to approval.",
            "无需服务三年。",
        ],
    )
    def test_r2_optional_and_duration_negated_preserved_for_review(self, uncertain_text: str):
        snap = _snap(funding=uncertain_text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is None
        assert det.coverage.bond_years is None
        assert det.coverage.bond_summary is not None
        assert len(det.ambiguous_conditions) >= 1


class TestR3MultipleAndScopedBondDurations:
    def test_r3_01_02_local_and_overseas_bond_order_independent(self):
        s1 = (
            "A 2-year bond applies to local students and a 4-year bond applies "
            "to overseas students."
        )
        s2 = (
            "A 4-year bond applies to overseas students and a 2-year bond applies "
            "to local students."
        )
        for text in (s1, s2):
            snap = _snap(funding=text)
            det = extract_structured_deterministically(snap)
            assert det.coverage is not None
            assert det.coverage.bond_required is None
            assert det.coverage.bond_years is None
            assert det.coverage.bond_summary is not None
            assert "2-year" in det.coverage.bond_summary and "4-year" in det.coverage.bond_summary
            assert len(det.ambiguous_conditions) >= 1
            assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in det.extraction_warnings)

            # LLM attempting to flatten to 2-year bond must be blocked
            llm = _llm_base(
                coverage={"summary": "Scholarship", "bond_required": True, "bond_years": 2}
            )
            merged = merge_deterministic_and_llm_extraction(det, llm, snap)
            assert merged.coverage is not None
            assert merged.coverage.bond_required is None
            assert merged.coverage.bond_years is None

    def test_r3_03_undergraduate_vs_postgraduate_bond_durations(self):
        text = (
            "Undergraduate recipients must serve for 2 years while postgraduate "
            "recipients must serve for 4 years."
        )
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is None
        assert det.coverage.bond_years is None
        assert len(det.ambiguous_conditions) >= 1
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in det.extraction_warnings)

    def test_r3_04_bond_free_local_but_overseas_three_years(self):
        text = "Local recipients are bond-free, but overseas recipients must serve for 3 years."
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is None
        assert det.coverage.bond_years is None
        assert len(det.ambiguous_conditions) >= 1

    def test_r3_05_repeated_equivalent_three_year_bond_no_conflict(self):
        text = "The service bond is 3 years. Successful applicants must serve for 3 years."
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is True
        assert det.coverage.bond_years == 3
        assert not any(w.code == "EXTRACTION_DISAGREEMENT" for w in det.extraction_warnings)

    def test_r3_06_conflicting_bond_durations_warn_and_leave_unresolved(self):
        text = "Service bond: 2 years. Service bond: 4 years."
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_years is None
        assert any(
            w.code == "EXTRACTION_DISAGREEMENT" and "bond" in (w.field or "")
            for w in det.extraction_warnings
        )

    def test_r3_07_programme_four_years_and_serve_two_years(self):
        text = "The programme lasts four years and recipients must serve for two years."
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is True
        assert det.coverage.bond_years == 2

    def test_r3_08_range_bond_duration_unresolved(self):
        text = "Recipients must serve for between 2 and 4 years depending on their programme."
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_years is None
        assert det.coverage.bond_summary is not None
        assert len(det.ambiguous_conditions) >= 1

    def test_r3_09_minimum_qualified_bond_duration_not_flattened(self):
        text = "Recipients must serve for at least 3 years."
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is True
        assert det.coverage.bond_years is None
        assert (
            det.coverage.bond_summary is not None
            and "at least 3 years" in det.coverage.bond_summary
        )
        assert any("at least 3 years" in c.source_excerpt.lower() for c in det.ambiguous_conditions)

    @pytest.mark.parametrize(
        "text",
        [
            (
                "Penerima dalam negara berkhidmat selama 2 tahun manakala "
                "penerima luar negara berkhidmat selama 4 tahun."
            ),
            "本地受惠者须服务2年，而海外受惠者须服务4年。",
        ],
    )
    def test_r3_10_multilingual_conditional_bond_statements(self, text: str):
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is None
        assert det.coverage.bond_years is None
        assert len(det.ambiguous_conditions) >= 1


class TestR4AndR6CurrencyContextAttributionAndISO4217:
    @pytest.mark.parametrize(
        ("text", "expected_currency", "expect_warning"),
        [
            ("Household income currency: USD. Monthly allowance: 1500.", None, False),
            ("Household income currency: MYR. Tuition fully covered.", None, False),
            (
                "Monthly allowance: RM1,500 and household income must be below RM5,000.",
                "MYR",
                False,
            ),
            (
                "Household income must be below RM5,000 and monthly allowance is USD500.",
                "USD",
                False,
            ),
            ("Application fee currency: GBP. Monthly allowance: 500.", None, False),
            ("Application fee: RM50. Monthly stipend: USD500.", "USD", False),
            ("Monthly allowance: 1500.", None, False),
            ("Currency: MYR", "MYR", False),
            ("Funding currency: USD", "USD", False),
            ("Mata wang pendapatan isi rumah: MYR.", None, False),
            ("Elaun bulanan RM800 dan pendapatan keluarga di bawah RM5,000.", "MYR", False),
            ("Monthly allowance: RM1,500 or USD500.", None, True),
            ("Monthly allowance: RM1,500. Tuition support: USD5,000.", None, True),
            ("Monthly allowance: 1,500. Tuition fees of USD5,000 are covered.", None, True),
            ("Household income below USD5000. Tuition fully covered.", None, False),
        ],
    )
    def test_r4_currency_context_attribution_matrix(
        self, text: str, expected_currency: str | None, expect_warning: bool
    ):
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        actual = det.coverage.currency if det.coverage else None
        assert actual == expected_currency
        if expect_warning:
            assert any(
                w.field == "coverage.currency" or "currency" in w.message.lower()
                for w in det.extraction_warnings
            )

    def test_r4_mixed_allowance_and_income_preserves_both_det_and_hybrid(self):
        text = "Monthly allowance: RM1,500 and household income must be below RM5,000."
        snap = _snap(eligibility=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None and det.coverage.currency == "MYR"
        incomes = [r for r in det.requirements if r.type == RequirementType.HOUSEHOLD_INCOME_MAX]
        assert len(incomes) == 1 and incomes[0].value == 5000

        # Also check hybrid rejects USD hallucinated from "Household income currency: USD."
        snap_inc_curr = _snap(funding="Household income currency: USD. Monthly allowance: 1500.")
        det_inc_curr = extract_structured_deterministically(snap_inc_curr)
        llm_inc_curr = _llm_base(
            coverage={"summary": "Monthly allowance", "currency": "USD", "monthly_allowance": 1500}
        )
        merged = merge_deterministic_and_llm_extraction(det_inc_curr, llm_inc_curr, snap_inc_curr)
        assert merged.coverage is not None and merged.coverage.currency is None

    @pytest.mark.parametrize(
        ("text", "expected_currency"),
        [
            ("Currency: AED", "AED"),
            ("Monthly stipend of AED1500", "AED"),
            ("Funding currency: SAR", "SAR"),
            ("Annual allowance of QAR 10,000", "QAR"),
            ("Monthly allowance: OMR 300", "OMR"),
            ("Annual grant of KWD 2,000", "KWD"),
            ("Monthly stipend: BHD 250", "BHD"),
            ("Monthly allowance: TWD 15,000", "TWD"),
            ("Annual grant of PHP 80,000", "PHP"),
            ("Monthly stipend of VND 5,000,000", "VND"),
            ("Monthly stipend: PKR 40,000", "PKR"),
            ("Annual award: BDT 120,000", "BDT"),
            ("Annual bursary: ZAR 50,000", "ZAR"),
            ("Monthly stipend: SEK 10,000", "SEK"),
            ("Annual funding: NOK 120,000", "NOK"),
            ("Monthly allowance: DKK 6,500", "DKK"),
            ("Currency: XYZ", None),
            ("Applicants must have an SPM qualification.", None),
            ("Household income below AED5000.", None),
            ("Monthly allowance of $500.", None),
            ("All 500 students receive mentorship.", None),
        ],
    )
    def test_r6_iso_4217_valid_currencies_and_false_positive_guards(
        self, text: str, expected_currency: str | None
    ):
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        actual = det.coverage.currency if det.coverage else None
        assert actual == expected_currency


# =============================================================================
# Phase 1B Regression Tests: R1, R2, R3, R4, R6, R7
# =============================================================================


class TestPhase1BR1MandatoryAndPreference:
    def test_r1_repro_and_those_preferred_det_and_hybrid_with_provenance(self):
        sent = (
            "Applicants must have a minimum CGPA of 3.50 and those from rural areas are preferred."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)

        cgpas = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpas) == 1
        assert cgpas[0].operator == RequirementOperator.GTE
        assert cgpas[0].value == pytest.approx(3.5)
        assert cgpas[0].is_mandatory is True
        assert cgpas[0].source_doc_id == "doc_main"
        rural_ambig = [c for c in det.ambiguous_conditions if "rural" in c.source_excerpt.lower()]
        assert len(rural_ambig) == 1

        # Hybrid: LLM emits full-sentence excerpt for CGPA 3.50 and tries to make rural mandatory
        llm = _llm_base(
            requirements=[
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sent,
                    "source_doc_id": "doc_main",
                },
                {
                    "type": "subjective_requirement",
                    "operator": "eq",
                    "value": True,
                    "is_mandatory": True,
                    "is_subjective": True,
                    "source_excerpt": "those from rural areas are preferred.",
                },
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        merged_cgpas = [r for r in merged.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(merged_cgpas) == 1
        assert merged_cgpas[0].operator == RequirementOperator.GTE
        assert merged_cgpas[0].value == pytest.approx(3.5)
        assert merged_cgpas[0].is_mandatory is True
        assert merged_cgpas[0].source_doc_id == "doc_main"
        assert not any(
            r.type == RequirementType.SUBJECTIVE_REQUIREMENT for r in merged.requirements
        )
        merged_rural = [
            c for c in merged.ambiguous_conditions if "rural" in c.source_excerpt.lower()
        ]
        assert len(merged_rural) == 1

        # LLM-only candidate (empty deterministic requirements) still survives full-sentence guard
        det_empty = det.model_copy(update={"requirements": []})
        merged_llm_only = merge_deterministic_and_llm_extraction(det_empty, llm, snap)
        llm_only_cgpas = [
            r for r in merged_llm_only.requirements if r.type == RequirementType.ACADEMIC_CGPA
        ]
        assert len(llm_only_cgpas) == 1
        assert llm_only_cgpas[0].value == pytest.approx(3.5)
        assert llm_only_cgpas[0].source_doc_id == "doc_main"

    @pytest.mark.parametrize(
        "sent",
        [
            "Applicants must have a minimum CGPA of 3.50 and those from rural areas are preferred.",
            "Those from rural areas are preferred and applicants must have a minimum CGPA of 3.50.",
            (
                "Applicants must have a minimum CGPA of 3.50 and applicants from rural "
                "areas are preferred."
            ),
            "Applicants must have a minimum CGPA of 3.50 but rural applicants are preferred.",
            "Applicants must have a minimum CGPA of 3.50 while rural applicants are preferred.",
            "Applicants must have a minimum CGPA of 3.50; rural applicants are preferred.",
            (
                "Pemohon mesti mempunyai PNGK minimum 3.50 dan mereka dari kawasan "
                "luar bandar diutamakan."
            ),
            "申请者必须拥有至少3.50的CGPA并且来自农村地区的申请者将被优先考虑。",
        ],
    )
    def test_r1_clause_connectors_and_multilingual_variants(self, sent: str):
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)
        cgpas = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpas) == 1
        assert cgpas[0].operator == RequirementOperator.GTE
        assert cgpas[0].value == pytest.approx(3.5)
        assert cgpas[0].is_mandatory is True
        assert len(det.ambiguous_conditions) >= 1

    def test_r1_mandatory_and_preferred_cgpa_and_compound_np_protection(self):
        # Mandatory + preferred CGPA joined by 'while' and 'and those'
        sent = (
            "Applicants must have a minimum CGPA of 3.50 while those with a CGPA "
            "of 3.80 are preferred."
        )
        snap = _snap(eligibility=sent)
        det = extract_structured_deterministically(snap)
        cgpas = [r for r in det.requirements if r.type == RequirementType.ACADEMIC_CGPA]
        assert len(cgpas) == 1
        assert cgpas[0].value == pytest.approx(3.5)
        assert any("3.80" in c.source_excerpt for c in det.ambiguous_conditions)

        # Preferred-only CGPA without mandatory threshold
        snap_pref = _snap(eligibility="A CGPA of 3.70 is preferred.")
        det_pref = extract_structured_deterministically(snap_pref)
        assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in det_pref.requirements)
        assert any("3.70" in c.source_excerpt for c in det_pref.ambiguous_conditions)

        # Compound noun phrase with 'and' sharing single preference predicate stays preference-only
        snap_np = _snap(
            eligibility="Applicants studying Engineering and Computer Science are preferred."
        )
        det_np = extract_structured_deterministically(snap_np)
        assert not any(r.type == RequirementType.FIELD_OF_STUDY for r in det_np.requirements)
        assert len(det_np.ambiguous_conditions) >= 1

        # Existing negation & waiver still suppress mandatory CGPA
        for neg in (
            "No minimum CGPA of 3.50 is required.",
            "The minimum CGPA of 3.50 is waived for diploma holders.",
        ):
            det_neg = extract_structured_deterministically(_snap(eligibility=neg))
            assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in det_neg.requirements)


class TestPhase1BR2ConditionalBondNegationAndWaiver:
    def test_r2_repro_a_no_bond_unless_overseas_det_and_hybrid(self):
        sent = "No service bond is required unless the recipient studies overseas."
        snap = _snap(funding=sent)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is None
        assert det.coverage.bond_years is None
        assert det.coverage.bond_summary is not None
        assert "overseas" in det.coverage.bond_summary.lower()
        assert any("overseas" in c.source_excerpt.lower() for c in det.ambiguous_conditions)
        assert any(
            "bond" in (w.field or "").lower() or "bond" in w.message.lower()
            for w in det.extraction_warnings
        )

        # Hybrid: LLM claiming unconditional bond_required=False or True must be rejected
        for llm_req in (False, True):
            llm = _llm_base(
                coverage={
                    "summary": "Scholarship",
                    "bond_required": llm_req,
                    "bond_years": None,
                }
            )
            merged = merge_deterministic_and_llm_extraction(det, llm, snap)
            assert merged.coverage is not None
            assert merged.coverage.bond_required is None
            assert merged.coverage.bond_years is None
            assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged.extraction_warnings)

    def test_r2_repro_b_required_but_may_be_waived_continuation_clause(self):
        sent = "A service bond is required but may be waived subject to approval."
        snap = _snap(funding=sent)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is None
        assert det.coverage.bond_years is None
        assert det.coverage.bond_summary is not None
        assert "waived" in det.coverage.bond_summary.lower()
        assert any("waived" in c.source_excerpt.lower() for c in det.ambiguous_conditions)
        assert any(
            "bond" in (w.field or "").lower() or "bond" in w.message.lower()
            for w in det.extraction_warnings
        )

        llm = _llm_base(
            coverage={"summary": "Scholarship", "bond_required": True, "bond_years": None}
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.bond_required is None
        assert merged.coverage.bond_years is None
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged.extraction_warnings)

    @pytest.mark.parametrize(
        "sent",
        [
            "No service bond is required except when the recipient studies overseas.",
            "The service bond is conditional upon overseas placement.",
            "Service bond requirements apply depending on study destination.",
            "Service bond is applicable only to overseas scholars.",
            "A service bond is required, subject to approval for waiver.",
            (
                "Tiada ikatan perkhidmatan diperlukan kecuali penerima melanjutkan "
                "pengajian di luar negara."
            ),
            "Ikatan perkhidmatan diperlukan tetapi boleh dikecualikan tertakluk kepada kelulusan.",
            "除非在海外深造，否则无需履行服务合约。",
            "须履行服务合约，但经批准可豁免。",
        ],
    )
    def test_r2_multilingual_conditional_and_exception_bond_variants(self, sent: str):
        snap = _snap(funding=sent)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is None
        assert det.coverage.bond_years is None
        assert len(det.ambiguous_conditions) >= 1
        assert any(
            "bond" in (w.field or "").lower() or "bond" in w.message.lower()
            for w in det.extraction_warnings
        )


class TestPhase1BR3CoordinatedAndScopedBondDurations:
    @pytest.mark.parametrize(
        "sent",
        [
            "Service bond: 2 years for local students and 4 years for overseas students.",
            "Service bond: 4 years for overseas students and 2 years for local students.",
            "Service bond: 2 years locally or 4 years overseas.",
            "Service bond — Undergraduate: 2 years, postgraduate: 3 years.",
            "Service bond:\nUndergraduate: 2 years\nPostgraduate: 3 years",
            (
                "Ikatan perkhidmatan: 2 tahun untuk pelajar dalam negara dan "
                "4 tahun untuk pelajar luar negara."
            ),
            "服务合约：本地学生2年，海外学生4年。",
        ],
    )
    def test_r3_coordinated_scoped_bond_durations_preserve_required_and_null_years(self, sent: str):
        snap = _snap(funding=sent)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is True
        assert det.coverage.bond_years is None
        assert det.coverage.bond_summary is not None
        assert not any(r.type == RequirementType.STUDY_LEVEL for r in det.requirements)
        assert len(det.ambiguous_conditions) >= 1
        assert any(
            w.code == "EXTRACTION_DISAGREEMENT" and "bond" in (w.field or "")
            for w in det.extraction_warnings
        )

        # Hybrid: LLM attempting to pick first/shortest duration (2) must be blocked
        llm = _llm_base(coverage={"summary": "Scholarship", "bond_required": True, "bond_years": 2})
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.bond_required is True
        assert merged.coverage.bond_years is None
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged.extraction_warnings)

    def test_r3_repeated_identical_single_non_bond_and_waiver_combinations(self):
        # Repeated identical coordinated durations -> 3 years, no conflict
        snap_same = _snap(
            funding="Service bond: 3 years for local students and 3 years for overseas students."
        )
        det_same = extract_structured_deterministically(snap_same)
        assert det_same.coverage is not None
        assert det_same.coverage.bond_required is True
        assert det_same.coverage.bond_years == 3
        assert not any(w.code == "EXTRACTION_DISAGREEMENT" for w in det_same.extraction_warnings)

        # Single explicit unconditional bond duration
        snap_single = _snap(funding="Service bond: 3 years.")
        det_single = extract_structured_deterministically(snap_single)
        assert det_single.coverage is not None
        assert det_single.coverage.bond_required is True
        assert det_single.coverage.bond_years == 3

        # Non-bond durations (programme, funding, internship, application period) ignored
        snap_noise = _snap(
            funding=(
                "The degree programme lasts 4 years, scholarship funding duration is 4 years, "
                "internship duration is 1 year, application period is 2 months, and "
                "service bond: 2 years."
            )
        )
        det_noise = extract_structured_deterministically(snap_noise)
        assert det_noise.coverage is not None
        assert det_noise.coverage.bond_required is True
        assert det_noise.coverage.bond_years == 2

        # Conditional scoped durations combined with a waiver -> bond_required=None, bond_years=None
        snap_waiver = _snap(
            funding=(
                "Service bond: 2 years for local students and 4 years for overseas students, "
                "which may be waived subject to approval."
            )
        )
        det_waiver = extract_structured_deterministically(snap_waiver)
        assert det_waiver.coverage is not None
        assert det_waiver.coverage.bond_required is None
        assert det_waiver.coverage.bond_years is None
        assert len(det_waiver.ambiguous_conditions) >= 1
        assert any(
            "bond" in (w.field or "").lower() or "bond" in w.message.lower()
            for w in det_waiver.extraction_warnings
        )


class TestPhase1BR4FinancialComponentAndCurrency:
    @pytest.mark.parametrize(
        "funding_text",
        [
            "Monthly allowance: 1500. Tuition currency: USD.",
            "Tuition currency: USD. Monthly allowance: 1500.",
            "Monthly allowance of 1500, tuition: USD5000.",
            "Tuition: USD5000, monthly allowance of 1500.",
        ],
    )
    def test_r4_repro_a_b_bare_allowance_with_tuition_usd_det_and_hybrid(self, funding_text: str):
        snap = _snap(funding=funding_text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.monthly_allowance == pytest.approx(1500.0)
        assert det.coverage.currency is None
        assert any(
            w.code == "EXTRACTION_DISAGREEMENT" and w.field == "coverage.currency"
            for w in det.extraction_warnings
        )
        # Tuition currency evidence preserved separately (tuition or ambiguous_conditions/notes)
        preserved = " ".join(
            filter(
                None,
                [
                    det.coverage.tuition,
                    det.coverage.notes,
                    det.coverage.summary,
                    *(c.source_excerpt for c in det.ambiguous_conditions),
                ],
            )
        )
        assert "USD" in preserved

        # Hybrid: LLM attempting to attach USD globally to the allowance must be rejected
        llm = _llm_base(
            coverage={
                "summary": "Monthly allowance and tuition",
                "currency": "USD",
                "monthly_allowance": 1500,
                "tuition": "USD 5000",
            }
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.monthly_allowance == pytest.approx(1500.0)
        assert merged.coverage.monthly_stipend is None
        assert merged.coverage.currency is None
        assert any(w.field == "coverage.currency" for w in merged.extraction_warnings)

    @pytest.mark.parametrize(
        "funding_text",
        [
            "Monthly allowance: RM1,500 and application fee: USD50.",
            "Application fee: USD50 and monthly allowance: RM1,500.",
            "Elaun bulanan RM1,500 dan yuran permohonan USD50.",
            "每月津贴为RM1,500，申请费为USD50。",
        ],
    )
    def test_r4_repro_c_allowance_with_application_fee_preserves_myr_and_amount(
        self, funding_text: str
    ):
        snap = _snap(funding=funding_text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.monthly_allowance == pytest.approx(1500.0)
        assert det.coverage.currency == "MYR"
        assert not any(w.field == "coverage.currency" for w in det.extraction_warnings)

        # Hybrid: LLM claiming USD from application fee must be rejected in favour of MYR
        llm = _llm_base(
            coverage={
                "summary": "Monthly allowance",
                "currency": "USD",
                "monthly_allowance": 1500,
            }
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.monthly_allowance == pytest.approx(1500.0)
        assert merged.coverage.currency == "MYR"

    @pytest.mark.parametrize(
        ("funding_text", "expected_allowance", "expected_currency", "expect_curr_warning"),
        [
            ("Monthly stipend of AED1500.", 1500.0, "AED", False),
            ("Monthly stipend of AED 1,500.", 1500.0, "AED", False),
            ("Monthly allowance: £1,200.", 1200.0, "GBP", False),
            ("Monthly living allowance: €1,500.", 1500.0, "EUR", False),
            ("Monthly stipend: US$1,000.", 1000.0, "USD", False),
            ("Monthly allowance: S$1,200.", 1200.0, "SGD", False),
            ("Funding currency: SGD. Monthly allowance: 1,200.", 1200.0, "SGD", False),
            ("Monthly allowance: RM1,500, book allowance: RM500.", 1500.0, "MYR", False),
            ("Monthly allowance: RM1,500 or USD500.", None, None, True),
            ("Annual grant of RM12,000.", None, "MYR", False),
            ("Tuition fees of RM10,000 per year.", None, "MYR", False),
            ("Annual allowance of QAR 10,000.", None, "QAR", False),
            ("Bantuan tahunan RM6,000.", None, "MYR", False),
            ("每年资助RM10,000。", None, "MYR", False),
            ("Elaun bulanan sebanyak RM800.", 800.0, "MYR", False),
            ("每月生活费为CNY2,000。", 2000.0, "CNY", False),
            ("Financial support details will be announced later.", None, None, False),
        ],
    )
    def test_r4_financial_component_matrix(
        self,
        funding_text: str,
        expected_allowance: float | None,
        expected_currency: str | None,
        expect_curr_warning: bool,
    ):
        snap = _snap(funding=funding_text)
        det = extract_structured_deterministically(snap)
        actual_allowance = det.coverage.monthly_allowance if det.coverage else None
        actual_currency = det.coverage.currency if det.coverage else None
        assert actual_allowance == expected_allowance
        assert actual_currency == expected_currency
        if expect_curr_warning:
            assert any(w.field == "coverage.currency" for w in det.extraction_warnings)

    def test_r4_hybrid_does_not_infer_monthly_from_annual_amount(self):
        snap = _snap(funding="Annual grant of RM12,000.")
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.monthly_allowance is None
        assert det.coverage.currency == "MYR"

        # If LLM tries to divide annual 12,000 by 12 into monthly_allowance=1000, reject it
        llm = _llm_base(
            coverage={
                "summary": "Annual grant of RM12,000",
                "currency": "MYR",
                "monthly_allowance": 1000,
            }
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.monthly_allowance is None
        assert merged.coverage.currency == "MYR"


class TestPhase1BR6ISOCurrencyAmbiguousCodes:
    @pytest.mark.parametrize(
        ("funding_text", "expected_currency", "expected_allowance"),
        [
            ("Monthly stipend: TRY 1500.", "TRY", 1500.0),
            ("Monthly stipend: TRY1500.", "TRY", 1500.0),
            ("Monthly stipend: PEN 1500.", "PEN", 1500.0),
            ("Monthly stipend: PEN1500.", "PEN", 1500.0),
            ("Monthly stipend: 1500 TRY.", "TRY", 1500.0),
            ("Funding currency: TRY", "TRY", None),
        ],
    )
    def test_r6_ambiguous_uppercase_iso_positive_monetary_context(
        self,
        funding_text: str,
        expected_currency: str,
        expected_allowance: float | None,
    ):
        snap = _snap(funding=funding_text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.currency == expected_currency
        assert det.coverage.monthly_allowance == expected_allowance

        llm = _llm_base(
            coverage={
                "summary": "Monthly stipend",
                "currency": expected_currency,
                "monthly_allowance": expected_allowance,
            }
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.currency == expected_currency

    @pytest.mark.parametrize(
        "text",
        [
            "Applicants should try again.",
            "Bring a pen to the interview.",
            "TRY to submit your application.",
            "A PEN is required.",
            "ALL 500 scholarship recipients receive mentorship.",
            "TOP 10 scholarship applicants receive mentorship.",
            "Monthly stipend: XYZ 1500.",
            "Funding currency: XYZ.",
        ],
    )
    def test_r6_ambiguous_ordinary_words_and_invalid_codes_rejected(self, text: str):
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert (det.coverage.currency if det.coverage else None) is None

        # Hybrid: LLM attempting to claim TRY/PEN/ALL/TOP/XYZ on non-monetary text is rejected
        llm = _llm_base(coverage={"summary": "Scholarship", "currency": "TRY"})
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.currency is None


# =============================================================================
# Phase 1C Regression Tests: C1, C3, C4, C5
# =============================================================================


class TestPhase1CC1CrossSentenceBondWaivers:
    def test_c1_01_two_year_bond_followed_by_it_may_be_waived(self):
        text = "A two-year service bond is required. It may be waived subject to approval."
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is None
        assert det.coverage.bond_years is None
        assert det.coverage.bond_summary is not None
        assert "waived" in det.coverage.bond_summary.lower()
        assert any("waived" in c.source_excerpt.lower() for c in det.ambiguous_conditions)
        assert any(
            "bond" in (w.field or "").lower() or "bond" in w.message.lower()
            for w in det.extraction_warnings
        )
        assert not any(r.type == RequirementType.STUDY_LEVEL for r in det.requirements)

        # Hybrid: LLM claiming unconditional 2-year bond must be blocked
        llm = _llm_base(coverage={"summary": "Scholarship", "bond_required": True, "bond_years": 2})
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.bond_required is None
        assert merged.coverage.bond_years is None
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged.extraction_warnings)

    def test_c1_02_three_year_bond_followed_by_this_obligation_waived_upon_approval(self):
        text = "A three-year bond applies. This obligation may be waived upon approval."
        snap = _snap(funding=text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_required is None
        assert det.coverage.bond_years is None
        assert det.coverage.bond_summary is not None
        assert "waived" in det.coverage.bond_summary.lower()
        assert any("waived" in c.source_excerpt.lower() for c in det.ambiguous_conditions)
        assert any(
            "bond" in (w.field or "").lower() or "bond" in w.message.lower()
            for w in det.extraction_warnings
        )

    def test_c1_03_04_05_non_bond_following_sentence_and_unconditional_preserved(self):
        # Case 3: tuition fee waiver does NOT make the preceding bond conditional
        snap_tuition = _snap(
            funding="A service bond is required. The tuition fee may be waived subject to approval."
        )
        det_tuition = extract_structured_deterministically(snap_tuition)
        assert det_tuition.coverage is not None
        assert det_tuition.coverage.bond_required is True
        assert det_tuition.coverage.bond_years is None
        assert not any(
            w.code == "BOND_CLARIFICATION_REQUIRED" for w in det_tuition.extraction_warnings
        )

        # Case 4: unrelated transcript sentence preserves 2-year unconditional bond
        snap_doc = _snap(
            funding=(
                "A two-year service bond is required. "
                "Applicants must submit their academic transcript."
            )
        )
        det_doc = extract_structured_deterministically(snap_doc)
        assert det_doc.coverage is not None
        assert det_doc.coverage.bond_required is True
        assert det_doc.coverage.bond_years == 2
        assert not any(w.code == "BOND_CLARIFICATION_REQUIRED" for w in det_doc.extraction_warnings)

        # Case 5: explicit no service bond preserved
        snap_none = _snap(funding="No service bond is required.")
        det_none = extract_structured_deterministically(snap_none)
        assert det_none.coverage is not None
        assert det_none.coverage.bond_required is False
        assert det_none.coverage.bond_years is None

        # Separate paragraph / section does NOT propagate bond context
        snap_sep = (
            "Test Prog\nTest Prov\nIntake: 2026.\n\n"
            "Funding\nA two-year service bond is required.\n\n"
            "Eligibility\nIt may be waived subject to approval.\n"
        )
        det_sep = extract_structured_deterministically(snap_sep)
        assert det_sep.coverage is not None
        assert det_sep.coverage.bond_required is True
        assert det_sep.coverage.bond_years == 2


class TestPhase1CC3MonthlyStipendSafeguards:
    @pytest.mark.parametrize(
        "funding_text",
        [
            "Monthly allowance: RM1,500 to RM2,000.",
            "Monthly allowance: RM1,500 to 2,000.",
            "Monthly allowance: USD1500. Monthly allowance: USD2000.",
        ],
    )
    def test_c3_01_02_03_conflict_and_range_block_monthly_stipend_all_branches(
        self, funding_text: str
    ):
        snap = _snap(funding=funding_text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.monthly_allowance is None
        assert det.coverage.monthly_stipend is None

        llm = _llm_base(
            coverage={
                "summary": "Monthly allowance",
                "monthly_allowance": None,
                "monthly_stipend": 1500,
            }
        )

        # Combined det + llm branch
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.coverage is not None
        assert merged.coverage.monthly_allowance is None
        assert merged.coverage.monthly_stipend is None
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged.extraction_warnings)

        # LLM-only coverage branch (det.coverage is None)
        det_no_cov = det.model_copy(update={"coverage": None})
        merged_llm_only = merge_deterministic_and_llm_extraction(det_no_cov, llm, snap)
        assert merged_llm_only.coverage is not None
        assert merged_llm_only.coverage.monthly_allowance is None
        assert merged_llm_only.coverage.monthly_stipend is None
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged_llm_only.extraction_warnings)

        # Det-only coverage branch (llm.coverage is None) with stale det monthly_stipend
        det_stale_stip = det.model_copy(
            update={"coverage": det.coverage.model_copy(update={"monthly_stipend": 1500.0})}
        )
        llm_no_cov = _llm_base(coverage=None)
        merged_det_only = merge_deterministic_and_llm_extraction(det_stale_stip, llm_no_cov, snap)
        assert merged_det_only.coverage is not None
        assert merged_det_only.coverage.monthly_allowance is None
        assert merged_det_only.coverage.monthly_stipend is None

    def test_c3_04_contradictory_allowance_and_stipend_rejected(self):
        snap = _snap(funding="Monthly allowance is provided to scholars.")
        det = extract_structured_deterministically(snap)
        llm_contradict = _llm_base(
            coverage={
                "summary": "Monthly allowance",
                "monthly_allowance": 1500,
                "monthly_stipend": 2000,
            }
        )
        merged = merge_deterministic_and_llm_extraction(det, llm_contradict, snap)
        assert merged.coverage is not None
        assert merged.coverage.monthly_allowance is None
        assert merged.coverage.monthly_stipend is None
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged.extraction_warnings)

        # Also when deterministic allowance=1500 and LLM supplies conflicting monthly_stipend=2000
        snap_det = _snap(funding="Monthly allowance: RM1,500.")
        det_1500 = extract_structured_deterministically(snap_det)
        llm_stip_2000 = _llm_base(
            coverage={"summary": "Monthly stipend", "currency": "MYR", "monthly_stipend": 2000}
        )
        merged_det = merge_deterministic_and_llm_extraction(det_1500, llm_stip_2000, snap_det)
        assert merged_det.coverage is not None
        assert merged_det.coverage.monthly_allowance == pytest.approx(1500.0)
        assert merged_det.coverage.monthly_stipend is None
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged_det.extraction_warnings)

    def test_c3_05_06_07_valid_stipend_valid_allowance_and_annual_guard(self):
        # Case 5: valid single monthly stipend preserved (LLM-only coverage)
        snap_stip = _snap(funding="Monthly stipend is paid to scholars in Malaysia.")
        det_empty_cov = extract_structured_deterministically(snap_stip).model_copy(
            update={"coverage": None}
        )
        llm_stip = _llm_base(coverage={"summary": "Monthly stipend", "monthly_stipend": 1200})
        merged_stip = merge_deterministic_and_llm_extraction(det_empty_cov, llm_stip, snap_stip)
        assert merged_stip.coverage is not None
        assert merged_stip.coverage.monthly_stipend == pytest.approx(1200.0)

        # Case 6: valid explicit monthly allowance preserved
        snap_allow = _snap(funding="Monthly allowance: RM1,500.")
        det_allow = extract_structured_deterministically(snap_allow)
        assert det_allow.coverage is not None
        assert det_allow.coverage.monthly_allowance == pytest.approx(1500.0)
        assert det_allow.coverage.monthly_stipend is None
        assert det_allow.coverage.currency == "MYR"

        # Case 7: annual-only grant blocks inferred LLM monthly_stipend in BOTH branches
        snap_ann = _snap(funding="Annual grant of RM12,000.")
        det_ann = extract_structured_deterministically(snap_ann)
        llm_ann = _llm_base(
            coverage={"summary": "Annual grant", "currency": "MYR", "monthly_stipend": 1000}
        )
        merged_ann = merge_deterministic_and_llm_extraction(det_ann, llm_ann, snap_ann)
        assert merged_ann.coverage is not None
        assert merged_ann.coverage.monthly_allowance is None
        assert merged_ann.coverage.monthly_stipend is None
        assert merged_ann.coverage.currency == "MYR"
        assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged_ann.extraction_warnings)

        merged_ann_llm_only = merge_deterministic_and_llm_extraction(
            det_ann.model_copy(update={"coverage": None}), llm_ann, snap_ann
        )
        assert merged_ann_llm_only.coverage is not None
        assert merged_ann_llm_only.coverage.monthly_allowance is None
        assert merged_ann_llm_only.coverage.monthly_stipend is None


class TestPhase1CC4BondScheduleStudyLevelGuard:
    @pytest.mark.parametrize(
        "funding_text",
        [
            "Service bond — Undergraduate: 2 years, postgraduate: 3 years.",
            "Service bond:\nUndergraduate: 2 years\nPostgraduate: 3 years",
            "Undergraduates must serve 2 years and postgraduate recipients must serve 3 years.",
        ],
    )
    def test_c4_01_02_bond_schedule_does_not_emit_study_level_det_or_hybrid(
        self, funding_text: str
    ):
        snap = _snap(funding=funding_text)
        det = extract_structured_deterministically(snap)
        assert det.coverage is not None
        assert det.coverage.bond_years is None
        assert not any(r.type == RequirementType.STUDY_LEVEL for r in det.requirements)

        # Controlled hybrid: LLM reintroducing study_level solely from bond schedule must be blocked
        llm = _llm_base(
            requirements=[
                {
                    "type": "study_level",
                    "operator": "in",
                    "value": ["Undergraduate"],
                    "is_mandatory": True,
                    "source_excerpt": funding_text.splitlines()[0],
                }
            ]
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert not any(r.type == RequirementType.STUDY_LEVEL for r in merged.requirements)

    def test_c4_03_04_06_legitimate_study_level_preserved_alongside_bond(self):
        # Case 3: explicit undergraduate-only eligibility + 2-year bond
        snap_ug = _snap(
            eligibility="This scholarship is open only to undergraduate students.",
            funding="A two-year service bond applies.",
        )
        det_ug = extract_structured_deterministically(snap_ug)
        ug_reqs = [r for r in det_ug.requirements if r.type == RequirementType.STUDY_LEVEL]
        assert len(ug_reqs) == 1
        assert ug_reqs[0].value in ("Undergraduate", ["Undergraduate"])
        assert det_ug.coverage is not None
        assert det_ug.coverage.bond_required is True
        assert det_ug.coverage.bond_years == 2

        # Case 4: explicit postgraduate eligibility + postgraduate bond sentence
        snap_pg = _snap(
            eligibility="Applicants must be postgraduate students.",
            funding="Service bond: postgraduate recipients must serve three years.",
        )
        det_pg = extract_structured_deterministically(snap_pg)
        pg_reqs = [r for r in det_pg.requirements if r.type == RequirementType.STUDY_LEVEL]
        assert len(pg_reqs) == 1
        assert pg_reqs[0].value in ("Postgraduate", ["Postgraduate"])
        assert det_pg.coverage is not None
        assert det_pg.coverage.bond_required is True
        assert det_pg.coverage.bond_years == 3

        # Case 6: mixed UG-only eligibility + UG/PG bond schedule does NOT leak PG into eligibility
        snap_mixed = _snap(
            eligibility="This scholarship is open only to undergraduate students.",
            funding="Service bond — Undergraduate: 2 years, postgraduate: 3 years.",
        )
        det_mixed = extract_structured_deterministically(snap_mixed)
        mixed_reqs = [r for r in det_mixed.requirements if r.type == RequirementType.STUDY_LEVEL]
        assert len(mixed_reqs) == 1
        assert mixed_reqs[0].value in ("Undergraduate", ["Undergraduate"])
        assert det_mixed.coverage is not None
        assert det_mixed.coverage.bond_required is True
        assert det_mixed.coverage.bond_years is None


class TestPhase1FinalStudyLevelBondGuard:
    @pytest.mark.parametrize(
        ("sentence", "expected_level", "expected_bond_years"),
        [
            (
                "Only undergraduate students may apply and must sign a service bond.",
                "Undergraduate",
                None,
            ),
            (
                "Undergraduate students only, with a two-year service bond.",
                "Undergraduate",
                2,
            ),
            (
                "Scholarship for undergraduate students with a 2-year bond.",
                "Undergraduate",
                2,
            ),
            (
                "Only postgraduate applicants may apply and must serve a three-year service bond.",
                "Postgraduate",
                3,
            ),
            (
                "Applicants must be undergraduate students and sign a service bond.",
                "Undergraduate",
                None,
            ),
            (
                "This scholarship is open only to undergraduate students. "
                "A two-year service bond applies.",
                "Undergraduate",
                2,
            ),
            (
                "This scholarship is restricted to postgraduate students with a "
                "mandatory service bond.",
                "Postgraduate",
                None,
            ),
            (
                "The scholarship is restricted to undergraduate students.",
                "Undergraduate",
                None,
            ),
            (
                "This scholarship is restricted to undergraduate students with a "
                "mandatory service bond.",
                "Undergraduate",
                None,
            ),
        ],
    )
    def test_group_a_legitimate_eligibility_preserved_alongside_bond(
        self,
        sentence: str,
        expected_level: str,
        expected_bond_years: int | None,
    ):
        snap = _snap(eligibility=sentence)
        det = extract_structured_deterministically(snap)
        sl_reqs = [r for r in det.requirements if r.type == RequirementType.STUDY_LEVEL]
        assert len(sl_reqs) == 1
        assert sl_reqs[0].is_mandatory is True
        assert sl_reqs[0].value in (expected_level, [expected_level])
        assert sl_reqs[0].source_excerpt is not None
        assert sl_reqs[0].source_excerpt in snap
        if expected_bond_years is not None:
            assert det.coverage is not None
            assert det.coverage.bond_required is True
            assert det.coverage.bond_years == expected_bond_years

    @pytest.mark.parametrize(
        "sentence",
        [
            "Service bond — Undergraduate: 2 years, postgraduate: 3 years.",
            "Undergraduates must serve 2 years and postgraduate recipients must serve 3 years.",
            (
                "Service bond: 2 years for undergraduate students and 4 years for "
                "postgraduate students."
            ),
            (
                "The service bond duration is two years for undergraduate recipients "
                "and four years for postgraduate recipients."
            ),
            "Undergraduate students only need to serve a two-year bond.",
            "Only postgraduate recipients are required to complete a three-year service bond.",
        ],
    )
    def test_group_b_bond_schedules_and_obligation_only_excluded(self, sentence: str):
        snap = _snap(funding=sentence)
        det = extract_structured_deterministically(snap)
        assert not any(r.type == RequirementType.STUDY_LEVEL for r in det.requirements)
        assert det.coverage is not None
        assert det.coverage.bond_summary is not None

    @pytest.mark.parametrize(
        ("text", "expected_level", "expected_excerpt_substr", "expected_bond_years"),
        [
            (
                "This scholarship is open only to undergraduate students. "
                "Service bond — Undergraduate: 2 years, postgraduate: 3 years.",
                "Undergraduate",
                "open only to undergraduate students",
                None,
            ),
            (
                "Only postgraduate students may apply. "
                "Successful recipients must serve a three-year bond.",
                "Postgraduate",
                "Only postgraduate students may apply",
                3,
            ),
            (
                "Service bond: undergraduate recipients serve 2 years and "
                "postgraduate recipients serve 4 years. "
                "Only undergraduate students may apply.",
                "Undergraduate",
                "Only undergraduate students may apply",
                None,
            ),
        ],
    )
    def test_group_c_mixed_eligibility_and_bond_schedules(
        self,
        text: str,
        expected_level: str,
        expected_excerpt_substr: str,
        expected_bond_years: int | None,
    ):
        snap = _snap(eligibility=text)
        det = extract_structured_deterministically(snap)
        sl_reqs = [r for r in det.requirements if r.type == RequirementType.STUDY_LEVEL]
        assert len(sl_reqs) == 1
        assert sl_reqs[0].is_mandatory is True
        assert sl_reqs[0].value in (expected_level, [expected_level])
        assert sl_reqs[0].source_excerpt is not None
        assert expected_excerpt_substr in sl_reqs[0].source_excerpt
        assert "Service bond" not in sl_reqs[0].source_excerpt
        assert det.coverage is not None
        assert det.coverage.bond_years == expected_bond_years

    def test_group_d_hybrid_reconciliation_preserves_legit_and_blocks_bond_schedule(self):
        # 1. Legitimate study_level LLM candidate survives (both LLM-only and deduped with det)
        sent_legit = "Only undergraduate students may apply and must sign a service bond."
        snap_legit = _snap(eligibility=sent_legit)
        det_legit = extract_structured_deterministically(snap_legit)
        llm_legit = _llm_base(
            requirements=[
                {
                    "type": "study_level",
                    "operator": "eq",
                    "value": "Undergraduate",
                    "is_mandatory": True,
                    "source_excerpt": sent_legit,
                    "source_doc_id": "doc_main",
                }
            ]
        )
        # LLM-only path (det requirements cleared) must survive _guard_llm_requirement()
        merged_llm_only = merge_deterministic_and_llm_extraction(
            det_legit.model_copy(update={"requirements": []}), llm_legit, snap_legit
        )
        sl_only = [r for r in merged_llm_only.requirements if r.type == RequirementType.STUDY_LEVEL]
        assert len(sl_only) == 1
        assert sl_only[0].value in ("Undergraduate", ["Undergraduate"])
        assert sl_only[0].source_doc_id == "doc_main"

        # Combined path deduplicates matching deterministic + LLM study_level cleanly
        merged_both = merge_deterministic_and_llm_extraction(det_legit, llm_legit, snap_legit)
        sl_both = [r for r in merged_both.requirements if r.type == RequirementType.STUDY_LEVEL]
        assert len(sl_both) == 1
        assert sl_both[0].value in ("Undergraduate", ["Undergraduate"])
        assert sl_both[0].source_doc_id == "doc_main"
        assert sl_both[0].study_level_scope is None

        # 2. Bond-schedule-only LLM candidate (including 'only' negative controls) remains rejected
        for sent_bond in (
            "Undergraduate students only need to serve a two-year bond.",
            "Only postgraduate recipients are required to complete a three-year service bond.",
        ):
            snap_bond = _snap(funding=sent_bond)
            det_bond = extract_structured_deterministically(snap_bond)
            llm_bond = _llm_base(
                requirements=[
                    {
                        "type": "study_level",
                        "operator": "in",
                        "value": [
                            "Undergraduate" if "Undergraduate" in sent_bond else "Postgraduate"
                        ],
                        "is_mandatory": True,
                        "source_excerpt": sent_bond,
                    }
                ]
            )
            merged_bond = merge_deterministic_and_llm_extraction(det_bond, llm_bond, snap_bond)
            assert not any(r.type == RequirementType.STUDY_LEVEL for r in merged_bond.requirements)

    @pytest.mark.parametrize(
        ("sentence", "expected_bond_required", "expected_bond_years"),
        [
            ("The service bond is restricted to undergraduate students.", None, None),
            ("The three-year service bond applies to undergraduate students only.", True, 3),
        ],
    )
    def test_bond_subject_restrictions_excluded_det_and_hybrid(
        self,
        sentence: str,
        expected_bond_required: bool | None,
        expected_bond_years: int | None,
    ):
        snap = _snap(funding=sentence)
        det = extract_structured_deterministically(snap)
        # 1. Deterministic extraction: no study_level, no unrelated reqs, bond preserved
        assert not any(r.type == RequirementType.STUDY_LEVEL for r in det.requirements)
        assert det.requirements == []
        if expected_bond_required is not None or expected_bond_years is not None:
            assert det.coverage is not None
            assert det.coverage.bond_required is expected_bond_required
            assert det.coverage.bond_years == expected_bond_years
            assert det.coverage.bond_summary is not None
            assert sentence in det.coverage.bond_summary

        llm = _llm_base(
            requirements=[
                {
                    "type": "study_level",
                    "operator": "in",
                    "value": ["Undergraduate"],
                    "is_mandatory": True,
                    "source_excerpt": sentence,
                }
            ]
        )

        # 2. Controlled LLM-only reconciliation
        merged_llm_only = merge_deterministic_and_llm_extraction(
            det.model_copy(update={"requirements": []}), llm, snap
        )
        assert not any(r.type == RequirementType.STUDY_LEVEL for r in merged_llm_only.requirements)
        assert merged_llm_only.requirements == []

        # 3. Combined deterministic + LLM reconciliation
        merged_both = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert not any(r.type == RequirementType.STUDY_LEVEL for r in merged_both.requirements)
        assert merged_both.requirements == []
        if expected_bond_required is not None or expected_bond_years is not None:
            assert merged_both.coverage is not None
            assert merged_both.coverage.bond_required is expected_bond_required
            assert merged_both.coverage.bond_years == expected_bond_years
