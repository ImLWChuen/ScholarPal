# Google & Apple OAuth Setup (Vercel Production) and Stock Media Attribution

ScholarPal routes frontend and backend on the **same Vercel domain** via `vercel.json` (`/api/(.*)` -> `backend` FastAPI service, `/(.*)` -> `frontend` Vite app). Keeping API requests relative (leave `VITE_API_URL` unset on Vercel) ensures authentication cookies stay first-party across Chromium, Safari/WebKit, and Firefox.

---

## 1. Shared Vercel Origin & Security Variables

Set these server-side environment variables in **Vercel Project Settings -> Environment Variables**.

> **Preview vs Production OAuth host matching:** Scope OAuth variables (`FRONTEND_BASE_URL`, `GOOGLE_REDIRECT_URI`, `APPLE_REDIRECT_URI`) either strictly to **Production**, OR assign a **stable Preview custom domain** (e.g. `preview.scholarpal.my`) whose exact origin and callback URLs are also registered in Google Cloud Console and Apple Developer Portal. Never point a Preview deployment's callback URL to the Production host — the `scholarpal_oauth_state` cookie is bound to the Preview host, so the Production callback cannot read it and state verification will fail.

- `ENVIRONMENT=production`
- `FRONTEND_BASE_URL=https://<your-domain>` (e.g. `https://scholarpal.vercel.app` or your custom domain)
- `BACKEND_CORS_ORIGINS=["https://<your-domain>"]`
- `REFRESH_COOKIE_SECURE=true` (automatically enforced outside dev/test)
- `REFRESH_COOKIE_SAMESITE=lax` (Apple's cross-site `form_post` callback automatically uses `SameSite=None; Secure` for its `scholarpal_oauth_state` cookie and the initial post-callback refresh cookie, then rotates back to `SameSite=Lax` on the first same-site `POST /api/v1/auth/refresh`, with strict `Origin` CSRF validation on refresh/logout)
- `VITE_API_URL=` (leave empty/unset on Vercel so browser calls use same-origin `/api/v1/...`)

---

## 2. Google OAuth 2.0 / OIDC Configuration

1. In [Google Cloud Console](https://console.cloud.google.com/apis/credentials), create an **OAuth 2.0 Client ID** (Web application).
2. Add **Authorized JavaScript origins**:
   - Local development: `http://localhost:5173`
   - Vercel production: `https://<your-domain>`
3. Add the exact **Authorized Redirect URI**:
   - Local development: `http://localhost:9000/api/v1/auth/oauth/google/callback`
   - Vercel production: `https://<your-domain>/api/v1/auth/oauth/google/callback`
4. Set these server-side environment variables (never expose `GOOGLE_CLIENT_SECRET` to the frontend):
   - `GOOGLE_CLIENT_ID`
   - `GOOGLE_CLIENT_SECRET`
   - `GOOGLE_REDIRECT_URI=https://<your-domain>/api/v1/auth/oauth/google/callback` (if omitted on Vercel, derived automatically from `FRONTEND_BASE_URL`)

---

## 3. Sign in with Apple Configuration

1. In [Apple Developer -> Identifiers](https://developer.apple.com/account/resources/identifiers/list), register an **App ID** (primary) and create a **Services ID** (e.g. `com.scholarpal.web`) with **Sign in with Apple** enabled.
2. Under the Services ID's **Web Authentication Configuration**:
   - **Domains and Subdomains**: `<your-domain>` (hostname only, no `https://`, e.g. `scholarpal.vercel.app`)
   - **Return URLs**:
     - Local development (via HTTPS tunnel such as ngrok/Cloudflare Tunnel, since Apple rejects HTTP localhost): `https://<your-tunnel-domain>/api/v1/auth/oauth/apple/callback`
     - Vercel production: `https://<your-domain>/api/v1/auth/oauth/apple/callback`
3. In **Apple Developer -> Keys**, generate a **Sign in with Apple Key** (`.p8` ES256 private key) bound to your primary App ID, and note the `Key ID` and your Apple `Team ID`.
4. Set these server-side environment variables in Vercel:
   - `APPLE_CLIENT_ID` (your **Services ID**, e.g. `com.scholarpal.web`)
   - `APPLE_TEAM_ID` (10-character Apple Developer Team ID)
   - `APPLE_KEY_ID` (10-character Sign in with Apple Key ID)
   - `APPLE_PRIVATE_KEY` (full `.p8` PEM contents; literal `\n` escapes are normalized automatically and ES256 `client_secret` JWTs are dynamically signed with a 30-minute lifetime, well below Apple's 6-month limit)
   - `APPLE_REDIRECT_URI=https://<your-domain>/api/v1/auth/oauth/apple/callback` (must be HTTPS and non-localhost in production)

---

## 4. Transactional & Digest Emails (Resend / SMTP + Vercel Hobby Schedules)

- **Recommended on Vercel (Resend HTTPS API — free tier ~100 emails/day):**
  - `EMAIL_PROVIDER=auto` (or `resend`)
  - `RESEND_API_KEY=re_...`
  - `EMAIL_FROM=no-reply@<your-verified-domain>`
  - `EMAIL_FROM_NAME="ScholarPal"`
  - `EMAIL_REPLY_TO=support@<your-verified-domain>` (optional)
  - `EMAIL_DAILY_LIMIT=80` (conservative default for Resend free tier, leaving headroom for security emails which always bypass daily caps; raise on paid plans)
  - `EMAIL_BATCH_LIMIT=25` (bounded per-tick batch size for fast serverless completion)
- **Manual SMTP fallback (not automatic failover):** Switching from Resend to SMTP requires explicitly setting `EMAIL_PROVIDER=smtp` (SMTP does not automatically catch failed Resend API requests when `RESEND_API_KEY` is configured). Set `SMTP_HOST`, `SMTP_PORT` (`587` STARTTLS or `465` SMTPS; port `25` is blocked), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS=true`, and **update or unset `EMAIL_FROM`** if your SMTP provider requires a different sender address (`EMAIL_FROM` takes precedence over `SMTP_FROM_EMAIL`).
- **Vercel Hobby Fluid Compute & Schedules:**
  - `vercel.json` runs one daily MYT tick (`0 10 * * *` in `Asia/Kuala_Lumpur`, 10:00 MYT / 02:00 UTC) with `run_crawler=true`. Running at 10:00 MYT ensures all configured daily portal schedules (02:00–09:00 MYT, including Yayasan Khazanah, JPA, PETRONAS, Yayasan Sarawak, Kuok Foundation, Penang Future Foundation, YTAR, Yayasan Gamuda, and Huazong) are due and crawled on the same day within Vercel Hobby's once-daily cron limit.
  - With Fluid Compute (`"fluid": true`), Vercel Hobby's default and maximum function duration is `300s` (5 minutes), so `maxDuration: 300` on `backend` and `crawler` is valid on Hobby. `/api/v1/internal/scheduler/tick` enforces a shared `260s` invocation budget: Pass 1 flushes time-sensitive student reminders/emails before crawling, crawling receives only the remaining budget after reserving post-crawl time, and Pass 2 flushes post-crawl digests/alerts.
  - **Recommended on Hobby for timely same-day reminders & retries:** Enable `.github/workflows/scheduler-tick.yml` (`15 */2 * * *`, lightweight `run_crawler=false`) by setting GitHub repo variable `APP_BASE_URL` (e.g. `https://<your-domain>`) and least-privilege secret `LIGHTWEIGHT_CRON_SECRET` (also set on Vercel; cannot authorize crawls, or falls back to `CRON_SECRET`).

---

## 5. Stock Photograph Attribution

- **Login slide 1 (`frontend/public/images/campus-library-students.jpg`):** *Three People in the Library* (`8199634`), Yan Krukau — https://www.pexels.com/photo/three-people-in-the-library-8199634/
- **Login slide 2 (`frontend/public/images/login-students-studying.jpg`):** Pexels `8199562` — https://www.pexels.com/photo/8199562/
- **Login slide 3 (`frontend/public/images/login-library-books.jpg`):** Pexels `8199602` — https://www.pexels.com/photo/three-diverse-students-studying-together-in-a-university-library-with-books-around-them-8199602/
- **Register slide 1 (`frontend/public/images/register-library-discussion.jpg`):** Pexels `8197508` — https://www.pexels.com/photo/a-diverse-group-of-students-studying-together-at-a-university-library-engaged-in-discussion-8197508/
- **Register slide 2 (`frontend/public/images/register-library-shelves.jpg`):** Pexels `6549588` — https://www.pexels.com/photo/students-studying-together-at-a-library-6549588/
- **Register slide 3 (`frontend/public/images/register-library-group.jpg`):** Pexels `16420457` — https://www.pexels.com/photo/a-group-of-students-sitting-in-a-library-and-studying-16420457/
- **Hero animated student vector characters (`frontend/public/sprites/student-*.svg`):** 20 tightly cropped transparent student SVGs extracted from supplied Freepik EPS packs (`5629602_2940480.eps`, `5648415_2963571.eps`, `5528706_2867732.eps`, `5802886_3015610.eps`, `5802885_3015614.eps`, `9456975_4171298.eps`, `9456978_4171301.eps`, `9471261_4188790.eps`, `designed by freepik`).
- **Hero backdrop:** Warm ScholarPal ivory-to-gold gradient with faint line-art study & scholarship decals (`HeroChibiScene.tsx`).
- **Landing-page decision section photo (`frontend/public/images/student-reviewing-papers.jpg`):** *Woman studies at a desk with a laptop notebook and drink in a bright room*, Shixart1985 — https://commons.wikimedia.org/wiki/File:Woman_studies_at_a_desk_with_a_laptop_notebook_and_drink_in_a_bright_room.jpg (CC BY 2.0).
- **License:** Pexels License (photos), CC BY 2.0 (Wikimedia Commons photo), and Freepik License (vector character artwork).
