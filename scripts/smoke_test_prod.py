#!/usr/bin/env python3
"""Lightweight post-deploy smoke test for ScholarPal on Vercel + Supabase.

Uses only the Python standard library (zero extra dependencies) and reads
`CRON_SECRET` exclusively from the environment when `--trigger-tick` is set.
Never accepts secrets via CLI flags and never prints tokens, cookies, or secrets.

Examples:
    python scripts/smoke_test_prod.py --base-url https://scholarpal.vercel.app
    CRON_SECRET=... python scripts/smoke_test_prod.py \
        --base-url https://scholarpal.vercel.app --trigger-tick
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

_LOCAL_HTTP_HOSTS = {"localhost", "127.0.0.1", "::1"}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject HTTP redirects so Bearer tokens never leave the validated target origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def normalize_base_url(raw_url: str, *, allow_http_local: bool = False) -> str:
    """Validate and normalize --base-url (strips trailing slashes, enforces HTTPS)."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise ValueError("--base-url must not be empty.")
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("--base-url must not contain whitespace.")

    parsed = urllib.parse.urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()

    if not host:
        raise ValueError("--base-url must include a valid hostname.")
    if parsed.query or parsed.fragment:
        raise ValueError("--base-url must not include query parameters or fragments.")

    if scheme == "https":
        pass
    elif scheme == "http" and allow_http_local and host in _LOCAL_HTTP_HOSTS:
        pass
    else:
        hint = " (pass --allow-http-local only for http://localhost or http://127.0.0.1)"
        raise ValueError(f"--base-url must use https://{hint}.")

    path = parsed.path.rstrip("/")
    return f"{scheme}://{parsed.netloc}{path}"


def _request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> tuple[int, Any | None, str | None]:
    """Perform an HTTP request and parse JSON safely without echoing secrets."""
    req_headers = {"Accept": "application/json", "User-Agent": "ScholarPal-SmokeTest/1.0"}
    if headers:
        req_headers.update(headers)
    data = b"" if method.upper() == "POST" else None
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())

    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            status_code = int(resp.getcode() or 0)
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        status_code = int(exc.code)
        try:
            raw = exc.read()
        except Exception:
            raw = b""
    except urllib.error.URLError as exc:
        return 0, None, f"Network error: {exc.reason}"
    except TimeoutError:
        return 0, None, f"Request timed out after {timeout:.0f}s"

    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return status_code, None, None
    try:
        return status_code, json.loads(text), None
    except json.JSONDecodeError:
        snippet = text[:120].replace("\n", " ")
        return status_code, None, f"Non-JSON response body (starts with: {snippet!r})"


