"""Unit tests for Phase 11 artifact store, deterministic report generator, metrics, and SPSS CSV."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from ev_masre_core.reports.export_spss import SPSS_COLUMNS, export_research_csv, sanitize_csv_cell
from ev_masre_core.reports.generator import (
    assemble_report_document,
    render_json,
    render_markdown,
    render_pdf,
    render_report,
)
from ev_masre_core.reports.metrics import calculate_incident_metrics
from ev_masre_core.reports.storage import LocalArtifactStore, sanitize_download_filename


def test_local_artifact_store_security_and_integrity(tmp_path: Path) -> None:
    store = LocalArtifactStore(tmp_path, max_bytes=2048)
    ws_id = uuid4()
    rep_id = uuid4()

    stored = store.write_bytes(
        workspace_id=ws_id, report_id=rep_id, extension="pdf", data=b"%PDF-1.4\ntest"
    )
    assert stored.size_bytes == 13
    assert len(stored.sha256) == 64

    assert store.read_verified(
        storage_key=stored.storage_key, expected_sha256=stored.sha256
    ).startswith(b"%PDF-1.4")

    with pytest.raises(ValueError, match="integrity"):
        store.read_verified(storage_key=stored.storage_key, expected_sha256="0" * 64)

    # Path traversal and invalid extension rejected.
    with pytest.raises(ValueError, match="Invalid"):
        store.read_verified(storage_key="../secret.txt")
    with pytest.raises(ValueError, match="Unsupported"):
        store.write_bytes(workspace_id=ws_id, report_id=rep_id, extension="exe", data=b"x")
    with pytest.raises(ValueError, match="maximum"):
        store.write_bytes(workspace_id=ws_id, report_id=rep_id, extension="json", data=b"x" * 4096)

    assert store.delete(storage_key=stored.storage_key) is True
    assert store.delete(storage_key=stored.storage_key) is False
    with pytest.raises(FileNotFoundError):
        store.read_verified(storage_key=stored.storage_key)

    assert sanitize_download_filename("../../evil name!.pdf", extension="pdf").endswith(".pdf")
    assert "/" not in sanitize_download_filename("../../evil/name", extension="json")
    assert sanitize_download_filename("file", extension="exe").endswith(".bin")


def test_report_generator_redaction_incomplete_and_formats() -> None:
    doc = assemble_report_document(
        report_id="rep-1",
        incident={
            "id": "inc-1",
            "title": "API latency spike",
            "symptom_summary": "Alert with password=supersecret api_key=sk-1234",
            "severity": "high",
            "status": "open",
            "service_names": ["checkout-api"],
        },
        evidence=[{"summary": "bearer=jwt-raw", "api_token": "secret-val"}],
        include_evidence=True,
        include_audit=False,
    )
    assert "supersecret" not in str(doc)
    assert "sk-1234" not in str(doc)
    assert "secret-val" not in str(doc)
    assert doc["completeness"]["has_investigation"] is False
    assert doc["audit_events"] == []

    md_bytes = render_markdown(doc)
    assert b"EV-MASRE Incident Report" in md_bytes
    json_bytes = render_json(doc)
    assert b'"schema_version": "1.0"' in json_bytes
    pdf_bytes = render_pdf(doc)
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert pdf_bytes.rstrip().endswith(b"%%EOF")

    raw, media, ext = render_report(doc, fmt="pdf")
    assert raw.startswith(b"%PDF-1.4") and media == "application/pdf" and ext == "pdf"
    assert render_report(doc, fmt="json")[2] == "json"
    assert render_report(doc, fmt="markdown")[2] == "md"
    with pytest.raises(ValueError, match="Unsupported"):
        render_report(doc, fmt="docx")


def test_metrics_and_spss_csv_export() -> None:
    now = datetime.now(tz=UTC)
    metrics = calculate_incident_metrics(
        detected_at=now - timedelta(seconds=120),
        resolved_at=now,
        investigation_duration_ms=6490.0,
        token_usage={"input_tokens": 1000, "output_tokens": 250, "total_tokens": 1250},
        approval_requested_at=now - timedelta(seconds=60),
        approval_decided_at=now - timedelta(seconds=15),
        measurement_source="fixture",
    )
    assert metrics.detection_to_resolution_ms == 120000.0
    assert metrics.ai_workflow_latency_ms == 6490.0
    assert metrics.approval_wait_ms == 45000.0
    assert metrics.total_tokens == 1250
    assert metrics.measurement_source == "fixture"

    # Missing values remain None — never zero!
    empty_metrics = calculate_incident_metrics(
        detected_at=None,
        resolved_at=None,
        investigation_duration_ms=None,
        token_usage=None,
    )
    assert empty_metrics.detection_to_resolution_ms is None
    assert empty_metrics.ai_workflow_latency_ms is None
    assert empty_metrics.total_tokens is None

    # Formula injection neutralized.
    assert sanitize_csv_cell("=CMD|' /C calc'!A0").startswith("'")
    assert sanitize_csv_cell("+1+1").startswith("'")
    assert sanitize_csv_cell("@SUM(A1)").startswith("'")
    assert sanitize_csv_cell(None) == ""

    csv_text = export_research_csv(
        [
            {
                "experiment_id": "exp-1",
                "run_id": "r-2",
                "system_type": "multi_agent",
                "predicted_label": "=HYPERLINK('evil')",
                "input_tokens": None,
            },
            {
                "experiment_id": "exp-1",
                "run_id": "r-1",
                "system_type": "single_agent",
                "input_tokens": 500,
            },
        ]
    )
    parsed = list(csv.reader(io.StringIO(csv_text)))
    assert tuple(parsed[0]) == SPSS_COLUMNS
    assert parsed[1][1] == "r-1"
    assert parsed[2][1] == "r-2"
    pred_idx = SPSS_COLUMNS.index("predicted_label")
    assert parsed[2][pred_idx].startswith("'")
    tok_idx = SPSS_COLUMNS.index("input_tokens")
    assert parsed[2][tok_idx] == ""
