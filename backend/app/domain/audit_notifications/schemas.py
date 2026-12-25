"""
Audit and Notifications Domain Module.
Covers system reminders, notifications, and immutable administrative audit logs.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.common_validators import reject_explicit_nulls

MYT_ZONE = ZoneInfo("Asia/Kuala_Lumpur")


def _to_utc(dt: datetime | str | None) -> datetime | None:
    if dt is None:
        return None
    parsed = (
        datetime.fromisoformat(dt.strip().replace("Z", "+00:00")) if isinstance(dt, str) else dt
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=MYT_ZONE)
    return parsed.astimezone(UTC)


# ---------------------------------------------------------------------------
# Reminder Schemas
# ---------------------------------------------------------------------------
class ReminderBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    application_id: str | None = None
    remind_at: datetime
    message: str = Field(..., min_length=1)
    is_sent: bool = False


class ReminderCreate(ReminderBase):
    id: str | None = None


class ReminderCreateRequest(BaseModel):
    """Student-facing request to schedule a deadline, interview, or custom reminder."""

    application_id: str | None = None
    interview_id: str | None = None
    remind_at: datetime | None = None
    days_before: int | None = Field(default=None, ge=0, le=60)
    message: str | None = Field(default=None, min_length=1, max_length=500)

    @field_validator("remind_at", mode="before")
    @classmethod
    def normalize_remind_at(cls, v: datetime | str | None) -> datetime | None:
        return _to_utc(v)


class ReminderUpdate(BaseModel):
    remind_at: datetime | None = None
    message: str | None = None
    is_sent: bool | None = None


class ReminderRead(ReminderBase):
    id: str
    interview_id: str | None = None
    task_id: str | None = None
    reminder_type: str = "custom"
    sent_at: datetime | None = None
    is_cancelled: bool = False
    suppressed_at: datetime | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Notification Schemas
# ---------------------------------------------------------------------------
class NotificationBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    title: str = Field(..., min_length=1, max_length=255)
    content: str
    is_read: bool = False
    link: str | None = None


class NotificationCreate(NotificationBase):
    """Server generates notification primary key."""


class NotificationUpdate(BaseModel):
    is_read: bool | None = None

    @model_validator(mode="after")
    def validate_non_nullable_fields(self) -> NotificationUpdate:
        return reject_explicit_nulls(self, ("is_read",))


class NotificationRead(NotificationBase):
    id: str
    notification_type: str = "general"
    read_at: datetime | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Audit Log Schemas (Immutable records)
# ---------------------------------------------------------------------------
class AuditLogBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    actor_id: str
    action: str = Field(..., min_length=1, max_length=100)
    entity_type: str = Field(..., min_length=1, max_length=100)
    entity_id: str
    details: dict[str, Any] = Field(default_factory=dict)


class AuditLogCreate(AuditLogBase):
    id: str | None = None


class AuditLogRead(AuditLogBase):
    id: str
    created_at: datetime


# ---------------------------------------------------------------------------
# Support Report Schemas
# ---------------------------------------------------------------------------
SUPPORT_REPORT_STATUSES = ("open", "in_review", "resolved", "dismissed")


class SupportReportCreateRequest(BaseModel):
    category: str = Field(..., min_length=2, max_length=100)
    subject: str = Field(..., min_length=3, max_length=255)
    description: str = Field(..., min_length=5, max_length=4000)
    scholarship_id: str | None = Field(default=None, max_length=128)

    @field_validator("category", "subject", "description", mode="before")
    @classmethod
    def strip_text(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v


class SupportReportAdminUpdate(BaseModel):
    status: str | None = Field(default=None, max_length=32)
    admin_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, v: Any) -> Any:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("status must be a string")
        cleaned = v.strip().lower()
        if cleaned not in SUPPORT_REPORT_STATUSES:
            allowed = ", ".join(SUPPORT_REPORT_STATUSES)
            raise ValueError(f"status must be one of: {allowed}")
        return cleaned

    @model_validator(mode="after")
    def validate_non_nullable_status(self) -> SupportReportAdminUpdate:
        return reject_explicit_nulls(self, ("status",))


class SupportReportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    scholarship_id: str | None = None
    scholarship_title: str | None = None
    category: str
    subject: str
    description: str
    status: str
    admin_notes: str | None = None
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    reporter_name: str | None = None
    reporter_email: str | None = None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Email Notification Preferences & Unsubscribe Schemas
# ---------------------------------------------------------------------------
EMAIL_PREFERENCE_FIELDS: tuple[str, ...] = (
    "email_enabled",
    "new_scholarships_digest",
    "scholarship_updates",
    "interview_alerts",
    "deadline_reminders",
    "offer_alerts",
    "support_report_updates",
    "admin_crawler_digest",
    "admin_source_alerts",
    "admin_support_reports",
)


class EmailPreferencesRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    email_enabled: bool = True
    new_scholarships_digest: bool = True
    scholarship_updates: bool = True
    interview_alerts: bool = True
    deadline_reminders: bool = True
    offer_alerts: bool = True
    support_report_updates: bool = True
    admin_crawler_digest: bool = True
    admin_source_alerts: bool = True
    admin_support_reports: bool = True
    updated_at: datetime | None = None


class EmailPreferencesUpdate(BaseModel):
    email_enabled: bool | None = None
    new_scholarships_digest: bool | None = None
    scholarship_updates: bool | None = None
    interview_alerts: bool | None = None
    deadline_reminders: bool | None = None
    offer_alerts: bool | None = None
    support_report_updates: bool | None = None
    admin_crawler_digest: bool | None = None
    admin_source_alerts: bool | None = None
    admin_support_reports: bool | None = None

    @model_validator(mode="after")
    def validate_non_nullable_fields(self) -> EmailPreferencesUpdate:
        return reject_explicit_nulls(self, EMAIL_PREFERENCE_FIELDS)


class EmailUnsubscribeResponse(BaseModel):
    unsubscribed: bool
    category: str
    message: str
