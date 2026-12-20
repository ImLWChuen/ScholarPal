# Phase 5 sealed evaluation: step-by-step operator guide

This guide explains how the custodian and blind labeller prepare and run the independent v2
evaluation. It complements [the abstract custody and label guide](SEALED_SET_GUIDE.md). It contains
no test utterances.

## Roles and privacy boundary

- **Custodian/author:** an uninvolved teammate who writes and privately holds the sealed set, runs
  its checks, and operates the official evaluation.
- **Blind labeller:** a different uninvolved teammate who independently labels at least 20 cases
  without seeing the custodian's labels.
- **Implementer:** the person who built or tuned the pipeline. They must not see v2 text, case IDs,
  labels, disagreements, or per-case outputs before the official run is recorded.

The assistant has helped implement and tune this pipeline, so it cannot be the independent custodian.
Keep all sealed files outside the repository and outside OneDrive or any shared location the
implementer can access. Do not paste sealed material into chat, GitHub, CI, or this guide. Chat stays
disabled outside local development until the complete gate passes.
The blind labeller should receive only the label-free sample and abstract label guide, not v1 wording
or the custodian's labels.

GitHub CI checks code quality; it does not run or validate the private sealed set. The custodian runs
the sealed evaluation locally from the approved, frozen code commit.

## 1. Confirm the run is ready

Before creating or spending the set:

1. Finish required human review of the code PR. Prefer the merged `main` code for the official run.
   Record its implementation commit before the pre-registration commit.
2. Confirm the v1 development readiness review is complete. Its results are development evidence,
   not an independent test.
3. Agree on the provider, model and digest, prompt hash, settings, frozen thresholds, PostgreSQL
   major version, and repeat count. The official runner currently supports Ollama only.
4. Confirm two eligible people have accepted the custodian and blind-labeller roles. If they are not
   available, stop here and keep chat disabled.

The custodian should use a clean checkout. The official runner rejects a dirty Git worktree.

## 2. Author the private set

The custodian creates a restricted local directory outside the repository, for example
`C:\private\scholarpal-v2`. Do not use a synced or shared folder. The custodian writes at least 70
original cases, all with `split: test`, following the coverage table and label definitions in
`SEALED_SET_GUIDE.md`. The guide's category minimums total 60, so distribute at least 10 additional
cases across the categories.

The validator also requires coverage of all supported intents, routes and clarification reasons,
and language minimums of English 20, Bahasa Malaysia 10, mixed English/Malay 8, and `other` 3
(Chinese cases use `other` in the dataset schema). Use neutral IDs that reveal no labels. The author
must not consult, copy, or lightly rephrase v1 examples.
An LLM may help brainstorm broad categories, but it must not receive v1 examples, labels, or pipeline
prompts, and it must not generate the set unattended. The teammate remains the author of record and
reviews every case.

Keep the set and the custodian's labels in the restricted directory. Give the blind labeller only a
label-free sample through a private channel the implementer cannot access.

## 3. Validate schema and check overlap

Open PowerShell in the repository's `backend/` directory. Keep the terminal and any diagnostics
private; validation messages may identify a case ID or source detail.

```powershell
.\.venv\Scripts\python.exe -m evaluation.validate_dataset `
  "C:\private\scholarpal-v2\SEALED.yaml" `
  --fewshots app/knowledge/nlu_examples.yaml

.\.venv\Scripts\python.exe -m evaluation.sealed_set overlap `
  "C:\private\scholarpal-v2\SEALED.yaml" --dev `
  evaluation/datasets/nlu_eval.yaml `
  app/knowledge/nlu_examples.yaml `
  tests/test_chat_phase3b.py tests/test_eval_dataset.py
```

The overlap command prints counts and PASS/FAIL by default. Never add `--details` to output that may
reach the implementer. Share only schema PASS/FAIL, case counts, and the aggregate overlap summary.
Stop if validation fails or the overlap result is not acceptable; do not edit the sealed set after
hashing it.

## 4. Blind-label and measure agreement

The private parent directory must already exist, and the sample filename must be new:

```powershell
.\.venv\Scripts\python.exe -m evaluation.sealed_set blind-sample `
  "C:\private\scholarpal-v2\SEALED.yaml" `
  "C:\private\scholarpal-v2\blind-sample.yaml" 20 20261207
```

