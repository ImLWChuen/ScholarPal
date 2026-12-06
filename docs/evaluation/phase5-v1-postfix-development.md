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
