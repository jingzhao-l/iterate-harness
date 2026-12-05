"""Last-run summary for the iterate resume screen (TUI startup).

When the React TUI boots in a project with iterate history, the backend
reads ``.iterate/decision-log.jsonl`` and builds a compact summary of the
last finished loop (verdict, mode, rounds, findings) plus the last Esc
intervention — enough context for the user to decide whether to resume
via ``/iterate resume`` without re-reading the whole log.

All parsing is defensive: a missing or malformed log yields ``None``.
"""

from __future__ import annotations

from typing import Any

from .checkpoint import load_checkpoint
from .decision_log import (
    DecisionLogEntry,
    _timestamp_ms,
    findings_from_report,
    read_entries,
)

#: How many finding summaries to preview in the resume panel.
MAX_PREVIEW_FINDINGS = 3

_SEVERITY_KEYS = ("critical", "high", "medium", "low")


def _severity_label(value: Any) -> str:
    """Normalize a finding severity for counting and preview.

    Producers are not consistent about case (``HIGH`` / ``High`` / ``high``),
    and the checkpoint path used the raw value as a dict key, so an uppercase
    severity was silently dropped from every bucket. Lowercasing here makes
    the resume summary agree with the report path, which already lowercased
    for counting.
    """
    return str(value or "").strip().lower() or "?"


def summarize_last_run(project_root: str) -> dict[str, Any] | None:
    """Summarize the last iterate run; ``None`` when no history.

    The newest evidence wins: a checkpoint written *after* the last report
    belongs to a newer run that was interrupted/failed before writing its own
    report, so it must not be reported as the older finished run. When the
    checkpoint is older (or its timestamp is unreadable), the final ``report``
    entry wins as before. With no report at all the checkpoint is the
    interrupted-run fallback that ``/iterate resume`` continues from.
    """
    entries = read_entries(project_root)
    checkpoint = load_checkpoint(project_root)
    if not entries and checkpoint is None:
        return None

    report = _last_entry(entries, "report")
    checkpoint_summary = (
        _summarize_checkpoint(entries, checkpoint) if checkpoint is not None else None
    )
    if checkpoint_summary is not None and _checkpoint_is_newer(checkpoint or {}, report):
        summary = checkpoint_summary
    elif report is not None:
        summary = _summarize_report(entries, report)
    elif checkpoint_summary is not None:
        summary = checkpoint_summary
    else:
        return None

    # Carry the persisted deferred-architectural list so a resume prompt can
    # re-surface what was deliberately left unfixed (design §11.2.2).
    raw_deferred = (checkpoint or {}).get("deferred_architectural")
    if isinstance(raw_deferred, list):
        cleaned = [entry for entry in raw_deferred if isinstance(entry, dict)]
        if cleaned:
            summary["deferred_architectural"] = cleaned
    return summary


def _checkpoint_is_newer(
    checkpoint: dict[str, Any], report: DecisionLogEntry | None
) -> bool:
    """Return True when the checkpoint was written after the last report.

    Checkpoints store ``time.time()`` (epoch seconds); decision-log entries
    store ISO-8601. A missing/unparseable timestamp on either side keeps the
    historical behaviour (prefer the report) rather than guessing recency.
    """
    if report is None:
        return True
    report_ms = _timestamp_ms(report.timestamp)
    if report_ms is None:
        return False
    raw = checkpoint.get("timestamp")
    if isinstance(raw, bool) or raw is None:
        return False
    try:
        checkpoint_ms = int(float(raw) * 1000)
    except (TypeError, ValueError):
        return False
    return checkpoint_ms > report_ms


