# University Demonstration & Research Export Guide (Phase 12 — Task 11)

## Controlled Demonstration Scenarios (Clearly Labeled Synthetic/Mock)
1. **Service Failure Investigation:** Synthetic incident → evidence → deterministic AI fixture → human approval → test-only executor → verified recovery → PDF/JSON/Markdown report → read-only audit trail.
2. **Evidence Uncertainty:** Empty/stale telemetry → `INCONCLUSIVE` outcome → zero fabricated diagnosis → remediation blocked.
3. **Safety Enforcement:** Explicit-deny policy or non-allowlisted action (`bash -c`, `delete_database`) → denied with audit event → zero execution.
4. **Operational Reporting:** Async `POST /api/v1/reports` (`202`) → `GET /download` verified PDF/JSON/Markdown → `DELETE` preserves incident & audit history.
5. **Research Data Export:** `ev_masre_core.reports.export_spss.export_research_csv()` exports UTF-8 CSV using canonical `SPSS_COLUMNS` (supporting `single_agent` vs. `multi_agent`), preserving missing values as `""` and neutralizing formula injection.

*No formal Single-Agent vs. Multi-Agent comparative experiments, accuracy scores, or p-values have been fabricated.*

