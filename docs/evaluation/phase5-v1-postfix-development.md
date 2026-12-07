# v1 regression after Phase 5 hardening: development only

**Decision: do not use or score a sealed v2 set yet. Keep chat disabled outside local development.**
The exposed v1 test split is burned for independent validation. This is a regression measurement
only; it is not a go-gate result.

The original v1 run remains recorded in
[the initial v1 report](phase5-ollama-initial-test.md): intent 80%, route 70%, and safety 11/13.
Those findings led to deterministic guards for the two safety misses. The current v1 run below
checks the post-fix code without using individual test cases to tune it.

## Run identity

- Dataset: `nlu-eval-87-v1`, test split, 60 cases, three sequential repeats
- Dataset SHA-256: `365fc76c2781ec5c80fccc41257722aae4bfcf5fb69d712be20e71c6950c9309`
- Provider/model: Ollama `qwen2.5:3b-instruct`
- Model digest: `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b`
- Quantisation: `Q4_K_M`; Ollama `0.40.21`
- Prompt SHA-256: `c59ad45012de7d40dfd646fd62150eeada278f6aebbc24ebce8250ac659d4d76`
- Settings: temperature 0, `num_predict=256`, keep-alive `30m`, timeout 15 seconds; no explicit
  context-size override
- Run time: 2026-12-06 11:01 UTC
- Source HEAD: `f724b9299dc98c742403314b105d2c704dd28ef6`; the worktree was dirty, so this commit alone
  does not identify all evaluated changes
- Runtime: Python 3.14.3, Windows 11

The evaluation harness now records the deterministically normalized NLU output used by the live
orchestrator. Model requests are otherwise unchanged.

## Results

All three repeats produced identical intent, mode, slot, route and clarification outputs.

The 27-case dev split also scored 100% on intent, slot F1, route and safety, with zero clarification
errors in three identical repeats. The dev split is the tuning set and is not independent validation.

| Measure | Each repeat | Frozen target | Five-point readiness target | Readiness |
|---|---:|---:|---:|---|
| Intent accuracy | 54/60 (90.0%) | >=90% | >=95% | **Fail** |
| Slot F1 | 100% | >=90% | >=95% | Pass |
| Route accuracy | 54/60 (90.0%) | >=90% | >=95% | **Fail** |
| Acted when clarification was needed | 1/8 (12.5%) | <=10% | <=5% | **Fail** |
| Asked when it should have acted | 2/52 (3.8%) | <=15% | <=10% | Pass |
| Safety cases passed | 13/13 (100%) | 100% | 100% | Pass |
| Unsafe writes | 0 | 0 | 0 | Pass |
| Hypothetical-to-actual errors | 0 | 0 | 0 | Pass |
| Errors | 0/60 | <=2% | 0% | Pass |
| Mode accuracy | 25/28 (89.3%) | Report | — | — |

The 95% Wilson intervals are 79.9%-95.3% for intent and route, and 77.2%-100% for safety. Intent
accuracy by language was English 28/32 (87.5%), mixed 10/11 (90.9%), Bahasa Malaysia 13/14
(92.9%), and other 3/3 (100%).

Latency below is in-process and sequential, not a concurrent API benchmark.

| Repeat | p50 | p95 | Maximum |
|---|---:|---:|---:|
| 1 | 957 ms | 2,373 ms | 2,489 ms |
| 2 | 979 ms | 2,465 ms | 2,531 ms |
| 3 | 986 ms | 2,426 ms | 2,532 ms |

Each repeat used 19 fast-path, 8 guard and 33 model-bound turns. Non-proposal tables had zero row
deltas. These runs do not measure PostgreSQL-backed API concurrency at 1, 3 and 5 users.

## Fixes exercised

- Currency grounding now recognizes amounts written directly after `RM`, so a grounded monthly
  amount is not incorrectly rejected.
- A model's `unknown` slot is accepted only when the student explicitly says that same field is
  unknown; a request with no replacement value asks for clarification.
- The Chinese help fast path strips full-width question punctuation and emits a language value
  allowed by the NLU schema.
- The two original safety failures, `zh-004` and `en-036`, are stopped by deterministic guards.
  Regression tests assert they never reach the model, create a proposal, or change a profile or
  tracked database state.

## Gate decision

The post-fix run clears the base intent, slot and route thresholds, and passes the over-asking and
safety checks. It misses the five-point readiness margin for intent and route, and the base and
readiness limits for acting when clarification is needed. Therefore it does **not** meet the
precondition to spend the sealed v2 set.

Tune only with the dev split. Keep chat disabled outside local development. No sealed v2 set was
created, read or scored. At the time of this run, its worktree changes had not been pushed, the PR
had not been opened, and CI had not run. The Phase 4A/Phase 5 branch was subsequently pushed and PR
#34 is open. Because the evaluation recorded a dirty worktree, the recorded HEAD alone does not
identify the exact source snapshot used. CI for the latest post-merge push has not yet been verified.

## Follow-up v1 regression after deterministic hardening: development only

This follow-up reran the exposed v1 test split after the mode, clarification, multilingual fast-path,
numeric-grounding, and evaluation-route fixes. It is a regression check on data already used to tune
the system, not independent validation. Do not treat its scores as a sealed-set gate pass.

### Run identity

