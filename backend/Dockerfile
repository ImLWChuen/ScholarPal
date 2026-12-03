FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app \
    CRAWLER_WORKDIR=/app/crawler

WORKDIR /app

# Install curl for docker healthcheck and runtime libraries
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpq-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Install backend and crawler python dependencies
COPY backend/pyproject.toml backend/README.md ./
COPY crawler/pyproject.toml crawler/README.md ./crawler/
RUN pip install --upgrade pip && \
    pip install ".[dev]" greenlet

# Copy backend and crawler application sources
COPY backend/app/ app/
COPY backend/alembic/ alembic/
COPY backend/alembic.ini backend/entrypoint.sh ./
COPY crawler/crawler/ ./crawler/crawler/
COPY crawler/scrapy.cfg ./crawler/scrapy.cfg
RUN pip install ./crawler && \
    sed -i 's/\r$//' entrypoint.sh && chmod +x entrypoint.sh

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=5 \
    CMD curl -f http://localhost:8000/health || exit 1

CMD ["/bin/sh", "/app/entrypoint.sh"]
