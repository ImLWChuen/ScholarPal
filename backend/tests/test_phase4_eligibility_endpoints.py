from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.security import create_access_token
from app.domain.scholarship_discovery.models import Scholarship
from tests.test_eligibility_impact import JPA_ID, _seed_sample_database


@pytest.mark.asyncio
async def test_public_catalogue_lists_approved_non_demo_scholarships(
    async_client, async_db
) -> None:
    async with async_db() as db:
        await _seed_sample_database(db)
        demo_ids = set(
            (await db.scalars(select(Scholarship.id).where(Scholarship.is_demo.is_(True)))).all()
        )

    response = await async_client.get("/api/v1/scholarships")
    assert response.status_code == 200
    ids = {item["id"] for item in response.json()}
    assert JPA_ID in ids
    assert "sch-petronas-pesp-2026" in ids
    assert not ids.intersection(demo_ids)


@pytest.mark.asyncio
async def test_saved_eligibility_endpoint_uses_authenticated_student(
    async_client, async_db
) -> None:
    async with async_db() as db:
        await _seed_sample_database(db)
    token = create_access_token("student-demo-123", role="student")
    response = await async_client.get(
        "/api/v1/eligibility/saved",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["scope"] == "saved"
    assert response.json()["evaluated_count"] == len(response.json()["items"])
