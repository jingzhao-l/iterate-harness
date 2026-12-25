"""Failure-recovery checkpoint for the iterate loop.

The engine persists a compact checkpoint every time a new convergence
aggregate (round boundary) lands — see ``ReviewProgressEvent``. The file
``.iterate/checkpoint.json`` records the last *successful* convergence
point (round, per-dimension counts, tokens, cost) so that after a model /
network failure the run can be resumed from there via ``/iterate resume``
instead of restarting from scratch.

Design rules:

- The checkpoint only ever advances: it is overwritten with newer state,
  never merged or rolled back.
- Writes are atomic (temp file + ``os.replace``) so a crash mid-write can
  never corrupt the previous checkpoint.
- Reads are defensive: a missing / malformed file yields ``None``.
- ``last_state.summarize_last_run`` reports whichever is newer: a checkpoint
  written after the last ``report`` entry is an interrupted run, while an
  older checkpoint is the fallback only when no report exists.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

#: Subdirectory (mirrors ``decision_log.LOG_DIR``).
CHECKPOINT_DIR = ".iterate"
#: Checkpoint file name.
CHECKPOINT_FILE = "checkpoint.json"


def resolve_checkpoint_path(project_root: str | Path) -> Path:
    """Resolve the checkpoint file path **without creating** ``.iterate``.

    Read-only inspectors (the sessions workbench, doctor, WebUI checkpoint
    view) must be able to locate the checkpoint without materialising a
    ``.iterate/`` directory in a project that was merely inspected.
    """
    return Path(project_root) / CHECKPOINT_DIR / CHECKPOINT_FILE


def checkpoint_path(project_root: str | Path) -> Path:
    """Resolve the checkpoint file path, creating the directory if needed."""
    directory = Path(project_root) / CHECKPOINT_DIR
    directory.mkdir(parents=True, exist_ok=True)
    return directory / CHECKPOINT_FILE


def save_checkpoint(
    project_root: str | Path,
    *,
    round: int,
    new_findings: int,
    total_findings: int,
    per_dimension: dict[str, int],
    converged: bool,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float,
    mode: str,
    deferred_architectural: list[dict[str, Any]] | None = None,
) -> Path | None:
    """Persist the latest convergence state atomically.

    Returns the checkpoint file path, or ``None`` when the write
    fails (the loop must not abort on a failed checkpoint)."""
    try:
        target = checkpoint_path(project_root)
    except OSError as exc:
        log.warning("iterate checkpoint dir creation failed: %s", exc)
        return None
    payload = {
        "round": round,
        "new_findings": new_findings,
        "total_findings": total_findings,
        "per_dimension": dict(per_dimension),
        "converged": converged,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": cost_usd,
        "mode": mode,
        "timestamp": time.time(),
        "deferred_architectural": list(deferred_architectural or []),
    }
    # Process-unique temp name (mkstemp) avoids concurrent writers using the
    # same ".json.tmp" and tearing each other's partial write; os.replace
    # keeps the swap atomic.
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=target.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        os.replace(tmp_name, target)
    except OSError as exc:
        log.warning("iterate checkpoint write failed: %s", exc)
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError as exc2:
            log.debug("Could not remove failed checkpoint temp file %s: %s", tmp_name, exc2)
        return None
    return target


def load_checkpoint(project_root: str | Path) -> dict[str, Any] | None:
    """Load the last checkpoint, or ``None`` when missing / malformed.

    Reads directly instead of an ``exists()``-then-read race, treats any
    non-regular entry (directory, FIFO, dangling symlink) as missing, and
    catches ``UnicodeDecodeError`` so a checkpoint truncated mid-multibyte
    sequence cannot crash ``summarize_last_run`` / ``/iterate resume``.
    """
    path = resolve_checkpoint_path(project_root)
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        parsed = json.loads(content)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    return parsed


def clear_checkpoint(project_root: str | Path) -> None:
    """Remove the checkpoint (used when a fresh run starts)."""
    path = Path(project_root) / CHECKPOINT_DIR / CHECKPOINT_FILE
    try:
        if path.exists():
            path.unlink()
    except OSError as exc:
        log.warning("iterate checkpoint clear failed: %s", exc)


__all__ = [
    "CHECKPOINT_DIR",
    "CHECKPOINT_FILE",
    "resolve_checkpoint_path",
    "checkpoint_path",
    "save_checkpoint",
    "load_checkpoint",
    "clear_checkpoint",
]
