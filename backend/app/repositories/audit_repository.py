from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.audit_notifications.models import AuditLog
from app.repositories.base import BaseRepository


class AuditLogRepository(BaseRepository[AuditLog]):
    """Repository for append-only audit log entries."""

    def __init__(self) -> None:
        super().__init__(model=AuditLog)

    async def record_event(
        self,
        db: AsyncSession,
        *,
        actor_id: str | None,
        action: str,
        entity_type: str,
        entity_id: str,
        changes: dict[str, Any] | None = None,
        ip_address: str | None = None,
        timestamp: datetime | None = None,
        commit: bool = True,
    ) -> AuditLog:
        """
        Append an immutable audit log entry.
        Pass `commit=False` to participate atomically in an outer transaction.
        """
        entry = AuditLog(
            id=f"aud_{uuid.uuid4().hex[:12]}",
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            changes=changes,
            ip_address=ip_address,
            timestamp=timestamp or datetime.now(UTC),
        )
        if not commit:
            db.add(entry)
            await db.flush()
            return entry
        return await self.create(db, entry)

    async def list_entity_events(
        self,
        db: AsyncSession,
        *,
        entity_type: str,
        entity_id: str,
    ) -> list[AuditLog]:
        """List audit log entries for a given entity chronologically."""
        stmt = (
            select(AuditLog)
            .where(
                AuditLog.entity_type == entity_type,
                AuditLog.entity_id == entity_id,
            )
            .order_by(AuditLog.timestamp.asc(), AuditLog.id.asc())
        )
        return list((await db.execute(stmt)).scalars().all())


audit_log_repository = AuditLogRepository()
