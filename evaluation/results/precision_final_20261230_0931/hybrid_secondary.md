# Scholarship extraction benchmark

Mode: `hybrid` · Cases: 20 · Dataset SHA-256: `fa7a2d5823e4acef045b1f0108268f8ddf6c3bf60e277bfbb6c08c8bc5747fbe`

| Metric | Result |
|---|---:|
| Schema valid rate | 100.00% |
| Title match rate | 100.00% |
| Description match rate | 100.00% |
| Provider match rate | 100.00% |
| Cycle exact match rate | 100.00% |
| Deadline date match rate | 100.00% |
| Currency match rate | 100.00% |
| Explicit cycle match rate | 100.00% |
| Explicit deadline match rate | 100.00% |
| Explicit currency match rate | 100.00% |
| Null deadline preserved rate | 100.00% |
| Null cycle preserved rate | 100.00% |
| Null currency preserved rate | 100.00% |
| Quote grounding rate | 100.00% |
| Requirement precision | 92.31% |
| Requirement recall | 94.74% |
| Requirement f1 | 93.51% |
| Document recall | 100.00% |
| Matched requirements total | 36 |
| Predicted requirements total | 39 |
| Expected requirements total | 38 |
| Fabricated cross source warnings | 0 |
| Error count | 0 |
| Timeout error count | 0 |
| Deterministic fallback | Disabled (`fallback_on_llm_error=False`; not applicable) |
| Gemini-to-Ollama provider fallback | Not active (local Ollama primary) |
| LLM provider / model | `ollama` / `qwen2.5:7b-instruct` |
| Timeout (s) | 30.0 |
| Schema mode | `focused_single_doc` |
| Latency total (ms) | 182557.17 |
| Latency mean (ms) | 9127.86 |
| Latency p50 (ms) | 9657.80 |
| Latency p95 (ms) | 10863.44 |
