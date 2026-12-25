# ScholarPal Production Cutover Checklist (Vercel Hobby + Supabase)

Ordered checklist for deploying ScholarPal to **Vercel Hobby** (`fluid: true`, `maxDuration: 300`, once-daily MYT crawl schedule `0 10 * * *`) with **Supabase PostgreSQL**.

> **Security rule:** Never paste live credentials, `.env` contents, database passwords, or `.p8` private keys into Git, issues, or chat logs. Use only freshly generated secrets stored directly in Vercel / GitHub Secrets.

---

## 1. Supabase Database Preparation & Migration `0020` (Run Before Vercel Deploy)

1. **Coordinate database password rotation (if previously shared or used during dev):**
   - **If a live deployment already uses this database:** do **not** reset the live `postgres` password before coordinating cutover — resetting it immediately breaks live DB connections until Vercel env vars are updated and redeployed. Instead, either schedule a brief maintenance window (rotate password -> update Vercel `DATABASE_URL` -> redeploy -> verify `/api/v1/health/db`) or use a staged dedicated PostgreSQL role during cutover and retire the old credential after verifying the new deployment.
   - Rotate in **Supabase Dashboard -> Project Settings -> Database -> Reset database password**.
   - If the password contains URL-reserved characters (`*`, `/`, `@`, `%`, `#`, `?`), percent-encode them in `DATABASE_URL` (e.g., `*` -> `%2A`, `/` -> `%2F`).
