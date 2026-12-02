# Google & Apple OAuth Setup and Stock Media Attribution

## 1. Google OAuth 2.0 / OIDC Configuration

1. In [Google Cloud Console](https://console.cloud.google.com/apis/credentials), create an **OAuth 2.0 Client ID** (Web application).
2. Add the exact Authorized Redirect URI:
   - Local development: `http://localhost:8000/api/v1/auth/oauth/google/callback`
   - Production: `https://<your-domain>/api/v1/auth/oauth/google/callback`
3. Set these server-side environment variables in `.env` (never expose `GOOGLE_CLIENT_SECRET` to the frontend):
   - `GOOGLE_CLIENT_ID`
   - `GOOGLE_CLIENT_SECRET`
   - `GOOGLE_REDIRECT_URI`

---

## 2. Sign in with Apple Configuration

1. In [Apple Developer](https://developer.apple.com/account/resources/identifiers/list), create a **Services ID** (e.g. `com.scholarpal.web`) and enable **Sign in with Apple**.
2. Configure the domain and exact **Return URL**:
   - Local development (via HTTPS tunnel such as ngrok/Cloudflare Tunnel, since Apple requires HTTPS): `https://<your-tunnel-or-domain>/api/v1/auth/oauth/apple/callback`
   - Production: `https://<your-domain>/api/v1/auth/oauth/apple/callback`
3. Generate a **Sign in with Apple Key** (`.p8` private key) and note the `Key ID` and your Apple `Team ID`.
4. Set these server-side environment variables in `.env`:
   - `APPLE_CLIENT_ID` (Services ID)
   - `APPLE_TEAM_ID`
   - `APPLE_KEY_ID`
   - `APPLE_PRIVATE_KEY` (PEM contents with `\n` escapes)
   - `APPLE_REDIRECT_URI`

---

## 3. Shared Frontend Origin

- `FRONTEND_BASE_URL` (defaults to `http://localhost:5173`): where the backend redirects after OAuth callback completion (`/profile` for first-time student onboarding, `/dashboard` for returning students, `/admin` for existing administrators, or `/login?oauth_error=...` on cancellation/failure).

---

## 4. Stock Photograph Attribution

- **Asset:** `frontend/public/images/campus-library-students.jpg`
- **Title:** *Three People in the Library* (`8199634`)
- **Photographer:** Yan Krukau
- **Source:** https://www.pexels.com/photo/three-people-in-the-library-8199634/
- **License:** Pexels License (free for personal and commercial use; attribution recorded here for project transparency).
