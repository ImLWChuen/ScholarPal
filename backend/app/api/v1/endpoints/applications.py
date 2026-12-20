from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_student
from app.domain.applications_interviews.models import (
    Application,
    ApplicationStage,
    DocumentChecklistItem,
)
from app.domain.applications_interviews.schemas import (
    ApplicationChecklistRead,
    ApplicationCreateRequest,
    ApplicationRead,
    ApplicationUpdate,
    DocumentChecklistItemCreateRequest,
    DocumentChecklistItemRead,
    DocumentChecklistItemUpdate,
    DocumentReadinessRead,
    MissingRequiredDocumentRead,
)
from app.domain.extraction_review.models import RequiredDocument
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import (
    Scholarship,
    ScholarshipVersion,
    published_scholarship_filter,
)
from app.repositories import application_repository, checklist_repository
from app.services.deadline_status import compute_effective_deadline_status
from app.services.readiness import calculate_document_readiness
from app.services.reminder_service import (
    TERMINAL_OR_SUBMITTED_STAGES,
    suppress_pending_deadline_reminders,
)
from app.services.scholarship_catalogue import (
    get_latest_approved_version,
    load_latest_approved_versions,
    resolve_effective_title,
)

router = APIRouter()


async def _get_latest_approved_required_documents(
    db: AsyncSession, scholarship_id: str
) -> tuple[str | None, list[RequiredDocument] | None]:
    """
    Return (latest_approved_version_id, required_documents) for a scholarship,
    or (None, None) when no approved version exists.
    """
    approved_version = await get_latest_approved_version(db, scholarship_id)
    if approved_version is None:
        return None, None

    docs_stmt = select(RequiredDocument).where(
        RequiredDocument.scholarship_version_id == approved_version.id
    )
    return approved_version.id, list((await db.execute(docs_stmt)).scalars().all())


def _mandatory_doc_ids(docs: list[RequiredDocument] | None) -> list[str] | None:
    if docs is None:
        return None
    return [doc.id for doc in docs if doc.is_mandatory]


def _serialize_checklist_item(
    item: DocumentChecklistItem,
    latest_version_id: str | None,
    doc: RequiredDocument | None = None,
) -> DocumentChecklistItemRead:
    req_doc = doc or getattr(item, "required_document", None)
    doc_version_id = req_doc.scholarship_version_id if req_doc is not None else None
    is_current = (
        latest_version_id is not None and doc_version_id == latest_version_id
        if doc_version_id is not None
        else True
    )
    return DocumentChecklistItemRead(
        id=item.id,
        application_id=item.application_id,
        required_document_id=item.required_document_id,
        file_path=item.file_path,
        file_name=item.file_name,
        is_ready=item.is_verified,
        notes=item.notes,
        uploaded_at=item.uploaded_at,
        created_at=item.created_at,
        document_name=req_doc.name if req_doc is not None else None,
        document_description=req_doc.description if req_doc is not None else None,
        is_mandatory=req_doc.is_mandatory if req_doc is not None else None,
        format_instructions=req_doc.format_instructions if req_doc is not None else None,
        scholarship_version_id=doc_version_id,
        is_current_version=is_current,
    )


