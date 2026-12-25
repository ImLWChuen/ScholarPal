"""Admin Source Health, Crawl Control, and Manual Snapshot Import endpoints (Phase 4)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_db, require_admin
from app.core.db import AsyncSessionLocal
from app.core.rate_limiter import get_client_ip
from app.core.url_safety import UnsafeURLError, validate_public_http_url
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.schemas import (
    AdminCrawlRunStatusRead,
    AdminCrawlTriggerResponse,
    AdminSourceUpdateRequest,
    ManualImportResponse,
    ManualImportSnapshotRequest,
    ManualImportUrlRequest,
    RetrievalSourceSummary,
)
from app.domain.shared_enums import CrawlMode
from app.jobs.scheduler import (
    CrawlAlreadyRunningError,
    CrawlNotAllowedError,
    SpiderLauncher,
    get_crawl_run_status,
    launch_scrapy_spider,
    trigger_single_source_crawl_async,
    validate_cron_expression,
)
from app.repositories.audit_repository import audit_log_repository
from app.repositories.retrieval_repository import retrieval_repository
from app.services.email_notification_service import enqueue_admin_crawl_digest
from app.services.manual_import import (
    MAX_PDF_UPLOAD_BYTES,
    ManualImportError,
    clean_html_snapshot,
    extract_pdf_snapshot,
    fetch_public_url_safely,
    ingest_manual_snapshot,
)
from app.services.portal_registry import sync_portal_registry_to_db

logger = logging.getLogger(__name__)
router = APIRouter()


def get_crawl_session_factory() -> async_sessionmaker[AsyncSession]:
    """Overridable dependency returning the async session factory for background crawl tasks."""
    return AsyncSessionLocal


def get_spider_launcher() -> SpiderLauncher:
    """Overridable dependency returning the Scrapy spider launcher."""
    return launch_scrapy_spider


@router.get("", response_model=list[RetrievalSourceSummary])
async def list_admin_sources(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List all portal sources with health metrics, failure counts, and active lock status."""
    return await retrieval_repository.list_source_retrieval_summaries(db)


