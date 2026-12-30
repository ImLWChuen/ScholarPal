# Scholarship extraction benchmark

Mode: `hybrid` · Cases: 24 · Dataset SHA-256: `56f3b605d0d0ab1d30e47ef79493ec8b8385dac1d518ef5a6f2146b050954d08`

| Metric | Result |
|---|---:|
| Schema valid rate | 100.00% |
| Title match rate | 95.83% |
| Description match rate | 95.83% |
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
| Requirement precision | 95.65% |
| Requirement recall | 91.67% |
| Requirement f1 | 93.62% |
| Document recall | 100.00% |
| Matched requirements total | 22 |
| Predicted requirements total | 23 |
| Expected requirements total | 24 |
| Fabricated cross source warnings | 0 |
| Error count | 0 |
| Timeout error count | 0 |
| Deterministic fallback | Disabled (`fallback_on_llm_error=False`; not applicable) |
| Gemini-to-Ollama provider fallback | Not active (local Ollama primary) |
| LLM provider / model | `ollama` / `qwen2.5:7b-instruct` |
| Timeout (s) | 30.0 |
| Schema mode | `focused_single_doc` |
| Latency total (ms) | 175718.76 |
| Latency mean (ms) | 7321.62 |
| Latency p50 (ms) | 6946.96 |
| Latency p95 (ms) | 9186.67 |
