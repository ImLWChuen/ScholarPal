# Module 3 evaluation

These benchmarks evaluate scholarship extraction and the evidence shown to administrators. Each
record carries `split: "held_out"` and `is_historical_or_simulated: true`. The fixtures use
simulated scholarship text and, in some cases, real provider names to represent Malaysian
scholarship formats. Use the fixtures for benchmarking and keep them out of development examples and
provider prompts used for tuning. Treat results as measurements on this set of simulated cases.

| Dataset | Cases | Coverage |
|---|---:|---|
| [Evidence pairs](datasets/evidence_pairs_60.jsonl) | 66 | 22 supported, 22 contradicted and 22 unclear. English, Bahasa Melayu and mixed-language examples include quote normalization, threshold and comparator changes, programme scope, and missing or ambiguous excerpts. |
| [Extraction texts](datasets/extraction_texts_20.jsonl) | 24 | English, Bahasa Melayu and mixed-language source texts with independently specified expected fields, requirements and documents. Includes missing deadlines, cycles and currencies, and discretionary and ambiguous conditions. |

Both files are UTF-8 JSON Lines. The extraction runner maps the fixture field `coverage_details`
to the application schema's `coverage` field before validation. Example URLs use the reserved
`example.scholarpal.test` domain.

## Offline runs

Run from the repository root in PowerShell with the backend virtual environment installed.

```powershell
backend\.venv\Scripts\python.exe evaluation\run_evidence_benchmark.py --providers deterministic_only --output-dir evaluation\results --report-name evidence_benchmark_baseline
$module3MockOutput = Join-Path ([System.IO.Path]::GetTempPath()) 'scholarpal-module3-extraction'
backend\.venv\Scripts\python.exe evaluation\run_extraction_benchmark.py --mode mock_perfect --output-dir $module3MockOutput --report-name extraction_benchmark_baseline
```

The evidence baseline runs the excerpt locator and numeric precheck and emits `unclear` when
either layer defers. The mock extraction run replays the expected annotations and checks the scoring
pipeline. Its accuracy reflects the mock inputs. Both runners write a JSON report and a Markdown
summary with the dataset SHA-256. Default input paths resolve from the script location. Use
`--dataset` to select another JSONL file and `--limit` for a smoke run.

The evidence report gives a 3×3 confusion matrix with gold labels on rows and predictions on columns.
It includes precision, recall and F1 by class, accuracy, macro and weighted F1, false support among
actually contradicted or unclear cases, locator accuracy, layer counts, qualifier misses and latency.
Count any `fallback_unavailable` cases when interpreting results for a live provider.

The extraction report measures schema validity, scalar matches, null preservation, quote grounding,
requirement precision/recall/F1 and document-name recall. Requirement matching uses type, operator
and normalized value, and counts each prediction once. Grounding divides located quotes by all
predicted requirements, including requirements with missing quotes. Schema or provider failures
count as misses and contribute no predicted requirements or documents. Metrics with no eligible
cases are reported as zero. Latency includes each attempted case and percentiles use nearest rank.

## Live provider runs

Configure credentials in your local environment before running. Evidence verification accepts
`gemini_decision`, `gemini_flash_judge` (the `gemini_flash` application provider), `ollama`,
`local_nli`, `jev` and `deterministic_only`. Gemini uses `GEMINI_API_KEY` or `LLM_API_KEY`.
Ollama uses `OLLAMA_BASE_URL` and `OLLAMA_MODEL`. Local NLI uses locally installed optional
dependencies and cached model files. Jev is currently an adapter for the application's stub,
which can return `fallback_unavailable`.

```powershell
backend\.venv\Scripts\python.exe evaluation\run_evidence_benchmark.py --providers gemini_decision,gemini_flash_judge,ollama --report-name evidence_benchmark_live
backend\.venv\Scripts\python.exe evaluation\run_extraction_benchmark.py --mode live_llm --report-name extraction_benchmark_gemini
```

For Ollama-only extraction, start Ollama with the configured model and use a separate PowerShell
session. Set both Gemini keys to the application's placeholder to select the local fallback.

```powershell
$env:LLM_API_KEY = 'your-llm-api-key-here'
$env:GEMINI_API_KEY = 'your-llm-api-key-here'
$env:LLM_OLLAMA_FALLBACK_ENABLED = 'true'
$env:OLLAMA_BASE_URL = 'http://localhost:11434'
backend\.venv\Scripts\python.exe evaluation\run_extraction_benchmark.py --mode live_llm --report-name extraction_benchmark_ollama
```

Live extraction uses the application's `LLMClient.extract_structured` and
`StructuredScholarshipExtraction` schema. The fixture URL is provenance. The input is the saved
cleaned snapshot. Record the model and settings alongside any live report used for comparison.

Cost estimates use roughly four characters per token, a per-call allowance for prompts and response
formatting, and illustrative input/output rates in USD per million tokens of 1.00/1.00 for Gemini
Decision and 0.30/2.50 for Gemini Flash. These estimates count successful semantic calls only.
Local and deterministic providers have zero estimated API cost. Jev reports cost as unavailable.
