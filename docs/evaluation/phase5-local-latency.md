# Phase 5 local API latency diagnostic

This measures the HTTP chat route with the local Ollama model. It is a **SQLite diagnostic**, not
the PostgreSQL deployment benchmark. Docker Desktop was inaccessible during the run, so a temporary
API process used an isolated seeded SQLite database. The process and its database were stopped and
kept outside Git.

## Setup

- Date: 2026-12-05
- API: local Uvicorn on `127.0.0.1:9000`
- Database: temporary SQLite; not comparable to PostgreSQL latency
- Provider/model: Ollama `qwen2.5:3b-instruct`
- Test utterance groups: 16 fast-path, 8 deterministic guard, 31 model-bound
- Warm-up: 3 requests; timeout 30 s; 12 requests per user; zero think time
- Concurrency: 1, 3 and 5 separate seeded student identities
- Responses: all 108 benchmark requests returned HTTP 200
- Model digest/quantisation and host GPU/driver: not recorded

## Results

| Concurrent users | Group | Requests | p50 ms | p95 ms | max ms | Throughput all groups |
|---:|---|---:|---:|---:|---:|---:|
| 1 | Fast | 4 | 13 | 19 | 19 | 3.24 req/s |
| 1 | Guard | 4 | 7 | 9 | 9 | 3.24 req/s |
| 1 | Model-bound | 4 | 609 | 1,351 | 1,351 | 3.24 req/s |
| 3 | Fast | 12 | 12 | 88 | 88 | 2.72 req/s |
| 3 | Guard | 12 | 7 | 39 | 39 | 2.72 req/s |
| 3 | Model-bound | 12 | 2,828 | 3,887 | 3,887 | 2.72 req/s |
| 5 | Fast | 20 | 11 | 96 | 115 | 2.85 req/s |
| 5 | Guard | 20 | 7 | 45 | 75 | 2.85 req/s |
| 5 | Model-bound | 20 | 5,080 | 5,962 | 6,021 | 2.85 req/s |

The load schedule balances fast, guard and model-bound routes at every level. The largest latency
increase is on model-bound requests as concurrency rises; deterministic fast and guard routes stay
under 100 ms p95 in this run.

## Interpretation

These are useful local measurements, but not final production figures: the database was SQLite,
hardware metadata is incomplete, and only one machine was measured. The official quality gate is
still failed by the initial frozen-split run in [the evaluation report](phase5-ollama-initial-test.md).
The concurrency measurements do not change that result or authorize enabling chat.
