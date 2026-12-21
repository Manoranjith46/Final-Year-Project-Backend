r"""SPSS-compatible UTF-8 CSV research dataset exporter (no fabricated rows).

Neutralizes spreadsheet formula injection (leading ``=``, ``+``, ``-``, ``@``,
``\\t``, ``\\r``) and preserves empty strings for missing values instead of ``0``.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from typing import Any

SPSS_COLUMNS: tuple[str, ...] = (
    "experiment_id",
    "run_id",
    "incident_id",
    "scenario_id",
    "system_type",
    "dataset_source",
    "execution_mode",
    "ground_truth_available",
    "ground_truth_label",
    "predicted_label",
    "diagnosis_correct",
    "evidence_correctness",
    "evidence_grounding_rate",
    "investigation_latency_ms",
    "ai_workflow_latency_ms",
    "verification_latency_ms",
    "report_generation_latency_ms",
    "approval_wait_ms",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "investigation_success",
    "report_completeness",
    "remediation_attempted",
    "remediation_success",
    "recovery_verified",
    "model_version",
    "configuration_version",
    "started_at",
    "completed_at",
)

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: Any) -> str:
    """Serialize a cell value safely while neutralizing formula injection."""
    if value is None:
        return ""
    text = str(value)
    if text and text[0] in _FORMULA_PREFIXES:
        return f"'{text}"
    return text


def export_research_csv(rows: Iterable[dict[str, Any]]) -> str:
    """Render deterministic UTF-8 CSV with canonical headers and missing preservation."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(SPSS_COLUMNS)
    sorted_rows = sorted(
        rows,
        key=lambda r: (str(r.get("experiment_id", "")), str(r.get("run_id", ""))),
    )
    for row in sorted_rows:
        writer.writerow([sanitize_csv_cell(row.get(col)) for col in SPSS_COLUMNS])
    return buf.getvalue()


__all__ = ["SPSS_COLUMNS", "export_research_csv", "sanitize_csv_cell"]
