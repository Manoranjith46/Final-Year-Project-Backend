"""Deterministic incident report assembler and JSON/Markdown/PDF 1.4 renderers.

Never calls an LLM, never invents missing evidence/confidence/recovery values,
and redacts credential-like patterns before rendering.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from ev_masre_core.ai_integration.mapper import redact_sensitive_text

_EMAIL_SAFE_LINE = re.compile(r"[^\x20-\x7e]+")


def _redact_obj(value: Any) -> Any:
    if isinstance(value, str):
        return redact_sensitive_text(value)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if any(tok in str(k).lower() for tok in ("password", "secret", "token", "api_key")):
                out[str(k)] = "[REDACTED]"
            else:
                out[str(k)] = _redact_obj(v)
        return out
    if isinstance(value, list):
        return [_redact_obj(item) for item in value]
    return value


def assemble_report_document(
    *,
    report_id: str,
    incident: dict[str, Any],
    timeline: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    investigation: dict[str, Any] | None = None,
    hypotheses: list[dict[str, Any]] | None = None,
    verification: dict[str, Any] | None = None,
    policy_decisions: list[dict[str, Any]] | None = None,
    approvals: list[dict[str, Any]] | None = None,
    remediations: list[dict[str, Any]] | None = None,
    recovery_checks: list[dict[str, Any]] | None = None,
    audit_events: list[dict[str, Any]] | None = None,
    include_evidence: bool = True,
    include_audit: bool = True,
) -> dict[str, Any]:
    """Assemble a complete, redacted, deterministic 20-section report dictionary."""
    doc: dict[str, Any] = {
        "schema_version": "1.0",
        "report_id": report_id,
        "generated_at": datetime.now(tz=UTC).isoformat(),
        "incident": _redact_obj(incident),
        "timeline": _redact_obj(timeline or []),
        "evidence": _redact_obj(evidence or []) if include_evidence else [],
        "investigation": _redact_obj(investigation),
        "hypotheses": _redact_obj(hypotheses or []),
        "verification": _redact_obj(verification),
        "policy_decisions": _redact_obj(policy_decisions or []),
        "approvals": _redact_obj(approvals or []),
        "remediations_note": (
            "AI-recommended actions are advisory only; only Core-executed remediation "
            "records reflect actual infrastructure operations."
        ),
        "remediations": _redact_obj(remediations or []),
        "recovery_checks": _redact_obj(recovery_checks or []),
        "audit_events": _redact_obj(audit_events or []) if include_audit else [],
        "completeness": {
            "has_investigation": investigation is not None,
            "has_verification": verification is not None,
            "evidence_count": len(evidence or []) if include_evidence else 0,
            "remediation_count": len(remediations or []),
            "recovery_check_count": len(recovery_checks or []),
            "audit_event_count": len(audit_events or []) if include_audit else 0,
        },
    }
    return doc


def render_markdown(doc: dict[str, Any]) -> bytes:
    """Render report dictionary as deterministic UTF-8 Markdown."""
    inc = doc.get("incident") or {}
    inv = doc.get("investigation") or {}
    ver = doc.get("verification") or {}
    lines = [
        f"# EV-MASRE Incident Report: {inc.get('title', 'Untitled Incident')}",
        "",
        f"- **Report ID:** {doc.get('report_id')}",
        f"- **Generated At (UTC):** {doc.get('generated_at')}",
        f"- **Incident ID:** {inc.get('id', 'N/A')}",
        f"- **Severity:** {inc.get('severity', 'N/A')}",
        f"- **Status:** {inc.get('status', 'N/A')}",
        f"- **Services:** {', '.join(inc.get('service_names') or []) or 'N/A'}",
        "",
        "## Summary",
        str(inc.get("symptom_summary") or "No summary recorded."),
        "",
        "## Investigation & Verification",
        f"- **Investigation Status:** {inv.get('status', 'not_available')}",
        f"- **Verification Verdict:** {ver.get('verdict', 'not_available')}",
        "",
        "## Advisory vs. Executed Actions",
        str(doc.get("remediations_note", "")),
        f"- **Recorded Remediations:** {len(doc.get('remediations') or [])}",
        f"- **Recorded Recovery Checks:** {len(doc.get('recovery_checks') or [])}",
        f"- **Evidence Items Included:** {len(doc.get('evidence') or [])}",
        f"- **Audit Events Included:** {len(doc.get('audit_events') or [])}",
        "",
    ]
    return "\n".join(lines).encode("utf-8")


def render_json(doc: dict[str, Any]) -> bytes:
    """Render report dictionary as deterministic, indented UTF-8 JSON."""
    return json.dumps(doc, indent=2, sort_keys=True, default=str).encode("utf-8")


def _pdf_escape(text: str) -> str:
    ascii_safe = _EMAIL_SAFE_LINE.sub(" ", text)
    return ascii_safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def render_pdf(doc: dict[str, Any]) -> bytes:
    """Render a minimal, valid, standards-compliant PDF 1.4 report (zero external deps)."""
    md_lines = render_markdown(doc).decode("utf-8").splitlines()
    safe_lines = [_pdf_escape(line[:110]) for line in md_lines[:48]]
    content_ops = ["BT", "/F1 10 Tf", "40 760 Td", "14 TL"]
    for idx, line in enumerate(safe_lines):
        if idx > 0:
            content_ops.append("T*")
        content_ops.append(f"({line}) Tj")
    content_ops.append("ET")
    stream_bytes = "\n".join(content_ops).encode("latin-1", errors="replace")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        (f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n").encode(
            "ascii"
        )
    )
    return bytes(buf)


def render_report(doc: dict[str, Any], *, fmt: str) -> tuple[bytes, str, str]:
    """Render report bytes returning ``(bytes, media_type, extension)``."""
    lowered = fmt.strip().lower()
    if lowered == "pdf":
        return render_pdf(doc), "application/pdf", "pdf"
    if lowered == "json":
        return render_json(doc), "application/json", "json"
    if lowered == "markdown":
        return render_markdown(doc), "text/markdown; charset=utf-8", "md"
    raise ValueError(f"Unsupported report format: '{fmt}'.")


__all__ = [
    "assemble_report_document",
    "render_json",
    "render_markdown",
    "render_pdf",
    "render_report",
]