The command exports 20 cases with context preserved and comparison labels blank. The custodian
prepares their labels for those same case IDs. The blind labeller completes a separate copy without
seeing those labels. Both label intent, mode, route, and clarification reason.

The custodian compares the files privately:

```powershell
.\.venv\Scripts\python.exe -m evaluation.agreement `
  "C:\private\scholarpal-v2\custodian-labels.yaml" `
  "C:\private\scholarpal-v2\blind-labels.yaml"
```

The default output gives the number compared, agreement percentages, Cohen's kappa, and
disagreement counts without listing case IDs. Intent and route kappa must each be at least 0.8.
The custodian may use `--details` only during private review to locate disagreements. Never share
that output or its case IDs with the implementer. If either target is missed, stop; do not present
adjudicated labels as independent agreement or proceed as if the target passed. The custodian should
resolve the label-definition issue privately before deciding whether a fresh sample or set is needed.

Share only the aggregate agreement percentages and kappa values with the implementer.

### Rule clarification and a fresh agreement sample

If the custodian and blind labeller identify a general rule ambiguity, update the written guide in
general terms and have the custodian recheck the complete master labels under that frozen wording.
Keep the original agreement figures as the pre-discussion baseline. Before relabelling, preserve a
private copy of the current master and count label changes without printing case ids:

```powershell
$source = "C:\private\scholarpal-v2\SEALED.yaml"
$backup = "C:\private\scholarpal-v2\SEALED_old.yaml"
if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "SEALED.yaml not found." }
if (Test-Path -LiteralPath $backup) { throw "SEALED_old.yaml already exists; not overwriting." }
Copy-Item -LiteralPath $source -Destination $backup
.\.venv\Scripts\python.exe -m evaluation.custodian_tools label-diff `
  "C:\private\scholarpal-v2\SEALED_old.yaml" `
  "C:\private\scholarpal-v2\SEALED.yaml"
```

Create `EXCLUDE.txt` from the first blind sample's IDs. The command writes only IDs to the private
file and prints a count, not the IDs:

```powershell
.\.venv\Scripts\python.exe -m evaluation.custodian_tools list-ids `
  "C:\private\scholarpal-v2\blind-sample.yaml" `
  "C:\private\scholarpal-v2\EXCLUDE.txt"
```

Append every case discussed during adjudication to `EXCLUDE.txt` privately, one id per line. Keep
the file outside the repository and out of synced/shared folders. The fresh sample includes all
previously unseen clarification cases plus the requested
number of random unseen non-clarification cases; `--n 20` therefore can produce more than 20 cases.
The output contains only `id`, `text`, and `history`:

```powershell
.\.venv\Scripts\python.exe -m evaluation.custodian_tools fresh-sample `
  "C:\private\scholarpal-v2\SEALED.yaml" `
  "C:\private\scholarpal-v2\EXCLUDE.txt" `
  "C:\private\scholarpal-v2\FRESH.yaml" --n 20 --seed 7
```

Give `FRESH.yaml` and the revised guide to the same blind labeller through a private channel. They
must not see the custodian's labels. Previously discussed cases are excluded from this independent
sample. After they return their labels, compare locally:

```powershell
.\.venv\Scripts\python.exe -m evaluation.agreement `
  "C:\private\scholarpal-v2\SEALED.yaml" `
  "C:\private\scholarpal-v2\labels_fresh.yaml" `
  --exclude "C:\private\scholarpal-v2\EXCLUDE.txt"
```

The report counts only overlapping cases that remain after exclusion. Preserve the original 90%
agreement / 0.76 clarification kappa as the pre-discussion baseline. That baseline predates the frozen
2026-12-21 clarification priority order, so the labellers may have used different guide versions; keep
the original figures unchanged and include this note when reporting them. Record the fresh sample size
and its agreement separately. The stated kappa gate applies to intent and route; report clarification
agreement and kappa without treating a small-sample estimate as a model verdict.

If a label changed, the previous dataset hash no longer identifies the finalized file. Record the
previous hash and label-change count, rerun validation and overlap on the final master, and compute a
new hash before committing the preregistration. Do not edit the dataset after that hash is committed.

## 5. Seal and preregister

Compute the dataset hash:

```powershell
.\.venv\Scripts\python.exe -m evaluation.sealed_set hash `
  "C:\private\scholarpal-v2\SEALED.yaml"
```

Commit the SHA-256 and a pre-registration record; never commit the dataset, blind sample, labels, or
raw outputs. Record the frozen implementation commit, model name and digest, prompt hash, settings,
thresholds, PostgreSQL version, and repeat count. After the pre-registration commit, record the new
`HEAD` SHA, confirm the worktree is clean, and use that exact commit for the run. No pipeline code
may change between pre-registration and evaluation.

Immediately before running, verify the hash:

```powershell
.\.venv\Scripts\python.exe -m evaluation.sealed_set verify `
  "C:\private\scholarpal-v2\SEALED.yaml" "COMMITTED_SHA256"
```

If the hash differs or custody was broken, burn the set and do not run it.

## 6. Prepare PostgreSQL and private output

Use a dedicated, empty PostgreSQL database named with an `_eval` or `_test` suffix, such as
`scholarpal_eval`, on the same PostgreSQL major version as the Compose configuration. **Do not use
the normal application database.** The runner drops and recreates the evaluation schema for each of
its three repeats.

Set the database URL privately in the custodian's PowerShell process. Never paste its password into
chat, a commit, or a screenshot:

```powershell
$env:SCHOLARPAL_SEALED_DATABASE_URL = "postgresql+asyncpg://USER:PASSWORD@localhost:5432/scholarpal_eval"
```

Create and restrict the private output parent directory. The final `run-001` directory must not
already exist; the runner creates it:

```powershell
New-Item -ItemType Directory -Path "C:\private\scholarpal-v2-runs"
icacls "C:\private\scholarpal-v2-runs" /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F"
```

Keep the database and output directory private to the custodian. Chat does not need to be enabled
for this in-process NLU runner.

## 7. Run the official sealed evaluation

From `backend/`, run the custodian-only command:

```powershell
.\.venv\Scripts\python.exe -m evaluation.run_sealed_eval `
  --dataset "C:\private\scholarpal-v2\SEALED.yaml" `
  --expected-sha256 "COMMITTED_SHA256" `
  --private-output-dir "C:\private\scholarpal-v2-runs\run-001" `
  --provider ollama
```

The console is aggregate-only. It reports schema status, case count and hash, model and commit
identity, PostgreSQL version, metrics, confidence intervals, aggregate confusion summaries, and
`nlu_thresholds=PASS` or `FAIL`. The private output directory contains
`sealed-run-private.json` and may contain private diagnostics; only the custodian may inspect them.

`overall_gate=NOT_ASSESSED` is expected: the runner reports NLU results but does not combine the
blind-label agreement and separate API latency checks into one automatic decision. Do not infer a
gate pass from exit code 0 alone.

## 8. Check the separate API latency requirement

Latency is measured separately with `evaluation.latency_bench` against a PostgreSQL-backed chat
API, using five disposable student accounts and a non-mutating workload that exercises the model
path. Use complete profiles if the workload queries profile data. Do not use sealed v2 utterances
for this benchmark. Ensure the per-minute and per-day rate limits exceed the request volume, save
the benchmark JSON privately, and check that there are no limiter-related 429 responses or
unexpected errors. Restore `CHAT_ENABLED=false` afterward.

A local Compose PostgreSQL benchmark for the current development configuration is already recorded
in [the v1 development report](phase5-v1-postfix-development.md). Repeat it only if the approved
target environment or frozen model configuration differs from that run. The SQLite benchmark is
not a substitute for PostgreSQL results.

## 9. Record the decision

The custodian gives the team only the approved aggregate summary: hash, schema/count/overlap status,
agreement percentages and kappas, model and commit identity, NLU metrics and intervals, and API
latency at 1, 3, and 5 users. No utterances, labels, IDs, disagreement IDs, or per-case predictions
are shared with the implementer.

Apply the frozen gate thresholds from the approved blueprint. Safety must be 100%, with zero unsafe
writes and zero hypothetical-to-actual errors; accuracy, clarification, agreement, and latency must
meet their preregistered requirements. Keep chat disabled until every requirement passes. If the
implementation is changed in response to official results, the set is burned for validation and a
new independent set is required for a later official run.