async def _serialize_applications_batch(
    db: AsyncSession, apps: Sequence[Application], user_id: str
) -> list[ApplicationRead]:
    if not apps:
        return []

    scholarship_ids = list(dict.fromkeys(app_obj.scholarship_id for app_obj in apps))
    scholarships = (
        await db.scalars(select(Scholarship).where(Scholarship.id.in_(scholarship_ids)))
    ).all()
    scholarship_by_id = {sch.id: sch for sch in scholarships}
    approved_by_sch = await load_latest_approved_versions(db, scholarship_ids)

    version_ids = [ver.id for ver in approved_by_sch.values()]
    docs_by_version: dict[str, list[RequiredDocument]] = {vid: [] for vid in version_ids}
    if version_ids:
        doc_rows = (
            await db.scalars(
                select(RequiredDocument).where(
                    RequiredDocument.scholarship_version_id.in_(version_ids)
                )
            )
        ).all()
        for doc in doc_rows:
            docs_by_version[doc.scholarship_version_id].append(doc)

    serialized: list[ApplicationRead] = []
    for app_obj in apps:
        scholarship = scholarship_by_id.get(app_obj.scholarship_id)
        approved_version = approved_by_sch.get(app_obj.scholarship_id)
        docs = docs_by_version.get(approved_version.id) if approved_version is not None else None
        items = await checklist_repository.list_by_application_scoped(
            db, application_id=app_obj.id, user_id=user_id
        )
        readiness = calculate_document_readiness(_mandatory_doc_ids(docs), items)
        eff = (
            compute_effective_deadline_status(scholarship, approved_version)
            if scholarship is not None
            else None
        )
        serialized.append(
            ApplicationRead(
                id=app_obj.id,
                student_id=app_obj.student_id,
                scholarship_id=app_obj.scholarship_id,
                stage=ApplicationStage(app_obj.stage),
                submitted_at=app_obj.submitted_at,
                submission_reference=app_obj.submission_reference,
                portal_submission_reference=app_obj.submission_reference,
                notes=app_obj.notes,
                created_at=app_obj.created_at,
                updated_at=app_obj.updated_at,
                scholarship_title=resolve_effective_title(scholarship, approved_version),
                scholarship_provider=scholarship.provider if scholarship is not None else None,
                application_cycle=(
                    approved_version.application_cycle if approved_version is not None else None
                ),
                scholarship_deadline=eff.deadline if eff is not None else None,
                scholarship_deadline_type=eff.deadline_type.value if eff is not None else None,
                scholarship_application_status=(
                    eff.application_status.value if eff is not None else None
                ),
                scholarship_freshness=scholarship.freshness if scholarship is not None else None,
                scholarship_freshness_status=(
                    eff.freshness_status.value if eff is not None else None
                ),
                scholarship_last_checked_at=(
                    (scholarship.last_successful_check_at or scholarship.last_verified_at)
                    if scholarship is not None
                    else None
                ),
                official_portal_url=(
                    scholarship.official_portal_url if scholarship is not None else None
                ),
                readiness=readiness,
            )
        )
    return serialized


async def _serialize_application(
    db: AsyncSession, app_obj: Application, user_id: str
) -> ApplicationRead:
    return (await _serialize_applications_batch(db, [app_obj], user_id))[0]


@router.get("", response_model=list[ApplicationRead])
async def list_applications(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List applications strictly scoped to current student."""
    apps = await application_repository.list_scoped(
        db, user_id=current_user.id, skip=skip, limit=limit
    )
    return await _serialize_applications_batch(db, apps, current_user.id)


@router.post("", response_model=ApplicationRead, status_code=status.HTTP_201_CREATED)
async def create_application(
    app_in: ApplicationCreateRequest,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Create a new application for the current student (student_id derived from auth token)."""
    scholarship = await db.scalar(
        select(Scholarship).where(
            Scholarship.id == app_in.scholarship_id,
            *published_scholarship_filter(include_demo=False),
        )
    )
    if scholarship is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scholarship not found in approved catalogue.",
        )

    stage_val = app_in.stage.value if hasattr(app_in.stage, "value") else str(app_in.stage)

    # Enforce active application uniqueness (uq_applications_active_student_scholarship)
    if stage_val != ApplicationStage.WITHDRAWN.value:
        existing_active = (
            await db.execute(
                select(Application.id).where(
                    Application.student_id == current_user.id,
                    Application.scholarship_id == app_in.scholarship_id,
                    Application.stage != ApplicationStage.WITHDRAWN.value,
                )
            )
        ).scalar_one_or_none()
        if existing_active is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An active application for this scholarship already exists.",
            )

    new_app = Application(
        id=f"app_{uuid.uuid4().hex[:12]}",
        student_id=current_user.id,
        scholarship_id=app_in.scholarship_id,
        stage=stage_val,
        submitted_at=app_in.submitted_at,
        submission_reference=app_in.submission_reference or app_in.portal_submission_reference,
        notes=app_in.notes,
    )
    try:
        created = await application_repository.create(db, new_app)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active application for this scholarship already exists.",
        ) from exc

    # Seed initial not-ready checklist items for any known required/optional documents
    _ver_id, docs = await _get_latest_approved_required_documents(db, created.scholarship_id)
    if docs:
        for doc in docs:
            slot = DocumentChecklistItem(
                id=f"chk_{uuid.uuid4().hex[:12]}",
                application_id=created.id,
                required_document_id=doc.id,
                is_verified=False,
            )
            db.add(slot)
        await db.commit()

    return await _serialize_application(db, created, current_user.id)


