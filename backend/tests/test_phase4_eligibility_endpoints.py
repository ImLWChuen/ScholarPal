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


@pytest.mark.asyncio
async def test_public_catalogue_hydrates_approved_coverage_bond_and_hides_draft_versions(
    async_client, async_db
) -> None:
    from datetime import UTC, datetime

    from app.domain.eligibility_impact.models import Requirement
    from app.domain.scholarship_discovery.models import Retrieval, ScholarshipVersion
    from app.domain.shared_enums import RetrievalStatus, VersionStatus

    async with async_db() as db:
        await _seed_sample_database(db)
        ret = Retrieval(
            id="ret-bnm-live-1",
            source_id="src-bank-negara-malaysia",
            url="https://www.bnm.gov.my/careers/scholarships",
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            retrieved_at=datetime(2026, 5, 1, 9, 0, tzinfo=UTC),
        )
        sch = Scholarship(
            id="sch-bnm-kijang-live",
            source_id="src-bank-negara-malaysia",
            title="BNM Kijang Scholarship",
            provider="Bank Negara Malaysia",
            programme_key="bnm-kijang-live",
            official_portal_url="https://www.bnm.gov.my/careers/scholarships",
            status="open",
            freshness="fresh",
            is_demo=False,
        )
        approved_ver = ScholarshipVersion(
            id="ver-bnm-kijang-approved",
            scholarship_id=sch.id,
            retrieval_id=ret.id,
            application_cycle="2026",
            version_number=1,
            title="BNM Kijang Undergraduate Scholarship 2026",
            description="Full undergraduate sponsorship by Bank Negara Malaysia.",
            coverage_details={
                "summary": "Full tuition, RM 1,800/month living allowance, and laptop grant",
                "tuition": "Full tuition",
                "monthly_allowance": 1800,
                "bond_years": 4,
                "notes": "4-year service bond with BNM upon graduation.",
            },
            status=VersionStatus.APPROVED.value,
            approved_at=datetime(2026, 5, 2, 10, 0, tzinfo=UTC),
        )
        # Newer draft version must NOT overwrite approved details returned to students
        draft_ver = ScholarshipVersion(
            id="ver-bnm-kijang-draft",
            scholarship_id=sch.id,
            application_cycle="2027",
            version_number=2,
            title="Unapproved Draft Title",
            coverage_details={"tuition": "Draft only", "bond_years": 99},
            status=VersionStatus.DRAFT.value,
        )
        draft_only_sch = Scholarship(
            id="sch-unapproved-draft-only",
            source_id="src-bank-negara-malaysia",
            title="Draft Only Scholarship",
            provider="Bank Negara Malaysia",
            programme_key="bnm-draft-only",
            official_portal_url="https://www.bnm.gov.my/draft",
            status="open",
            freshness="fresh",
            is_demo=False,
        )
        draft_only_ver = ScholarshipVersion(
            id="ver-draft-only-1",
            scholarship_id=draft_only_sch.id,
            application_cycle="2026",
            version_number=1,
            title="Draft Only Scholarship",
            status=VersionStatus.DRAFT.value,
        )
        req_level = Requirement(
            id="req-bnm-level",
            scholarship_version_id=approved_ver.id,
            type="study_level",
            operator="eq",
            value="Undergraduate",
            is_mandatory=True,
        )
        req_field = Requirement(
            id="req-bnm-field",
            scholarship_version_id=approved_ver.id,
            type="field_of_study",
            operator="in",
            value=["Economics", "Finance"],
            is_mandatory=True,
        )
        db.add_all(
            [
                ret,
                sch,
                approved_ver,
                draft_ver,
                draft_only_sch,
                draft_only_ver,
                req_level,
                req_field,
            ]
        )
        await db.commit()

    # List endpoint returns hydrated approved version details and excludes draft-only scholarships
    list_res = await async_client.get("/api/v1/scholarships")
    assert list_res.status_code == 200
    items_by_id = {item["id"]: item for item in list_res.json()}
    assert "sch-unapproved-draft-only" not in items_by_id
    bnm = items_by_id["sch-bnm-kijang-live"]
    assert bnm["title"] == "BNM Kijang Undergraduate Scholarship 2026"
    assert bnm["application_cycle"] == "2026"
    assert bnm["coverage_details"]["tuition"] == "Full tuition"
    assert bnm["coverage_details"]["monthly_allowance"] == 1800
    assert bnm["coverage_details"]["bond_years"] == 4
    assert bnm["study_levels"] == ["Undergraduate"]
    assert bnm["fields_of_study"] == ["Economics", "Finance"]
    assert bnm["approved_version_id"] == "ver-bnm-kijang-approved"
    assert bnm["last_checked_at"] is not None
    assert bnm["last_reviewed_at"] is not None

    # Detail endpoint returns the same hydrated record, and 404 for unpublished/draft-only records
    detail_res = await async_client.get("/api/v1/scholarships/sch-bnm-kijang-live")
    assert detail_res.status_code == 200
    assert detail_res.json()["coverage_details"]["bond_years"] == 4

    hidden_res = await async_client.get("/api/v1/scholarships/sch-unapproved-draft-only")
    assert hidden_res.status_code == 404

    # Published eligibility batch endpoint evaluates published scholarships for student
    token = create_access_token("student-demo-123", role="student")
    batch_res = await async_client.get(
        "/api/v1/eligibility/published",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert batch_res.status_code == 200
    assert batch_res.json()["scope"] == "all"
    eval_ids = {item["scholarship_id"] for item in batch_res.json()["items"]}
    assert "sch-bnm-kijang-live" in eval_ids
    assert "sch-unapproved-draft-only" not in eval_ids

    # Cross-cycle ordering: approved 2027 v1 beats approved 2026 v2 in both catalogue & eligibility
    async with async_db() as db:
        db.add_all(
            [
                ScholarshipVersion(
                    id="ver-bnm-kijang-2026-v2",
                    scholarship_id="sch-bnm-kijang-live",
                    application_cycle="2026",
                    version_number=2,
                    title="BNM Kijang 2026 v2",
                    coverage_details={"tuition": "2026 v2 tuition", "bond_years": 2},
                    status=VersionStatus.APPROVED.value,
                ),
                ScholarshipVersion(
                    id="ver-bnm-kijang-2027-v1",
                    scholarship_id="sch-bnm-kijang-live",
                    application_cycle="2027",
                    version_number=1,
                    title="BNM Kijang Undergraduate Scholarship 2027",
                    coverage_details={"tuition": "Full 2027 tuition", "bond_years": 5},
                    status=VersionStatus.APPROVED.value,
                ),
            ]
        )
        await db.commit()

    cross_detail_res = await async_client.get("/api/v1/scholarships/sch-bnm-kijang-live")
    assert cross_detail_res.status_code == 200
    cross_bnm = cross_detail_res.json()
    assert cross_bnm["approved_version_id"] == "ver-bnm-kijang-2027-v1"
    assert cross_bnm["application_cycle"] == "2027"
    assert cross_bnm["coverage_details"]["bond_years"] == 5

    cross_batch_res = await async_client.get(
        "/api/v1/eligibility/published",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert cross_batch_res.status_code == 200
    cross_evals = {item["scholarship_id"]: item for item in cross_batch_res.json()["items"]}
    assert cross_evals["sch-bnm-kijang-live"]["version_id"] == "ver-bnm-kijang-2027-v1"


@pytest.mark.asyncio
async def test_catalogue_recognizes_prefixed_cycle_and_preserves_null_version_deadline(
    async_client, async_db
) -> None:
    from datetime import UTC, datetime

    from app.domain.scholarship_discovery.models import ScholarshipVersion
    from app.domain.shared_enums import VersionStatus

    async with async_db() as db:
        await _seed_sample_database(db)
        old_deadline = datetime(2026, 8, 31, 23, 59, tzinfo=UTC)
        sch = Scholarship(
            id="sch-fy-prefixed-null-deadline",
            source_id="src-bank-negara-malaysia",
            title="BNM Prefixed Cycle Scholarship",
            provider="Bank Negara Malaysia",
            programme_key="bnm-prefixed-cycle",
            official_portal_url="https://www.bnm.gov.my/careers/scholarships",
            deadline=old_deadline,
            status="open",
            freshness="fresh",
            is_demo=False,
        )
        ver_2026 = ScholarshipVersion(
            id="ver-fy-2026-v2",
            scholarship_id=sch.id,
            application_cycle="2026",
            version_number=2,
            title="BNM 2026 Scholarship",
            deadline=old_deadline,
            status=VersionStatus.APPROVED.value,
        )
        ver_fy2027 = ScholarshipVersion(
            id="ver-fy-2027-v1",
            scholarship_id=sch.id,
            application_cycle="FY2027",
            version_number=1,
            title="BNM FY2027 Scholarship",
            deadline=None,
            status=VersionStatus.APPROVED.value,
        )
        db.add_all([sch, ver_2026, ver_fy2027])
        await db.commit()

    res = await async_client.get("/api/v1/scholarships/sch-fy-prefixed-null-deadline")
    assert res.status_code == 200
    body = res.json()
    assert body["approved_version_id"] == "ver-fy-2027-v1"
    assert body["application_cycle"] == "FY2027"
    assert body["deadline"] is None

    # Eligibility and Applications endpoints resolve the exact same FY2027 version & None deadline
    token = create_access_token("student-demo-123", role="student")
    headers = {"Authorization": f"Bearer {token}"}

    eval_res = await async_client.post(
        "/api/v1/eligibility/evaluate",
        json={"scholarship_id": "sch-fy-prefixed-null-deadline"},
        headers=headers,
    )
    assert eval_res.status_code == 200
    eval_body = eval_res.json()
    assert eval_body["version_id"] == "ver-fy-2027-v1"
    assert eval_body["scholarship_title"] == "BNM FY2027 Scholarship"
    assert eval_body["deadline"] is None

    app_res = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": "sch-fy-prefixed-null-deadline", "stage": "Saved"},
        headers=headers,
    )
    assert app_res.status_code == 201
    app_body = app_res.json()
    assert app_body["application_cycle"] == "FY2027"
    assert app_body["scholarship_title"] == "BNM FY2027 Scholarship"
    assert app_body["scholarship_deadline"] is None
