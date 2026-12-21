# ML Integration Readiness (Phase 12 — Task 5)

**Status:** **PENDING** (no trained model artifacts present locally in `Backend/` or `AI/`).

Planned independent Core ML models:
- **ML-01A:** Isolation Forest — metric anomaly detection.
- **ML-01B:** TF-IDF + Logistic Regression — log anomaly classification.
- **ML-02:** Random Forest — diagnosis assistance.

## Required Integration Contract (When Artifacts Arrive)
1. Do not load untrusted serialized artifacts (prefer ONNX or checksum-verified signed bundles).
2. Declare model version, feature schema, preprocessing version, and output label mapping.
3. Preserve separation: ML inference informs deterministic detection/triage only — it never bypasses evidence verification, policy evaluation, or mandatory human approval.
4. No fabricated ML predictions may substitute for unavailable artifacts.