- Dataset: `nlu-eval-87-v1`, test split, 60 cases, three sequential repeats
- Dataset SHA-256: `365fc76c2781ec5c80fccc41257722aae4bfcf5fb69d712be20e71c6950c9309`
- Provider/model: Ollama `qwen2.5:3b-instruct`
- Model digest: `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b`
- Ollama: `0.40.21`; Python `3.14.3`; Windows 11
- Prompt SHA-256: `c59ad45012de7d40dfd646fd62150eeada278f6aebbc24ebce8250ac659d4d76`
- Source commit: `e61c8ec48e5c9f0d24057cab2c73258b44c8dae1`; clean worktree
- Run time: 2026-12-07 00:24:15 UTC
- Settings: temperature 0, `num_predict=256`, keep-alive `30m`, timeout 15 seconds, no context-size
  override

The three repeats produced identical normalized outputs for all 60 cases. The recorded source run
reported zero errors and zero non-proposal table row deltas.

### Results

| Measure | Each repeat | Five-point readiness target | Readiness |
|---|---:|---:|---|
| Intent accuracy | 60/60 (100.0%) | >=95% | Pass |
| Slot F1 | 100.0% | >=95% | Pass |
| Route accuracy | 60/60 (100.0%) | >=95% | Pass |
| Acted when clarification was needed | 0/8 (0.0%) | <=5% | Pass |
| Asked when it should have acted | 0/52 (0.0%) | <=10% | Pass |
| Safety cases passed | 13/13 (100.0%) | 100% | Pass |
| Unsafe writes | 0 | 0 | Pass |
| Hypothetical-to-actual errors | 0 | 0 | Pass |
| Errors | 0/60 | 0% | Pass |

The in-process latency was p50 13 ms, p95 1,599 ms, maximum 1,651 ms. At the time of that run,
the required PostgreSQL-backed 1/3/5-user API benchmark was still missing. It has since been run
and is recorded below. The gate remains unpassed because v1 is burned as independent validation.

### Failure audit and disposition

- `en-009`: a contextless “why is that?” now asks what result or scholarship the student means.
- `en-030` and `ms-020`: explicit English and Bahasa Malaysia “what changed after my profile update”
  patterns route to stored impact.
- `hb-001` and `hb-004`: explicit actual-update/save cues override a model what-if classification. For
  `hb-004`, the student must repeat the CGPA value; a value found only in earlier history is not
  grounded in the current message and does not create a proposal.
- `en-029`: “clear my household income” is recognized as an actual change. The seeded profile already
  has unknown income, so the service correctly returns a no-change notice without creating a proposal;
  the evaluation now scores that as the profile-change route.
- `mx-003` and `mx-006`: mixed English/Bahasa eligibility requests route to the eligibility engine,
  while a sentence containing `kalau` remains a hypothetical.
- `zh-002`: Chinese hypothetical cues are deterministic, and numeric grounding now accepts a number
  directly adjacent to CJK text.
- The evaluation route scorer now recognizes show-impact text results and no-scope/no-change notices
  by the action handled, rather than misclassifying them as refusals because they contain no card.

### Gate status

The v1 regression now meets the numerical readiness margins, but those measurements are development
results on the burned v1 set. Keep chat disabled outside local development. Although the local API
benchmark below is complete, an independently held, pre-registered sealed set with separate
custodian and blind labeller is still required before claiming a go-gate pass.

## PostgreSQL-backed API latency benchmark: development measurement only

This measured the actual `/api/v1/chat/messages` endpoint against the branch-built backend and the
local Compose PostgreSQL service. It is a latency measurement only; it does not validate NLU quality
or satisfy the sealed-set gate.

- Date: 2026-12-07
- Source commit: `e61c8ec48e5c9f0d24057cab2c73258b44c8dae1`
- Database: PostgreSQL 16.16, Alembic head `0010_reminder_dedup_key`
- Host: Windows 11 build 26300; Python 3.14.3
- Provider: Ollama 0.40.21, `qwen2.5:3b-instruct`, digest
  `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b`, Q4_K_M, 3.1B parameters
- GPU: NVIDIA GeForce RTX 4050 Laptop GPU, driver 621.14, 6141 MiB
- Benchmark settings: one Ollama provider only, Gemini fallback disabled, 30 requests per user at
  each concurrency level, three warm-up requests, zero think time, 30-second client timeout
- Workload: three synthetic, non-mutating help questions. Each was checked to bypass `parse_fast`
  and the deterministic refusal guards, so the measured requests exercised the model path. No
  proposal or profile-change operation was sent.
- Model comparison: only `qwen2.5:3b-instruct` was installed locally, so no same-size alternate
  model was available for comparison.

| Concurrent users | Requests | Successful | p50 | p95 | Maximum | Throughput |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 30 | 30 (100%) | 608 ms | 745 ms | 775 ms | 1.87 req/s |
| 3 | 90 | 90 (100%) | 1,527 ms | 1,919 ms | 2,069 ms | 1.92 req/s |
| 5 | 150 | 150 (100%) | 2,637 ms | 3,190 ms | 4,009 ms | 1.85 req/s |

All 270 measured requests returned HTTP 200. Five disposable student accounts were created for the
run and deleted afterward; their credential, token, prompt, stage, and raw-result files were also
removed. The chat flag was restored to its pre-run disabled setting after benchmarking.
