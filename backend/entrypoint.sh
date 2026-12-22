#!/bin/sh
set -e

echo "==> Starting ScholarPal Backend service..."

# Wait for database availability (uses shared Supabase TLS / PgBouncer engine config)
echo "==> Checking database connection..."
python -c "
import asyncio, sys, time
from sqlalchemy import text
from app.core.config import settings
from app.core.db import create_scholar_async_engine

async def check():
    engine = create_scholar_async_engine(settings.DATABASE_URL, echo=False, use_null_pool=True)
    last_err = None
    for attempt in range(1, 6):
        try:
            async with engine.connect() as conn:
                await conn.execute(text('SELECT 1'))
            print('==> Database connection successful!')
            await engine.dispose()
            sys.exit(0)
        except Exception as exc:
            last_err = exc
            print(f'==> Database connection attempt {attempt}/5 failed: {exc}')
            await asyncio.sleep(2)
    await engine.dispose()
    print(f'==> Could not connect to database after 5 attempts: {last_err}', file=sys.stderr)
    sys.exit(1)

asyncio.run(check())
"

# Run database migrations if enabled
if [ "$RUN_MIGRATIONS" = "true" ]; then
    echo "==> Running database migrations via Alembic..."
    alembic upgrade head
fi

# Run seed data if enabled (defaults to monitored sources only; no demo fixtures)
if [ "$SEED_DATA" = "true" ]; then
    if [ "$SEED_INCLUDE_DEMO" = "true" ]; then
        echo "==> Seeding initial scholarship data (including demo fixtures)..."
        python -m app.core.seed --include-demo
    else
        echo "==> Seeding monitored portal sources (skipping demo fixtures)..."
        python -m app.core.seed --skip-demo
    fi
fi

echo "==> Launching FastAPI application via Uvicorn..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
