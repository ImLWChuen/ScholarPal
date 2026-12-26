from __future__ import annotations

import pytest

from app.core.security import create_access_token
from app.domain.applications_interviews.models import Application, AwardOffer, DocumentChecklistItem
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.models import RequiredDocument
from app.domain.profile_preparation.models import StudentProfile, User
from app.domain.scholarship_discovery.models import Scholarship, ScholarshipVersion

BASE = "/api/v1/comparisons"
CURRENT = f"{BASE}/current"
ITEMS = f"{CURRENT}/items"
MATRIX = f"{BASE}/matrix"

pytestmark = pytest.mark.asyncio


def auth(user_id="student-a", role="student"):
    return {"Authorization": f"Bearer {create_access_token(user_id, role=role)}"}


def ref(item_id, item_type="scholarship"):
    return {"item_type": item_type, "item_id": item_id}


OFFER = ref("offer-a", "award_offer")


@pytest.fixture
async def comparison_data(async_db):
    async with async_db() as db:
        db.add_all(
            User(id=user_id, email=f"{user_id}@example.org", full_name=user_id, role=role)
            for user_id, role in (
                ("student-a", "student"),
                ("student-b", "student"),
                ("admin", "administrator"),
            )
        )
        db.add_all(
            Scholarship(
                id=scholarship_id,
                title=f"Base {scholarship_id}",
                provider="Test Provider",
                official_portal_url="https://example.org/portal",
                freshness="uncertain" if scholarship_id == "sch-a" else "fresh",
                is_demo=scholarship_id == "demo",
            )
            for scholarship_id in ("sch-a", "sch-b", "sch-c", "draft", "baseline", "demo")
        )
        await db.flush()
        terms = {
            "sch-a": {"monthly_allowance": 1500, "currency": " myr ", "tuition": "Full tuition"},
            "sch-b": {"monthly_stipend": 500, "currency": "GBP"},
            "sch-c": None,
            "draft": {"monthly_allowance": 9000},
            "demo": {},
        }
        db.add_all(
            ScholarshipVersion(
                id=f"ver-{item_id}",
                scholarship_id=item_id,
                title=f"Reviewed {item_id}",
                application_cycle="2026",
                status="draft" if item_id == "draft" else "approved",
                coverage_details=coverage,
            )
            for item_id, coverage in terms.items()
        )
        db.add(
            ScholarshipVersion(
                id="ver-unapproved-newer",
                scholarship_id="sch-a",
                title="Unreviewed title",
                application_cycle="2027",
                status="draft",
                coverage_details={"monthly_allowance": 9999},
            )
        )
        db.add(
            Application(
                id="app-a",
                student_id="student-a",
                scholarship_id="sch-a",
                stage="Offered",
            )
        )
        await db.flush()
        db.add(
            AwardOffer(
                id="offer-a",
                application_id="app-a",
                offer_amount=40000,
                currency="MYR",
                bond_duration_years=0,
                coverage_terms={"monthly_allowance": 100, "other_benefits": [" Laptop ", None]},
            )
        )
        await db.commit()


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("GET", CURRENT, None),
        ("PUT", CURRENT, {"items": []}),
        ("POST", ITEMS, ref("sch-a")),
        ("DELETE", f"{ITEMS}/scholarship/sch-a", None),
        ("POST", MATRIX, {"items": [ref("sch-a")]}),
    ],
)
async def test_student_role_required(async_client, comparison_data, method, url, body):
    for headers, status in (({}, 401), (auth("admin", "administrator"), 403)):
        response = await async_client.request(method, url, json=body, headers=headers)
        assert response.status_code == status, response.text
        assert response.headers["cache-control"] == "no-store"


