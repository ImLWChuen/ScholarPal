# Admin Account Setup (Local Development)

Each developer runs their own local database (PostgreSQL in Docker or local PostgreSQL/SQLite), so admin accounts are not shared automatically through Git. Follow the steps below to create the shared development admin account on your machine.

---

## Option 1: Automatic Seeding via `.env` (Recommended)

### Step 1: Create or edit your `.env` file
If you do not have a `.env` file in the repository root yet, copy `.env.example`:

```bash
cp .env.example .env
```

Add (or update) these values in `.env`:

```env
ENVIRONMENT=development
SEED_DATA=true
SEED_ADMIN_EMAIL=admin1@scholarpal.my
SEED_ADMIN_PASSWORD=admin1scholarpal
SEED_ADMIN_FULL_NAME="ScholarPal Admin"
```

> **Note:** Automatic admin seeding only runs when `ENVIRONMENT` is set to `development`, `dev`, `local`, or `test`. It is ignored in `production`.

### Step 2: Run the seed

**If using Docker Compose:**
```bash
docker compose up -d
docker compose exec backend python -m app.core.seed
```

**If running the backend locally (Windows PowerShell):**
```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m app.core.seed
```

**If running the backend locally (macOS / Linux):**
```bash
cd backend
source .venv/bin/activate
python -m app.core.seed
```

### Step 3: Log in
1. Open the frontend at `http://localhost:5173/login`.
2. Sign in with:
   - **Email:** `admin1@scholarpal.my`
   - **Password:** `admin1scholarpal`
3. You will be redirected to `/admin`.

---

## Option 2: Promote an Existing Account Manually

If you already registered an account through the UI and want to promote it to an administrator:

1. Register normally at `http://localhost:5173/register` (e.g. `admin1@scholarpal.my` / `admin1scholarpal`).
2. Update the user's role in your local database:

   **Docker Compose (PostgreSQL):**
   ```bash
   docker compose exec db psql -U postgres -d scholarpal -c "UPDATE users SET role = 'administrator' WHERE email = 'admin1@scholarpal.my';"
   ```

   **Local PostgreSQL or SQLite:**
   ```sql
   UPDATE users SET role = 'administrator' WHERE email = 'admin1@scholarpal.my';
   ```
3. **Log out and log back in** so the backend issues a new JWT with `role = "administrator"`.

---

## Troubleshooting

- **Still getting `403 Forbidden` on `/admin`?** Log out and log back in so your browser receives a fresh access token with the `administrator` role.
- **Changed `SEED_ADMIN_PASSWORD` later?** Just re-run `python -m app.core.seed` — seeding is idempotent and will update the password hash without creating a duplicate account.
- **Seeded demo admins (`admin.siti@scholarpal.my`, etc.) cannot log in:** Those fixture accounts have no password set by design; use Option 1 or Option 2 instead.