def run_smoke_tests(
    base_url: str,
    *,
    trigger_tick: bool = False,
    timeout: float = 30.0,
) -> int:
    failures = 0
    warnings = 0

    def report(level: str, label: str, detail: str) -> None:
        nonlocal failures, warnings
        if level == "FAIL":
            failures += 1
        elif level == "WARN":
            warnings += 1
        print(f"[{level}] {label}: {detail}")

    print(f"ScholarPal production smoke test -> {base_url}")

    # 1. GET /health -> 200 JSON {"status": "ok"}
    code, body, err = _request_json("GET", f"{base_url}/health", timeout=timeout)
    if code == 200 and isinstance(body, dict) and body.get("status") == "ok":
        report("PASS", "GET /health", "HTTP 200 (status=ok)")
    else:
        report("FAIL", "GET /health", f"HTTP {code} ({err or body})")

    # 2. GET /api/v1/health/db -> 200 JSON {"status": "ok", "database": "connected", "dialect": ...}
    # Routed through `/api/(.*)` in vercel.json so it always hits backend instead of the SPA index.
    code, body, err = _request_json("GET", f"{base_url}/api/v1/health/db", timeout=timeout)
    if (
        code == 200
        and isinstance(body, dict)
        and body.get("status") == "ok"
        and body.get("database") == "connected"
    ):
        dialect = body.get("dialect", "unknown")
        report("PASS", "GET /api/v1/health/db", f"HTTP 200 (connected, dialect={dialect})")
    else:
        report("FAIL", "GET /api/v1/health/db", f"HTTP {code} ({err or body})")

    # 3. GET /api/v1/auth/oauth/providers -> 200 JSON {"google": bool, "apple": bool}
    code, body, err = _request_json(
        "GET", f"{base_url}/api/v1/auth/oauth/providers", timeout=timeout
    )
    if (
        code == 200
        and isinstance(body, dict)
        and isinstance(body.get("google"), bool)
        and isinstance(body.get("apple"), bool)
    ):
        google_ok = body["google"]
        apple_ok = body["apple"]
        if google_ok and apple_ok:
            report(
                "PASS",
                "GET /api/v1/auth/oauth/providers",
                "HTTP 200 (google=true, apple=true)",
            )
        else:
            missing = [p for p, ok in (("google", google_ok), ("apple", apple_ok)) if not ok]
            unconfigured = ", ".join(missing)
            report(
                "WARN",
                "GET /api/v1/auth/oauth/providers",
                f"HTTP 200 (google={google_ok}, apple={apple_ok}; unconfigured: {unconfigured})",
            )
    else:
        report("FAIL", "GET /api/v1/auth/oauth/providers", f"HTTP {code} ({err or body})")

    # 4. Read-only GET /api/v1/chat/status check (unauth -> 401; SMOKE_STUDENT_TOKEN -> 200)
    chat_status_url = f"{base_url}/api/v1/chat/status"
    code, body, err = _request_json("GET", chat_status_url, timeout=timeout)
    if code == 401:
        report("PASS", "GET /api/v1/chat/status (unauth)", "HTTP 401 (student auth enforced)")
    else:
        report(
            "FAIL",
            "GET /api/v1/chat/status (unauth)",
            f"Expected HTTP 401, got HTTP {code} ({err or body})",
        )

    smoke_student_token = (os.environ.get("SMOKE_STUDENT_TOKEN") or "").strip()
    if smoke_student_token:
        code, body, err = _request_json(
            "GET",
            chat_status_url,
            headers={"Authorization": f"Bearer {smoke_student_token}"},
            timeout=timeout,
        )
        if code == 200 and isinstance(body, dict) and isinstance(body.get("enabled"), bool):
            enabled = body.get("enabled")
            available = body.get("assistant_available")
            ext_allowed = body.get("external_llm_allowed")
            warming = body.get("warming_up")
            level = "PASS" if enabled and available else "WARN"
            report(
                level,
                "GET /api/v1/chat/status (student)",
                f"HTTP 200 (enabled={enabled}, assistant_available={available}, "
                f"external_llm_allowed={ext_allowed}, warming_up={warming})",
            )
        else:
            report(
                "FAIL",
                "GET /api/v1/chat/status (student)",
                f"HTTP {code} ({err or body})",
            )

    # 5. Unauthenticated POST /api/v1/internal/scheduler/tick?run_crawler=false -> 401 (or 503)
    tick_url = f"{base_url}/api/v1/internal/scheduler/tick?run_crawler=false"
    code, body, err = _request_json("POST", tick_url, timeout=timeout)
    if code == 401:
        report("PASS", "POST /api/v1/internal/scheduler/tick (unauth)", "HTTP 401 (fail-closed)")
    elif code == 503:
        report(
            "WARN",
            "POST /api/v1/internal/scheduler/tick (unauth)",
            "HTTP 503 (fail-closed, but CRON_SECRET appears unset on server)",
        )
    else:
        report(
            "FAIL",
            "POST /api/v1/internal/scheduler/tick (unauth)",
            f"Expected HTTP 401/503, got HTTP {code} ({err or body})",
        )

    # 5. Optional authenticated lightweight tick using LIGHTWEIGHT_CRON_SECRET or CRON_SECRET
    if trigger_tick:
        cron_secret = (
            os.environ.get("LIGHTWEIGHT_CRON_SECRET") or os.environ.get("CRON_SECRET") or ""
        ).strip()
        if not cron_secret:
            report(
                "FAIL",
                "POST /api/v1/internal/scheduler/tick (--trigger-tick)",
                "Neither LIGHTWEIGHT_CRON_SECRET nor CRON_SECRET env var is set.",
            )
        else:
            code, body, err = _request_json(
                "POST",
                tick_url,
                headers={"Authorization": f"Bearer {cron_secret}"},
                timeout=max(timeout, 60.0),
            )
            if code == 200 and isinstance(body, dict):
                summary_fields = (
                    "status",
                    "freshness_ok",
                    "reassessment_ok",
                    "reminders_ok",
                    "emails_sent",
                    "emails_failed",
                    "emails_skipped",
                    "outbox_pending",
                    "errors",
                )
                formatted = ", ".join(f"{k}={body.get(k)!r}" for k in summary_fields)
                has_errors = bool(body.get("errors"))
                has_failed_emails = int(body.get("emails_failed") or 0) > 0
                is_clean_ok = (
                    body.get("status") == "ok" and not has_errors and not has_failed_emails
                )
                level = "PASS" if is_clean_ok else "FAIL"
                report(level, "POST /api/v1/internal/scheduler/tick (auth)", formatted)
            else:
                detail = err or (body.get("detail") if isinstance(body, dict) else body)
                report(
                    "FAIL",
                    "POST /api/v1/internal/scheduler/tick (auth)",
                    f"HTTP {code} ({detail})",
                )

    print(f"Summary: {failures} failure(s), {warnings} warning(s).")
    return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run lightweight live production smoke checks against ScholarPal. "
            "Reads CRON_SECRET only from the CRON_SECRET environment variable."
        )
    )
    parser.add_argument(
        "--base-url",
        required=True,
        help="Deployment base URL (e.g. https://scholarpal.vercel.app).",
    )
    parser.add_argument(
        "--allow-http-local",
        action="store_true",
        help="Allow http://localhost or http://127.0.0.1 for local verification only.",
    )
    parser.add_argument(
        "--trigger-tick",
        action="store_true",
        help=(
            "Also execute POST /api/v1/internal/scheduler/tick?run_crawler=false "
            "using the CRON_SECRET environment variable."
        ),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Per-request timeout in seconds (default: 30).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        normalized_url = normalize_base_url(
            args.base_url,
            allow_http_local=args.allow_http_local,
        )
    except ValueError as exc:
        print(f"[FAIL] Invalid --base-url: {exc}", file=sys.stderr)
        return 2

    return run_smoke_tests(
        normalized_url,
        trigger_tick=args.trigger_tick,
        timeout=args.timeout,
    )


if __name__ == "__main__":
    raise SystemExit(main())