@router.post("/sync")
async def sync_admin_sources(
    request: Request,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    """Idempotently sync new portals from portal_registry.yaml without overwriting DB overrides."""
    summary = await sync_portal_registry_to_db(db)
    await audit_log_repository.record_event(
        db,
        actor_id=current_admin.id,
        action="admin_sync_portal_registry",
        entity_type="source_registry",
        entity_id="portal_registry",
        changes=summary,
        ip_address=get_client_ip(request),
    )
    return summary


@router.patch("/{source_id}", response_model=RetrievalSourceSummary)
async def update_admin_source(
    source_id: str,
    payload: AdminSourceUpdateRequest,
    request: Request,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Update admin-editable portal settings (pause/resume, schedule, crawl_mode, notes, seeds)."""
    source = await retrieval_repository.get_source_by_id(db, source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found.")

    update_fields = payload.model_dump(exclude_unset=True)
    before = {
        "is_active": source.is_active,
        "schedule": source.schedule,
        "crawl_mode": source.crawl_mode,
        "admin_notes": source.admin_notes,
        "seed_urls": source.seed_urls,
    }

    if "schedule" in update_fields and update_fields["schedule"] is not None:
        try:
            source.schedule = validate_cron_expression(update_fields["schedule"])
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid cron schedule: {exc}",
            ) from exc

    if "crawl_mode" in update_fields and update_fields["crawl_mode"] is not None:
        mode_val = (
            update_fields["crawl_mode"].value
            if isinstance(update_fields["crawl_mode"], CrawlMode)
            else str(update_fields["crawl_mode"])
        )
        source.crawl_mode = mode_val
        if mode_val == CrawlMode.MANUAL_IMPORT_ONLY.value:
            source.is_active = False

    if "is_active" in update_fields and update_fields["is_active"] is not None:
        if (
            bool(update_fields["is_active"])
            and source.crawl_mode == CrawlMode.MANUAL_IMPORT_ONLY.value
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot enable automated crawling while crawl_mode is manual_import_only.",
            )
        source.is_active = bool(update_fields["is_active"])

    if "admin_notes" in update_fields:
        raw_notes = update_fields["admin_notes"]
        source.admin_notes = (
            raw_notes.strip() if isinstance(raw_notes, str) and raw_notes.strip() else None
        )

    if "seed_urls" in update_fields and update_fields["seed_urls"] is not None:
        validated_seeds: list[str] = []
        for raw_url in update_fields["seed_urls"]:
            try:
                validated_seeds.append(validate_public_http_url(raw_url, resolve_dns=False))
            except UnsafeURLError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Unsafe seed URL '{raw_url}': {exc}",
                ) from exc
        source.seed_urls = validated_seeds
        if validated_seeds:
            cfg = dict(source.config or {})
            cfg["listing_url"] = validated_seeds[0]
            source.config = cfg

    after = {
        "is_active": source.is_active,
        "schedule": source.schedule,
        "crawl_mode": source.crawl_mode,
        "admin_notes": source.admin_notes,
        "seed_urls": source.seed_urls,
    }
    await audit_log_repository.record_event(
        db,
        actor_id=current_admin.id,
        action="admin_update_source",
        entity_type="source",
        entity_id=source.id,
        changes={"before": before, "after": after},
        ip_address=get_client_ip(request),
        commit=False,
    )
    await db.commit()

    summaries = await retrieval_repository.list_source_retrieval_summaries(db)
    match = next((s for s in summaries if s.source_id == source.id), None)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found.")
    return match


@router.post(
    "/{source_id}/crawl",
    response_model=AdminCrawlTriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_admin_source_crawl(
    source_id: str,
    request: Request,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_crawl_session_factory),
    spider_launcher: SpiderLauncher = Depends(get_spider_launcher),
) -> Any:
    """Launch an asynchronous single-source crawl under the atomic DB lease lock."""
    source = await retrieval_repository.get_source_by_id(db, source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found.")

    try:
        run_status = await trigger_single_source_crawl_async(
            source,
            session_factory=session_factory,
            spider_launcher=spider_launcher,
        )
    except CrawlNotAllowedError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except CrawlAlreadyRunningError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    await audit_log_repository.record_event(
        db,
        actor_id=current_admin.id,
        action="admin_trigger_crawl",
        entity_type="source",
        entity_id=source.id,
        changes={
            "run_id": run_status.run_id,
            "portal_key": run_status.portal_key,
            "spider_name": run_status.spider_name,
        },
        ip_address=get_client_ip(request),
    )

    return AdminCrawlTriggerResponse(
        run_id=run_status.run_id,
        source_id=source.id,
        portal_key=run_status.portal_key,
        spider_name=run_status.spider_name or "",
        status=run_status.status,
        started_at=run_status.started_at,
    )


@router.get("/{source_id}/runs/{run_id}", response_model=AdminCrawlRunStatusRead)
async def get_admin_crawl_run_status(
    source_id: str,
    run_id: str,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Poll status of a manually triggered crawl run."""
    status_obj = get_crawl_run_status(run_id)
    if status_obj is not None and status_obj.source_id == source_id:
        return status_obj

    source = await retrieval_repository.get_source_by_id(db, source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found.")
    if source.active_run_id == run_id:
        return AdminCrawlRunStatusRead(
            run_id=run_id,
            source_id=source.id,
            portal_key=source.portal_key,
            spider_name=source.spider_name,
            status="running",
            started_at=source.last_attempted_at,
        )
    last_run = (source.config or {}).get("last_crawl_run")
    if isinstance(last_run, dict) and last_run.get("run_id") == run_id:
        return AdminCrawlRunStatusRead(
            run_id=run_id,
            source_id=source.id,
            portal_key=source.portal_key,
            spider_name=source.spider_name,
            status=str(last_run.get("status") or "completed"),
            outcome=last_run.get("outcome"),
            error=last_run.get("error"),
            started_at=last_run.get("started_at"),
            finished_at=last_run.get("finished_at"),
        )
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Crawl run not found.")


@router.post(
    "/{source_id}/import/url",
    response_model=ManualImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def manual_import_url(
    source_id: str,
    payload: ManualImportUrlRequest,
    request: Request,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Fetch a public URL safely (SSRF + redirect hop + size + MIME guarded) into draft review."""
    source = await retrieval_repository.get_source_by_id(db, source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found.")

    try:
        final_url, http_status, mime_type, raw_bytes = await fetch_public_url_safely(payload.url)
        if mime_type == "application/pdf":
            cleaned = extract_pdf_snapshot(raw_bytes)
            source_type = "pdf_attachment"
        elif mime_type == "text/plain":
            cleaned = raw_bytes.decode("utf-8", errors="replace")
            source_type = "main_html"
        else:
            cleaned = clean_html_snapshot(raw_bytes.decode("utf-8", errors="replace"))
            source_type = "main_html"

        result = await ingest_manual_snapshot(
            db,
            source_id=source.id,
            url=final_url,
            cleaned_text=cleaned,
            source_type=source_type,
            http_status_code=http_status,
            title=payload.title,
            application_cycle=payload.application_cycle,
        )
    except ManualImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    await audit_log_repository.record_event(
        db,
        actor_id=current_admin.id,
        action="admin_manual_import_url",
        entity_type="retrieval",
        entity_id=result.retrieval_id,
        changes={
            "source_id": source.id,
            "url": result.url,
            "content_hash": result.content_hash,
            "outcome": result.outcome.value,
        },
        ip_address=get_client_ip(request),
    )
    if result.created_version_ids or result.clarification_ids:
        try:
            await enqueue_admin_crawl_digest(
                db,
                run_batch_id=f"manual_{result.retrieval_id}",
                crawled_source_ids=[source.id],
                created_version_ids=result.created_version_ids,
                created_clarification_ids=result.clarification_ids,
                trigger_label="Manual URL import",
            )
        except Exception:
            logger.exception("Failed enqueuing admin digest after manual URL import")
    return result


@router.post(
    "/{source_id}/import/snapshot",
    response_model=ManualImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def manual_import_snapshot(
    source_id: str,
    payload: ManualImportSnapshotRequest,
    request: Request,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Ingest admin-pasted HTML or plain text snapshot into draft review (never auto-published)."""
    source = await retrieval_repository.get_source_by_id(db, source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found.")

    try:
        validated_url = validate_public_http_url(payload.url, resolve_dns=False)
    except UnsafeURLError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        cleaned = (
            clean_html_snapshot(payload.content)
            if payload.content_format == "html"
            else payload.content
        )
        result = await ingest_manual_snapshot(
            db,
            source_id=source.id,
            url=validated_url,
            cleaned_text=cleaned,
            source_type="main_html",
            http_status_code=200,
            title=payload.title,
            application_cycle=payload.application_cycle,
        )
    except ManualImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    await audit_log_repository.record_event(
        db,
        actor_id=current_admin.id,
        action="admin_manual_import_snapshot",
        entity_type="retrieval",
        entity_id=result.retrieval_id,
        changes={
            "source_id": source.id,
            "url": result.url,
            "content_format": payload.content_format,
            "content_hash": result.content_hash,
        },
        ip_address=get_client_ip(request),
    )
    if result.created_version_ids or result.clarification_ids:
        try:
            await enqueue_admin_crawl_digest(
                db,
                run_batch_id=f"manual_{result.retrieval_id}",
                crawled_source_ids=[source.id],
                created_version_ids=result.created_version_ids,
                created_clarification_ids=result.clarification_ids,
                trigger_label="Manual snapshot import",
            )
        except Exception:
            logger.exception("Failed enqueuing admin digest after manual snapshot import")
    return result


@router.post(
    "/{source_id}/import/pdf",
    response_model=ManualImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def manual_import_pdf(
    source_id: str,
    request: Request,
    url: str = Form(..., min_length=8, max_length=2048),
    title: str | None = Form(default=None, max_length=255),
    application_cycle: str | None = Form(default=None, max_length=64),
    file: UploadFile = File(...),
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Upload a PDF brochure/circular (max 15 MB, %PDF- magic verified) into draft review."""
    source = await retrieval_repository.get_source_by_id(db, source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found.")

    try:
        validated_url = validate_public_http_url(url, resolve_dns=False)
    except UnsafeURLError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    filename = (file.filename or "").strip().lower()
    if not filename.endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Uploaded file must have a .pdf extension.",
        )

    raw_bytes = await file.read(MAX_PDF_UPLOAD_BYTES + 1)
    try:
        cleaned = extract_pdf_snapshot(raw_bytes, max_bytes=MAX_PDF_UPLOAD_BYTES)
        result = await ingest_manual_snapshot(
            db,
            source_id=source.id,
            url=validated_url,
            cleaned_text=cleaned,
            source_type="pdf_attachment",
            http_status_code=200,
            title=title,
            application_cycle=application_cycle,
        )
    except ManualImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    await audit_log_repository.record_event(
        db,
        actor_id=current_admin.id,
        action="admin_manual_import_pdf",
        entity_type="retrieval",
        entity_id=result.retrieval_id,
        changes={
            "source_id": source.id,
            "url": result.url,
            "filename": file.filename,
            "size_bytes": len(raw_bytes),
            "content_hash": result.content_hash,
        },
        ip_address=get_client_ip(request),
    )
    if result.created_version_ids or result.clarification_ids:
        try:
            await enqueue_admin_crawl_digest(
                db,
                run_batch_id=f"manual_{result.retrieval_id}",
                crawled_source_ids=[source.id],
                created_version_ids=result.created_version_ids,
                created_clarification_ids=result.clarification_ids,
                trigger_label="Manual PDF import",
            )
        except Exception:
            logger.exception("Failed enqueuing admin digest after manual PDF import")
    return result


# Keep Callable referenced for typing clarity
_SessionFactoryGetter = Callable[[], async_sessionmaker[AsyncSession]]