async def test_empty_board_and_add_flow(async_client, comparison_data):
    headers = auth()
    empty = (await async_client.get(CURRENT, headers=headers)).json()
    assert empty["items"] == []
    assert empty["matrix"]["count"] == 0
    for item in (ref("sch-a"), ref("sch-b"), OFFER, OFFER):
        response = await async_client.post(ITEMS, headers=headers, json=item)
        assert response.status_code == 200, response.text
    reloaded = (await async_client.get(CURRENT, headers=headers)).json()
    assert reloaded["items"] == [ref("sch-a"), ref("sch-b"), OFFER]
    assert reloaded["matrix"]["count"] == 3


async def test_limit_swap_remove_and_replace(async_client, comparison_data):
    headers = auth()
    original = [ref("sch-a"), OFFER, ref("sch-b")]
    response = await async_client.put(CURRENT, headers=headers, json={"items": original})
    assert response.status_code == 200, response.text

    response = await async_client.post(ITEMS, headers=headers, json=ref("sch-c"))
    assert response.status_code == 409, response.text
    assert response.headers["cache-control"] == "no-store"
    detail = response.json()["detail"]
    assert detail["code"] == "comparison_limit_reached"
    assert detail["max_items"] == 3
    assert detail["current_items"] == [
        {**item, "title": f"Reviewed {sch_id}", "provider": "Test Provider"}
        for item, sch_id in zip(original, ["sch-a", "sch-a", "sch-b"], strict=True)
    ]

    offer_slot = {"replace_item_type": "award_offer", "replace_item_id": "offer-a"}
    duplicate = await async_client.post(ITEMS, headers=headers, json={**ref("sch-b"), **offer_slot})
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "item_already_in_comparison"

    missing = await async_client.post(
        ITEMS,
        headers=headers,
        json={
            **ref("sch-c"),
            "replace_item_type": "scholarship",
            "replace_item_id": "missing",
        },
    )
    assert missing.status_code == 404
    assert (await async_client.get(CURRENT, headers=headers)).json()["items"] == original

    replaced = await async_client.post(ITEMS, headers=headers, json={**ref("sch-c"), **offer_slot})
    assert replaced.status_code == 200
    assert replaced.json()["items"] == [ref("sch-a"), ref("sch-c"), ref("sch-b")]
    removed = await async_client.delete(f"{ITEMS}/scholarship/sch-a", headers=headers)
    assert removed.json()["items"] == [ref("sch-c"), ref("sch-b")]
    assert (await async_client.post(ITEMS, headers=headers, json=OFFER)).json()["items"][
        -1
    ] == OFFER
    assert (await async_client.put(CURRENT, headers=headers, json={"items": []})).json()[
        "items"
    ] == []


@pytest.mark.parametrize("item_id", ["draft", "baseline", "demo"])
async def test_direct_scholarships_must_be_published_and_versioned(
    async_client, comparison_data, item_id
):
    headers = auth()
    for method, url, body in (
        ("POST", ITEMS, ref(item_id)),
        ("POST", MATRIX, {"items": [ref(item_id)]}),
        ("PUT", CURRENT, {"items": [ref(item_id)]}),
    ):
        assert (
            await async_client.request(method, url, headers=headers, json=body)
        ).status_code == 404


async def test_student_ownership(async_client, comparison_data):
    response_a = await async_client.post(ITEMS, headers=auth(), json=OFFER)
    assert response_a.status_code == 200
    student_b = auth("student-b")
    for url, body in [(ITEMS, OFFER), (MATRIX, {"items": [OFFER]})]:
        response = await async_client.post(url, headers=student_b, json=body)
        assert response.status_code == 404
    response_b = await async_client.get(CURRENT, headers=student_b)
    assert response_b.json()["items"] == []
    assert response_b.json()["board_id"] != response_a.json()["board_id"]
    matrix = await async_client.post(MATRIX, headers=student_b, json={"items": [ref("sch-a")]})
    option = matrix.json()["options"][0]
    assert option["application_id"] is None
    assert option["readiness"] is None


