"""
Comparison Domain Module.
Covers side-by-side matrix comparisons of scholarships (allowances, bond durations, eligibility).
Rule 8: Record ownership on student saved comparison sets.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.applications_interviews.schemas import DocumentReadinessRead
from app.domain.shared_enums import FreshnessStatus, OverallEligibility


class ScholarshipComparisonItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scholarship_id: str
    title: str
    provider: str
    bond_duration_months: int | None = None
    monthly_allowance: float | None = None
    tuition_covered: bool | None = None
    eligibility_summary: str | None = None


class ComparisonSetBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    student_id: str
    name: str = Field(..., min_length=1, max_length=255)
    scholarship_ids: list[str] = Field(default_factory=list)


class ComparisonSetCreate(ComparisonSetBase):
    id: str | None = None


class ComparisonSetUpdate(BaseModel):
    name: str | None = None
    scholarship_ids: list[str] | None = None


class ComparisonSetRead(ComparisonSetBase):
    id: str
    created_at: datetime
    updated_at: datetime


MAX_COMPARISON_ITEMS = 3
ComparisonItemType = Literal["scholarship", "award_offer"]
ComparisonSupportBasis = Literal["allowance_only", "offer_amount", "not_disclosed"]


class ComparisonItemRef(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    item_type: ComparisonItemType
    item_id: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_token(self) -> Self:
        if self.item_type == "scholarship" and self.item_id.startswith("offer:"):
            raise ValueError("Scholarship IDs cannot use the reserved offer prefix.")
        return self


class ComparisonSlotSummary(ComparisonItemRef):
    title: str
    provider: str


class ComparisonCostInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    estimated_annual_cost: float | None = Field(default=None, ge=0)
    cost_currency: str = Field(default="MYR", min_length=3, max_length=3)

    @model_validator(mode="after")
    def normalize_currency(self) -> Self:
        if not self.cost_currency.isascii() or not self.cost_currency.isalpha():
            raise ValueError("Cost currency must be a three-letter currency code.")
        self.cost_currency = self.cost_currency.upper()
        return self


class ComparisonAddItemRequest(ComparisonItemRef, ComparisonCostInput):
    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        json_schema_extra={
            "anyOf": [
                {
                    "properties": {
                        "replace_item_type": {"type": "null"},
                        "replace_item_id": {"type": "null"},
                    }
                },
                {
                    "required": ["replace_item_type", "replace_item_id"],
                    "properties": {
                        "replace_item_type": {"not": {"type": "null"}},
                        "replace_item_id": {"not": {"type": "null"}},
                    },
                },
            ]
        },
    )

    replace_item_type: ComparisonItemType | None = None
    replace_item_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_replacement(self) -> Self:
        if (self.replace_item_type is None) != (self.replace_item_id is None):
            raise ValueError("Supply both replacement fields together.")
        if self.replace_item_type is not None:
            ComparisonItemRef(item_type=self.replace_item_type, item_id=self.replace_item_id)
        return self


class ComparisonBoardReplaceRequest(ComparisonCostInput):
    items: list[ComparisonItemRef] = Field(default_factory=list, max_length=MAX_COMPARISON_ITEMS)

    @model_validator(mode="after")
    def reject_duplicates(self) -> Self:
        if len({(item.item_type, item.item_id) for item in self.items}) != len(self.items):
            raise ValueError("Comparison items must be unique.")
        return self


class ComparisonMatrixRequest(ComparisonBoardReplaceRequest):
    items: list[ComparisonItemRef] = Field(min_length=1, max_length=MAX_COMPARISON_ITEMS)


class ComparisonEligibilitySummary(BaseModel):
    overall_status: OverallEligibility
    satisfied_count: int = Field(ge=0)
    unmet_count: int = Field(ge=0)
    unresolved_count: int = Field(ge=0)
    total_requirements: int = Field(ge=0)


class ComparisonMatrixOption(BaseModel):
    item_type: ComparisonItemType
    item_id: str
    scholarship_id: str
    application_id: str | None = None
    offer_id: str | None = None
    title: str
    provider: str
    application_cycle: str | None = None
    deadline: datetime | None = None
    official_portal_url: str | None = None
    freshness: FreshnessStatus | None = None
    offer_decision: str | None = None
    currency: str | None = None
    tuition_coverage: str | None = None
    monthly_allowance: float | None = None
    estimated_annual_support: float | None = None
    support_basis: ComparisonSupportBasis = "not_disclosed"
    estimated_annual_cost: float | None = None
    cost_currency: str | None = None
    estimated_funding_gap: float | None = None
    funding_gap_note: str | None = None
    bond_duration_years: int | None = None
    bond_notes: str | None = None
    funding_duration: str | None = None
    renewal_terms: str | None = None
    other_benefits: list[str] = Field(default_factory=list)
    coverage_summary: str | None = None
    eligibility: ComparisonEligibilitySummary | None = None
    readiness: DocumentReadinessRead | None = None


class ComparisonMatrixResponse(BaseModel):
    max_items: int = MAX_COMPARISON_ITEMS
    count: int
    estimated_annual_cost: float | None = None
    cost_currency: str | None = None
    has_student_profile: bool
    options: list[ComparisonMatrixOption] = Field(default_factory=list)


class ComparisonBoardResponse(BaseModel):
    board_id: str
    max_items: int = MAX_COMPARISON_ITEMS
    items: list[ComparisonItemRef] = Field(default_factory=list)
    pruned_items: list[ComparisonItemRef] = Field(default_factory=list)
    matrix: ComparisonMatrixResponse


class ComparisonErrorResponse(BaseModel):
    detail: str


class ComparisonConflictDetail(BaseModel):
    code: str
    message: str
    max_items: int
    current_items: list[ComparisonSlotSummary] = Field(default_factory=list)


class ComparisonConflictResponse(BaseModel):
    detail: ComparisonConflictDetail
