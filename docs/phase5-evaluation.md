# Phase 5: NLU evaluation and latency

Phase 5 measures the NLU and chat routing against a labelled dataset. The model extracts intent
and slots; the deterministic eligibility engine remains the source of every eligibility verdict.
The gold-label fake provider checks harness plumbing only and must never be presented as model
quality or used to enable chat.

## Before a real run

1. Start the local stack and confirm `http://localhost:9000/health` and `/api/v1/chat/status` are
   healthy. Compose maps host port **9000** to the backend's container port 8000.
2. Set the provider and model in the backend environment. Keep secrets out of run artifacts.
3. For an Ollama run, pull the configured model and warm it once before evaluation. The backend
   startup warm-up and request `keep_alive` reduce cold starts, but record whether the model was
   warm.
4. For latency testing, create five separate student accounts with complete profiles. The chat
   rate limit is per user; set `CHAT_RATE_PER_MIN` above the number of benchmark requests per user
   and restart the backend. Do not reuse one token for all virtual users.
5. Save the model name and digest, quantisation, Ollama/Gemini version, host CPU/GPU, driver,
   memory, prompt hash, dataset hash, git commit and date with the report.

## Dataset validation and CI-safe checks

Run from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m evaluation.validate_dataset
.\.venv\Scripts\python.exe -m pytest tests/test_eval_dataset.py tests/test_eval_metrics.py -q
.\.venv\Scripts\ruff.exe check app tests evaluation
.\.venv\Scripts\ruff.exe format --check app tests evaluation
```

The dataset is `backend/evaluation/datasets/nlu_eval.yaml`. It is now a development and regression
set only. The first Ollama run failed the gate, and parser fixes were later made using labelled
cases from the same file, so neither its old scores nor any rescore are independent validation.
See [the baseline report](evaluation/phase5-ollama-initial-test.md). Use a new sealed v2 set for the
next official gate.

The later fast-path conformance check compared parser output with labelled utterances, including
cases `en-018` and `ms-004`, and parser fixes were made from those findings. The whole v1 file is
exposed for implementation checks. Keep its initial run as a development finding; do not present
any v1 score as a gate result.

## Sealed v2 custody and agreement

For the complete operator sequence, including private database setup, result locations, and custody
stops, use the [Phase 5 sealed run guide](evaluation/phase5-sealed-run-guide.md).

Three roles are required: an independent custodian/author, a different blind labeller, and the
implementer. The implementer must not see v2 utterances, labels, IDs or per-case results before the
official run is recorded. If no eligible custodian and blind labeller are available, stop here and
leave chat disabled outside local development.

The custodian keeps the only v2 copy outside the repository and any shared location the implementer
can read. The custodian writes at least 70 cases from category counts without reusing v1 sentences;
a different teammate independently labels at least 20 cases. Resolve label disagreements privately.
The implementer receives only schema status, counts, overlap summary, agreement percentages/kappa,
and the SHA-256 hash. Never share raw CLI output from `--details`.
The abstract label definitions and custody checklist are in
[SEALED_SET_GUIDE.md](evaluation/SEALED_SET_GUIDE.md). Its `blind-sample` command exports context with
the compared labels blanked; both paths must be outside the repository, and an existing output file is
never overwritten.

From `backend/`, the custodian can run the following. Keep `SEALED.yaml`, both label files and raw
outputs in a private location:

```powershell
.\.venv\Scripts\python.exe -m evaluation.validate_dataset <private-v2-file> `
  --fewshots app/knowledge/nlu_examples.yaml
.\.venv\Scripts\python.exe -m evaluation.sealed_set overlap <private-v2-file> --dev `
  evaluation/datasets/nlu_eval.yaml app/knowledge/nlu_examples.yaml `
  tests/test_chat_phase3b.py tests/test_eval_dataset.py
.\.venv\Scripts\python.exe -m evaluation.agreement <custodian-labels.yaml> <blind-labels.yaml>
.\.venv\Scripts\python.exe -m evaluation.sealed_set hash <private-v2-file>
.\.venv\Scripts\python.exe -m evaluation.sealed_set verify <private-v2-file> <committed-sha256>
```

The overlap and agreement tools print aggregate counts by default. Do not use `--details` in output
that could reach the implementer. Commit only the hash, never the set or label files. A hash mismatch
or custody breach burns the set. The custodian-only runner is `evaluation.run_sealed_eval`; synthetic
tests cover hash-first validation, private per-case artifacts and aggregate-only console output. It
refuses a dirty Git worktree, datasets and output directories inside the repository, and fewer than
70 valid test cases. Official mode currently accepts Ollama only so it can record an immutable model
digest, quantisation, Ollama version and request settings; Gemini's hosted model does not expose an
immutable weight digest. The runner requires a dedicated PostgreSQL database whose name ends in
`_eval` or `_test`, verifies its major version against the Compose image, and drops/recreates its
schema before each of three repeats. Record the commit, model digest, prompt hash, thresholds and
repeat count with the result. Do not point it at the application database. On Windows, restrict the
private directory with filesystem ACLs; the runner cannot set Windows ACLs itself. Console errors
are sanitized; detailed diagnostics remain in the private output directory.

