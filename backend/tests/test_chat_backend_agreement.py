"""The chat renderer must present the same deterministic results as eligibility services."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.core.seed import seed_data
from app.domain.eligibility_impact.schemas import EligibilityWhatIfRequest, SimulationOverrides
from app.domain.shared_enums import OverallEligibility
from app.services.chat.renderer import evaluation_card, whatif_block
from app.services.eligibility_service import (
    detect_version_drift,
    evaluate_scholarship,
    get_profile_view,
    what_if,
)

STUDENT_ID = "student-demo-123"
BASELINE_IDS = (
    "sch-khazanah-global-2026",
    "sch-jpa-ppn-2026",
    "sch-petronas-pesp-2026",
)


@pytest.mark.asyncio
async def test_chat_eligibility_cards_agree_with_deterministic_service(async_db) -> None:
    async with async_db() as db:
        await seed_data(db)
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None

        for scholarship_id in BASELINE_IDS:
            result = await evaluate_scholarship(
                db,
                user_id=STUDENT_ID,
                profile=profile,
                scholarship_id=scholarship_id,
            )
            assert result is not None
            card = evaluation_card(result, now=datetime(2026, 1, 1, tzinfo=UTC))
            assert card.scholarship_id == result.scholarship_id
            assert card.overall_result == result.overall_result.value
            assert card.overall_reason_code == (
                result.overall_reason_code.value if result.overall_reason_code else None
            )
            assert [item["state"] for item in card.requirements] == [
                item.state.value for item in result.evaluations
            ]
            assert [item["reason_code"] for item in card.requirements] == [
                item.reason_code.value if item.reason_code else None for item in result.evaluations
            ]

        petronas = await evaluate_scholarship(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            scholarship_id=BASELINE_IDS[2],
        )
        assert petronas is not None
        assert petronas.overall_result == OverallEligibility.NEEDS_CLARIFICATION
        assert petronas.overall_reason_code.value == "no_requirements"


@pytest.mark.asyncio
async def test_chat_what_if_summary_agrees_with_service_counts_and_verdicts(async_db) -> None:
    async with async_db() as db:
        await seed_data(db)
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None
        result = await what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scope="all",
                overrides=SimulationOverrides(cgpa=3.78),
            ),
            now=datetime(2026, 1, 1, tzinfo=UTC),
        )
        block = whatif_block(result)

        assert result.evaluated_count == result.changed_count + result.unchanged_count
        assert len(block.items) == len(result.items)
        assert len(block.unchanged) == len(result.unchanged)
        assert block.evaluated_count == result.evaluated_count
        assert {item["scholarship_id"]: item["after"] for item in block.items} == {
            item.scholarship_id: item.after.overall_result.value for item in result.items
        }
        assert {item["scholarship_id"]: item["overall_result"] for item in block.unchanged} == {
            item.scholarship_id: item.overall_result.value for item in result.unchanged
        }
        assert any(item.scholarship_id == "sch-jpa-ppn-2026" for item in result.items)
        assert any(item.scholarship_id == "sch-khazanah-global-2026" for item in result.unchanged)


@pytest.mark.asyncio
async def test_version_drift_detects_a_new_version_without_storing_old_verdict(async_db) -> None:
    async with async_db() as db:
        await seed_data(db)
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None
        old = await evaluate_scholarship(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            scholarship_id=BASELINE_IDS[0],
        )
        assert old is not None and old.version_id is not None

        new_version_result = old.model_copy(update={"version_id": "approved-version-new"})
        drift = detect_version_drift({BASELINE_IDS[0]: old.version_id}, [new_version_result])
        assert len(drift) == 1
        assert drift[0].previous_version_id == old.version_id
        assert drift[0].current_version_id == "approved-version-new"
        assert old.overall_result == new_version_result.overall_result
