"""Internal Vercel Python ASGI entrypoint for the ScholarPal crawler service.

This service stays internal (not exposed via public rewrites in `vercel.json`) and is
invoked by `backend` over the one-way `CRAWLER_URL` service binding. Scraped retrieval
payloads are returned directly in the `POST /crawl` response JSON so `backend` can ingest
them in-process without a circular service binding (`backend -> crawler` DAG only).
"""

from __future__ import annotations

import ast
import asyncio
import hmac
import json
import os
import sys
import tempfile
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

CRAWLER_ROOT = Path(__file__).resolve().parent
SPIDERS_DIR = CRAWLER_ROOT / "crawler" / "spiders"


def discover_allowed_spiders(spiders_dir: Path = SPIDERS_DIR) -> set[str]:
    """Discover registered Scrapy spider names via AST without importing Scrapy."""
    names: set[str] = set()
    if not spiders_dir.is_dir():
        return names
    for py_file in spiders_dir.glob("*.py"):
        if py_file.name.startswith("_") or py_file.name == "base_spider.py":
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                    and stmt.targets[0].id == "name"
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                    and stmt.value.value.strip()
                ):
                    names.add(stmt.value.value.strip())
    return names


def _expected_token() -> str:
    return (os.getenv("BACKEND_INGESTION_TOKEN") or os.getenv("INGESTION_API_KEY") or "").strip()


async def _send_json(
    send: Callable[[dict[str, Any]], Awaitable[None]],
    status_code: int,
    payload: dict[str, Any],
) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _read_body(receive: Callable[[], Awaitable[dict[str, Any]]]) -> bytes:
    chunks: list[bytes] = []
    while True:
        message = await receive()
        chunks.append(message.get("body", b""))
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


def _read_captured_retrievals(capture_path: Path) -> list[dict[str, Any]]:
    if not capture_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line in capture_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            records.append(parsed)
    return records


async def run_spider_subprocess(
    *,
    source_id: str,
    spider_name: str,
    listing_url: str | None = None,
    portal_key: str | None = None,
) -> tuple[int, str | None, list[dict[str, Any]]]:
    """Execute Scrapy spider with `shell=False` and capture retrieval payloads for RPC return."""
    cmd = [
        sys.executable,
        "-m",
        "scrapy",
        "crawl",
        spider_name,
        "-a",
        f"source_id={source_id}",
    ]
    if listing_url:
        cmd.extend(["-a", f"listing_url={listing_url}"])
    if portal_key and spider_name == "generic_malaysia":
        cmd.extend(["-a", f"portal_key={portal_key}"])

    capture_path = Path(tempfile.gettempdir()) / f"scholarpal_crawl_{uuid.uuid4().hex}.jsonl"
    env = os.environ.copy()
    env.pop("BACKEND_INGESTION_URL", None)
    env.pop("BACKEND_URL", None)
    env["CRAWLER_CAPTURE_PATH"] = str(capture_path)

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(CRAWLER_ROOT),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await proc.communicate()
        retrievals = _read_captured_retrievals(capture_path)
        if proc.returncode != 0:
            err_text = (
                stderr_bytes.decode("utf-8", errors="replace").strip()
                or stdout_bytes.decode("utf-8", errors="replace").strip()
                or f"Scrapy exited with status {proc.returncode}"
            )
            return int(proc.returncode or 1), err_text[-1000:], retrievals
        return 0, None, retrievals
    finally:
        try:
            if capture_path.exists():
                capture_path.unlink()
        except OSError:
            pass


async def app(
    scope: dict[str, Any],
    receive: Callable[[], Awaitable[dict[str, Any]]],
    send: Callable[[dict[str, Any]], Awaitable[None]],
) -> None:
    """Minimal ASGI entrypoint (`service:app`) for Vercel Python runtime."""
    if scope["type"] != "http":
        return

    method = str(scope.get("method", "GET")).upper()
    path = str(scope.get("path", "/")).rstrip("/") or "/"

    if method == "GET" and path in {"/", "/health"}:
        await _send_json(send, 200, {"status": "ok", "service": "crawler"})
        return

    if method == "POST" and path == "/crawl":
        expected = _expected_token()
        if not expected:
            await _send_json(
                send,
                503,
                {"exit_code": 1, "error": "Crawler ingestion token is not configured."},
            )
            return

        headers = {k.lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        supplied = headers.get(b"x-ingestion-token", "").strip()
        if not supplied or not hmac.compare_digest(supplied, expected):
            await _send_json(
                send,
                401,
                {"exit_code": 1, "error": "Invalid or missing X-Ingestion-Token."},
            )
            return

        raw_body = await _read_body(receive)
        try:
            payload = json.loads(raw_body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            await _send_json(send, 400, {"exit_code": 1, "error": "Invalid JSON body."})
            return

        if not isinstance(payload, dict):
            await _send_json(send, 400, {"exit_code": 1, "error": "JSON object required."})
            return

        source_id = str(payload.get("source_id") or "").strip()
        spider_name = str(payload.get("spider_name") or "").strip()
        listing_url = (
            str(payload["listing_url"]).strip() if payload.get("listing_url") is not None else None
        )
        portal_key = (
            str(payload["portal_key"]).strip() if payload.get("portal_key") is not None else None
        )

        if not source_id or not spider_name:
            await _send_json(
                send,
                400,
                {"exit_code": 1, "error": "Both 'source_id' and 'spider_name' are required."},
            )
            return

        allowed = discover_allowed_spiders()
        if spider_name not in allowed:
            await _send_json(
                send,
                400,
                {"exit_code": 1, "error": f"Spider '{spider_name}' is not allowed."},
            )
            return

        exit_code, err, retrievals = await run_spider_subprocess(
            source_id=source_id,
            spider_name=spider_name,
            listing_url=listing_url or None,
            portal_key=portal_key or None,
        )
        status_code = 200 if exit_code == 0 else 500
        await _send_json(
            send,
            status_code,
            {
                "exit_code": exit_code,
                "source_id": source_id,
                "spider_name": spider_name,
                "retrievals": retrievals,
                "error": err,
            },
        )
        return

    await _send_json(send, 404, {"error": "Not found"})