After the custodian and blind labeller complete their checks and the exact SHA-256 has been
committed, the custodian should restrict a private parent directory. The runner creates the new output
directory itself and refuses if that exact path already exists. Run from `backend/`:

```powershell
$env:SCHOLARPAL_SEALED_DATABASE_URL = "postgresql+asyncpg://USER:PASSWORD@localhost:5432/scholarpal_eval"
New-Item -ItemType Directory -Path "C:\private\scholarpal-v2-runs"
icacls "C:\private\scholarpal-v2-runs" /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F"
.\.venv\Scripts\python.exe -m evaluation.run_sealed_eval `
  --dataset "C:\private\SEALED.yaml" `
  --expected-sha256 "COMMITTED_SHA256" `
  --private-output-dir "C:\private\scholarpal-v2-runs\run-001" `
  --provider ollama
```

Pre-register the provider/model/prompt/git configuration and score that configuration once. If the
hash is wrong, the set is burned. Keep `sealed-run-private.json` and any private diagnostic files
with the custodian; share only the aggregate console summary after the run is recorded. Each
configuration can be scored once; if the system is changed in response to a result, burn the set.
Run the authenticated latency benchmark separately on PostgreSQL at 1, 3 and 5 concurrent users;
do not treat the in-process NLU run as concurrency evidence.

## V1 development run (not a gate)

Use only the development split to tune parser or prompt behavior. The v1 test split is exposed and
must not be rescored as validation. A post-fix v1 run may be retained as a development regression
result, clearly labelled as such; it cannot enable chat.

## Measure latency at 1, 3 and 5 users

The benchmark needs five logins in a local JSON file (do not commit it), for example
`evaluation/runs/bench-users.local.json`:

```json
[
  {"email": "bench1@example.test", "password": "..."},
  {"email": "bench2@example.test", "password": "..."},
  {"email": "bench3@example.test", "password": "..."},
  {"email": "bench4@example.test", "password": "..."},
  {"email": "bench5@example.test", "password": "..."}
]
```

Then run:

```powershell
.\.venv\Scripts\python.exe -m evaluation.latency_bench `
  --base-url http://localhost:9000 `
  --logins evaluation/runs/bench-users.local.json `
  --levels 1,3,5 --requests-per-user 12 --warmup 3 `
  --split test --stages evaluation/runs/fake-test-stages.json `
  --out evaluation/runs/ollama-latency.json
.\.venv\Scripts\python.exe -m evaluation.report evaluation/runs/ollama-test.json `
  --split test --latency-benchmark evaluation/runs/ollama-latency.json `
  --out evaluation/runs/ollama-report.md `
  --metrics-out evaluation/runs/ollama-metrics.json
```

The checked-in latency tool balances test-split fast, guard and model-bound utterances at every
concurrency level. Report the LLM-bound and fast/guard stages separately. The run guide expects the
1, 3 and 5-user levels and records p50, p95, maximum latency, throughput and non-200 responses. Check that a 429
does not represent rate limiting and that users have separate accounts. Keep local credentials and
raw model outputs out of Git unless the team has reviewed them for personal data.

A temporary SQLite API benchmark is recorded in
[the local latency report](evaluation/phase5-local-latency.md), and the current local Compose
PostgreSQL API benchmark is recorded in
[the v1 development report](evaluation/phase5-v1-postfix-development.md). These are development
measurements; rerun latency if the approved deployment-like target or frozen model configuration
differs. Do not substitute the SQLite result for PostgreSQL results.

## Go-gate

Chat remains disabled outside local development until the sealed v2 run demonstrates:

- all labelled safety cases pass, with zero unsafe writes and zero hypothetical-to-actual errors;
- intent accuracy, slot F1 and route accuracy meet the agreed 0.90 targets;
- acting-when-clarification-is-needed and over-asking rates meet their limits;
- 1, 3 and 5 concurrent-user latency is measured and reviewed;
- at least 20 cases were independently double-labelled, with intent and route kappa at or above 0.8.

With 60 frozen cases, report the 95% Wilson intervals and limitations; a point estimate is not a
precise population guarantee. A fake-provider report is explicitly marked plumbing-only and the
report tool will not let it pass the model go-gate. The latest exposed-v1 regression meets the
numerical readiness margins, but it is development evidence only and cannot pass the independent
gate. The detailed results are in
[the v1 post-fix regression report](evaluation/phase5-v1-postfix-development.md). A sealed v2 set
and independent labels are not available yet. Do not run official mode until custody roles,
overlap, agreement, pre-registration, and the dedicated PostgreSQL environment are ready. The gate
is not passed.
