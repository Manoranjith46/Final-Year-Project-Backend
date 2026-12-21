# Phase 12 Reliability & Failure-Recovery Matrix (Task 9)

| Failure Scenario | Expected Behavior | Observed (Offline Tests) | Result |
| --- | --- | --- | --- |
| Missing/expired PG/Redis readiness | `/api/v1/system/readiness` returns `503` without secret leakage | Verified in `test_app_and_health.py` | **PASS** |
| Redis `XADD` failure during outbox dispatch | Row stays `pending` with backoff, then `failed` at max attempts | Verified in `test_phase7_workflows.py` | **PASS** |
| Expired worker job lease | Requeued until `max_attempts`, then moved to `dlq` | Verified in `test_phase7_workflows.py` | **PASS** |
| AI service HTTP timeout | Marked `ambiguous=True` (`CONNECTION_TIMEOUT`); no blind retry | Verified in `test_phase8_contracts_and_gateway.py` | **PASS** |
| Remediation timeout after dispatch | Marked `ExecutionStatus.UNCERTAIN`; never blindly retried | Verified in `test_phase10_remediation.py` | **PASS** |
| Missing/stale post-action telemetry | Recovery returns `INCONCLUSIVE`; incident escalated to `needs_attention` | Verified in `test_phase10_remediation.py` | **PASS** |
| Corrupted/missing report artifact | Download rejected (`409`/`404`); source incident/audit preserved | Verified in `test_phase11_reports_and_export.py` & `test_phase11_apis.py` | **PASS** |
| Live PG/Redis/Qdrant outage & restart | Requires live Docker container fault injection | **NOT RUN** (pending live infra test) | **NOT RUN** |

