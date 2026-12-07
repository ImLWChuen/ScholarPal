# Evidence verification benchmark

Cases: 66 · Dataset SHA-256: `623ae08c6c101df856ba867049b368555739a6b7e5b22818934dd69965548047`

Confusion matrix rows are gold labels and columns are predictions.

| Provider | Accuracy | Macro F1 | Weighted F1 | False support | Locator | p95 ms | Est. USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| deterministic_only | 68.2% | 0.683 | 0.683 | 0.0% | 100.0% | 1.82 | 0.000000 |
| ollama | 83.3% | 0.820 | 0.820 | 11.4% | 100.0% | 4962.33 | 0.000000 |

## deterministic_only

| Gold / Predicted | Supported | Contradicted | Unclear |
|---|---:|---:|---:|
| supported | 11 | 0 | 11 |
| contradicted | 0 | 12 | 10 |
| unclear | 0 | 0 | 22 |

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| supported | 1.000 | 0.500 | 0.667 | 22 |
| contradicted | 1.000 | 0.545 | 0.706 | 22 |
| unclear | 0.512 | 1.000 | 0.677 | 22 |

Layers: layer2_numeric 23, layer3_semantic 31, layer1_locator 12

### Classification failure sample

- ev-004 (dash_normalization): supported → unclear (layer3_semantic)
- ev-008 (alternative_thresholds): supported → unclear (layer3_semantic)
- ev-009 (bm_en_equivalent): supported → unclear (layer3_semantic)
- ev-010 (study_level): supported → unclear (layer3_semantic)
- ev-011 (stem_field): supported → unclear (layer3_semantic)
- ev-012 (state_of_origin): supported → unclear (layer3_semantic)
- ev-015 (nationality): supported → unclear (layer3_semantic)
- ev-017 (exact_threshold): supported → unclear (layer3_semantic)
- ev-018 (field_of_study): supported → unclear (layer3_semantic)
- ev-021 (study_level): supported → unclear (layer3_semantic)

## ollama

| Gold / Predicted | Supported | Contradicted | Unclear |
|---|---:|---:|---:|
| supported | 22 | 0 | 0 |
| contradicted | 1 | 21 | 0 |
| unclear | 4 | 6 | 12 |

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| supported | 0.815 | 1.000 | 0.898 | 22 |
| contradicted | 0.778 | 0.955 | 0.857 | 22 |
| unclear | 1.000 | 0.545 | 0.706 | 22 |

Layers: layer2_numeric 23, layer3_semantic 31, layer1_locator 12

### Classification failure sample

- ev-044 (stem_mismatch): contradicted → supported (layer3_semantic)
- ev-057 (subjective_criterion): unclear → supported (layer3_semantic)
- ev-058 (subjective_criterion): unclear → supported (layer3_semantic)
- ev-059 (missing_threshold): unclear → contradicted (layer3_semantic)
- ev-060 (missing_threshold): unclear → contradicted (layer3_semantic)
- ev-061 (missing_threshold): unclear → contradicted (layer3_semantic)
- ev-062 (missing_threshold): unclear → contradicted (layer3_semantic)
- ev-063 (subjective_criterion): unclear → supported (layer3_semantic)
- ev-064 (missing_threshold): unclear → contradicted (layer3_semantic)
- ev-065 (missing_threshold): unclear → contradicted (layer3_semantic)

Cloud cost uses illustrative token rates and excludes failed requests, service overhead, and retries. See the evaluation README.
