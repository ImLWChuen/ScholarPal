"""Internal Vercel Python ASGI entrypoint for the ScholarPal crawler service.

This service stays internal (not exposed via public rewrites in `vercel.json`) and is
invoked by `backend` over the one-way `CRAWLER_URL` service binding. Scraped retrieval
payloads are streamed incrementally as NDJSON (`application/x-ndjson`) while the Scrapy
subprocess runs so `backend` persists each item before the crawl ends or times out,
without creating a circular service binding (`backend -> crawler` DAG only).
"""

from __future__ import annotations

import ast
import asyncio
import hmac
import json
import os
import sys
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

CRAWLER_ROOT = Path(__file__).resolve().parent
SPIDERS_DIR = CRAWLER_ROOT / "crawler" / "spiders"
DEFAULT_MAX_RUNTIME_SECONDS = 240
MIN_MAX_RUNTIME_SECONDS = 10
MAX_MAX_RUNTIME_SECONDS = 240
STREAM_POLL_INTERVAL_SECONDS = 0.25
HEARTBEAT_INTERVAL_SECONDS = 15.0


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


_WEAK_TOKEN_MARKERS = (
    "change-this",
    "placeholder",
    "example",
    "dev-internal",
    "your-secret",
    "super-secret-key",
    "changeme",
)


def _expected_token() -> str:
    return (os.getenv("BACKEND_INGESTION_TOKEN") or os.getenv("INGESTION_API_KEY") or "").strip()


def _is_non_dev_environment() -> bool:
    env_name = (os.getenv("ENVIRONMENT") or "").strip().lower()
    return bool(env_name) and env_name not in {"development", "dev", "test", "testing"}


def _is_weak_production_token(token: str) -> bool:
    lowered = token.strip().lower()
    return (
        len(token) < 32
        or len(set(token)) < 8
        or any(marker in lowered for marker in _WEAK_TOKEN_MARKERS)
    )


def _tokens_match(supplied: str, expected: str) -> bool:
    """Constant-time UTF-8 byte comparison (safely returns False for non-ASCII tokens)."""
    return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def _clamp_max_runtime(raw: Any) -> int:
    if raw is None:
        return DEFAULT_MAX_RUNTIME_SECONDS
    try:
        parsed = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_RUNTIME_SECONDS
    return max(MIN_MAX_RUNTIME_SECONDS, min(MAX_MAX_RUNTIME_SECONDS, parsed))


def _build_scrapy_cmd(
    *,
    source_id: str,
    spider_name: str,
    listing_url: str | None = None,
    portal_key: str | None = None,
    max_runtime_seconds: int = DEFAULT_MAX_RUNTIME_SECONDS,
) -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "scrapy",
        "crawl",
        spider_name,
        "-s",
        f"CLOSESPIDER_TIMEOUT={max_runtime_seconds}",
        "-a",
        f"source_id={source_id}",
    ]
    if listing_url:
        cmd.extend(["-a", f"listing_url={listing_url}"])
    if portal_key and spider_name == "generic_malaysia":
        cmd.extend(["-a", f"portal_key={portal_key}"])
    return cmd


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


def _drain_new_capture_lines(capture_path: Path, offset: int) -> tuple[list[dict[str, Any]], int]:
    """Read complete JSONL lines written to `capture_path` starting at byte `offset`."""
    if not capture_path.is_file():
        return [], offset
    records: list[dict[str, Any]] = []
    with capture_path.open("rb") as fh:
        fh.seek(offset)
        while True:
            pos_before = fh.tell()
            raw_line = fh.readline()
            if not raw_line:
                break
            if not raw_line.endswith(b"\n"):
                # Incomplete line still being flushed by child; retry on next poll
                fh.seek(pos_before)
                break
            offset = fh.tell()
            stripped = raw_line.decode("utf-8", errors="replace").strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                records.append(parsed)
    return records, offset


async def _terminate_subprocess(proc: asyncio.subprocess.Process | None) -> None:
    """Kill and reap a still-running Scrapy subprocess before cleaning up temp files."""
    if proc is None or proc.returncode is not None:
        return
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    try:
        await proc.wait()
    except OSError:
        return