2. **Download Supabase's trusted root CA certificate** (`prod-ca-2021.crt`) from **Supabase Dashboard -> Project Settings -> Database -> SSL Configuration** so both Alembic migrations and the deployed application verify the database server's certificate and hostname (`DB_SSL_MODE=verify-full`, preventing CWE-295 MITM impersonation).
3. **Copy the IPv4 Transaction Pooler URI** from **Supabase Dashboard -> Connect -> Transaction pooler (port `6543`)**:
   ```text
   postgresql+asyncpg://postgres.<project-ref>:<URL_ENCODED_PASSWORD>@aws-1-<region>.pooler.supabase.com:6543/postgres?sslmode=verify-full&pgbouncer=true
   ```
   *(ScholarPal's `config.py`, `db.py`, and `alembic/env.py` automatically strip `sslmode`/`pgbouncer`, configure `ssl.SSLContext` verification via `DB_SSL_ROOT_CERT`, disable asyncpg prepared-statement caches, auto-enable `NullPool` on `VERCEL=1`, and preserve `%`-encoded passwords.)*
4. **Apply Alembic migrations up to `0020_email_notifications`** from a trusted terminal before promoting the Vercel deployment:
   ```bash
   cd backend
   DB_SSL_MODE="verify-full" \
   DB_SSL_ROOT_CERT="/path/to/prod-ca-2021.crt" \
   DB_USE_PGBOUNCER="true" \
   DATABASE_URL="postgresql+asyncpg://postgres.<project-ref>:<URL_ENCODED_PASSWORD>@aws-1-<region>.pooler.supabase.com:6543/postgres?sslmode=verify-full&pgbouncer=true" \
     alembic upgrade head
   ```
   *(On Windows PowerShell, set `$env:DB_SSL_MODE="verify-full"`, `$env:DB_SSL_ROOT_CERT="C:\path\to\prod-ca-2021.crt"`, `$env:DB_USE_PGBOUNCER="true"`, and `$env:DATABASE_URL="..."` first, then run `.\.venv\Scripts\python.exe -m alembic upgrade head`.)*
5. **Verify Supabase RLS hardening** on `email_deliveries` and `email_preferences` in **Supabase SQL Editor**:
   ```sql
   -- 1. Confirm rowsecurity = true for both tables (and all public tables)
   SELECT schemaname, tablename, rowsecurity
   FROM pg_tables
   WHERE schemaname = 'public'
     AND tablename IN ('email_deliveries', 'email_preferences')
   ORDER BY tablename;

   -- 2. Confirm ZERO rows returned (no grants to anon or authenticated roles)
   SELECT grantee, table_name, privilege_type
   FROM information_schema.role_table_grants
   WHERE table_schema = 'public'
     AND table_name IN ('email_deliveries', 'email_preferences')
     AND grantee IN ('anon', 'authenticated');
   ```
   Expected result: Query 1 shows `rowsecurity = true` for both tables; Query 2 returns **0 rows**.

---

## 2. Vercel Production Environment Variables

Generate **three distinct 32-byte random secrets** for `SECRET_KEY`, `INGESTION_API_KEY`, and `CRON_SECRET`:
- **macOS / Linux / Git Bash:** `openssl rand -hex 32`
- **Cross-platform / Windows PowerShell:** `python -c "import secrets; print(secrets.token_hex(32))"`

Configure the following in **Vercel Dashboard -> Project Settings -> Environment Variables (Production)**:

| Variable | Example / Placeholder Value | Notes |
| --- | --- | --- |
| `ENVIRONMENT` | `production` | Enables fail-closed secret checks, `Secure` cookies, HSTS, and disables dev auth routes. |
| `SECRET_KEY` | `<64-hex-random-secret-1>` | JWT signing + stateless unsubscribe tokens. Must be distinct from other secrets. |
| `INGESTION_API_KEY` | `<64-hex-random-secret-2>` | Shared between `backend` and `crawler` services (`X-Ingestion-Token`). Must be distinct. |
| `CRON_SECRET` | `<64-hex-random-secret-3>` | Authenticates Vercel Schedules (`run_crawler=true`) `/api/v1/internal/scheduler/tick`. Must be distinct. |
| `LIGHTWEIGHT_CRON_SECRET` | `<64-hex-random-secret-4>` | Recommended least-privilege secret for GitHub Actions (`run_crawler=false` only; `403` on crawl). Must be distinct. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `15` | Keep short-lived (`15`–`60` mins; values `> 60` emit a production startup warning). |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `7` | Refresh cookie lifetime. |
| `REFRESH_COOKIE_SECURE` | `true` | Automatically enforced `true` in production. |
| `REFRESH_COOKIE_SAMESITE` | `lax` | Apple `form_post` callback sets `SameSite=None`, then first `/auth/refresh` rotates back to `lax`. |
| `FRONTEND_BASE_URL` | `https://<your-domain>` | No trailing slash. Used for OAuth redirects, CORS/CSRF origin check, and email links. |
| `BACKEND_CORS_ORIGINS` | `["https://<your-domain>"]` | Exact origin(s), no trailing slash, no wildcards. |
| `VITE_API_URL` | **(UNSET — DO NOT SET)** | Leaving unset ensures browser requests & OAuth links stay same-origin (`/api/v1/...`). |
| `CRAWLER_URL` | **(AUTO-INJECTED — DO NOT SET)** | Injected automatically by `vercel.json` service binding (`backend` -> `crawler`). |
| `DATABASE_URL` | `postgresql+asyncpg://postgres.<ref>:<ENC_PW>@aws-1-<region>.pooler.supabase.com:6543/postgres?sslmode=verify-full&pgbouncer=true` | Supabase IPv4 Transaction Pooler URI. |
| `DB_SSL_MODE` | `verify-full` | Verifies Supabase server certificate & hostname (CWE-295); pair with `DB_SSL_ROOT_CERT`. |
| `DB_SSL_ROOT_CERT` | `/var/task/certs/prod-ca-2021.crt` (or trusted CA bundle path) | Path to Supabase's `prod-ca-2021.crt` root CA certificate. |
| `DB_USE_PGBOUNCER` | `true` | Disables asyncpg statement caches on Transaction Pooler (`:6543`). |
| `DB_USE_NULL_POOL` | `true` | Auto-enabled on `VERCEL=1`; setting explicitly documents intent. |
| `RUN_MIGRATIONS` | `false` | Run Alembic manually/CI before deploy rather than inside serverless cold starts. |
| `SEED_DATA` | `false` | Never seed demo/dev fixtures in production. |
| `GOOGLE_CLIENT_ID` | `<id>.apps.googleusercontent.com` | From Google Cloud Console Web OAuth client. |
| `GOOGLE_CLIENT_SECRET` | `<google-client-secret>` | Server-side only. |
| `GOOGLE_REDIRECT_URI` | `https://<your-domain>/api/v1/auth/oauth/google/callback` | Exact match in Google Cloud Console. |
| `APPLE_CLIENT_ID` | `com.scholarpal.web` | Apple Services ID identifier. |
| `APPLE_TEAM_ID` | `<10-char-team-id>` | Apple Developer Team ID. |
| `APPLE_KEY_ID` | `<10-char-key-id>` | Apple Sign-in Key ID. |
| `APPLE_PRIVATE_KEY` | `-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----` | Full `.p8` PEM contents with literal `\n` line escapes. |
| `APPLE_REDIRECT_URI` | `https://<your-domain>/api/v1/auth/oauth/apple/callback` | Exact HTTPS Return URL in Apple Developer Portal. |
| `EMAIL_PROVIDER` | `resend` (or `auto`) | `auto` selects `resend` when `RESEND_API_KEY` is set. |
| `RESEND_API_KEY` | `re_<your-live-resend-key>` | Resend API key scoped to verified sending domain. |
| `EMAIL_FROM` | `no-reply@<your-verified-domain>` | Verified domain sender in Resend (and Apple Relay allowlist). |
| `EMAIL_FROM_NAME` | `ScholarPal` | Display name in `From` header. |
| `EMAIL_REPLY_TO` | `support@<your-domain>` | Optional reply-to address. |
| `EMAIL_DAILY_LIMIT` | `80` | Protects Resend free-tier (~100/day) while reserving headroom for `security` emails. |
| `EMAIL_BATCH_LIMIT` | `25` | Keeps serverless outbox passes fast and rate-limit safe. |
| `LLM_API_KEY` | `<your-gemini-api-key>` | Structured extraction only (Rule 1: never used for eligibility). |
| `LLM_MODEL` | `gemini-2.5-flash` | Extraction model override supported cleanly. |
| `TYPESAFE_API_KEY` | `<your-typesafe-jev-key>` | Evidence verification (`JEV_API_KEY` alias also accepted). |
| `CHAT_ENABLED` | `false` | Keep disabled unless intentionally provisioned. |

> **Vercel Hobby limits reminder:** `vercel.json` sets `"fluid": true`, `"maxDuration": 300`, and a once-daily schedule `"0 10 * * *"` (`Asia/Kuala_Lumpur`, i.e., `02:00` UTC — after all configured 02:00–09:00 MYT portal schedules). Backend enforces a shared `260s` invocation budget across Pass 1 outbox, crawling (`<= 220s`), and Pass 2 outbox so slow crawls never starve student reminders or exceed the 300s cap.

---

## 3. GitHub Actions Lightweight Scheduler Setup (Recommended on Hobby)

Because Vercel Hobby limits native schedules to once daily, configure the 2-hour lightweight workflow so same-day student reminders (e.g. approaching offer/application deadlines) and outbox retries run promptly without invoking crawls:

1. Go to **GitHub Repository -> Settings -> Secrets and variables -> Actions**:
   - **Variables -> New repository variable:**
     - `APP_BASE_URL` = `https://<your-domain>` *(HTTPS required, no trailing slash, no spaces)*
   - **Secrets -> New repository secret:**
     - `LIGHTWEIGHT_CRON_SECRET` = `<same value as Vercel LIGHTWEIGHT_CRON_SECRET>` *(least-privilege: restricted to `run_crawler=false`; workflow falls back to `CRON_SECRET` only if unset)*
2. `.github/workflows/scheduler-tick.yml` runs at `15 */2 * * *` (staggered 15 minutes past the hour so it never collides with Vercel's `02:00` UTC daily crawl) and fails CI if the tick returns `status != "ok"`, non-empty `errors`, or `emails_failed > 0`.
3. Test it once via **Actions -> ScholarPal Lightweight Scheduler Tick -> Run workflow** (`workflow_dispatch`).
   - *Note:* GitHub scheduled workflows can slip slightly during peak load and may auto-pause after 60 days of repository inactivity; re-enable or trigger via `workflow_dispatch` if needed.

---

## 4. External Provider Dashboards

### Google Cloud Console (APIs & Services -> Credentials)
- [ ] **Authorized JavaScript origins:** `https://<your-domain>`
- [ ] **Authorized redirect URIs:** `https://<your-domain>/api/v1/auth/oauth/google/callback`
- [ ] **OAuth consent screen:** Publishing status set to **In production** (otherwise non-test users receive `403 access_denied`).

### Apple Developer Portal (Certificates, Identifiers & Profiles)
- [ ] **Services ID (`APPLE_CLIENT_ID`):** Sign in with Apple enabled.
- [ ] **Domains and Subdomains:** `<your-domain>` (domain verification file hosted/verified if required).
- [ ] **Return URLs:** `https://<your-domain>/api/v1/auth/oauth/apple/callback`
- [ ] **Keys:** ES256 Sign in with Apple key active (`APPLE_KEY_ID` + `.p8` stored in `APPLE_PRIVATE_KEY` with `\n` escapes; keep `.p8` file out of Git).
- [ ] **Sign in with Apple for Email Communication (Configure -> More -> Sign in with Apple for Email Communication):**
  - Register your verified sending domain (`<your-verified-domain>`) and exact `EMAIL_FROM` address (`no-reply@<your-verified-domain>`).
  - Verify SPF passes for Resend so emails to `@privaterelay.appleid.com` users are relayed instead of silently dropped.

### Resend Dashboard
- [ ] Sending domain added and **SPF + DKIM** DNS records verified (plus recommended DMARC TXT record).
- [ ] `EMAIL_FROM` matches the verified domain.
- [ ] Confirm free-tier daily/monthly limits align with `EMAIL_DAILY_LIMIT=80` / `EMAIL_BATCH_LIMIT=25`.

---

## 5. Deploy & Run Automated Production Smoke Test

1. Deploy/promote the production build on Vercel (`git push` to `main` or `vercel --prod`).
2. Run the zero-dependency smoke test script (reads `CRON_SECRET` only from the environment):
   - **macOS / Linux / Git Bash:**
     ```bash
     CRON_SECRET="<your-cron-secret>" python scripts/smoke_test_prod.py \
       --base-url "https://<your-domain>" \
       --trigger-tick
     ```
   - **Windows PowerShell:**
     ```powershell
     $env:CRON_SECRET = "<your-cron-secret>"
     python scripts/smoke_test_prod.py --base-url "https://<your-domain>" --trigger-tick
     Remove-Item Env:CRON_SECRET
     ```
3. Verify all checks report `[PASS]`:
   - `GET /health` -> `200` (`status=ok`)
   - `GET /api/v1/health/db` -> `200` (`connected`, `dialect=postgresql`)
   - `GET /api/v1/auth/oauth/providers` -> `200` (`google=true`, `apple=true`)
   - Unauthenticated `POST /api/v1/internal/scheduler/tick?run_crawler=false` -> `401`
   - Authenticated tick -> `status='ok'`, `freshness_ok=True`, `reassessment_ok=True`, `reminders_ok=True`, `errors=[]`

---

## 6. Post-Deploy Manual Browser Verification

- [ ] **Google OAuth:** Sign in via Google on Chrome/Firefox -> verify landing on `/dashboard` (or `/finish-signup` for new accounts) -> hard-refresh page -> verify session persists via `POST /api/v1/auth/refresh` (200) -> sign out and confirm refresh cookie is cleared.
- [ ] **Apple OAuth (Safari / WebKit + Chrome):** Sign in via Apple (test Hide My Email `@privaterelay.appleid.com` if possible) -> verify `form_post` callback succeeds -> hard-refresh immediately to confirm `SameSite=None` -> `SameSite=Lax` refresh cookie rotation works on Safari -> sign out and confirm cookie is cleared.
- [ ] **Existing-account OAuth linking:** Sign in with an OAuth provider sharing an existing password-account email -> verify `/login` prompts for password proof (`/api/v1/auth/oauth/link`) -> verify security confirmation email arrives.
- [ ] **Password reset & security email:** Trigger `/forgot-password` -> verify reset email arrives from `EMAIL_FROM` via Resend -> complete password reset -> verify "password was reset" security confirmation email arrives (even if digest emails are opted out).
- [ ] **Preferences & one-click `/unsubscribe`:** Toggle a preference in the Email Notification Preferences card -> reload page to confirm persistence; click an unsubscribe link from a non-security email -> verify `/unsubscribe` confirms opt-out and the preference reflects disabled in DB.
- [ ] **Admin review & Rule 3 check:** Confirm unapproved drafts/demo scholarships never email students; approve a real non-demo scholarship -> verify student daily digest batches at most 1 email per student per MYT day with official portal disclaimer (Rule 7).
