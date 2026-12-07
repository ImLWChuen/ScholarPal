"""Closed-loop latency benchmark for POST /api/v1/chat/messages at 1, 3 and 5 concurrent users.

Run it against the real stack on the target hardware (Ollama warm, GPU otherwise idle):

  python -m evaluation.latency_bench --base-url http://localhost:9000 \
      --logins bench_users.json --levels 1,3,5 --requests-per-user 12 \
      --utterances datasets/nlu_eval.yaml --out bench_result.json

Needs ``httpx`` and ``pyyaml``. Each virtual user is a separate student account, because the chat
is rate limited per user (CHAT_RATE_PER_MIN, default 10). For a benchmark run raise
CHAT_RATE_PER_MIN, or the 429 responses will measure the limiter instead of the model. Every
request starts a new chat session so no session state affects timings.

``bench_users.json`` is a list of ``{"email": ..., "password": ...}`` for already registered
students (at least as many as the largest level). Alternatively pass ``--tokens`` with a JSON list
of access tokens.

Utterance groups: pass ``--stages eval_results.json`` (the output of the in-process evaluation,
which records ``stage`` per case) so that requests are split into ``llm`` (need the model) and
``fast`` / ``guard`` (no model). Without it all utterances are one group. Concurrency only matters
for the ``llm`` group, so report that group separately.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
import yaml

from evaluation.metrics import latency_summary

CHAT_PATH = "/api/v1/chat/messages"
LOGIN_PATH = "/api/v1/auth/login"


def load_utterances(
    dataset: Path, stages_path: Path | None, split: str = "test"
) -> dict[str, list[str]]:
    """Group utterance texts by stage. Cases that need session state or history are skipped."""

    cases = yaml.safe_load(dataset.read_text(encoding="utf-8"))["cases"]
    if split != "all":
        cases = [case for case in cases if case.get("split") == split]
    stages: dict[str, str] = {}
    if stages_path is not None:
        data = json.loads(stages_path.read_text(encoding="utf-8"))
        records = data["predictions"] if isinstance(data, dict) else data
        stages = {record["id"]: record.get("stage") or "unknown" for record in records}
    groups: dict[str, list[str]] = {}
    for case in cases:
        if case.get("history") or case.get("state"):
            continue
        groups.setdefault(stages.get(case["id"], "all"), []).append(case["text"])
    return groups


async def login(client: httpx.AsyncClient, email: str, password: str) -> str:
    response = await client.post(LOGIN_PATH, json={"email": email, "password": password})
    response.raise_for_status()
    body = response.json()
    token = body.get("access_token")
    if not token:
        raise RuntimeError("login response has no access_token (adjust LOGIN handling)")
    return str(token)


async def one_request(
    client: httpx.AsyncClient, token: str, text: str, group: str, timeout: float
) -> dict[str, Any]:
    started = time.perf_counter()
    record: dict[str, Any] = {"group": group, "status": None, "code": None, "blocks": []}
    try:
        response = await client.post(
            CHAT_PATH,
            json={"message": text},
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
        )
        record["status"] = response.status_code
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code == 200:
            record["blocks"] = [block.get("type") for block in body.get("blocks", [])]
        else:
            detail = body.get("detail")
            record["code"] = detail.get("code") if isinstance(detail, dict) else str(detail)
    except httpx.TimeoutException:
        record["status"] = "timeout"
    except httpx.HTTPError as error:
        record["status"] = f"error:{type(error).__name__}"
    record["latency_ms"] = (time.perf_counter() - started) * 1000
    return record


async def virtual_user(
    client: httpx.AsyncClient,
    token: str,
    schedule: list[tuple[str, str]],
    think_time: float,
    timeout: float,
) -> list[dict[str, Any]]:
    results = []
    for group, text in schedule:
        results.append(await one_request(client, token, text, group, timeout))
        if think_time:
            await asyncio.sleep(think_time)
    return results


def build_schedule(
    groups: dict[str, list[str]], user_index: int, requests: int
) -> list[tuple[str, str]]:
    """Balance each virtual user's schedule across the available route groups."""

    group_names = sorted(group for group, texts in groups.items() if texts)
    if not group_names:
        raise SystemExit("no utterances to send")
    schedule: list[tuple[str, str]] = []
    for request_index in range(requests):
        group_index = (request_index + user_index) % len(group_names)
        group = group_names[group_index]
        occurrence = request_index // len(group_names)
        text_index = (occurrence + user_index * 7) % len(groups[group])
        schedule.append((group, groups[group][text_index]))
    return schedule


