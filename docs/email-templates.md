# ScholarPal Transactional Email System

ScholarPal uses a centralized, email-client-safe design system (**Refined Academic SaaS**) for all transactional emails so password resets, security alerts, deadline reminders, interview notices, offer alerts, digests, and admin notifications share one consistent visual language.

## Architecture & Source Files

- **`backend/app/core/email_templates.py`** — Centralized visual tokens (`EMAIL_THEME`), reusable dataclasses (`EmailCallout`, `EmailSection`), safe URL sanitization (`build_safe_app_url`, `sanitize_email_url`), greeting formatter (`format_first_name_greeting`), and the shared multipart renderer (`render_email_template`).
- **`backend/app/core/email.py`** — Pluggable async email transports (`resend`, `smtp`, `console`, `disabled`), RFC 5322/3834 headers (`Date`, `Message-ID`, `Auto-Submitted`), and `send_password_reset_email()`.
- **`backend/app/services/email_notification_service.py`** — Outbox-backed rendering (`render_delivery_message`) for all supported notification categories (`account_security`, `deadline_reminders`, `interview_alerts`, `offer_alerts`, `scholarship_updates`, `new_scholarships_digest`, `support_report_updates`, `admin_crawl_digest`, `admin_source_alerts`, and `admin_support_reports`).
- **`frontend/public/images/email/`** — Hosted 2× retina PNG email assets (`scholarpal-wordmark.png` derived from `ScholarPal_Logo-02.png`, plus `icon-clock.png`, `icon-shield.png`, `icon-check.png`, and `icon-alert.png`) so branding and status callouts render sharply in Gmail, Outlook, and Apple Mail without SVG support.

## Visual Tokens (`EMAIL_THEME`)

| Token | Value | Usage |
| --- | --- | --- |
| `bg_outer` | `#F5F5F2` | Outer email canvas |
| `surface` | `#FFFFFF` | Main 600px card container |
| `surface_subtle` | `#FAFAF7` | Footer, section cards, and fallback URL box |
| `text_primary` | `#20252C` | Headings, brand name, and CTA button fill |
| `text_body` | `#374151` | Primary body copy (15px, line-height 1.6) |
| `text_secondary` | `#5A626C` | Supporting notes and footer metadata |
| `brand_gold` | `#DDBB42` | Top 3px brand accent bar |
| `gold_bg` / `gold_border` | `#F8F4E7` / `#E6D7A3` | Security and expiration callout panels |
| `border` | `#E9E8E3` | Card outline and section dividers |
| `success_bg` / `success_text` | `#EDF7F1` / `#256040` | Recovery and positive status badges |
| `warning_bg` / `warning_text` | `#FEF6E7` / `#8A580F` | Conflict and health warning badges |

Typography uses `Arial, Helvetica, sans-serif` with table-based layout, inline critical CSS, and a progressive `@media only screen and (max-width:600px)` block for mobile padding and full-width tap-friendly buttons (`min-height: 48px`).

## Adding a New Transactional Email

Use `render_email_template()` instead of authoring custom HTML:

```python
from app.core.email import (
    EmailCallout,
    EmailSection,
    build_safe_app_url,
    format_first_name_greeting,
    render_email_template,
)

html_body, text_body = render_email_template(
    eyebrow="Application Update",
    title="Your application has been updated",
    preheader="Review the latest update to your tracked scholarship application.",
    greeting=format_first_name_greeting(recipient_name),
    intro="Your application record in ScholarPal was updated.",
    callout=EmailCallout(
        label="Current stage",
        value="Interview",
        detail="Check your schedule and required documents in ScholarPal.",
        tone="gold",
    ),
    sections=[
        EmailSection(
            heading="BNM Kijang Scholarship",
            badge="Updated",
            badge_tone="success",
            lines=["Deadline: 15 Apr 2026, 11:59 PM MYT"],
        )
    ],
    cta_label="View application",
    cta_url=build_safe_app_url("/applications"),
    show_cta_fallback_url=False,
    portal_disclaimer=True,
    unsubscribe_url=unsub_url,
    preferences_url=prefs_url,
)
```

### Guidelines
- Always pass dynamic URLs through `build_safe_app_url()` or `sanitize_email_url()`. Never hardcode production origins or unsafe schemes.
- Always pass optional user names through `format_first_name_greeting()` so missing names cleanly fall back to `"Hello,"`.
- Never log raw password-reset or unsubscribe tokens.
- Keep `show_cta_fallback_url=True` on security-critical flows (such as password reset) where a wrapped copy-and-paste link improves reliability.
- Footer support links only render a `mailto:` link when `EMAIL_REPLY_TO` or `EMAIL_FROM` is configured to a valid non-`.local` address.

## Local Preview & Testing Procedure

1. **Automated tests:**
   ```bash
   cd backend
   pytest tests/test_email_notifications.py tests/test_password_reset.py -q
   ```
2. **Generate local HTML + plain-text previews (no external service needed):**
   ```bash
   cd backend
   python -c "
   from pathlib import Path
   from app.core.email_templates import EmailCallout, format_first_name_greeting, render_email_template
   html_body, text_body = render_email_template(
       eyebrow='Account Security',
       title='Reset your password',
       preheader='Choose a new password for your ScholarPal account. This secure link expires in 30 minutes.',
       greeting=format_first_name_greeting('Wei Chuen'),
       intro='We received a request to reset the password associated with your ScholarPal account. If you made this request, use the button below to choose a new password.',
       callout=EmailCallout(
           label='Link expiration',
           value='30 minutes',
           detail='This secure link can only be used once. For your protection, please complete the reset process before it expires.',
       ),
       cta_label='Reset my password',
       cta_url='https://scholarpal.vercel.app/reset-password?token=preview-token-example',
       show_cta_fallback_url=True,
       security_note_title=\"Didn't request a password reset?\",
       security_note_body='You can safely ignore this email. Your password will remain unchanged unless you complete the password reset process.',
   )
   Path('email_preview.html').write_text(html_body, encoding='utf-8')
   Path('email_preview.txt').write_text(text_body, encoding='utf-8')
   "
   ```
   Open `email_preview.html` in a browser and test both desktop (`>600px`) and mobile (`320px`) widths via DevTools Device Toolbar to confirm zero horizontal overflow, legible 15px body copy, and a ≥48px CTA button. Delete the temporary preview files before committing.
3. **Live client check:** Trigger `/forgot-password` on staging or production and inspect rendering in Gmail desktop, Gmail mobile, and Apple Mail (light and dark modes).