async def test_financials_and_uncertain_freshness(async_client, comparison_data):
    headers = auth()
    body = {
        "items": [ref("sch-a"), ref("sch-b"), ref("sch-c")],
        "estimated_annual_cost": 30000,
        "cost_currency": "myr",
    }
    response = await async_client.post(MATRIX, headers=headers, json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["cost_currency"] == "MYR"
    assert result["has_student_profile"] is False
    allowance, mismatch, unknown = result["options"]
    assert allowance["freshness"] == "uncertain"
    assert allowance["title"] == "Reviewed sch-a"
    assert allowance["monthly_allowance"] == 1500
    assert allowance["estimated_annual_support"] == 18000
    assert allowance["estimated_funding_gap"] == 12000
    assert allowance["support_basis"] == "allowance_only"
    assert "tuition coverage text is not quantified" in allowance["funding_gap_note"]
    assert allowance["eligibility"] is None
    assert mismatch["monthly_allowance"] == 500
    assert mismatch["estimated_funding_gap"] is None
    assert mismatch["funding_gap_note"] == "Currency mismatch (GBP vs MYR)."
    assert unknown["support_basis"] == "not_disclosed"
    for field in ("monthly_allowance", "bond_duration_years", "currency", "estimated_funding_gap"):
        assert unknown[field] is None

    response = await async_client.post(
        MATRIX, headers=headers, json={"items": [OFFER], "estimated_annual_cost": 35000}
    )
    award = response.json()["options"][0]
    assert award["estimated_funding_gap"] == 0
    assert award["estimated_annual_support"] == 40000
    assert award["support_basis"] == "offer_amount"
    assert award["bond_duration_years"] == 0
    assert award["other_benefits"] == ["Laptop"]
    assert award["offer_decision"] == "pending"


async def test_live_eligibility_and_required_documents(async_client, async_db, comparison_data):
    async with async_db() as db:
        db.add(StudentProfile(id="profile-a", user_id="student-a", cgpa=3.0))
        db.add(
            Requirement(
                id="req-a",
                scholarship_version_id="ver-sch-a",
                type="academic_cgpa",
                operator="gte",
                value=3.5,
                is_mandatory=True,
            )
        )
        db.add(RequiredDocument(id="doc-a", scholarship_version_id="ver-sch-a", name="Transcript"))
        db.add(
            RequiredDocument(
                id="optional",
                scholarship_version_id="ver-sch-a",
                name="Optional",
                is_mandatory=False,
            )
        )
        await db.flush()
        db.add(
            DocumentChecklistItem(
                id="check-a",
                application_id="app-a",
                required_document_id="doc-a",
                is_verified=True,
            )
        )
        await db.commit()
    headers = auth()
    response = await async_client.post(
        MATRIX, headers=headers, json={"items": [ref("sch-a"), OFFER]}
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["has_student_profile"] is True
    for option in result["options"]:
        assert option["eligibility"] == {
            "overall_status": "Does not meet recorded requirements",
            "satisfied_count": 0,
            "unmet_count": 1,
            "unresolved_count": 0,
            "total_requirements": 1,
        }
        assert option["readiness"]["ready_count"] == option["readiness"]["total_required"] == 1
        assert option["readiness"]["readiness_percentage"] == 100


async def test_prunes_deleted_offers_and_persists_cleaned_board(
    async_client, async_db, comparison_data
):
    headers = auth()
    response = await async_client.put(
        CURRENT, headers=headers, json={"items": [ref("sch-a"), OFFER, ref("sch-b")]}
    )
    assert response.status_code == 200
    async with async_db() as db:
        await db.delete(await db.get(AwardOffer, "offer-a"))
        await db.commit()
    pruned = (await async_client.get(CURRENT, headers=headers)).json()
    assert pruned["pruned_items"] == [OFFER]
    assert pruned["items"] == [ref("sch-a"), ref("sch-b")]
    assert (await async_client.get(CURRENT, headers=headers)).json()["pruned_items"] == []
    assert (await async_client.post(ITEMS, headers=headers, json=ref("sch-c"))).status_code == 200


async def test_stateless_matrix_preserves_board(async_client, comparison_data):
    headers = auth()
    await async_client.put(CURRENT, headers=headers, json={"items": [OFFER]})
    matrix = await async_client.post(
        MATRIX, headers=headers, json={"items": [ref("sch-c"), ref("sch-a")]}
    )
    assert [row["item_id"] for row in matrix.json()["options"]] == ["sch-c", "sch-a"]
    assert (await async_client.get(CURRENT, headers=headers)).json()["items"] == [OFFER]
    for invalid in ([], [ref("sch-a")] * 2, [ref(str(i)) for i in range(4)]):
        assert (
            await async_client.post(MATRIX, headers=headers, json={"items": invalid})
        ).status_code == 422


async def test_validation_rejects_malformed_refs_and_nonfinite_costs(async_client, comparison_data):
    headers = auth()
    for item in (
        ref("offer:bad"),
        ref(" "),
        {**ref("sch-a"), "replace_item_type": "scholarship"},
        {**ref("sch-a"), "cost_currency": "123"},
        {**ref("sch-a"), "student_id": "student-b"},
    ):
        assert (await async_client.post(ITEMS, headers=headers, json=item)).status_code == 422
    for cost in ("nan", "inf", "-1"):
        response = await async_client.get(
            CURRENT, headers=headers, params={"estimated_annual_cost": cost}
        )
        assert response.status_code == 422, response.text
    response = await async_client.post(
        ITEMS,
        headers={**headers, "Content-Type": "application/json"},
        content='{"item_type":"scholarship","item_id":"sch-a","estimated_annual_cost":1e309}',
    )
    assert response.status_code == 422, response.text
    query = await async_client.get(
        CURRENT, headers=headers, params={"estimated_annual_cost": "0", "cost_currency": "gbp"}
    )
    assert query.json()["matrix"]["estimated_annual_cost"] == 0
    assert query.json()["matrix"]["cost_currency"] == "GBP"


async def test_clean_read_and_failed_add_cleanup(
    async_client, async_db, comparison_data, monkeypatch
):
    from unittest.mock import AsyncMock

    from app.repositories.comparison_repository import comparison_repository

    headers = auth()
    await async_client.post(ITEMS, headers=headers, json=OFFER)
    lock = AsyncMock(wraps=comparison_repository.lock_current_board)
    monkeypatch.setattr(comparison_repository, "lock_current_board", lock)
    assert (await async_client.get(CURRENT, headers=headers)).status_code == 200
    lock.assert_not_awaited()
    async with async_db() as db:
        await db.delete(await db.get(AwardOffer, "offer-a"))
        await db.commit()
    failed = await async_client.post(ITEMS, headers=headers, json=ref("missing"))
    assert failed.status_code == 404
    assert failed.headers["cache-control"] == "no-store"
    assert (await async_client.get(CURRENT, headers=headers)).json()["pruned_items"] == []


async def test_concurrent_offer_delete_fk_error_returns_404_not_500(
    async_client, comparison_data, monkeypatch
):
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.ext.asyncio import AsyncSession

    headers = auth()
    orig_commit = AsyncSession.commit
    triggered = {"done": False}

    async def fake_commit(self):
        if not triggered["done"]:
            triggered["done"] = True
            raise IntegrityError(
                "INSERT INTO comparison_set_items ...",
                {},
                Exception("FOREIGN KEY constraint failed"),
            )
        return await orig_commit(self)

    monkeypatch.setattr(AsyncSession, "commit", fake_commit)
    resp = await async_client.post(ITEMS, headers=headers, json=OFFER)
    assert resp.status_code == 404
    assert resp.headers["cache-control"] == "no-store"
    assert "no longer available" in resp.json()["detail"].lower()
