"""Typed academic result input shape accepted alongside legacy grade mappings."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.common_validators import validate_grade_value


class SpmGradeBreakdown(BaseModel):
    """Per-tier SPM A-grade counts (`A+`, `A`, `A-`) used for tiered SPM eligibility checks."""

    model_config = ConfigDict(extra="forbid")

    a_plus: int = Field(default=0, ge=0, le=20)
    a: int = Field(default=0, ge=0, le=20)
    a_minus: int = Field(default=0, ge=0, le=20)

    @model_validator(mode="after")
    def validate_total(self) -> SpmGradeBreakdown:
        if self.a_plus + self.a + self.a_minus > 20:
            raise ValueError("Total SPM A grades (A+, A, A-) cannot exceed 20.")
        return self


class AcademicSubjectResult(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    grade: Any

    @field_validator("grade")
    @classmethod
    def validate_grade(cls, value: Any) -> str | float:
        return validate_grade_value(value)


class AcademicResults(BaseModel):
    """Bounded exam record using an explicit exam and subject/grade list."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    exam: str = Field(min_length=1, max_length=50)
    subjects: list[AcademicSubjectResult] = Field(min_length=1, max_length=50)
    spm_a_count: int | None = Field(default=None, ge=0, le=20)
    spm_a_count_cleared: bool | None = None
    spm_grade_breakdown: SpmGradeBreakdown | None = None
