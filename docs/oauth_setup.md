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

- `FRONTEND_BASE_URL` (defaults to `http://localhost:5173`): where the backend redirects after OAuth callback completion (`/finish-signup` for first-time Terms acceptance before `/profile`, `/dashboard` for returning students, `/admin` for existing administrators, or `/login?oauth_error=...` on cancellation/failure).

---

## 4. Stock Photograph Attribution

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
