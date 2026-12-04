"""Reference data: national Malaysian household income groups (B40 / M40 / T20).

This module is reference data only. The eligibility engine never imports it: scholarship
requirements are always compared as the numeric thresholds recorded for that scholarship.
Use it to (a) explain a recorded threshold to a student, (b) support administrator review when
a source says "B40", and (c) give tests realistic boundaries.

Thresholds are gross monthly *household* income in MYR, as published by the Department of
Statistics Malaysia (DOSM) from the Household Income Survey. They are revised with each survey,
so the table is versioned. When DOSM publishes a new survey, add a new table; do not edit this
one. State-level thresholds also exist in the DOSM report and differ from the national ones;
they are intentionally not modelled here.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.domain.eligibility_impact.registry import as_decimal


@dataclass(frozen=True)
class IncomeBand:
    code: str
    label: str
    minimum_inclusive: Decimal | None  # None = no lower bound
    maximum_exclusive: Decimal | None  # None = no upper bound


@dataclass(frozen=True)
class IncomeBandTable:
    name: str
    source: str
    survey_year: int
    published: str  # ISO date the report was released
    bands: tuple[IncomeBand, ...]


# DOSM Household Income Survey Report 2024 (released 8 October 2025). DOSM publishes whole
# ringgit boundaries: B40 below RM5,860; M40 RM5,860 to RM12,679; T20 RM12,680 and above.
# Incomes are continuous here, so M40 ends just before RM12,680.
NATIONAL_HIES_2024 = IncomeBandTable(
    name="National household income groups, HIES 2024",
    source="Department of Statistics Malaysia (DOSM), Household Income Survey Report 2024",
    survey_year=2024,
    published="2025-10-08",
    bands=(
        IncomeBand("B40", "Bottom 40%", None, Decimal("5860")),
        IncomeBand("M40", "Middle 40%", Decimal("5860"), Decimal("12680")),
        IncomeBand("T20", "Top 20%", Decimal("12680"), None),
    ),
)

CURRENT_NATIONAL_TABLE = NATIONAL_HIES_2024


def classify_household_income(
    income: Any, table: IncomeBandTable = CURRENT_NATIONAL_TABLE
) -> str | None:
    """Return the band code for a gross monthly household income, or None if unknown.

    Unknown stays unknown (Rule 5): ``None`` returns ``None`` and is never treated as zero.
    Negative or non-numeric values raise ``ValueError``.
    """

    if income is None:
        return None
    value = as_decimal(income)
    if value is None or value < 0:
        raise ValueError("Household income must be a non-negative number")
    for band in table.bands:
        above_minimum = band.minimum_inclusive is None or value >= band.minimum_inclusive
        below_maximum = band.maximum_exclusive is None or value < band.maximum_exclusive
        if above_minimum and below_maximum:
            return band.code
    return None