@router.get("/{id}", response_model=ApplicationRead)
async def get_application_by_id(
    id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Retrieve application by ID scoped to current student.
    Returns 404 if application does not exist or belongs to another student.
    """
    app_obj = await application_repository.get_by_id_scoped(db, id=id, user_id=current_user.id)
    if not app_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )
    return await _serialize_application(db, app_obj, current_user.id)


@router.put("/{id}", response_model=ApplicationRead)
@router.patch("/{id}", response_model=ApplicationRead)
async def update_application(
    id: str,
    app_in: ApplicationUpdate,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Update application by ID scoped to current student.
    Returns 404 if application does not exist or belongs to another student.
    """
    try:
        updated = await application_repository.update_scoped(
            db, id=id, user_id=current_user.id, update_data=app_in
        )
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active application for this scholarship already exists.",
        ) from exc
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )
    if updated.stage in TERMINAL_OR_SUBMITTED_STAGES:
        suppressed = await suppress_pending_deadline_reminders(
            db,
            application_id=updated.id,
            user_id=current_user.id,
            reason=f"stage_changed:{updated.stage}",
        )
        if suppressed:
            await db.commit()
    return await _serialize_application(db, updated, current_user.id)


@router.delete("/{id}")
async def delete_application(
    id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Delete application by ID scoped to current student.
    Returns 404 if application does not exist or belongs to another student.
    """
    deleted = await application_repository.delete_scoped(db, id=id, user_id=current_user.id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )
    return {"message": "Application deleted successfully"}


@router.get("/{application_id}/readiness", response_model=DocumentReadinessRead)
async def get_application_readiness(
    application_id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Calculate document readiness for a saved application scoped to the current student.
    Returns not_available when known required documents are unknown or empty.
    """
    app_obj = await application_repository.get_by_id_scoped(
        db, id=application_id, user_id=current_user.id
    )
    if not app_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )
    _ver_id, docs = await _get_latest_approved_required_documents(db, app_obj.scholarship_id)
    required_doc_ids = _mandatory_doc_ids(docs)
    items = await checklist_repository.list_by_application_scoped(
        db, application_id=application_id, user_id=current_user.id
    )
    return calculate_document_readiness(required_doc_ids, items)


def _build_checklist_response(
    application_id: str,
    latest_version_id: str | None,
    docs: list[RequiredDocument] | None,
    items: list[DocumentChecklistItem],
) -> ApplicationChecklistRead:
    required_doc_ids = _mandatory_doc_ids(docs)
    readiness = calculate_document_readiness(required_doc_ids, items)
    serialized_items = [_serialize_checklist_item(item, latest_version_id) for item in items]
    existing_doc_ids = {item.required_document_id for item in items}

    missing_docs: list[MissingRequiredDocumentRead] = []
    if docs:
        for doc in docs:
            if doc.id not in existing_doc_ids:
                missing_docs.append(
                    MissingRequiredDocumentRead(
                        required_document_id=doc.id,
                        name=doc.name,
                        description=doc.description,
                        is_mandatory=doc.is_mandatory,
                        format_instructions=doc.format_instructions,
                        scholarship_version_id=doc.scholarship_version_id,
                    )
                )

    has_legacy_items = any(not item.is_current_version for item in serialized_items)
    return ApplicationChecklistRead(
        application_id=application_id,
        readiness=readiness,
        items=serialized_items,
        missing_documents=missing_docs,
        has_version_updates=bool(missing_docs or has_legacy_items),
    )


@router.get("/{application_id}/checklist", response_model=ApplicationChecklistRead)
async def get_application_checklist(
    application_id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List checklist items and document readiness for a saved application."""
    app_obj = await application_repository.get_by_id_scoped(
        db, id=application_id, user_id=current_user.id
    )
    if not app_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )
    latest_version_id, docs = await _get_latest_approved_required_documents(
        db, app_obj.scholarship_id
    )
    items = await checklist_repository.list_by_application_scoped(
        db, application_id=application_id, user_id=current_user.id
    )
    return _build_checklist_response(application_id, latest_version_id, docs, items)


@router.post("/{application_id}/checklist/sync", response_model=ApplicationChecklistRead)
async def sync_application_checklist(
    application_id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Safely add missing checklist slots from the latest approved scholarship version
    without deleting or overwriting existing student checklist progress.
    """
    app_obj = await application_repository.get_by_id_scoped(
        db, id=application_id, user_id=current_user.id
    )
    if not app_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )
    latest_version_id, docs = await _get_latest_approved_required_documents(
        db, app_obj.scholarship_id
    )
    items = await checklist_repository.list_by_application_scoped(
        db, application_id=application_id, user_id=current_user.id
    )
    existing_doc_ids = {item.required_document_id for item in items}

    added = False
    if docs:
        for doc in docs:
            if doc.id not in existing_doc_ids:
                db.add(
                    DocumentChecklistItem(
                        id=f"chk_{uuid.uuid4().hex[:12]}",
                        application_id=application_id,
                        required_document_id=doc.id,
                        is_verified=False,
                    )
                )
                added = True
    if added:
        await db.commit()
        items = await checklist_repository.list_by_application_scoped(
            db, application_id=application_id, user_id=current_user.id
        )

    return _build_checklist_response(application_id, latest_version_id, docs, items)


