# Research Data Dictionary & SPSS Export (Phase 11)

## Format & Safety
- **Encoding:** UTF-8 CSV, LF line endings, one row per experimental run / investigation.
- **Missing values:** Preserved as empty strings (`""`), never coerced to `0`.
- **Formula injection protection:** Leading `=`, `+`, `-`, `@`, `\t`, `\r` are prefixed with `'`.
- **No fabricated rows:** Export includes only executed and measured runs.

## Variables (`SPSS_COLUMNS`)

| Variable | Type | Measure | Notes |
| --- | --- | --- | --- |
| `experiment_id`, `run_id`, `incident_id`, `scenario_id` | String | Nominal | Identifiers |
| `system_type` | String | Nominal | `single_agent` or `multi_agent` |
| `dataset_source` | String | Nominal | `fixture`, `synthetic`, `sandbox`, or `live` |
| `execution_mode` | String | Nominal | Execution mode tag |
| `ground_truth_available` | Boolean | Nominal | Whether an independent ground-truth label exists |
| `ground_truth_label`, `predicted_label` | String | Nominal | Labels (blank when unavailable) |
| `diagnosis_correct` | Boolean | Nominal | Evaluated only when `ground_truth_available=true` |
| `evidence_correctness`, `evidence_grounding_rate` | Numeric | Scale | Ratio `[0.0, 1.0]` |
| `investigation_latency_ms`, `ai_workflow_latency_ms`, `verification_latency_ms`, `report_generation_latency_ms`, `approval_wait_ms` | Numeric | Scale | Milliseconds; approval wait excluded from AI latency |
| `input_tokens`, `output_tokens`, `total_tokens` | Numeric | Scale | Actual provider-reported counts only |
| `investigation_success`, `remediation_attempted`, `remediation_success`, `recovery_verified` | Boolean | Nominal | Actual recorded outcomes |
| `report_completeness` | Numeric | Scale | Completeness metric |
| `model_version`, `configuration_version` | String | Nominal | Reproducibility metadata |
| `started_at`, `completed_at` | ISO-8601 UTC | Scale | Authoritative timestamps |

## Importing into SPSS
Use **File → Import Data → CSV Data**, select UTF-8 encoding, header row = Yes, empty cells = system-missing, and assign Nominal/Scale measures per the table above.

