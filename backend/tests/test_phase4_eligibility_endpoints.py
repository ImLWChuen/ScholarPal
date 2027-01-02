from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.security import create_access_token
from app.domain.scholarship_discovery.models import Scholarship
from app.services.deadline_status import now_myt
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

    default_response = await async_client.get("/api/v1/scholarships")
    assert default_response.status_code == 200
    default_ids = {item["id"] for item in default_response.json()}
    # Seeded historical/past-deadline 2026 samples and demos are hidden by default
    assert JPA_ID not in default_ids
    assert "sch-petronas-pesp-2026" not in default_ids
    assert not default_ids.intersection(demo_ids)

    response = await async_client.get("/api/v1/scholarships?include_closed=true")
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

    year = now_myt().year
    async with async_db() as db:
        await _seed_sample_database(db)
        ret = Retrieval(
            id="ret-bnm-live-1",
            source_id="src-kuok-foundation",
            url="https://www.bnm.gov.my/careers/scholarships",
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            retrieved_at=datetime(year, 5, 1, 9, 0, tzinfo=UTC),
        )
        sch = Scholarship(
            id="sch-bnm-kijang-live",
            source_id="src-kuok-foundation",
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
            application_cycle=str(year),
            version_number=1,
            title=f"BNM Kijang Undergraduate Scholarship {year}",
            description="Full undergraduate sponsorship by Bank Negara Malaysia.",
            coverage_details={
                "summary": "Full tuition, RM 1,800/month living allowance, and laptop grant",
                "tuition": "Full tuition",
                "monthly_allowance": 1800,
                "bond_years": 4,
                "notes": "4-year service bond with BNM upon graduation.",
            },
            status=VersionStatus.APPROVED.value,
            approved_at=datetime(year, 5, 2, 10, 0, tzinfo=UTC),
        )
        # Newer draft version must NOT overwrite approved details returned to students
        draft_ver = ScholarshipVersion(
            id="ver-bnm-kijang-draft",
            scholarship_id=sch.id,
            application_cycle=str(year + 1),
            version_number=2,
            title="Unapproved Draft Title",
            coverage_details={"tuition": "Draft only", "bond_years": 99},
            status=VersionStatus.DRAFT.value,
        )
        draft_only_sch = Scholarship(
            id="sch-unapproved-draft-only",
            source_id="src-kuok-foundation",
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
            application_cycle=str(year),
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
    assert bnm["title"] == f"BNM Kijang Undergraduate Scholarship {year}"
    assert bnm["application_cycle"] == str(year)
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

    # The next cycle’s approved v1 outranks the current cycle’s v2 in both endpoints.
    async with async_db() as db:
        db.add_all(
            [
                ScholarshipVersion(
                    id="ver-bnm-kijang-current-v2",
                    scholarship_id="sch-bnm-kijang-live",
                    application_cycle=str(year),
                    version_number=2,
                    title=f"BNM Kijang {year} v2",
                    coverage_details={"tuition": f"{year} v2 tuition", "bond_years": 2},
                    status=VersionStatus.APPROVED.value,
                ),
                ScholarshipVersion(
                    id="ver-bnm-kijang-next-v1",
                    scholarship_id="sch-bnm-kijang-live",
                    application_cycle=str(year + 1),
                    version_number=1,
                    title=f"BNM Kijang Undergraduate Scholarship {year + 1}",
                    coverage_details={"tuition": f"Full {year + 1} tuition", "bond_years": 5},
                    status=VersionStatus.APPROVED.value,
                ),
            ]
        )
        await db.commit()

    cross_detail_res = await async_client.get("/api/v1/scholarships/sch-bnm-kijang-live")
    assert cross_detail_res.status_code == 200
    cross_bnm = cross_detail_res.json()
    assert cross_bnm["approved_version_id"] == "ver-bnm-kijang-next-v1"
    assert cross_bnm["application_cycle"] == str(year + 1)
    assert cross_bnm["coverage_details"]["bond_years"] == 5

    cross_batch_res = await async_client.get(
        "/api/v1/eligibility/published",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert cross_batch_res.status_code == 200
    cross_evals = {item["scholarship_id"]: item for item in cross_batch_res.json()["items"]}
    assert cross_evals["sch-bnm-kijang-live"]["version_id"] == "ver-bnm-kijang-next-v1"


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
            source_id="src-kuok-foundation",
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


@pytest.mark.asyncio
async def test_catalogue_resolves_and_filters_study_levels(async_client, async_db) -> None:
    from app.domain.eligibility_impact.models import Requirement
    from app.domain.scholarship_discovery.models import Retrieval, ScholarshipVersion
    from app.domain.shared_enums import RetrievalStatus, VersionStatus

    async with async_db() as db:
        await _seed_sample_database(db)
        pg_ret = Retrieval(
            id="ret-jpa-pil-1",
            source_id="src-jpa-penajaan",
            url="https://penajaan.jpa.gov.my/pil.html",
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            cleaned_snapshot="Program Ijazah Lanjutan (PIL) untuk pengajian Sarjana dan PhD.",
        )
        pg_sch = Scholarship(
            id="sch-jpa-pil-2026",
            source_id="src-jpa-penajaan",
            title="JPA Program Ijazah Lanjutan (PIL) 2026",
            provider="Jabatan Perkhidmatan Awam (JPA)",
            programme_key="jpa-pil-2026",
            official_portal_url="https://penajaan.jpa.gov.my/pil.html",
            status="open",
            freshness="fresh",
            is_demo=False,
        )
        pg_ver = ScholarshipVersion(
            id="ver-jpa-pil-2026-v1",
            scholarship_id=pg_sch.id,
            retrieval_id=pg_ret.id,
            application_cycle="2026",
            version_number=1,
            title="JPA Program Ijazah Lanjutan (PIL) 2026",
            status=VersionStatus.APPROVED.value,
        )
        alias_sch = Scholarship(
            id="sch-alias-levels-2026",
            source_id="src-yayasan-khazanah",
            title="Merit Pathway Award 2026",
            provider="Yayasan Khazanah",
            programme_key="merit-pathway-2026",
            official_portal_url="https://www.yayasankhazanah.com.my/merit",
            status="open",
            freshness="fresh",
            is_demo=False,
        )
        alias_ver = ScholarshipVersion(
            id="ver-alias-levels-2026-v1",
            scholarship_id=alias_sch.id,
            application_cycle="2026",
            version_number=1,
            title="Merit Pathway Award 2026",
            status=VersionStatus.APPROVED.value,
        )
        alias_req = Requirement(
            id="req-alias-levels",
            scholarship_version_id=alias_ver.id,
            type="study_level",
            operator="in",
            value=["Foundation", "Bachelor's"],
            is_mandatory=True,
        )
        db.add_all([pg_ret, pg_sch, pg_ver, alias_sch, alias_ver, alias_req])
        await db.commit()

    all_res = await async_client.get("/api/v1/scholarships?include_closed=true")
    assert all_res.status_code == 200
    by_id = {item["id"]: item for item in all_res.json()}
    assert by_id["sch-khazanah-global-2026"]["study_levels"] == ["Undergraduate"]
    assert by_id["sch-jpa-ppn-2026"]["study_levels"] == ["Pre-University", "Undergraduate"]
    assert by_id["sch-petronas-pesp-2026"]["study_levels"] == ["Pre-University", "Undergraduate"]
    assert by_id["sch-jpa-pil-2026"]["study_levels"] == ["Postgraduate"]
    assert by_id["sch-alias-levels-2026"]["study_levels"] == ["Pre-University", "Undergraduate"]

    pg_res = await async_client.get(
        "/api/v1/scholarships?study_level=Postgraduate&include_closed=true"
    )
    assert pg_res.status_code == 200
    assert [item["id"] for item in pg_res.json()] == ["sch-jpa-pil-2026"]

    preu_res = await async_client.get(
        "/api/v1/scholarships?study_level=Pre-University&include_closed=true"
    )
    assert preu_res.status_code == 200
    preu_ids = {item["id"] for item in preu_res.json()}
    assert {"sch-jpa-ppn-2026", "sch-petronas-pesp-2026", "sch-alias-levels-2026"} <= preu_ids
    assert "sch-jpa-pil-2026" not in preu_ids

    invalid_res = await async_client.get("/api/v1/scholarships?study_level=UnknownLevel")
    assert invalid_res.status_code == 422
    invalid_body = invalid_res.json()
    assert isinstance(invalid_body["detail"], list)
    assert invalid_body["detail"][0]["loc"] == ["query", "study_level"]


@pytest.mark.asyncio
async def test_catalogue_extracts_verbatim_coverage_without_synthesis(
    async_client, async_db
) -> None:
    from app.domain.scholarship_discovery.models import Retrieval, ScholarshipVersion
    from app.domain.shared_enums import RetrievalStatus, VersionStatus

    async with async_db() as db:
        await _seed_sample_database(db)
        fixtures = [
            (
                "ret-yk-watan",
                "sch-yk-watan-2026",
                "ver-yk-watan-2026",
                "src-yayasan-khazanah",
                "Khazanah Watan Scholarship",
                "Yayasan Khazanah",
                "https://www.yayasankhazanah.com.my/scholarship-programmes/khazanah-watan-scholarship",
                "Scholarship Coverage Full\n* Dates may be subject to change.",
            ),
            (
                "ret-yk-lestari",
                "sch-yk-lestari-2026",
                "ver-yk-lestari-2026",
                "src-yayasan-khazanah",
                "Khazanah Lestari Scholarship",
                "Yayasan Khazanah",
                "https://www.yayasankhazanah.com.my/scholarship-programmes/khazanah-lestari-scholarship",
                (
                    "The scholarship will support the tuition fee, living allowance, "
                    "a round trip economy class ticket, medical insurance, "
                    "and alumni & network support."
                ),
            ),
            (
                "ret-jpa-jkpj",
                "sch-jpa-jkpj-2026",
                "ver-jpa-jkpj-2026",
                "src-jpa-penajaan",
                "JPA Program Khas JKPJ",
                "Jabatan Perkhidmatan Awam (JPA)",
                "https://penajaan.jpa.gov.my/jkpj.html",
                (
                    "Bentuk penajaan : Pinjaman Boleh Ubah (PBU ) "
                    "Berasaskan Merit Akademik\nSyarat Umum"
                ),
            ),
            (
                "ret-jpa-db40",
                "sch-jpa-db40-2026",
                "ver-jpa-db40-2026",
                "src-jpa-penajaan",
                "JPA Dermasiswa B40 (DB40)",
                "Jabatan Perkhidmatan Awam (JPA)",
                "https://penajaan.jpa.gov.my/db40.html",
                "Bentuk Penajaan : Dermasiswa\nSyarat Umum",
            ),
            (
                "ret-partial-sample",
                "sch-partial-sample-2026",
                "ver-partial-sample-2026",
                "src-yayasan-khazanah",
                "Partial Bursary Sample",
                "Yayasan Khazanah",
                "https://www.yayasankhazanah.com.my/partial-sample",
                "This is a partial scholarship where tuition fees are not fully covered.",
            ),
            (
                "ret-rhodes-empty",
                "sch-rhodes-empty-2026",
                "ver-rhodes-empty-2026",
                "src-yayasan-khazanah",
                "Rhodes Scholarship for Malaysia",
                "Yayasan Khazanah",
                "https://www.yayasankhazanah.com.my/scholarship-programmes/rhodes",
                (
                    "Rhodes Scholarship for Malaysia. "
                    "Applications open for postgraduate study at Oxford."
                ),
            ),
        ]
        for ret_id, sch_id, ver_id, src_id, title, provider, url, snapshot in fixtures:
            db.add(
                Retrieval(
                    id=ret_id,
                    source_id=src_id,
                    url=url,
                    status=RetrievalStatus.SUCCESS.value,
                    http_status_code=200,
                    cleaned_snapshot=snapshot,
                )
            )
            db.add(
                Scholarship(
                    id=sch_id,
                    source_id=src_id,
                    title=title,
                    provider=provider,
                    programme_key=sch_id,
                    official_portal_url=url,
                    status="open",
                    freshness="fresh",
                    is_demo=False,
                )
            )
            db.add(
                ScholarshipVersion(
                    id=ver_id,
                    scholarship_id=sch_id,
                    retrieval_id=ret_id,
                    application_cycle="2026",
                    version_number=1,
                    title=title,
                    status=VersionStatus.APPROVED.value,
                )
            )
        await db.commit()

    res = await async_client.get("/api/v1/scholarships?include_closed=true")
    assert res.status_code == 200
    by_id = {item["id"]: item for item in res.json()}

    # 1. Yayasan Khazanah explicit "Scholarship Coverage Full" (exact source span preserved)
    watan_cov = by_id["sch-yk-watan-2026"]["coverage_details"]
    assert watan_cov["coverage_type"] == "full"
    assert watan_cov["tuition"] == "Full"
    assert watan_cov["source_excerpt"] == "Scholarship Coverage Full"
    assert "monthly_allowance" not in watan_cov
    assert "bond_years" not in watan_cov

    # 2. Yayasan Khazanah Lestari verbatim sentence (no guessed coverage_type or RM figure)
    lestari_cov = by_id["sch-yk-lestari-2026"]["coverage_details"]
    assert "coverage_type" not in lestari_cov
    assert (
        lestari_cov["source_excerpt"]
        == "The scholarship will support the tuition fee, living allowance, "
        "a round trip economy class ticket, medical insurance, and alumni & network support."
    )
    assert lestari_cov["tuition"] == "Tuition fees included"
    assert lestari_cov["living_allowance"] is True
    assert "monthly_allowance" not in lestari_cov
    assert set(lestari_cov["other_benefits"]) >= {
        "Airfare / travel",
        "Medical insurance",
        "Alumni & network support",
    }

    # 3. JPA PBU (preserves source punctuation/case while normalizing whitespace)
    jkpj_cov = by_id["sch-jpa-jkpj-2026"]["coverage_details"]
    assert jkpj_cov["coverage_type"] == "convertible_loan"
    assert (
        jkpj_cov["source_excerpt"]
        == "Bentuk penajaan : Pinjaman Boleh Ubah (PBU) Berasaskan Merit Akademik"
    )
    assert "tuition" not in jkpj_cov

    # 4. JPA Dermasiswa (preserves source punctuation/case)
    db40_cov = by_id["sch-jpa-db40-2026"]["coverage_details"]
    assert db40_cov["coverage_type"] == "bursary"
    assert db40_cov["source_excerpt"] == "Bentuk Penajaan : Dermasiswa"

    # 5. Partial / negated never classified as full
    partial_cov = by_id["sch-partial-sample-2026"]["coverage_details"]
    assert partial_cov["coverage_type"] == "partial"
    assert "not fully covered" in partial_cov["source_excerpt"].lower()

    # 6. Crawled page with NO coverage text stays None (zero synthetic data)
    assert by_id["sch-rhodes-empty-2026"]["coverage_details"] is None

    # 7. Existing explicit admin coverage_details is preserved untouched
    #    and description without a crawled snapshot is never mislabelled as source_excerpt.
    seeded_cov = by_id["sch-khazanah-global-2026"]["coverage_details"]
    assert seeded_cov["tuition"] == "Full"
    assert seeded_cov["living_allowance"] is True
    assert seeded_cov["airfare"] is True
    assert seeded_cov["coverage_type"] == "full"
    assert "source_excerpt" not in seeded_cov

    seeded_jpa_cov = by_id["sch-jpa-ppn-2026"]["coverage_details"]
    assert seeded_jpa_cov["tuition"] == "Full"
    assert seeded_jpa_cov["stipend"] == "Monthly"
    assert seeded_jpa_cov["coverage_type"] == "full"
    assert "source_excerpt" not in seeded_jpa_cov


@pytest.mark.asyncio
async def test_catalogue_url_fallback_and_structured_study_levels(async_client, async_db) -> None:
    from datetime import UTC, datetime

    from app.domain.eligibility_impact.models import Requirement
    from app.domain.scholarship_discovery.models import Retrieval, ScholarshipVersion
    from app.domain.shared_enums import RetrievalStatus, VersionStatus

    async with async_db() as db:
        await _seed_sample_database(db)

        # Unversioned 1-to-1 crawled detail pages (no ScholarshipVersion rows)
        unversioned = [
            (
                "ret-yk-global",
                "sch-yk-global-raw",
                "yk-global",
                "src-yayasan-khazanah",
                "Khazanah Global Scholarship Programme",
                "Yayasan Khazanah",
                "https://www.yayasankhazanah.com.my/scholarship-programmes/global",
                (
                    "Study Level\nUniversity\n"
                    "Application Cycle\nIn March / April, yearly\n"
                    "(for Foundation / A-Level studies)\n"
                    "In June, yearly\n(for Undergraduate studies)\n"
                    "Scholarship Coverage Full\n"
                ),
            ),
            (
                "ret-yk-equity",
                "sch-yk-equity-raw",
                "yk-equity",
                "src-yayasan-khazanah",
                "Khazanah Watan Scholarship - Equity Pathway",
                "Yayasan Khazanah",
                "https://www.yayasankhazanah.com.my/scholarship-programmes/equity",
                (
                    "Study Level\nFoundation (University)\n"
                    "Application Cycle\nIn March / April, yearly\n"
                    "Scholarship Coverage Full\n"
                    "Note: pathways also lead to undergraduate and postgraduate study.\n"
                ),
            ),
            (
                "ret-yk-acca",
                "sch-yk-acca-raw",
                "yk-acca",
                "src-yayasan-khazanah",
                "Khazanah Watan-ACCA Scholarship Programme",
                "Yayasan Khazanah",
                "https://www.yayasankhazanah.com.my/scholarship-programmes/acca",
                (
                    "Open to students after SPM or IGCSE.\n"
                    "Study Level\nProfessional Certification\n"
                    "Scholarship Coverage Full\n"
                ),
            ),
            (
                "ret-jpa-bydpa",
                "sch-jpa-bydpa-raw",
                "jpa-bydpa",
                "src-jpa-penajaan",
                "Biasiswa Yang Di-Pertuan Agong (BYDPA)",
                "JPA Penajaan (eSila)",
                "https://penajaan.jpa.gov.my/program/bydpa.html",
                (
                    "Lepasan Ijazah Pertama boleh memohon bagi melanjutkan pengajian di peringkat "
                    "Ijazah Lanjutan (Sarjana dan Kedoktoran) di universiti dalam dan luar negara."
                ),
            ),
            (
                "ret-jpa-db40",
                "sch-jpa-db40-raw",
                "jpa-db40",
                "src-jpa-penajaan",
                "Program Dermasiswa B40 (DB40)",
                "JPA Penajaan (eSila)",
                "https://penajaan.jpa.gov.my/program/db40.html",
                (
                    "Pelajar lepasan Sijil Pelajaran Malaysia (SPM) untuk melanjutkan pengajian "
                    "ke peringkat yang lebih tinggi, khususnya di peringkat Diploma.\n"
                    "Bentuk Penajaan : Dermasiswa\n"
                ),
            ),
        ]
        for ret_id, sch_id, prog_key, src_id, title, provider, url, snapshot in unversioned:
            db.add(
                Retrieval(
                    id=ret_id,
                    source_id=src_id,
                    url=url,
                    status=RetrievalStatus.SUCCESS.value,
                    http_status_code=200,
                    retrieved_at=datetime(2026, 6, 1, 8, 0, tzinfo=UTC),
                    cleaned_snapshot=snapshot,
                )
            )
            db.add(
                Scholarship(
                    id=sch_id,
                    source_id=src_id,
                    title=title,
                    provider=provider,
                    programme_key=prog_key,
                    official_portal_url=url,
                    status="open",
                    freshness="fresh",
                    is_demo=False,
                )
            )

        # Shared multi-programme hub URL must NOT cross-contaminate either list or detail endpoint.
        shared_url = "https://www.bnm.gov.my/careers/scholarships"
        db.add(
            Retrieval(
                id="ret-bnm-hub",
                source_id="src-kuok-foundation",
                url=shared_url,
                status=RetrievalStatus.SUCCESS.value,
                http_status_code=200,
                retrieved_at=datetime(2026, 6, 1, 9, 0, tzinfo=UTC),
                cleaned_snapshot=(
                    "Kijang Pre-University and Kijang Undergraduate and Postgraduate. "
                    "Scholarship Coverage Full."
                ),
            )
        )
        db.add_all(
            [
                Scholarship(
                    id="sch-bnm-preu-raw",
                    source_id="src-kuok-foundation",
                    title="Kijang Pre-University Scholarship",
                    provider="Bank Negara Malaysia",
                    programme_key="bnm-kijang-preu",
                    official_portal_url=shared_url,
                    status="open",
                    freshness="fresh",
                    is_demo=False,
                ),
                Scholarship(
                    id="sch-bnm-ug-raw",
                    source_id="src-kuok-foundation",
                    title="Kijang Undergraduate Scholarship",
                    provider="Bank Negara Malaysia",
                    programme_key="bnm-kijang-ug",
                    official_portal_url=shared_url,
                    status="open",
                    freshness="fresh",
                    is_demo=False,
                ),
            ]
        )

        # Admin-approved study_level requirement always overrides snapshot extraction.
        override_url = "https://www.yayasankhazanah.com.my/scholarship-programmes/override"
        db.add(
            Retrieval(
                id="ret-admin-override",
                source_id="src-yayasan-khazanah",
                url=override_url,
                status=RetrievalStatus.SUCCESS.value,
                http_status_code=200,
                cleaned_snapshot="Study Level\nFoundation (University)\nScholarship Coverage Full",
            )
        )
        db.add(
            Scholarship(
                id="sch-admin-override",
                source_id="src-yayasan-khazanah",
                title="Admin Override Scholarship",
                provider="Yayasan Khazanah",
                programme_key="admin-override",
                official_portal_url=override_url,
                status="open",
                freshness="fresh",
                is_demo=False,
            )
        )
        db.add(
            ScholarshipVersion(
                id="ver-admin-override-v1",
                scholarship_id="sch-admin-override",
                retrieval_id="ret-admin-override",
                application_cycle=str(now_myt().year),
                version_number=1,
                title="Admin Override Scholarship",
                status=VersionStatus.APPROVED.value,
            )
        )
        db.add(
            Requirement(
                id="req-admin-override-level",
                scholarship_version_id="ver-admin-override-v1",
                type="study_level",
                operator="eq",
                value="Postgraduate",
                is_mandatory=True,
            )
        )
        await db.commit()

    list_res = await async_client.get("/api/v1/scholarships")
    assert list_res.status_code == 200
    by_id = {item["id"]: item for item in list_res.json()}

    # 1. URL fallback populates BOTH study levels and verbatim coverage for unversioned pages
    assert by_id["sch-yk-global-raw"]["study_levels"] == ["Pre-University", "Undergraduate"]
    assert by_id["sch-yk-global-raw"]["coverage_details"]["coverage_type"] == "full"
    assert (
        by_id["sch-yk-global-raw"]["coverage_details"]["source_excerpt"]
        == "Scholarship Coverage Full"
    )

    # 2. Explicit Study Level field prevents boilerplate pollution
    assert by_id["sch-yk-equity-raw"]["study_levels"] == ["Pre-University"]

    # 3. Professional Certification stays unspecified (no false Secondary from SPM prose)
    assert by_id["sch-yk-acca-raw"]["study_levels"] == []
    assert by_id["sch-yk-acca-raw"]["coverage_details"]["coverage_type"] == "full"

    # 4. JPA target-study clauses avoid prerequisite false positives
    assert by_id["sch-jpa-bydpa-raw"]["study_levels"] == ["Postgraduate"]
    assert by_id["sch-jpa-db40-raw"]["study_levels"] == ["Pre-University"]
    assert by_id["sch-jpa-db40-raw"]["coverage_details"]["coverage_type"] == "bursary"

    # 5. Shared multi-programme hub URL never cross-contaminates on list OR single-detail endpoint
    assert by_id["sch-bnm-preu-raw"]["study_levels"] == ["Pre-University"]
    assert by_id["sch-bnm-preu-raw"]["coverage_details"] is None
    assert by_id["sch-bnm-ug-raw"]["study_levels"] == ["Undergraduate"]
    assert by_id["sch-bnm-ug-raw"]["coverage_details"] is None

    single_bnm = await async_client.get("/api/v1/scholarships/sch-bnm-preu-raw")
    assert single_bnm.status_code == 200
    assert single_bnm.json()["study_levels"] == ["Pre-University"]
    assert single_bnm.json()["coverage_details"] is None

    # 6. Admin-approved Requirement(type="study_level") takes highest priority
    assert by_id["sch-admin-override"]["study_levels"] == ["Postgraduate"]


@pytest.mark.asyncio
async def test_catalogue_edge_cases_negation_hub_isolation_and_colon_fields(
    async_client, async_db
) -> None:
    from app.domain.scholarship_discovery.models import Retrieval, ScholarshipVersion
    from app.domain.shared_enums import RetrievalStatus, VersionStatus
    from app.services.scholarship_catalogue import (
        _enrich_coverage_details,
        _extract_structured_study_levels_from_snapshot,
        extract_study_levels_from_text,
    )

    # Colon form of Study Level leaves Professional Certification unspecified
    has_auth, colon_levels = _extract_structured_study_levels_from_snapshot(
        "Study Level: Professional Certification\nPathways may lead to undergraduate study."
    )
    assert has_auth is True
    assert colon_levels == []

    # Postgraduate degree phrases must not trigger generic Undergraduate match
    assert extract_study_levels_from_text("Master's Degree Scholarship") == ["Postgraduate"]
    assert extract_study_levels_from_text("Postgraduate Degree Award") == ["Postgraduate"]
    assert extract_study_levels_from_text("Bachelor's Degree / Master's Degree Award") == [
        "Undergraduate",
        "Postgraduate",
    ]

    # Excluded subclauses inside JPA target sentences are stripped
    has_jpa, jpa_levels = _extract_structured_study_levels_from_snapshot(
        "Calon boleh melanjutkan pengajian peringkat Sarjana, tidak termasuk Diploma."
    )
    assert has_jpa is True
    assert jpa_levels == ["Postgraduate"]

    # Negated full-tuition summary or contracted negation must NOT be classified as full coverage
    neg_cov = _enrich_coverage_details(
        {"summary": "This award does not cover full tuition."}, None, None
    )
    assert neg_cov is not None
    assert "coverage_type" not in neg_cov

    contracted_neg = _enrich_coverage_details({"tuition": "Doesn't cover full tuition"}, None, None)
    assert contracted_neg is not None
    assert "coverage_type" not in contracted_neg

    pos_cov = _enrich_coverage_details({"summary": "This award covers full tuition."}, None, None)
    assert pos_cov is not None and pos_cov["coverage_type"] == "full"

    # Affirmative "not only ... full ..." phrasing stays classified as full coverage.
    not_only_cov = _enrich_coverage_details(
        {"summary": "The scholarship covers not only full tuition but also accommodation."},
        None,
        None,
    )
    assert not_only_cov is not None and not_only_cov["coverage_type"] == "full"

    not_only_tuition = _enrich_coverage_details(
        {"tuition": "Covers not only full tuition but also accommodation"},
        None,
        None,
    )
    assert not_only_tuition is not None and not_only_tuition["coverage_type"] == "full"

    # Percentage partial marker followed by punctuation still classifies as partial.
    pct_partial = _enrich_coverage_details({"tuition": "80% (not 100%)"}, None, None)
    assert pct_partial is not None and pct_partial["coverage_type"] == "partial"

    # Excluded benefits inside a coverage excerpt must NOT be marked as included
    excl_cov = _enrich_coverage_details(
        None,
        None,
        "The scholarship covers tuition fees but excludes accommodation and living allowance.",
    )
    assert excl_cov is not None
    assert excl_cov["tuition"] == "Tuition fees included"
    assert "living_allowance" not in excl_cov
    assert "other_benefits" not in excl_cov

    # An affirmative continuation after an excluded clause must be retained.
    resumed_cov = _enrich_coverage_details(
        None,
        None,
        (
            "The scholarship covers tuition fees, excludes accommodation, "
            "but includes living allowance."
        ),
    )
    assert resumed_cov is not None
    assert resumed_cov["tuition"] == "Tuition fees included"
    assert resumed_cov["living_allowance"] is True
    assert "other_benefits" not in resumed_cov

    incl_cov = _enrich_coverage_details(
        None,
        None,
        "The scholarship covers tuition fees, accommodation, and living allowance.",
    )
    assert incl_cov is not None
    assert incl_cov["tuition"] == "Tuition fees included"
    assert incl_cov["living_allowance"] is True
    assert "Accommodation" in incl_cov["other_benefits"]

    async with async_db() as db:
        await _seed_sample_database(db)

        # Shared URL where one scholarship has a programme_key and the other has None:
        # URL-only fallback must NOT apply to either record.
        mixed_url = "https://www.bnm.gov.my/careers/mixed-hub"
        db.add(
            Retrieval(
                id="ret-mixed-hub",
                source_id="src-kuok-foundation",
                url=mixed_url,
                status=RetrievalStatus.SUCCESS.value,
                http_status_code=200,
                cleaned_snapshot="Study Level: Postgraduate\nScholarship Coverage Full",
            )
        )
        db.add_all(
            [
                Scholarship(
                    id="sch-mixed-keyed",
                    source_id="src-kuok-foundation",
                    title="BNM Mixed Programme A",
                    provider="Bank Negara Malaysia",
                    programme_key="bnm-mixed-a",
                    official_portal_url=mixed_url,
                    status="open",
                    freshness="fresh",
                    is_demo=False,
                ),
                Scholarship(
                    id="sch-mixed-unkeyed",
                    source_id="src-kuok-foundation",
                    title="BNM Mixed Programme B",
                    provider="Bank Negara Malaysia",
                    programme_key=None,
                    official_portal_url=mixed_url,
                    status="open",
                    freshness="fresh",
                    is_demo=False,
                ),
            ]
        )

        # Two approved versions linked to the SAME hub retrieval must skip unscoped snapshot
        # inference while preserving their own approved coverage fields.
        hub_ret = Retrieval(
            id="ret-shared-linked-hub",
            source_id="src-kuok-foundation",
            url="https://www.bnm.gov.my/careers/linked-hub",
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            cleaned_snapshot="Study Level: Postgraduate\nScholarship Coverage Full",
        )
        sch_hub_a = Scholarship(
            id="sch-linked-hub-a",
            source_id="src-kuok-foundation",
            title="Linked Hub Programme A",
            provider="Bank Negara Malaysia",
            programme_key="linked-hub-a",
            official_portal_url="https://www.bnm.gov.my/careers/linked-hub",
            status="open",
            freshness="fresh",
            is_demo=False,
        )
        sch_hub_b = Scholarship(
            id="sch-linked-hub-b",
            source_id="src-kuok-foundation",
            title="Linked Hub Programme B",
            provider="Bank Negara Malaysia",
            programme_key="linked-hub-b",
            official_portal_url="https://www.bnm.gov.my/careers/linked-hub",
            status="open",
            freshness="fresh",
            is_demo=False,
        )
        ver_hub_a = ScholarshipVersion(
            id="ver-linked-hub-a",
            scholarship_id=sch_hub_a.id,
            retrieval_id=hub_ret.id,
            application_cycle="2026",
            version_number=1,
            title=sch_hub_a.title,
            coverage_details={"summary": "Approved A terms"},
            status=VersionStatus.APPROVED.value,
        )
        ver_hub_b = ScholarshipVersion(
            id="ver-linked-hub-b",
            scholarship_id=sch_hub_b.id,
            retrieval_id=hub_ret.id,
            application_cycle="2026",
            version_number=1,
            title=sch_hub_b.title,
            status=VersionStatus.APPROVED.value,
        )
        db.add_all([hub_ret, sch_hub_a, sch_hub_b, ver_hub_a, ver_hub_b])
        await db.commit()

    res = await async_client.get("/api/v1/scholarships?include_closed=true")
    assert res.status_code == 200
    by_id = {item["id"]: item for item in res.json()}

    assert by_id["sch-mixed-keyed"]["study_levels"] == []
    assert by_id["sch-mixed-keyed"]["coverage_details"] is None
    assert by_id["sch-mixed-unkeyed"]["study_levels"] == []
    assert by_id["sch-mixed-unkeyed"]["coverage_details"] is None

    assert by_id["sch-linked-hub-a"]["study_levels"] == []
    assert by_id["sch-linked-hub-a"]["coverage_details"] == {"summary": "Approved A terms"}
    assert by_id["sch-linked-hub-b"]["study_levels"] == []
    assert by_id["sch-linked-hub-b"]["coverage_details"] is None


@pytest.mark.asyncio
async def test_small_catalogue_pages_limit_hydration_and_preserve_order(
    async_client, async_db, monkeypatch
) -> None:
    from app.services import scholarship_catalogue

    ids = [f"sch-page-{i:02}" for i in range(25)]
    async with async_db() as db:
        await _seed_sample_database(db)
        for key in ids:
            db.add(
                Scholarship(
                    id=key,
                    source_id="src-kuok-foundation",
                    title=f"Award {key}",
                    provider="Test Foundation",
                    programme_key=key,
                    official_portal_url=f"https://example.org/{key}",
                    status="open",
                    freshness="fresh",
                    is_demo=False,
                )
            )
        await db.commit()

    hydrate = scholarship_catalogue._hydrate_published_scholarships
    batch_sizes = []

    async def record_batch(db, rows, **kwargs):
        batch_sizes.append(len(rows))
        return await hydrate(db, rows, **kwargs)

    monkeypatch.setattr(scholarship_catalogue, "_hydrate_published_scholarships", record_batch)
    offset = 0
    for start in (0, 10, 20):
        response = await async_client.get(f"/api/v1/scholarships?limit=10&offset={offset}")
        assert response.status_code == 200
        assert [item["id"] for item in response.json()] == ids[start : start + 10]
        if start < 20:
            assert response.headers["X-Has-More"] == "true"
            offset = int(response.headers["X-Next-Offset"])
        else:
            assert response.headers["X-Has-More"] == "false"
            assert "X-Next-Offset" not in response.headers
    assert batch_sizes[0] <= 20


@pytest.mark.asyncio
async def test_list_published_catalogue_caps_study_level_scan_budget(async_db, monkeypatch) -> None:
    from app.services import scholarship_catalogue

    monkeypatch.setattr(scholarship_catalogue, "_MAX_STUDY_LEVEL_SCAN_CANDIDATES", 2)
    async with async_db() as db:
        await _seed_sample_database(db)
        rows = []
        for idx, title in enumerate(
            [
                "Alpha Undergraduate Award",
                "Beta Undergraduate Award",
                "Gamma Postgraduate Award",
            ]
        ):
            rows.append(
                Scholarship(
                    id=f"sch-scan-{idx}",
                    source_id="src-kuok-foundation",
                    title=title,
                    provider="Bank Negara Malaysia",
                    programme_key=f"scan-{idx}",
                    official_portal_url=f"https://www.bnm.gov.my/scan-{idx}",
                    status="open",
                    freshness="fresh",
                    is_demo=False,
                )
            )
        db.add_all(rows)
        await db.commit()

        # Gamma Postgraduate Award is the 3rd ordered row, beyond the capped budget of 2.
        page1 = await scholarship_catalogue.list_published_catalogue_page(
            db, limit=1, study_level="Postgraduate"
        )
        assert page1.items == []
        assert page1.exhausted is False
        assert page1.next_offset == 2

        # Continuing from `next_offset` reaches Gamma Postgraduate Award without skipping it.
        page2 = await scholarship_catalogue.list_published_catalogue_page(
            db, limit=1, offset=page1.next_offset, study_level="Postgraduate"
        )
        assert [item.id for item in page2.items] == ["sch-scan-2"]

        # Raising the budget to 3 lets a single call reach Gamma Postgraduate Award.
        monkeypatch.setattr(scholarship_catalogue, "_MAX_STUDY_LEVEL_SCAN_CANDIDATES", 3)
        found = await scholarship_catalogue.list_published_catalogue(
            db, limit=1, study_level="Postgraduate"
        )
        assert [item.id for item in found] == ["sch-scan-2"]