def _summarize_report(entries: list[DecisionLogEntry], report: DecisionLogEntry) -> dict[str, Any]:
    severity_counts = {key: 0 for key in _SEVERITY_KEYS}
    findings = _findings_of(report)
    for finding in findings:
        key = _severity_label(finding.get("severity"))
        if key in severity_counts:
            severity_counts[key] += 1

    max_round = max((entry.round for entry in entries), default=0)
    intervention = _last_intervention(entries)
    # The recovered finding list may be a trimmed/legacy slice (e.g. the
    # ``notableFindings`` top-N), so prefer an explicit count from the entry
    # or its nested ``summary`` when present, and only fall back to the length
    # of the recovered list.
    data = report.data if isinstance(report.data, dict) else {}
    summary = data.get("summary")
    total = data.get("totalFindings")
    if not isinstance(total, int) and isinstance(summary, dict):
        total = summary.get("totalFindings")
    if not isinstance(total, int):
        total = len(findings)
    return {
        "timestamp": report.timestamp,
        "mode": str(data.get("mode") or "dry-run"),
        "verdict": str(data.get("verdict") or "unknown"),
        "rounds": max(max_round, report.round),
        "totalFindings": total,
        "severity": severity_counts,
        "preview": [
            {
                "severity": _severity_label(f.get("severity")),
                "file": str(f.get("file") or "?"),
                "dimension": str(f.get("dimension") or "?"),
                "summary": str(f.get("summary") or "")[:120],
            }
            for f in findings[:MAX_PREVIEW_FINDINGS]
        ],
        "lastIntervention": intervention,
        "entryCount": len(entries),
    }


def _summarize_checkpoint(
    entries: list[DecisionLogEntry], checkpoint: dict[str, Any]
) -> dict[str, Any]:
    """Build an "interrupted" summary from the persisted checkpoint."""
    per_dimension = checkpoint.get("per_dimension")
    if not isinstance(per_dimension, dict):
        per_dimension = {}
    severity_counts = {key: 0 for key in _SEVERITY_KEYS}
    # Collect ALL findings first so severity counts cover the full history;
    # the preview is truncated independently (most recent N) afterwards.
    # The old loop stopped counting once the preview limit was reached, which
    # distorted severity distributions (e.g. 3 low then 2 critical → critical=0).
    all_findings: list[dict[str, Any]] = []
    for entry in reversed(entries):
        if entry.type != "review_result":
            continue
        for finding in _findings_of(entry):
            severity = _severity_label(finding.get("severity"))
            if severity in severity_counts:
                severity_counts[severity] += 1
            all_findings.append(finding)
    preview = [
        {
            "severity": _severity_label(f.get("severity")),
            "file": str(f.get("file") or "?"),
            "dimension": str(f.get("dimension") or "?"),
            "summary": str(f.get("summary") or "")[:120],
        }
        for f in all_findings[:MAX_PREVIEW_FINDINGS]
    ]
    return {
        "timestamp": str(checkpoint.get("timestamp") or ""),
        "mode": str(checkpoint.get("mode") or "dry-run"),
        "verdict": "interrupted",
        "rounds": _int_field(checkpoint, "round", 0),
        "totalFindings": _int_field(checkpoint, "total_findings", 0),
        "severity": severity_counts,
        "perDimension": {
            str(key): _int_value(value) for key, value in per_dimension.items()
        },
        "preview": preview,
        "lastIntervention": _last_intervention(entries),
        "entryCount": len(entries),
        "interrupted": True,
    }


def _int_field(checkpoint: dict[str, Any], key: str, default: int) -> int:
    """Safely coerce a checkpoint field to an int (legacy/historical shapes may
    store strings, floats, or entirely wrong types — the resume panel must
    degrade to a partial summary, never crash)."""
    value = checkpoint.get(key, default)
    return _int_value(value) if value is not None else default


def _int_value(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


def _last_entry(entries: list[DecisionLogEntry], entry_type: str) -> DecisionLogEntry | None:
    for entry in reversed(entries):
        if entry.type == entry_type:
            return entry
    return None


def _findings_of(entry: DecisionLogEntry) -> list[dict[str, Any]]:
    # Model-driven loops may record the full ``findings`` list or only a
    # trimmed/legacy slice (``topFindings`` / ``notableFindings`` / nested
    # ``summary``) — delegate to the shared consumer so the resume panel and
    # the WebUI last-run summary stay populated for every historical shape.
    return findings_from_report(entry.data if isinstance(entry.data, dict) else None)


def _last_intervention(entries: list[DecisionLogEntry]) -> dict[str, Any] | None:
    for entry in reversed(entries):
        if entry.type != "decision":
            continue
        data = entry.data if isinstance(entry.data, dict) else {}
        if data.get("kind") == "intervention":
            return {
                "timestamp": entry.timestamp,
                "round": entry.round,
                "action": str(data.get("action") or ""),
                "detail": str(data.get("detail") or ""),
            }
    return None


__all__ = ["MAX_PREVIEW_FINDINGS", "summarize_last_run"]