@router.post(
    "/{application_id}/checklist",
    response_model=DocumentChecklistItemRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_checklist_item(
    application_id: str,
    item_in: DocumentChecklistItemCreateRequest,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Add a document checklist item with ready/not-ready flag to a saved application.
    Returns 404 if application does not belong to current student.
    """
    app_obj = await application_repository.get_by_id_scoped(
        db, id=application_id, user_id=current_user.id
    )
    if not app_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )

    # Verify required_document belongs to this application's scholarship
    doc_stmt = (
        select(RequiredDocument.id)
        .join(
            ScholarshipVersion,
            ScholarshipVersion.id == RequiredDocument.scholarship_version_id,
        )
        .where(
            RequiredDocument.id == item_in.required_document_id,
            ScholarshipVersion.scholarship_id == app_obj.scholarship_id,
        )
    )
    if (await db.execute(doc_stmt)).scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Required document does not belong to the application's scholarship",
        )

    existing_stmt = select(DocumentChecklistItem.id).where(
        DocumentChecklistItem.application_id == application_id,
        DocumentChecklistItem.required_document_id == item_in.required_document_id,
    )
    if (await db.execute(existing_stmt)).scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Checklist item for this required document already exists",
        )

    item = DocumentChecklistItem(
        id=f"chk_{uuid.uuid4().hex[:12]}",
        application_id=application_id,
        required_document_id=item_in.required_document_id,
        file_path=item_in.file_path,
        file_name=item_in.file_name,
        is_verified=item_in.is_ready,
        notes=item_in.notes,
    )
    created_item = await checklist_repository.create(db, item)
    latest_version_id, _docs = await _get_latest_approved_required_documents(
        db, app_obj.scholarship_id
    )
    req_doc = await db.get(RequiredDocument, created_item.required_document_id)
    return _serialize_checklist_item(created_item, latest_version_id, doc=req_doc)


@router.put("/{application_id}/checklist/{item_id}", response_model=DocumentChecklistItemRead)
@router.patch("/{application_id}/checklist/{item_id}", response_model=DocumentChecklistItemRead)
async def update_checklist_item(
    application_id: str,
    item_id: str,
    item_in: DocumentChecklistItemUpdate,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Update ready/not-ready flag or file metadata on a checklist item."""
    existing = await checklist_repository.get_by_app_and_id_scoped(
        db, application_id=application_id, item_id=item_id, user_id=current_user.id
    )
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Checklist item not found",
        )
    updated = await checklist_repository.update_scoped(
        db, id=item_id, user_id=current_user.id, update_data=item_in
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Checklist item not found",
        )
    app_obj = await application_repository.get_by_id_scoped(
        db, id=application_id, user_id=current_user.id
    )
    latest_version_id = None
    if app_obj is not None:
        latest_version_id, _docs = await _get_latest_approved_required_documents(
            db, app_obj.scholarship_id
        )
    req_doc = await db.get(RequiredDocument, updated.required_document_id)
    return _serialize_checklist_item(updated, latest_version_id, doc=req_doc)


@router.delete("/{application_id}/checklist/{item_id}")
async def delete_checklist_item(
    application_id: str,
    item_id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Delete a checklist item from a saved application."""
    existing = await checklist_repository.get_by_app_and_id_scoped(
        db, application_id=application_id, item_id=item_id, user_id=current_user.id
    )
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Checklist item not found",
        )
    await checklist_repository.delete_scoped(db, id=item_id, user_id=current_user.id)
    return {"message": "Checklist item deleted successfully"}