async def stream_spider_events(
    *,
    source_id: str,
    spider_name: str,
    listing_url: str | None = None,
    portal_key: str | None = None,
    max_runtime_seconds: int = DEFAULT_MAX_RUNTIME_SECONDS,
) -> AsyncIterator[dict[str, Any]]:
    """
    Execute Scrapy with `shell=False` and `CLOSESPIDER_TIMEOUT`, yielding each captured
    retrieval payload incrementally as soon as the pipeline flushes it to disk.
    Always terminates and reaps the child process before unlinking `capture_path`.
    """
    cmd = _build_scrapy_cmd(
        source_id=source_id,
        spider_name=spider_name,
        listing_url=listing_url,
        portal_key=portal_key,
        max_runtime_seconds=max_runtime_seconds,
    )
    capture_path = Path(tempfile.gettempdir()) / f"scholarpal_crawl_{uuid.uuid4().hex}.jsonl"
    env = os.environ.copy()
    env.pop("BACKEND_INGESTION_URL", None)
    env.pop("BACKEND_URL", None)
    env["CRAWLER_CAPTURE_PATH"] = str(capture_path)

    proc: asyncio.subprocess.Process | None = None
    offset = 0
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []

    async def _drain_stream(stream: asyncio.StreamReader | None, bucket: list[bytes]) -> None:
        if stream is None:
            return
        while True:
            chunk = await stream.read(4096)
            if not chunk:
                break
            bucket.append(chunk)
            # Keep only bounded tail in memory for diagnostics
            if sum(len(c) for c in bucket) > 16384:
                joined = b"".join(bucket)[-8192:]
                bucket.clear()
                bucket.append(joined)

    stdout_task: asyncio.Task[None] | None = None
    stderr_task: asyncio.Task[None] | None = None

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(CRAWLER_ROOT),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_task = asyncio.create_task(_drain_stream(proc.stdout, stdout_chunks))
        stderr_task = asyncio.create_task(_drain_stream(proc.stderr, stderr_chunks))
        last_activity = time.monotonic()

        while proc.returncode is None:
            records, offset = _drain_new_capture_lines(capture_path, offset)
            for rec in records:
                last_activity = time.monotonic()
                yield {"type": "retrieval", "payload": rec}
            if time.monotonic() - last_activity >= HEARTBEAT_INTERVAL_SECONDS:
                last_activity = time.monotonic()
                yield {"type": "heartbeat"}
            try:
                await asyncio.wait_for(proc.wait(), timeout=STREAM_POLL_INTERVAL_SECONDS)
            except TimeoutError:
                continue

        await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)

        # Drain any final lines flushed just before process exit
        final_records, offset = _drain_new_capture_lines(capture_path, offset)
        for rec in final_records:
            yield {"type": "retrieval", "payload": rec}

        exit_code = int(proc.returncode or 0)
        err: str | None = None
        if exit_code != 0:
            stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
            stdout_text = b"".join(stdout_chunks).decode("utf-8", errors="replace").strip()
            err = (stderr_text or stdout_text or f"Scrapy exited with status {exit_code}")[-1000:]
        yield {
            "type": "done",
            "exit_code": exit_code,
            "source_id": source_id,
            "spider_name": spider_name,
            "error": err,
        }
    finally:
        await _terminate_subprocess(proc)
        for task in (stdout_task, stderr_task):
            if task is not None and not task.done():
                task.cancel()
        try:
            if capture_path.exists():
                capture_path.unlink()
        except OSError:
            pass


async def run_spider_subprocess(
    *,
    source_id: str,
    spider_name: str,
    listing_url: str | None = None,
    portal_key: str | None = None,
    max_runtime_seconds: int = DEFAULT_MAX_RUNTIME_SECONDS,
) -> tuple[int, str | None, list[dict[str, Any]]]:
    """Collect all streamed events from a bounded Scrapy run into (exit_code, error, retrievals)."""
    retrievals: list[dict[str, Any]] = []
    exit_code = 1
    error: str | None = None
    async for event in stream_spider_events(
        source_id=source_id,
        spider_name=spider_name,
        listing_url=listing_url,
        portal_key=portal_key,
        max_runtime_seconds=max_runtime_seconds,
    ):
        if event.get("type") == "retrieval" and isinstance(event.get("payload"), dict):
            retrievals.append(event["payload"])
        elif event.get("type") == "done":
            exit_code = int(event.get("exit_code", 0))
            error = event.get("error")
    return exit_code, error, retrievals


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
        if _is_non_dev_environment() and _is_weak_production_token(expected):
            await _send_json(
                send,
                503,
                {
                    "exit_code": 1,
                    "error": "Crawler ingestion token must be a strong production secret.",
                },
            )
            return

        headers = {k.lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        supplied = headers.get(b"x-ingestion-token", "").strip()
        if not supplied or not _tokens_match(supplied, expected):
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
        max_runtime = _clamp_max_runtime(payload.get("max_runtime_seconds"))
        want_stream = payload.get("stream", True) is not False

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

        if not want_stream:
            exit_code, err, retrievals = await run_spider_subprocess(
                source_id=source_id,
                spider_name=spider_name,
                listing_url=listing_url or None,
                portal_key=portal_key or None,
                max_runtime_seconds=max_runtime,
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

        # Stream NDJSON so backend persists each item as soon as it is scraped
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/x-ndjson"),
                    (b"cache-control", b"no-cache"),
                ],
            }
        )
        async for event in stream_spider_events(
            source_id=source_id,
            spider_name=spider_name,
            listing_url=listing_url or None,
            portal_key=portal_key or None,
            max_runtime_seconds=max_runtime,
        ):
            line = (json.dumps(event) + "\n").encode("utf-8")
            await send({"type": "http.response.body", "body": line, "more_body": True})
        await send({"type": "http.response.body", "body": b"", "more_body": False})
        return

    await _send_json(send, 404, {"error": "Not found"})
