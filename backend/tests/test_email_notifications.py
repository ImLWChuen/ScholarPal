"""Comprehensive tests for ScholarPal email transport, durable outbox, preferences,
one-click unsubscribe, RLS migration, and full event matrix guardrails.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.email import (
    EmailDeliveryError,
    EmailMessagePayload,
    EmailSendResult,
    render_email_template,
    send_email,
    send_password_reset_email,
)
from app.core.security import create_access_token, get_password_hash
from app.domain.applications_interviews.models import (
    Application,
    ApplicationStage,
    AwardOffer,
)
from app.domain.audit_notifications.models import (
    EmailDelivery,
    EmailPreference,
    Reminder,
)
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.models import EvidenceCheck, ExtractionReview
from app.domain.profile_preparation.models import StudentProfile, User
from app.domain.scholarship_discovery.models import (
    Scholarship,
    ScholarshipVersion,
    Source,
    VersionStatus,
)
from app.domain.scholarship_discovery.schemas import RetrievalIngestRequest, RetrievalStatus
from app.domain.shared_enums import (
    CrawlOutcome,
    DeadlineType,
    EvidenceLabel,
    FreshnessStatus,
    RecordOrigin,
    UserRole,
)
from app.services.email_notification_service import (
    CAT_DEADLINE_REMINDER,
    CAT_NEW_SCHOLARSHIP_DIGEST,
    CAT_SECURITY,
    create_unsubscribe_token,
    enqueue_admin_crawl_digest,
    enqueue_email,
    enqueue_new_scholarship_digests,
    process_email_outbox,
    process_email_outbox_job,
    render_delivery_message,
    sanitize_email_payload,
)
from app.services.ingestion import ingestion_service
from app.services.reassessment_service import reassess_after_publish
from app.services.reminder_service import generate_and_dispatch_due_reminders


def _auth_header(user_id: str, role: str = UserRole.STUDENT.value) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, role=role)}"}


# ---------------------------------------------------------------------------
# 1. Transport Layer: Resend, SMTP, Console, Disabled
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_resend_transport_payload_and_idempotency_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "auto")
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_test_valid_key_12345")
    monkeypatch.setattr(settings, "EMAIL_FROM", "alerts@scholarpal.my")
    monkeypatch.setattr(settings, "EMAIL_FROM_NAME", "ScholarPal")
    monkeypatch.setattr(settings, "EMAIL_REPLY_TO", "support@scholarpal.my")

    captured: dict[str, object] = {}

    async def fake_post(self, url, *, json=None, headers=None, **kwargs):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return httpx.Response(200, json={"id": "re_msg_abc123"})

    with patch.object(httpx.AsyncClient, "post", new=fake_post):
        res = await send_email(
            EmailMessagePayload(
                to_email="student@example.my",
                subject="Test Subject",
                text_body="Hello plain",
                html_body="<p>Hello html</p>",
                idempotency_key="idem-key-001",
                headers={
                    "List-Unsubscribe": "<https://scholarpal.my/api/v1/notifications/unsubscribe?token=abc>"
                },
            )
        )

    assert res.provider == "resend"
    assert res.status == "sent"
    assert res.message_id == "re_msg_abc123"
    assert captured["url"] == "https://api.resend.com/emails"
    assert captured["headers"]["Authorization"] == "Bearer re_test_valid_key_12345"
    assert captured["headers"]["Idempotency-Key"] == "idem-key-001"
    assert captured["json"]["from"] == "ScholarPal <alerts@scholarpal.my>"
    assert captured["json"]["to"] == ["student@example.my"]
    assert captured["json"]["reply_to"] == "support@scholarpal.my"
    assert "List-Unsubscribe" in captured["json"]["headers"]
    assert captured["json"]["headers"]["Auto-Submitted"] == "auto-generated"


@pytest.mark.asyncio
async def test_smtp_fallback_587_465_and_blocks_port_25(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "auto")
    monkeypatch.setattr(settings, "RESEND_API_KEY", None)
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.org")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USER", "mailer")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "secret")
    monkeypatch.setattr(settings, "SMTP_USE_TLS", True)

    mock_server = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_server
    mock_cm.__exit__.return_value = False

    with patch("app.core.email.smtplib.SMTP", return_value=mock_cm) as smtp_cls:
        res = await send_email(
            EmailMessagePayload(
                to_email="user@example.my",
                subject="SMTP 587 Test",
                text_body="Plain body",
                html_body="<p>HTML body</p>",
            )
        )
    assert res.provider == "smtp"
    assert res.status == "sent"
    smtp_cls.assert_called_once()
    mock_server.starttls.assert_called_once()
    mock_server.login.assert_called_once_with("mailer", "secret")
    mock_server.send_message.assert_called_once()
    sent_msg = mock_server.send_message.call_args.args[0]
    assert sent_msg["Date"]
    assert sent_msg["Message-ID"] and "@" in sent_msg["Message-ID"]
    assert sent_msg["Auto-Submitted"] == "auto-generated"

    # Port 465 uses implicit TLS SMTP_SSL
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    with patch("app.core.email.smtplib.SMTP_SSL", return_value=mock_cm) as ssl_cls:
        res_465 = await send_email(
            EmailMessagePayload(
                to_email="user@example.my",
                subject="SMTP 465 Test",
                text_body="Plain",
                html_body="<p>HTML</p>",
            )
        )
    assert res_465.provider == "smtp"
    ssl_cls.assert_called_once()

    # Port 25 must be rejected explicitly
    monkeypatch.setattr(settings, "SMTP_PORT", 25)
    with pytest.raises(EmailDeliveryError, match="port 25"):
        await send_email(
            EmailMessagePayload(
                to_email="user@example.my",
                subject="Blocked Port",
                text_body="Plain",
                html_body="<p>HTML</p>",
            )
        )


@pytest.mark.asyncio
async def test_password_reset_email_includes_visible_fallback_url_and_rfc_headers(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "smtp")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USER", "scholarpal.support@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-password")
    monkeypatch.setattr(settings, "EMAIL_FROM", "scholarpal.support@gmail.com")
    monkeypatch.setattr(settings, "EMAIL_REPLY_TO", "scholarpal.support@gmail.com")
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://scholarpal.vercel.app")

    mock_server = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_server
    mock_cm.__exit__.return_value = False

    reset_url = "https://scholarpal.vercel.app/reset-password?token=test-reset-token"
    with patch("app.core.email.smtplib.SMTP", return_value=mock_cm):
        res = await send_password_reset_email(
            "student@example.my",
            reset_url,
            recipient_name="Wei Chuen",
        )

    assert res.provider == "smtp"
    assert res.status == "sent"
    sent_msg = mock_server.send_message.call_args.args[0]
    assert sent_msg["Subject"] == "Reset your ScholarPal password"
    assert sent_msg["Date"]
    assert sent_msg["Message-ID"].endswith("@gmail.com>")
    assert sent_msg["Auto-Submitted"] == "auto-generated"

    html_part = sent_msg.get_body(preferencelist=("html",)).get_content()
    text_part = sent_msg.get_body(preferencelist=("plain",)).get_content()

    # Brand header, design tokens, responsive rules, and accessible hierarchy
    assert "https://scholarpal.vercel.app/images/email/scholarpal-wordmark.png" in html_part
    assert "https://scholarpal.vercel.app/images/email/icon-clock.png" in html_part
    assert "https://scholarpal.vercel.app/images/email/icon-shield.png" in html_part
    assert 'alt="ScholarPal"' in html_part
    assert "max-width:600px" in html_part
    assert "#F5F5F2" in html_part
    assert "#20252C" in html_part
    assert "#DDBB42" in html_part
    assert "#F8F4E7" in html_part
    assert "min-height:48px" in html_part
    assert "font-size:15px" in html_part
    assert "@media only screen and (max-width:600px)" in html_part

    # Password reset content, personalized greeting, expiration callout, fallback URL, reassurance
    assert "Account Security" in html_part
    assert "Reset your password" in html_part
    assert "Hello Wei Chuen," in html_part
    assert "Link expiration" in html_part
    assert f"{settings.PASSWORD_RESET_EXPIRE_MINUTES} minutes" in html_part
    assert "Reset my password" in html_part
    assert "Having trouble with the button?" in html_part
    assert "Copy and paste the secure link below into your browser:" in html_part
    assert "word-break:break-all" in html_part
    assert "Didn&#x27;t request a password reset?" in html_part
    assert "Need assistance?" in html_part
    assert "mailto:scholarpal.support@gmail.com" in html_part
    assert f"&copy; {datetime.now(UTC).year} ScholarPal. All rights reserved." in html_part
    assert html_part.count(reset_url) >= 2

    # Plain-text parity
    assert "Hello Wei Chuen," in text_part
    assert f"Link expiration: {settings.PASSWORD_RESET_EXPIRE_MINUTES} minutes" in text_part
    assert "Didn't request a password reset?" in text_part
    assert reset_url in text_part


@pytest.mark.asyncio
async def test_password_reset_email_uses_neutral_greeting_when_name_missing(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "smtp")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.org")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "EMAIL_FROM", "no-reply@scholarpal.local")
    monkeypatch.setattr(settings, "EMAIL_REPLY_TO", None)
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://scholarpal.vercel.app")

    mock_server = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_server
    mock_cm.__exit__.return_value = False

    reset_url = "https://scholarpal.vercel.app/reset-password?token=abc-123"
    with patch("app.core.email.smtplib.SMTP", return_value=mock_cm):
        await send_password_reset_email("student@example.my", reset_url, recipient_name="   ")

    sent_msg = mock_server.send_message.call_args.args[0]
    html_part = sent_msg.get_body(preferencelist=("html",)).get_content()
    text_part = sent_msg.get_body(preferencelist=("plain",)).get_content()
    assert "Hello," in html_part
    assert "Hello," in text_part
    assert "mailto:" not in html_part  # Never invent or link a .local support address


def test_render_delivery_message_keeps_copyright_year_stable_across_year_boundary():
    created_at = datetime(2026, 12, 31, 23, 59, 55, tzinfo=UTC)
    delivery = EmailDelivery(
        id="deliv-year-boundary",
        user_id="usr-year-1",
        recipient_email="student@example.my",
        category=CAT_DEADLINE_REMINDER,
        subject="Scholarship deadline reminder",
        idempotency_key="deadline:year-boundary-1",
        payload={
            "recipient_name": "Wei Chuen",
            "scholarship_title": "BNM Kijang Scholarship",
            "message": "Your deadline is in 3 days.",
        },
        created_at=created_at,
    )

    class _Dec31Datetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 31, 23, 59, 59, tzinfo=tz or UTC)

    class _Jan01Datetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 1, 0, 0, 5, tzinfo=tz or UTC)

    with patch("app.core.email_templates.datetime", _Dec31Datetime):
        first = render_delivery_message(delivery)
    with patch("app.core.email_templates.datetime", _Jan01Datetime):
        retry = render_delivery_message(delivery)

    assert first.html_body == retry.html_body
    assert first.text_body == retry.text_body
    assert "&copy; 2026 ScholarPal. All rights reserved." in retry.html_body
    assert "© 2026 ScholarPal. All rights reserved." in retry.text_body


@pytest.mark.asyncio
async def test_console_and_disabled_fallbacks(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "auto")
    monkeypatch.setattr(settings, "RESEND_API_KEY", None)
    monkeypatch.setattr(settings, "SMTP_HOST", None)

    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    res_dev = await send_email(
        EmailMessagePayload(
            to_email="dev@example.my",
            subject="Dev Console",
            text_body="Hi",
            html_body="<p>Hi</p>",
        )
    )
    assert res_dev.provider == "console"
    assert res_dev.status == "sent"

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    res_prod = await send_email(
        EmailMessagePayload(
            to_email="prod@example.my",
            subject="Prod Disabled",
            text_body="Hi",
            html_body="<p>Hi</p>",
        )
    )
    assert res_prod.provider == "disabled"
    assert res_prod.status == "skipped"


# ---------------------------------------------------------------------------
# 2. Outbox Retry, Backoff, Daily Quota, and Idempotency
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_outbox_idempotency_retry_backoff_and_daily_limit(
    async_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "EMAIL_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(settings, "EMAIL_DAILY_LIMIT", 1)

    now = datetime(2026, 12, 25, 8, 0, 0, tzinfo=UTC)
    async with async_db() as db:
        db.add(
            User(
                id="usr-outbox-1",
                email="outbox1@example.my",
                full_name="Outbox Student",
                role=UserRole.STUDENT.value,
                is_active=True,
            )
        )
        await db.commit()

        # Duplicate enqueue with same idempotency_key produces only 1 row
        row1 = await enqueue_email(
            db,
            user_id="usr-outbox-1",
            recipient_email="outbox1@example.my",
            category=CAT_DEADLINE_REMINDER,
            idempotency_key="idem:outbox:1",
            subject="Reminder 1",
            payload={"message": "Deadline approaching"},
            scheduled_for=now,
            commit=True,
        )
        dup = await enqueue_email(
            db,
            user_id="usr-outbox-1",
            recipient_email="outbox1@example.my",
            category=CAT_DEADLINE_REMINDER,
            idempotency_key="idem:outbox:1",
            subject="Reminder 1",
            payload={"message": "Deadline approaching"},
            scheduled_for=now,
            commit=True,
        )
        assert row1 is not None
        assert dup is None

        # Simulate transient failure -> returns to pending with backoff, then succeeds
        with patch(
            "app.services.email_notification_service.send_email",
            new=AsyncMock(side_effect=EmailDeliveryError("Temporary 503")),
        ):
            tick1 = await process_email_outbox(db, now=now)
        assert tick1["emails_sent"] == 0
        assert tick1["emails_failed"] == 0
        assert tick1["outbox_pending"] == 1

        refreshed = await db.get(EmailDelivery, row1.id)
        assert refreshed is not None
        assert refreshed.status == "pending"
        assert refreshed.attempts == 1
        assert refreshed.scheduled_for.replace(tzinfo=UTC) > now

        # Re-running before backoff expires sends nothing
        with patch(
            "app.services.email_notification_service.send_email",
            new=AsyncMock(return_value=EmailSendResult("resend", "sent", "msg-1")),
        ) as mock_send:
            tick_early = await process_email_outbox(db, now=now + timedelta(minutes=1))
        assert tick_early["emails_sent"] == 0
        mock_send.assert_not_awaited()

        # After backoff window, row sends once and double-tick does not re-send
        later = now + timedelta(minutes=10)
        with patch(
            "app.services.email_notification_service.send_email",
            new=AsyncMock(return_value=EmailSendResult("resend", "sent", "msg-1")),
        ) as mock_send:
            tick2 = await process_email_outbox(db, now=later)
            tick3 = await process_email_outbox(db, now=later + timedelta(minutes=1))
        assert tick2["emails_sent"] == 1
        assert tick3["emails_sent"] == 0
        mock_send.assert_awaited_once()

        # Daily limit reached (1): another non-security email stays pending,
        # while a security email bypasses daily quota!
        await enqueue_email(
            db,
            user_id="usr-outbox-1",
            recipient_email="outbox1@example.my",
            category=CAT_DEADLINE_REMINDER,
            idempotency_key="idem:outbox:2",
            subject="Reminder 2",
            payload={"message": "Capped by daily limit"},
            scheduled_for=later,
            commit=True,
        )
        await enqueue_email(
            db,
            user_id="usr-outbox-1",
            recipient_email="outbox1@example.my",
            category=CAT_SECURITY,
            idempotency_key="idem:outbox:sec",
            subject="Security Alert",
            payload={"event_type": "password_changed"},
            scheduled_for=later,
            commit=True,
        )
        with patch(
            "app.services.email_notification_service.send_email",
            new=AsyncMock(return_value=EmailSendResult("resend", "sent", "msg-sec")),
        ) as mock_send_sec:
            tick_cap = await process_email_outbox(db, now=later + timedelta(minutes=2))
        assert tick_cap["emails_sent"] == 1
        assert tick_cap["outbox_pending"] == 1
        mock_send_sec.assert_awaited_once()

        # On the next MYT day reset, the deferred non-security row sends cleanly (never dropped)
        next_myt_day = later + timedelta(days=1)
        with patch(
            "app.services.email_notification_service.send_email",
            new=AsyncMock(return_value=EmailSendResult("resend", "sent", "msg-next-day")),
        ) as mock_next_day:
            tick_next = await process_email_outbox(db, now=next_myt_day)
        assert tick_next["emails_sent"] == 1
        assert tick_next["outbox_pending"] == 0
        mock_next_day.assert_awaited_once()


# ---------------------------------------------------------------------------
# 3. Migration 0020 Supabase RLS Verification
# ---------------------------------------------------------------------------
def test_migration_0020_contains_supabase_rls_and_revokes():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0020_email_notifications_and_prefs.py"
    )
    assert mig_path.is_file()
    content = mig_path.read_text(encoding="utf-8")
    assert 'down_revision: str | None = "0019_supabase_rls_hardening"' in content
    assert "email_deliveries" in content
    assert "email_preferences" in content
    assert "ENABLE ROW LEVEL SECURITY" in content
    assert "REVOKE ALL ON TABLE" in content
    assert "FROM anon" in content
    assert "FROM authenticated" in content


# ---------------------------------------------------------------------------
# 4. Preferences Ownership (Rule 8) & Signed One-Click Unsubscribe
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_email_preferences_and_signed_one_click_unsubscribe(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
):
    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="usr-pref-1",
                    email="pref1@example.my",
                    hashed_password=get_password_hash("StrongPass123!"),
                    full_name="Pref Student",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                ),
                User(
                    id="usr-pref-admin",
                    email="pref.admin@example.my",
                    full_name="Pref Admin",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                ),
            ]
        )
        await db.commit()

    # Lazy defaults returned on first GET
    h1 = _auth_header("usr-pref-1", UserRole.STUDENT.value)
    r_get = await async_client.get("/api/v1/notifications/preferences", headers=h1)
    assert r_get.status_code == 200
    assert r_get.json()["email_enabled"] is True
    assert r_get.json()["deadline_reminders"] is True

    # PATCH updates only authenticated user's own row
    r_patch = await async_client.patch(
        "/api/v1/notifications/preferences",
        headers=h1,
        json={"deadline_reminders": False},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["deadline_reminders"] is False

    # Admin row remains unaffected
    h_adm = _auth_header("usr-pref-admin", UserRole.ADMINISTRATOR.value)
    r_adm = await async_client.get("/api/v1/notifications/preferences", headers=h_adm)
    assert r_adm.status_code == 200
    assert r_adm.json()["deadline_reminders"] is True

    # Invalid token rejected
    r_bad = await async_client.post("/api/v1/notifications/unsubscribe?token=not-a-valid-jwt")
    assert r_bad.status_code == 400

    # Security category cannot be unsubscribed
    sec_tok = create_unsubscribe_token("usr-pref-1", CAT_SECURITY)
    r_sec = await async_client.post(f"/api/v1/notifications/unsubscribe?token={sec_tok}")
    assert r_sec.status_code == 400

    # RFC 8058 POST one-click unsubscribe disables specific category
    digest_tok = create_unsubscribe_token("usr-pref-1", CAT_NEW_SCHOLARSHIP_DIGEST)
    r_unsub = await async_client.post(
        f"/api/v1/notifications/unsubscribe?token={digest_tok}",
        content="List-Unsubscribe=One-Click",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r_unsub.status_code == 200
    assert r_unsub.json()["unsubscribed"] is True
    assert r_unsub.json()["category"] == CAT_NEW_SCHOLARSHIP_DIGEST

    # GET unsubscribe is read-only (RFC 8058 §1 safe against email link scanners)
    all_tok = create_unsubscribe_token("usr-pref-1", "all")
    r_get_preview = await async_client.get(f"/api/v1/notifications/unsubscribe?token={all_tok}")
    assert r_get_preview.status_code == 200
    assert r_get_preview.json()["unsubscribed"] is False

    async with async_db() as db:
        pref_after_get = await db.scalar(
            select(EmailPreference).where(EmailPreference.user_id == "usr-pref-1")
        )
        assert pref_after_get is not None
        assert pref_after_get.email_enabled is True
        assert pref_after_get.new_scholarships_digest is False

    # POST unsubscribe with "all" disables master switch
    r_all = await async_client.post(f"/api/v1/notifications/unsubscribe?token={all_tok}")
    assert r_all.status_code == 200
    assert r_all.json()["unsubscribed"] is True

    async with async_db() as db:
        pref = await db.scalar(
            select(EmailPreference).where(EmailPreference.user_id == "usr-pref-1")
        )
        assert pref is not None
        assert pref.email_enabled is False
        assert pref.new_scholarships_digest is False

        # Security email still delivers even when email_enabled=False!
        r_chg = await async_client.post(
            "/api/v1/auth/change-password",
            headers=h1,
            json={"current_password": "StrongPass123!", "new_password": "NewStrongPass456!"},
        )
        assert r_chg.status_code == 200

        sec_rows = list(
            (
                await db.scalars(
                    select(EmailDelivery).where(
                        EmailDelivery.user_id == "usr-pref-1",
                        EmailDelivery.category == CAT_SECURITY,
                    )
                )
            ).all()
        )
        assert len(sec_rows) == 1
        assert sec_rows[0].status == "sent"


# ---------------------------------------------------------------------------
# 5. Rule 3 + Rule 1: New Scholarship Digest (No Draft/Demo, Deterministic Match)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_new_scholarship_digest_enforces_rule_1_and_rule_3(
    async_db: async_sessionmaker[AsyncSession],
):
    now = datetime(2026, 12, 25, 6, 0, 0, tzinfo=UTC)
    async with async_db() as db:
        # High-CGPA student (matches) + Low-CGPA student (does not meet)
        db.add_all(
            [
                User(
                    id="stu-high",
                    email="high@example.my",
                    full_name="High CGPA Student",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                ),
                StudentProfile(
                    id="prof-high",
                    user_id="stu-high",
                    study_level="Undergraduate",
                    nationality="Malaysian",
                    cgpa=3.90,
                    household_income=4200.0,
                ),
                User(
                    id="stu-low",
                    email="low@example.my",
                    full_name="Low CGPA Student",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                ),
                StudentProfile(
                    id="prof-low",
                    user_id="stu-low",
                    study_level="Undergraduate",
                    nationality="Malaysian",
                    cgpa=2.20,
                    household_income=4200.0,
                ),
                # 1. Approved non-demo scholarship (SHOULD go to stu-high, NOT stu-low)
                Scholarship(
                    id="sch-live-ok",
                    title="Yayasan Excellence Award 2027",
                    provider="Yayasan Excellence",
                    official_portal_url="https://yayasan.example.my/apply",
                    deadline=now + timedelta(days=30),
                    deadline_type=DeadlineType.FIXED.value,
                    status="open",
                    is_demo=False,
                ),
                ScholarshipVersion(
                    id="ver-live-ok",
                    scholarship_id="sch-live-ok",
                    application_cycle="2027",
                    version_number=1,
                    title="Yayasan Excellence Award 2027",
                    deadline=now + timedelta(days=30),
                    status=VersionStatus.APPROVED.value,
                    approved_at=now - timedelta(hours=2),
                ),
                Requirement(
                    id="req-cgpa-35",
                    scholarship_version_id="ver-live-ok",
                    type="academic_cgpa",
                    operator="gte",
                    value=3.5,
                    is_mandatory=True,
                    source_excerpt="Minimum CGPA 3.50",
                ),
                # 2. Draft scholarship (Rule 3: NEVER emailed)
                Scholarship(
                    id="sch-draft-only",
                    title="Secret Draft Scholarship",
                    provider="Draft Foundation",
                    official_portal_url="https://draft.example.my",
                    status="open",
                    is_demo=False,
                ),
                ScholarshipVersion(
                    id="ver-draft-only",
                    scholarship_id="sch-draft-only",
                    application_cycle="2027",
                    version_number=1,
                    title="Secret Draft Scholarship",
                    status=VersionStatus.DRAFT.value,
                    approved_at=None,
                ),
                # 3. Demo approved scholarship (Rule 3: NEVER emailed)
                Scholarship(
                    id="sch-demo-only",
                    title="Demo Seed Scholarship",
                    provider="Demo Org",
                    official_portal_url="https://demo.example.my",
                    status="demo",
                    is_demo=True,
                ),
                ScholarshipVersion(
                    id="ver-demo-only",
                    scholarship_id="sch-demo-only",
                    application_cycle="2027",
                    version_number=1,
                    title="Demo Seed Scholarship",
                    status=VersionStatus.APPROVED.value,
                    approved_at=now - timedelta(hours=1),
                ),
            ]
        )
        await db.commit()

        count_first = await enqueue_new_scholarship_digests(db, now=now)
        # Running a second time same MYT day must not enqueue duplicates
        count_second = await enqueue_new_scholarship_digests(db, now=now + timedelta(hours=1))
        assert count_first == 1
        assert count_second == 0

        deliveries = list(
            (
                await db.scalars(
                    select(EmailDelivery).where(
                        EmailDelivery.category == CAT_NEW_SCHOLARSHIP_DIGEST
                    )
                )
            ).all()
        )
        assert len(deliveries) == 1
        d = deliveries[0]
        assert d.user_id == "stu-high"
        items = d.payload["items"]
        assert len(items) == 1
        assert items[0]["title"] == "Yayasan Excellence Award 2027"
        assert items[0]["match_badge"] == "Meets recorded requirements"
        # Ensure draft/demo absent and PII (CGPA/income) never stored or rendered
        rendered = render_delivery_message(d)
        assert "Secret Draft Scholarship" not in rendered.html_body
        assert "Demo Seed Scholarship" not in rendered.html_body
        assert "4200" not in rendered.html_body
        assert "3.90" not in rendered.html_body
        assert "List-Unsubscribe" in (rendered.headers or {})
        assert (rendered.headers or {}).get("List-Unsubscribe-Post") == "List-Unsubscribe=One-Click"


# ---------------------------------------------------------------------------
# 6. Rule 4: Source Health Failure Alert (Preserves Records + Dedupe + Recovery)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_source_failure_alert_preserves_scholarship_dedupes_and_recovers(
    async_db: async_sessionmaker[AsyncSession],
):
    now = datetime(2026, 12, 25, 3, 0, 0, tzinfo=UTC)
    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="adm-src-1",
                    email="admin.src@example.my",
                    full_name="Source Admin",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                ),
                Source(
                    id="src-rule4",
                    portal_key="rule4_portal",
                    name="Rule4 Foundation",
                    base_url="https://rule4.example.my",
                    schedule="0 * * * *",
                    is_active=True,
                ),
                Scholarship(
                    id="sch-rule4",
                    source_id="src-rule4",
                    title="Preserved Scholarship",
                    provider="Rule4 Foundation",
                    official_portal_url="https://rule4.example.my/award",
                    status="open",
                    freshness=FreshnessStatus.VERIFIED.value,
                ),
            ]
        )
        await db.commit()

        # Failure #1: threshold not yet crossed -> 0 alerts
        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-rule4",
                url="https://rule4.example.my/award",
                status=RetrievalStatus.FAILED,
                outcome=CrawlOutcome.BLOCKED_403,
                http_status_code=403,
                error="HTTP 403 Forbidden",
                retrieved_at=now,
            ),
        )
        alerts_1 = list(
            (
                await db.scalars(
                    select(EmailDelivery).where(EmailDelivery.category == "admin_source_alert")
                )
            ).all()
        )
        assert len(alerts_1) == 0

        # Failure #2: crosses threshold -> 1 alert; scholarship stays open & freshness=uncertain
        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-rule4",
                url="https://rule4.example.my/award",
                status=RetrievalStatus.FAILED,
                outcome=CrawlOutcome.BLOCKED_403,
                http_status_code=403,
                error="HTTP 403 Forbidden",
                retrieved_at=now + timedelta(hours=1),
            ),
        )
        # Failure #3 same MYT day -> deduped (still 1 alert!)
        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-rule4",
                url="https://rule4.example.my/award",
                status=RetrievalStatus.FAILED,
                outcome=CrawlOutcome.BLOCKED_403,
                http_status_code=403,
                error="HTTP 403 Forbidden",
                retrieved_at=now + timedelta(hours=2),
            ),
        )

        sch = await db.get(Scholarship, "sch-rule4")
        assert sch is not None
        assert sch.status == "open"  # Rule 4: never auto-closed
        assert sch.freshness == FreshnessStatus.UNCERTAIN.value

        alerts_fail = list(
            (
                await db.scalars(
                    select(EmailDelivery).where(EmailDelivery.category == "admin_source_alert")
                )
            ).all()
        )
        assert len(alerts_fail) == 1
        rendered_fail = render_delivery_message(alerts_fail[0])
        assert "never automatically closed" in rendered_fail.text_body.lower()

        # Recovery back to SUCCESS_WITH_ITEMS -> enqueues recovery alert
        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-rule4",
                url="https://rule4.example.my/award",
                status=RetrievalStatus.SUCCESS,
                outcome=CrawlOutcome.SUCCESS_WITH_ITEMS,
                http_status_code=200,
                cleaned_snapshot="Rule4 Foundation 2027 Scholarship is open for applications.",
                retrieved_at=now + timedelta(hours=3),
            ),
        )
        alerts_all = list(
            (
                await db.scalars(
                    select(EmailDelivery).where(EmailDelivery.category == "admin_source_alert")
                )
            ).all()
        )
        assert len(alerts_all) == 2
        assert any(a.payload.get("is_recovery") is True for a in alerts_all)


# ---------------------------------------------------------------------------
# 7. Admin Crawl Digest Batching (1 Digest per Run, Never per Item)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_admin_crawl_digest_batches_drafts_clarifications_and_conflicts(
    async_db: async_sessionmaker[AsyncSession],
):
    now = datetime(2026, 12, 25, 4, 0, 0, tzinfo=UTC)
    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="adm-dig-1",
                    email="admin.digest@example.my",
                    full_name="Digest Admin",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                ),
                Source(
                    id="src-dig-1",
                    name="Khazanah Portal",
                    base_url="https://khazanah.example.my",
                ),
                Scholarship(
                    id="sch-dig-1",
                    source_id="src-dig-1",
                    title="Khazanah Global 2027",
                    provider="Yayasan Khazanah",
                    official_portal_url="https://khazanah.example.my/global",
                ),
                ScholarshipVersion(
                    id="ver-dig-1",
                    scholarship_id="sch-dig-1",
                    application_cycle="2027",
                    version_number=1,
                    title="Khazanah Global 2027",
                    status=VersionStatus.DRAFT.value,
                    ai_verification_status="ai_pending",
                ),
                ScholarshipVersion(
                    id="ver-dig-2",
                    scholarship_id="sch-dig-1",
                    application_cycle="2028",
                    version_number=1,
                    title="Khazanah Watan 2028",
                    status=VersionStatus.DRAFT.value,
                ),
                Requirement(
                    id="req-dig-1",
                    scholarship_version_id="ver-dig-1",
                    type="academic_cgpa",
                    operator="gte",
                    value=3.5,
                ),
                EvidenceCheck(
                    id="ev-dig-1",
                    scholarship_version_id="ver-dig-1",
                    requirement_id="req-dig-1",
                    jev_label=EvidenceLabel.CONTRADICTED.value,
                    probabilities={"contradicted": 0.9},
                    confidence=0.9,
                ),
                ExtractionReview(
                    id="clar-dig-1",
                    scholarship_id="sch-dig-1",
                    source_url="https://khazanah.example.my/global",
                    extracted_data={"clarification_reason": "application_cycle_missing"},
                    review_status="needs_clarification",
                ),
            ]
        )
        await db.commit()

        sent_1 = await enqueue_admin_crawl_digest(
            db,
            run_batch_id="exec-batch-1",
            crawled_source_ids=["src-dig-1"],
            since=now - timedelta(minutes=30),
            now=now,
        )
        # Re-running with same run_batch_id is idempotent
        sent_2 = await enqueue_admin_crawl_digest(
            db,
            run_batch_id="exec-batch-1",
            crawled_source_ids=["src-dig-1"],
            since=now - timedelta(minutes=30),
            now=now,
        )
        assert sent_1 == 1
        assert sent_2 == 0

        rows = list(
            (
                await db.scalars(
                    select(EmailDelivery).where(EmailDelivery.category == "admin_crawl_digest")
                )
            ).all()
        )
        assert len(rows) == 1
        assert rows[0].payload["new_drafts_count"] == 2
        assert rows[0].payload["new_clarifications_count"] == 1
        assert rows[0].payload["conflict_count"] >= 1
        assert rows[0].payload["ai_pending_count"] == 1


# ---------------------------------------------------------------------------
# 8. Interviews, Offers, Support Reports, Reminders & Reassessment
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_interviews_offers_and_support_reports_trigger_emails(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
):
    now = datetime.now(UTC)
    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="stu-evt-1",
                    email="student.evt@example.my",
                    full_name="Event Student",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                ),
                User(
                    id="adm-evt-1",
                    email="admin.evt@example.my",
                    full_name="Event Admin",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                ),
                Scholarship(
                    id="sch-evt-1",
                    title="Petronas Education Sponsorship",
                    provider="PETRONAS",
                    official_portal_url="https://educationsponsorship.petronas.com.my/",
                    deadline=now + timedelta(days=5),
                    deadline_type=DeadlineType.FIXED.value,
                    status="open",
                    is_demo=False,
                ),
                ScholarshipVersion(
                    id="ver-evt-1",
                    scholarship_id="sch-evt-1",
                    application_cycle="2027",
                    version_number=1,
                    title="Petronas Education Sponsorship",
                    deadline=now + timedelta(days=5),
                    status=VersionStatus.APPROVED.value,
                    approved_at=now - timedelta(days=5),
                ),
                Application(
                    id="app-evt-1",
                    student_id="stu-evt-1",
                    scholarship_id="sch-evt-1",
                    stage=ApplicationStage.PREPARING.value,
                ),
            ]
        )
        await db.commit()

    h_stu = _auth_header("stu-evt-1", UserRole.STUDENT.value)
    h_adm = _auth_header("adm-evt-1", UserRole.ADMINISTRATOR.value)

    # 1. Create two overlapping interviews -> created + created + conflict emails
    t1 = (now + timedelta(days=4)).isoformat()
    t2 = (now + timedelta(days=4, minutes=30)).isoformat()
    r_int1 = await async_client.post(
        "/api/v1/interviews",
        headers=h_stu,
        json={
            "application_id": "app-evt-1",
            "round_name": "Round 1",
            "scheduled_at": t1,
            "duration_minutes": 60,
            "format": "online",
            "location_or_link": "https://meet.example.my/round-1",
        },
    )
    assert r_int1.status_code == 201
    int1_id = r_int1.json()["id"]

    r_int2 = await async_client.post(
        "/api/v1/interviews",
        headers=h_stu,
        json={
            "application_id": "app-evt-1",
            "round_name": "Round 2 Overlap",
            "scheduled_at": t2,
            "duration_minutes": 60,
            "format": "online",
        },
    )
    assert r_int2.status_code == 201
    assert r_int2.json()["has_conflict"] is True

    # Reschedule interview 1 -> rescheduled email
    r_upd = await async_client.patch(
        f"/api/v1/interviews/{int1_id}",
        headers=h_stu,
        json={"scheduled_at": (now + timedelta(days=6)).isoformat()},
    )
    assert r_upd.status_code == 200

    # 2. Log AwardOffer -> offer email
    r_offer = await async_client.post(
        "/api/v1/offers",
        headers=h_stu,
        json={
            "application_id": "app-evt-1",
            "offer_amount": 80000,
            "currency": "MYR",
            "bond_duration_years": 3,
            "decision": "pending",
            "decision_deadline": (now + timedelta(days=2)).isoformat(),
        },
    )
    assert r_offer.status_code == 201

    # 3. Create SupportReport -> admin alert; Admin resolves -> student update email
    r_rep = await async_client.post(
        "/api/v1/reports",
        headers=h_stu,
        json={
            "category": "data_correction",
            "subject": "Deadline moved to Friday",
            "description": "The official portal updated the closing date.",
            "scholarship_id": "sch-evt-1",
        },
    )
    assert r_rep.status_code == 201
    rep_id = r_rep.json()["id"]

    r_resolve = await async_client.patch(
        f"/api/v1/reports/admin/{rep_id}",
        headers=h_adm,
        json={"status": "resolved", "admin_notes": "Updated the deadline in version 2."},
    )
    assert r_resolve.status_code == 200

    async with async_db() as db:
        all_deliveries = list((await db.scalars(select(EmailDelivery))).all())
        cats = [d.category for d in all_deliveries]
        assert cats.count("interview") >= 4  # created + created + conflict + rescheduled
        assert any(
            d.category == "interview" and d.payload.get("event_type") == "conflict"
            for d in all_deliveries
        )
        assert any(
            d.category == "interview" and d.payload.get("event_type") == "rescheduled"
            for d in all_deliveries
        )
        assert "offer" in cats
        assert "admin_support_report" in cats
        assert "support_report_update" in cats


@pytest.mark.asyncio
async def test_deadline_and_offer_reminders_skip_submitted_withdrawn_and_suppressed(
    async_db: async_sessionmaker[AsyncSession],
):
    now = datetime(2026, 12, 25, 4, 0, 0, tzinfo=UTC)
    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="stu-rem-1",
                    email="rem1@example.my",
                    full_name="Reminder Student",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                ),
                Scholarship(
                    id="sch-rem-1",
                    title="Active Deadline Scholarship",
                    provider="Official Provider",
                    official_portal_url="https://official.example.my/apply",
                    deadline=now + timedelta(days=2),
                    deadline_type=DeadlineType.FIXED.value,
                    status="open",
                    is_demo=False,
                ),
                Scholarship(
                    id="sch-rem-sub",
                    title="Already Submitted Scholarship",
                    provider="Official Provider",
                    official_portal_url="https://official.example.my/sub",
                    deadline=now + timedelta(days=2),
                    deadline_type=DeadlineType.FIXED.value,
                    status="open",
                    is_demo=False,
                ),
                Scholarship(
                    id="sch-rem-wd",
                    title="Withdrawn Scholarship",
                    provider="Official Provider",
                    official_portal_url="https://official.example.my/wd",
                    deadline=now + timedelta(days=2),
                    deadline_type=DeadlineType.FIXED.value,
                    status="open",
                    is_demo=False,
                ),
                Application(
                    id="app-rem-active",
                    student_id="stu-rem-1",
                    scholarship_id="sch-rem-1",
                    stage=ApplicationStage.PREPARING.value,
                ),
                Application(
                    id="app-rem-submitted",
                    student_id="stu-rem-1",
                    scholarship_id="sch-rem-sub",
                    stage=ApplicationStage.SUBMITTED.value,
                ),
                Application(
                    id="app-rem-withdrawn",
                    student_id="stu-rem-1",
                    scholarship_id="sch-rem-wd",
                    stage=ApplicationStage.WITHDRAWN.value,
                ),
            ]
        )
        await db.flush()
        db.add_all(
            [
                # Pending offer due in 2 days -> 3d reminder is due immediately
                AwardOffer(
                    id="off-rem-1",
                    application_id="app-rem-active",
                    offer_amount=50000,
                    currency="MYR",
                    decision="pending",
                    response_deadline=now + timedelta(days=2),
                ),
                # Pre-suppressed reminder must NEVER email
                Reminder(
                    id="rem-suppressed",
                    user_id="stu-rem-1",
                    application_id="app-rem-active",
                    remind_at=now - timedelta(hours=1),
                    reminder_type="deadline",
                    reminder_key="suppressed:manual:key",
                    message="Should stay suppressed",
                    is_sent=False,
                    is_cancelled=True,
                    suppressed_at=now - timedelta(hours=2),
                ),
            ]
        )
        await db.commit()

        summary = await generate_and_dispatch_due_reminders(db, now=now)
        assert summary["notifications_delivered"] >= 1
        assert summary["offer_reminders_created"] >= 1

        deliveries = list((await db.scalars(select(EmailDelivery))).all())
        assert deliveries
        assert all(d.idempotency_key != "reminder:rem-suppressed" for d in deliveries)
        # Submitted and withdrawn apps must NEVER produce deadline emails
        for d in deliveries:
            msg_text = str(d.payload.get("message") or "")
            assert "Already Submitted Scholarship" not in msg_text
            assert "Withdrawn Scholarship" not in msg_text

        deadline_deliveries = [d for d in deliveries if d.category == CAT_DEADLINE_REMINDER]
        assert deadline_deliveries
        rendered = render_delivery_message(deadline_deliveries[0])
        assert "https://official.example.my/apply" in rendered.html_body
        assert "never submits applications on your behalf" in rendered.text_body.lower()

        offer_deliveries = [d for d in deliveries if d.category == "offer"]
        assert offer_deliveries


@pytest.mark.asyncio
async def test_reassessment_enqueues_scholarship_update_and_whatif_sends_zero_emails(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
):
    now = datetime(2026, 12, 25, 5, 0, 0, tzinfo=UTC)
    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="stu-reass-1",
                    email="reass@example.my",
                    full_name="Reassess Student",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                ),
                StudentProfile(
                    id="prof-reass-1",
                    user_id="stu-reass-1",
                    study_level="Undergraduate",
                    cgpa=3.6,
                    household_income=5000.0,
                ),
                Scholarship(
                    id="sch-reass-1",
                    title="Reassessment Scholarship",
                    provider="Test Provider",
                    official_portal_url="https://provider.example.my/award",
                    deadline=now + timedelta(days=20),
                    status="open",
                    is_demo=False,
                ),
                ScholarshipVersion(
                    id="ver-reass-1",
                    scholarship_id="sch-reass-1",
                    application_cycle="2027",
                    version_number=1,
                    title="Reassessment Scholarship",
                    deadline=now + timedelta(days=20),
                    status=VersionStatus.APPROVED.value,
                    approved_at=now - timedelta(days=2),
                ),
                ScholarshipVersion(
                    id="ver-reass-2",
                    scholarship_id="sch-reass-1",
                    application_cycle="2027",
                    version_number=2,
                    title="Reassessment Scholarship",
                    deadline=now + timedelta(days=35),
                    status=VersionStatus.APPROVED.value,
                    approved_at=now,
                ),
                Application(
                    id="app-reass-1",
                    student_id="stu-reass-1",
                    scholarship_id="sch-reass-1",
                    stage=ApplicationStage.PREPARING.value,
                ),
            ]
        )
        await db.commit()

    # Rule 6: Ephemeral what-if check triggers ZERO emails
    h_stu = _auth_header("stu-reass-1", UserRole.STUDENT.value)
    r_whatif = await async_client.post(
        "/api/v1/eligibility/what-if",
        headers=h_stu,
        json={"scope": "saved", "overrides": {"cgpa": 3.95, "household_income": 3000}},
    )
    assert r_whatif.status_code == 200

    async with async_db() as db:
        assert list((await db.scalars(select(EmailDelivery))).all()) == []

        # Approved version reassessment enqueues tracked scholarship update email
        ok = await reassess_after_publish(
            db,
            scholarship_id="sch-reass-1",
            new_version_id="ver-reass-2",
            now=now,
        )
        assert ok is True
        deliveries = list(
            (
                await db.scalars(
                    select(EmailDelivery).where(EmailDelivery.category == "scholarship_update")
                )
            ).all()
        )
        assert len(deliveries) == 1
        assert deliveries[0].user_id == "stu-reass-1"


# ---------------------------------------------------------------------------
# 9. PII Exclusion & HTML/URL Injection Guardrails
# ---------------------------------------------------------------------------
def test_pii_stripping_and_html_url_escaping():
    sanitized = sanitize_email_payload(
        {
            "title": "Valid Title",
            "household_income": 4500,
            "cgpa": 3.85,
            "academic_results": {"BM": "A+"},
            "hashed_password": "argon2$secret",
            "refresh_token": "jwt-secret",
            "nested": {"student_grades": ["A"], "safe_note": "ok"},
        }
    )
    assert sanitized == {"title": "Valid Title", "nested": {"safe_note": "ok"}}

    html_body, text_body = render_email_template(
        title='<script>alert("xss")</script> Award',
        intro="Check <b>details</b> carefully.",
        cta_label="Open",
        cta_url="javascript:alert(1)",
    )
    assert "<script>" not in html_body
    assert "&lt;script&gt;" in html_body
    assert "javascript:alert(1)" not in html_body
    assert "javascript:alert(1)" not in text_body


# ---------------------------------------------------------------------------
# 10. Free-Tier Email Defaults & Production Config Guardrails
# ---------------------------------------------------------------------------
def test_free_tier_email_defaults_and_production_config_guardrails(
    caplog: pytest.LogCaptureFixture,
):
    from app.core.config import Settings

    # Conservative defaults for Resend free tier (~100/day)
    dev_cfg = Settings(_env_file=None, ENVIRONMENT="development")
    assert dev_cfg.EMAIL_DAILY_LIMIT == 80
    assert dev_cfg.EMAIL_BATCH_LIMIT == 25
    assert dev_cfg.ACCESS_TOKEN_EXPIRE_MINUTES == 15

    # Key aliases & custom LLM_MODEL override
    alias_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="development",
        JEV_API_KEY="jev-live-alias-key",
        LLM_API_KEY="llm-live-alias-key",
        LLM_MODEL="gemini-2.5-pro-preview",
    )
    assert alias_cfg.resolved_typesafe_api_key == "jev-live-alias-key"
    assert alias_cfg.resolved_gemini_api_key == "llm-live-alias-key"
    assert alias_cfg.LLM_MODEL == "gemini-2.5-pro-preview"

    # Production rejects placeholder SECRET_KEY
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY="change-this-in-production-super-secret-key-at-least-32-bytes-long",
            INGESTION_API_KEY="A9!kL2#mP8$qR5^tV1&wX4*yZ7(bN0)c",
        )

    # Production warns loudly if ACCESS_TOKEN_EXPIRE_MINUTES is accidentally 1440
    caplog.clear()
    with caplog.at_level("WARNING", logger="scholarpal.config"):
        prod_cfg = Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY="S3cur3!Pr0dK3y#9876543210_AbCdEfGhIjKl",
            INGESTION_API_KEY="I9g3st!Pr0dK3y#9876543210_MnOpQrStUvWx",
            ACCESS_TOKEN_EXPIRE_MINUTES=1440,
        )
    assert prod_cfg.REFRESH_COOKIE_SECURE is True
    assert any("ACCESS_TOKEN_EXPIRE_MINUTES=1440" in rec.message for rec in caplog.records)

    # Production requires distinct SECRET_KEY, INGESTION_API_KEY, and CRON_SECRET
    shared_secret = "S3cur3!Pr0dK3y#9876543210_AbCdEfGhIjKl"
    with pytest.raises(ValueError, match="distinct secrets"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY=shared_secret,
            INGESTION_API_KEY=shared_secret,
        )
    with pytest.raises(ValueError, match="CRON_SECRET must be distinct"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY=shared_secret,
            INGESTION_API_KEY="I9g3st!Pr0dK3y#9876543210_MnOpQrStUvWx",
            CRON_SECRET=shared_secret,
        )


# ---------------------------------------------------------------------------
# 11. Stale Outbox Lock Recovery & Pass-2 Timeout Durability
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_outbox_reclaims_stale_processing_locks_without_resending_sent(
    async_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
):
    now = datetime(2026, 12, 24, 10, 0, 0, tzinfo=UTC)
    stale_time = now - timedelta(minutes=15)
    fresh_time = now - timedelta(minutes=2)

    async with async_db() as db:
        db.add(
            User(
                id="usr-lock-1",
                email="lock.test@example.test",
                full_name="Lock Test User",
                role=UserRole.STUDENT.value,
                is_active=True,
                is_verified=True,
            )
        )
        await db.flush()
        db.add_all(
            [
                # Stale processing row with remaining attempts -> must be reclaimed and sent
                EmailDelivery(
                    id="eml-stale-retry",
                    user_id="usr-lock-1",
                    recipient_email="lock.test@example.test",
                    category="interview",
                    idempotency_key="lock:stale-retry",
                    subject="Interview Reminder",
                    payload={"round_name": "Panel", "scholarship_title": "Test Award"},
                    status="processing",
                    attempts=1,
                    scheduled_for=stale_time,
                    updated_at=stale_time,
                ),
                # Fresh processing row (< 10 mins) -> still owned by active worker, leave alone
                EmailDelivery(
                    id="eml-fresh-active",
                    user_id="usr-lock-1",
                    recipient_email="lock.test@example.test",
                    category="interview",
                    idempotency_key="lock:fresh-active",
                    subject="Fresh Active",
                    payload={"round_name": "HR"},
                    status="processing",
                    attempts=1,
                    scheduled_for=fresh_time,
                    updated_at=fresh_time,
                ),
                # Stale processing row at max attempts -> mark failed without sending again
                EmailDelivery(
                    id="eml-stale-exhausted",
                    user_id="usr-lock-1",
                    recipient_email="lock.test@example.test",
                    category="interview",
                    idempotency_key="lock:stale-exhausted",
                    subject="Exhausted Delivery",
                    payload={"round_name": "Final"},
                    status="processing",
                    attempts=settings.EMAIL_MAX_ATTEMPTS,
                    scheduled_for=stale_time,
                    updated_at=stale_time,
                ),
                # Already-sent row -> must never be re-sent
                EmailDelivery(
                    id="eml-already-sent",
                    user_id="usr-lock-1",
                    recipient_email="lock.test@example.test",
                    category="interview",
                    idempotency_key="lock:already-sent",
                    subject="Already Delivered",
                    payload={"round_name": "Done"},
                    status="sent",
                    attempts=1,
                    sent_at=stale_time,
                    scheduled_for=stale_time,
                    updated_at=stale_time,
                ),
            ]
        )
        await db.commit()

    delivered_keys: list[str] = []

    async def _fake_send(msg, timeout=None):
        delivered_keys.append(msg.idempotency_key or "")
        return EmailSendResult(provider="resend", status="sent", message_id="re_recovered")

    monkeypatch.setattr("app.services.email_notification_service.send_email", _fake_send)

    async with async_db() as db:
        summary = await process_email_outbox(db, now=now)

    assert summary["emails_sent"] == 1
    assert delivered_keys == ["lock:stale-retry"]

    async with async_db() as db:
        r_retry = await db.get(EmailDelivery, "eml-stale-retry")
        r_fresh = await db.get(EmailDelivery, "eml-fresh-active")
        r_exhausted = await db.get(EmailDelivery, "eml-stale-exhausted")
        r_sent = await db.get(EmailDelivery, "eml-already-sent")
        assert r_retry is not None and r_retry.status == "sent" and r_retry.attempts == 2
        assert r_fresh is not None and r_fresh.status == "processing" and r_fresh.attempts == 1
        assert (
            r_exhausted is not None
            and r_exhausted.status == "failed"
            and "timed out" in (r_exhausted.last_error or "").lower()
        )
        assert r_sent is not None and r_sent.status == "sent" and r_sent.attempts == 1


@pytest.mark.asyncio
async def test_pass2_timeout_preserves_committed_crawl_digest_for_next_tick(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
):
    now = datetime.now(UTC)
    async with async_db() as db:
        db.add(
            User(
                id="adm-pass2-dur",
                email="admin.durability@example.test",
                full_name="Durability Admin",
                role=UserRole.ADMINISTRATOR.value,
                is_active=True,
                is_verified=True,
            )
        )
        db.add(
            Source(
                id="src-pass2-dur",
                name="Durability Portal",
                base_url="https://durability.example.my",
                schedule="0 2 * * *",
                is_active=True,
            )
        )
        await db.flush()
        db.add(
            Scholarship(
                id="sch-pass2-dur",
                source_id="src-pass2-dur",
                title="Durability Draft Award",
                provider="Durability Portal",
                official_portal_url="https://durability.example.my/apply",
                status="open",
                application_status="open",
                freshness=FreshnessStatus.VERIFIED.value,
                record_origin=RecordOrigin.LIVE_CRAWL.value,
                is_demo=False,
            )
        )
        await db.flush()
        db.add(
            ScholarshipVersion(
                id="ver-pass2-dur",
                scholarship_id="sch-pass2-dur",
                application_cycle="2027",
                version_number=1,
                title="Durability Draft Award",
                status=VersionStatus.DRAFT.value,
                created_at=now + timedelta(seconds=1),
            )
        )
        await db.commit()

    monkeypatch.setenv("CRON_SECRET", "durability-cron-secret-0123456789abcdef")
    monkeypatch.setattr(
        "app.api.v1.endpoints.internal_scheduler.AsyncSessionLocal",
        async_db,
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.internal_scheduler.sync_portal_registry_to_db",
        AsyncMock(return_value={"inserted": 0, "preserved": 1}),
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.internal_scheduler.audit_freshness_job",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.internal_scheduler.reconcile_unreassessed_versions_job",
        AsyncMock(),
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.internal_scheduler.process_reminders_job",
        AsyncMock(),
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.internal_scheduler.trigger_crawler_sync_job",
        AsyncMock(return_value=["src-pass2-dur"]),
    )

    real_outbox_job = process_email_outbox_job
    outbox_calls = 0

    async def _fail_on_pass2(*, session_factory=None, **kwargs):
        nonlocal outbox_calls
        outbox_calls += 1
        if outbox_calls == 2:
            raise TimeoutError("Simulated Pass 2 serverless timeout")
        return await real_outbox_job(session_factory=session_factory or async_db, **kwargs)

    delivered_subjects: list[str] = []

    async def _fake_send(msg, timeout=None):
        delivered_subjects.append(msg.subject)
        return EmailSendResult(provider="resend", status="sent", message_id="re_pass2_ok")

    monkeypatch.setattr(
        "app.api.v1.endpoints.internal_scheduler.process_email_outbox_job",
        _fail_on_pass2,
    )
    monkeypatch.setattr("app.services.email_notification_service.send_email", _fake_send)

    headers = {"Authorization": "Bearer durability-cron-secret-0123456789abcdef"}

    # Tick 1 (run_crawler=true): Pass 2 times out, but digest row is already committed as pending
    tick1 = await async_client.post(
        "/api/v1/internal/scheduler/tick?run_crawler=true",
        headers=headers,
    )
    assert tick1.status_code == 200
    body1 = tick1.json()
    assert body1["status"] == "partial_error"
    assert "email_outbox_post_crawl: TimeoutError" in body1["errors"]
    assert delivered_subjects == []

    async with async_db() as db:
        rows = list(
            (
                await db.scalars(
                    select(EmailDelivery).where(EmailDelivery.category == "admin_crawl_digest")
                )
            ).all()
        )
        assert len(rows) == 1
        assert rows[0].status == "pending"

    # Tick 2 (subsequent lightweight run_crawler=false tick): delivers preserved digest cleanly
    tick2 = await async_client.post(
        "/api/v1/internal/scheduler/tick?run_crawler=false",
        headers=headers,
    )
    assert tick2.status_code == 200
    body2 = tick2.json()
    assert body2["status"] == "ok"
    assert body2["emails_sent"] == 1
    assert body2["outbox_pending"] == 0
    assert len(delivered_subjects) == 1

    async with async_db() as db:
        rows_after = list(
            (
                await db.scalars(
                    select(EmailDelivery).where(EmailDelivery.category == "admin_crawl_digest")
                )
            ).all()
        )
        assert len(rows_after) == 1
        assert rows_after[0].status == "sent"


# ---------------------------------------------------------------------------
# 12. CodeRabbit Hardening Regression Guards
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_resend_rejects_non_https_base_url(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "resend")
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_live_test_token_123")
    monkeypatch.setattr(settings, "RESEND_API_BASE_URL", "http://api.resend.com")

    with pytest.raises(EmailDeliveryError, match="https://"):
        await send_email(
            EmailMessagePayload(
                to_email="student@example.test",
                subject="Test",
                text_body="Hello",
                html_body="<p>Hello</p>",
            )
        )


def test_unsubscribe_token_is_stable_across_retries():
    created = datetime(2026, 12, 25, 8, 0, 0, tzinfo=UTC)
    row = EmailDelivery(
        id="eml-stable-tok",
        user_id="usr-stable-1",
        recipient_email="student@example.test",
        category=CAT_DEADLINE_REMINDER,
        idempotency_key="rem:stable-1",
        subject="Deadline Reminder",
        payload={"scholarship_title": "Stable Award", "message": "Submit soon."},
        status="pending",
        attempts=1,
        created_at=created,
        updated_at=created,
        scheduled_for=created,
    )
    msg1 = render_delivery_message(row)
    msg2 = render_delivery_message(row)
    assert msg1.headers == msg2.headers
    assert msg1.html_body == msg2.html_body
    assert msg1.text_body == msg2.text_body


@pytest.mark.asyncio
async def test_inline_flush_enforces_daily_quota_and_isolates_caller_session(
    async_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
):
    from app.services.email_notification_service import (
        enqueue_security_email,
        flush_email_delivery_now,
    )

    monkeypatch.setattr(settings, "EMAIL_DAILY_LIMIT", 1)

    sent_ids: list[str] = []

    async def _fake_send(msg, timeout=None):
        sent_ids.append(msg.idempotency_key or "")
        return EmailSendResult(provider="resend", status="sent", message_id="re_quota_ok")

    monkeypatch.setattr("app.services.email_notification_service.send_email", _fake_send)

    async with async_db() as db:
        usr = User(
            id="usr-quota-inline",
            email="quota.inline@example.test",
            full_name="Quota User",
            role=UserRole.STUDENT.value,
            is_active=True,
            is_verified=True,
        )
        db.add(usr)
        await db.commit()

        d1 = await enqueue_email(
            db,
            user_id=usr.id,
            recipient_email=usr.email,
            category="interview",
            idempotency_key="inline:q1",
            subject="Interview 1",
            payload={"round_name": "R1"},
            commit=True,
        )
        d2 = await enqueue_email(
            db,
            user_id=usr.id,
            recipient_email=usr.email,
            category="interview",
            idempotency_key="inline:q2",
            subject="Interview 2",
            payload={"round_name": "R2"},
            commit=True,
        )
        assert d1 is not None and d2 is not None

        assert await flush_email_delivery_now(db, d1.id) == "sent"
        # Second non-security inline flush hits EMAIL_DAILY_LIMIT=1 and stays pending
        assert await flush_email_delivery_now(db, d2.id) == "quota_limited"
        # Security email STILL bypasses the daily cap
        sec = await enqueue_security_email(
            db,
            user=usr,
            event_type="password_changed",
            idempotency_key="inline:sec1",
            commit=True,
            flush_now=True,
        )
        assert sec is not None

        # Simulate DB failure inside isolated flush: caller's ORM object `usr` stays usable
        monkeypatch.setattr(
            "app.services.email_notification_service._deliver_outbox_row",
            AsyncMock(side_effect=RuntimeError("simulated db error")),
        )
        assert await flush_email_delivery_now(db, d2.id) == "pending"
        assert usr.id == "usr-quota-inline"
        assert usr.role == UserRole.STUDENT.value

    assert sent_ids == ["inline:q1", "inline:sec1"]


@pytest.mark.asyncio
async def test_student_digest_revalidates_publication_and_limits_one_per_myt_delivery_day(
    async_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
):
    now = datetime(2026, 12, 25, 4, 0, 0, tzinfo=UTC)  # 12:00 MYT

    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="stu-dig-guard",
                    email="digest.guard@example.test",
                    full_name="Digest Guard",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                    is_verified=True,
                ),
                Source(
                    id="src-dig-guard",
                    name="Guard Portal",
                    base_url="https://guard.example.my",
                    schedule="0 2 * * *",
                    is_active=True,
                ),
            ]
        )
        await db.flush()
        db.add_all(
            [
                Scholarship(
                    id="sch-dig-open",
                    source_id="src-dig-guard",
                    title="Open Award",
                    provider="Guard Portal",
                    official_portal_url="https://guard.example.my/open",
                    status="open",
                    application_status="open",
                    freshness=FreshnessStatus.VERIFIED.value,
                    record_origin=RecordOrigin.LIVE_CRAWL.value,
                    is_demo=False,
                ),
                Scholarship(
                    id="sch-dig-archived",
                    source_id="src-dig-guard",
                    title="Archived Award",
                    provider="Guard Portal",
                    official_portal_url="https://guard.example.my/arch",
                    status="closed",
                    application_status="closed",
                    freshness=FreshnessStatus.VERIFIED.value,
                    record_origin=RecordOrigin.LIVE_CRAWL.value,
                    is_demo=False,
                ),
            ]
        )
        await db.flush()
        db.add_all(
            [
                ScholarshipVersion(
                    id="ver-dig-open-1",
                    scholarship_id="sch-dig-open",
                    application_cycle="2027",
                    version_number=1,
                    title="Open Award",
                    status=VersionStatus.APPROVED.value,
                    approved_at=now - timedelta(hours=2),
                ),
                ScholarshipVersion(
                    id="ver-dig-archived-1",
                    scholarship_id="sch-dig-archived",
                    application_cycle="2027",
                    version_number=1,
                    title="Archived Award",
                    status=VersionStatus.ARCHIVED.value,
                    approved_at=now - timedelta(hours=3),
                ),
            ]
        )
        await db.flush()
        # 1) Digest whose only scholarship was archived/closed before delivery -> must skip
        db.add(
            EmailDelivery(
                id="eml-dig-stale",
                user_id="stu-dig-guard",
                recipient_email="digest.guard@example.test",
                category=CAT_NEW_SCHOLARSHIP_DIGEST,
                idempotency_key="new_sch_digest:stu-dig-guard:2026-12-23",
                subject="ScholarPal Digest: 1 new approved scholarship",
                payload={
                    "version_ids": ["ver-dig-archived-1"],
                    "items": [{"scholarship_id": "sch-dig-archived", "title": "Archived Award"}],
                },
                status="pending",
                attempts=0,
                scheduled_for=now - timedelta(hours=2),
                created_at=now - timedelta(days=2),
                updated_at=now - timedelta(hours=2),
            )
        )
        # 2) Two valid pending digests from Day A and Day B -> max 1 delivers today, other deferred
        db.add_all(
            [
                EmailDelivery(
                    id="eml-dig-dayA",
                    user_id="stu-dig-guard",
                    recipient_email="digest.guard@example.test",
                    category=CAT_NEW_SCHOLARSHIP_DIGEST,
                    idempotency_key="new_sch_digest:stu-dig-guard:2026-12-24",
                    subject="ScholarPal Digest: 1 new approved scholarship",
                    payload={
                        "version_ids": ["ver-dig-open-1"],
                        "items": [{"scholarship_id": "sch-dig-open", "title": "Open Award"}],
                    },
                    status="pending",
                    attempts=0,
                    scheduled_for=now - timedelta(hours=1),
                    created_at=now - timedelta(days=1),
                    updated_at=now - timedelta(hours=1),
                ),
                EmailDelivery(
                    id="eml-dig-dayB",
                    user_id="stu-dig-guard",
                    recipient_email="digest.guard@example.test",
                    category=CAT_NEW_SCHOLARSHIP_DIGEST,
                    idempotency_key="new_sch_digest:stu-dig-guard:2026-12-25",
                    subject="ScholarPal Digest: 1 new approved scholarship",
                    payload={
                        "version_ids": ["ver-dig-open-1"],
                        "items": [{"scholarship_id": "sch-dig-open", "title": "Open Award"}],
                    },
                    status="pending",
                    attempts=0,
                    scheduled_for=now,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        await db.commit()

    delivered_keys: list[str] = []

    async def _fake_send(msg, timeout=None):
        delivered_keys.append(msg.idempotency_key or "")
        return EmailSendResult(provider="resend", status="sent", message_id="re_dig_ok")

    monkeypatch.setattr("app.services.email_notification_service.send_email", _fake_send)

    async with async_db() as db:
        summary = await process_email_outbox(db, now=now)

    assert summary["emails_skipped"] == 1
    assert summary["emails_sent"] == 1
    assert summary["outbox_pending"] == 1
    assert delivered_keys == ["new_sch_digest:stu-dig-guard:2026-12-24"]

    async with async_db() as db:
        stale = await db.get(EmailDelivery, "eml-dig-stale")
        day_b = await db.get(EmailDelivery, "eml-dig-dayB")
        assert stale is not None and stale.status == "skipped"
        assert day_b is not None and day_b.status == "pending"
        # Deferred to next MYT day start (2026-12-26 00:00 MYT == 2026-12-25 16:00 UTC)
        assert day_b.scheduled_for.replace(tzinfo=UTC) > now


@pytest.mark.asyncio
async def test_offer_reminder_coalescing_and_obsolete_deadline_suppression(
    async_db: async_sessionmaker[AsyncSession],
):
    from app.services.reminder_service import (
        dispatch_due_reminders,
        generate_offer_deadline_reminders,
    )

    now = datetime(2026, 12, 25, 2, 0, 0, tzinfo=UTC)  # 10:00 MYT
    deadline_12h = now + timedelta(hours=12)

    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="stu-off-coal",
                    email="offer.coal@example.test",
                    full_name="Offer Student",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                    is_verified=True,
                ),
                Source(
                    id="src-off-coal",
                    name="Offer Portal",
                    base_url="https://offer.example.my",
                    schedule="0 2 * * *",
                    is_active=True,
                ),
            ]
        )
        await db.flush()
        db.add(
            Scholarship(
                id="sch-off-coal",
                source_id="src-off-coal",
                title="Coalesced Offer Award",
                provider="Offer Portal",
                official_portal_url="https://offer.example.my/apply",
                status="open",
                application_status="open",
                freshness=FreshnessStatus.VERIFIED.value,
                record_origin=RecordOrigin.LIVE_CRAWL.value,
                is_demo=False,
            )
        )
        await db.flush()
        db.add(
            Application(
                id="app-off-coal",
                student_id="stu-off-coal",
                scholarship_id="sch-off-coal",
                stage=ApplicationStage.OFFERED.value,
            )
        )
        await db.flush()
        offer = AwardOffer(
            id="off-coal-1",
            application_id="app-off-coal",
            decision="pending",
            response_deadline=deadline_12h,
        )
        db.add(offer)
        await db.commit()

        # 1) Deadline is 12h away: both 3d and 1d elapsed -> coalesced into 1 accurate reminder
        created = await generate_offer_deadline_reminders(db, now=now)
        await db.commit()
        assert created == 1

        rems = list((await db.scalars(select(Reminder))).all())
        assert len(rems) == 1
        assert "in 12 hour(s)" in rems[0].message
        assert "in 3 day(s)" not in rems[0].message

        # 2) Student extends deadline by 2 hours on the SAME date -> old reminder is suppressed!
        offer.response_deadline = deadline_12h + timedelta(hours=2)
        await db.commit()

        delivered = await dispatch_due_reminders(db, now=now)
        await db.commit()
        assert delivered == 0

        old_rem = await db.get(Reminder, rems[0].id)
        assert old_rem is not None and old_rem.is_cancelled is True

        # Re-generating creates fresh reminder for the new timestamp
        created_replacement = await generate_offer_deadline_reminders(db, now=now)
        await db.commit()
        assert created_replacement == 1