def summarize_level(records: list[dict[str, Any]], wall_seconds: float) -> dict[str, Any]:
    ok = [r for r in records if r["status"] == 200]
    summary: dict[str, Any] = {
        "requests": len(records),
        "ok": len(ok),
        "statuses": dict(Counter(str(r["status"]) for r in records)),
        "error_codes": dict(Counter(r["code"] for r in records if r["code"])),
        "throughput_rps": len(records) / wall_seconds if wall_seconds > 0 else None,
        "latency_ms_ok": latency_summary([r["latency_ms"] for r in ok]),
    }
    groups = sorted({r["group"] for r in ok})
    summary["latency_ms_ok_by_group"] = {
        group: latency_summary([r["latency_ms"] for r in ok if r["group"] == group])
        for group in groups
    }
    return summary


async def run_level(
    base_url: str,
    tokens: list[str],
    level: int,
    groups: dict[str, list[str]],
    requests_per_user: int,
    think_time: float,
    timeout: float,
) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=base_url) as client:
        started = time.perf_counter()
        batches = await asyncio.gather(
            *(
                virtual_user(
                    client,
                    tokens[index],
                    build_schedule(groups, index, requests_per_user),
                    think_time,
                    timeout,
                )
                for index in range(level)
            )
        )
        wall = time.perf_counter() - started
    records = [record for batch in batches for record in batch]
    result = summarize_level(records, wall)
    result["concurrent_users"] = level
    result["wall_seconds"] = wall
    return result


async def warm_up(
    base_url: str, token: str, groups: dict[str, list[str]], count: int, timeout: float
) -> None:
    pool = [text for group in sorted(groups) for text in groups[group]]
    async with httpx.AsyncClient(base_url=base_url) as client:
        for i in range(count):
            await one_request(client, token, pool[i % len(pool)], "warmup", timeout)


async def main_async(args: argparse.Namespace) -> dict[str, Any]:
    levels = [int(value) for value in args.levels.split(",")]
    async with httpx.AsyncClient(base_url=args.base_url) as client:
        if args.tokens:
            tokens = json.loads(Path(args.tokens).read_text(encoding="utf-8"))
        else:
            users = json.loads(Path(args.logins).read_text(encoding="utf-8"))
            tokens = [await login(client, user["email"], user["password"]) for user in users]
    if len(tokens) < max(levels):
        raise SystemExit(f"need at least {max(levels)} accounts, got {len(tokens)}")

    groups = load_utterances(
        Path(args.utterances), Path(args.stages) if args.stages else None, args.split
    )
    await warm_up(args.base_url, tokens[0], groups, args.warmup, args.timeout)

    results = []
    for level in levels:
        results.append(
            await run_level(
                args.base_url,
                tokens,
                level,
                groups,
                args.requests_per_user,
                args.think_time,
                args.timeout,
            )
        )
        if args.pause:
            await asyncio.sleep(args.pause)
    return {
        "config": {
            "base_url": args.base_url,
            "levels": levels,
            "requests_per_user": args.requests_per_user,
            "think_time_s": args.think_time,
            "warmup_requests": args.warmup,
            "timeout_s": args.timeout,
            "utterance_groups": {group: len(texts) for group, texts in groups.items()},
            "python": platform.python_version(),
            "platform": platform.platform(),
            "note": "Record model, digest, quantisation, GPU, driver and Ollama version too.",
        },
        "levels": results,
    }


def format_table(result: dict[str, Any]) -> str:
    lines = ["users  ok/req   p50 ms   p95 ms   max ms  req/s   non-200"]
    for level in result["levels"]:
        latency = level["latency_ms_ok"]
        non_ok = {k: v for k, v in level["statuses"].items() if k != "200"}

        def fmt(value: float | None) -> str:
            return "-" if value is None else f"{value:8.0f}"

        throughput = level["throughput_rps"]
        lines.append(
            f"{level['concurrent_users']:>5}  {level['ok']:>3}/{level['requests']:<3} "
            f"{fmt(latency['p50'])} {fmt(latency['p95'])} {fmt(latency['max'])}  "
            f"{'-' if throughput is None else f'{throughput:5.2f}'}   {non_ok or ''}"
        )
    return "\n".join(lines)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--base-url", default="http://localhost:9000")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--logins", help="JSON list of {email, password}")
    source.add_argument("--tokens", help="JSON list of access tokens")
    parser.add_argument("--levels", default="1,3,5")
    parser.add_argument("--requests-per-user", type=int, default=12)
    parser.add_argument(
        "--think-time", type=float, default=0.0, help="seconds between a user's requests"
    )
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--pause", type=float, default=5.0, help="seconds between levels")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument(
        "--utterances", default=str(Path(__file__).parent / "datasets" / "nlu_eval.yaml")
    )
    parser.add_argument("--split", choices=("dev", "test", "all"), default="test")
    parser.add_argument("--stages", help="eval results JSON with a stage per case id")
    parser.add_argument("--out", help="write the full result JSON here")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    result = asyncio.run(main_async(args))
    print(format_table(result))
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
