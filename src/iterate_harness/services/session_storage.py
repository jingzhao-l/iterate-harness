"""Session persistence helpers."""

from __future__ import annotations

import json
import logging
import time
from hashlib import sha1
from pathlib import Path
from typing import Any
from uuid import uuid4

from iterate_harness.api.usage import UsageSnapshot
from iterate_harness.config.paths import resolve_sessions_dir
from iterate_harness.engine.messages import (
    ConversationMessage,
    ToolResultBlock,
    sanitize_conversation_messages,
)
from iterate_harness.utils.fs import atomic_write_text
from iterate_harness.utils.file_lock import exclusive_file_lock

log = logging.getLogger(__name__)


_PERSISTED_TOOL_METADATA_KEYS = (
    "permission_mode",
    "read_file_state",
    "invoked_skills",
    "async_agent_state",
    "async_agent_tasks",
    "recent_work_log",
    "recent_verified_work",
    "task_focus_state",
    "compact_checkpoints",
    "compact_last",
    # Iterate loop state (round history / convergence counters) so
    # `ih iterate resume` restores a mid-loop session truthfully.
    "iterate_state",
)


def _sanitize_metadata(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _sanitize_metadata(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_sanitize_metadata(item) for item in value]
    return str(value)


def _persistable_tool_metadata(tool_metadata: dict[str, object] | None) -> dict[str, Any]:
    if not isinstance(tool_metadata, dict):
        return {}
    payload: dict[str, Any] = {}
    for key in _PERSISTED_TOOL_METADATA_KEYS:
        if key in tool_metadata:
            payload[key] = _sanitize_metadata(tool_metadata[key])
    return payload


def resolve_project_session_dir(cwd: str | Path) -> Path:
    """Return the session directory for a project **without creating it**.

    Read paths (loading / listing snapshots, the sessions workbench, doctor)
    use this resolver so inspecting a project never creates
    ``~/.iterate-harness/data/sessions/<project>-<hash>`` as a side effect.
    """
    path = Path(cwd).resolve()
    digest = sha1(str(path).encode("utf-8")).hexdigest()[:12]
    return resolve_sessions_dir() / f"{path.name}-{digest}"


def get_project_session_dir(cwd: str | Path) -> Path:
    """Return the session directory for a project, creating it if needed."""
    session_dir = resolve_project_session_dir(cwd)
    session_dir.mkdir(parents=True, exist_ok=True)
    return session_dir


def _text_blocks_summary(content: Any) -> str:
    """Extract a short preview from one message's ``content`` field.

    Persisted content is normally a list of blocks, but legacy/hand-edited
    snapshots may carry a plain string, ``None``, or a dict; every shape is
    tolerated and never iterates over string characters / dict keys.
    """
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    texts = [
        block["text"]
        for block in content
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    ]
    return " ".join(texts).strip()


def _summary_from_messages(messages: Any) -> str:
    """First non-empty user message preview, tolerating malformed entries."""
    if not isinstance(messages, list):
        return ""
    for msg in messages:
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        summary = _text_blocks_summary(msg.get("content"))[:80]
        if summary:
            return summary
    return ""


def _coerce_summary(data: dict[str, Any]) -> str:
    """Stored summary when it is a string, else derive from message history."""
    raw = data.get("summary")
    summary = raw.strip() if isinstance(raw, str) else ""
    if summary:
        return summary
    return _summary_from_messages(data.get("messages"))


def _coerce_message_count(data: dict[str, Any]) -> int:
    """Use the actual message list length; fall back to a valid integer count."""
    messages = data.get("messages")
    if isinstance(messages, list):
        return len(messages)
    raw = data.get("message_count")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw if raw >= 0 else 0
    return 0


def _coerce_model(data: dict[str, Any]) -> str:
    raw = data.get("model")
    return raw if isinstance(raw, str) else ""


def save_session_snapshot(
    *,
    cwd: str | Path,
    model: str,
    system_prompt: str,
    messages: list[ConversationMessage],
    usage: UsageSnapshot,
    session_id: str | None = None,
    tool_metadata: dict[str, object] | None = None,
) -> Path:
    """Persist a session snapshot. Saves both by ID and as latest."""
    session_dir = get_project_session_dir(cwd)
    sid = session_id or uuid4().hex[:12]
    now = time.time()
    messages = sanitize_conversation_messages(messages)
    # Extract a summary from the first user message
    summary = ""
    for msg in messages:
        if msg.role == "user" and msg.text.strip():
            summary = msg.text.strip()[:80]
            break

    payload = {
        "session_id": sid,
        "cwd": str(Path(cwd).resolve()),
        "model": model,
        "system_prompt": system_prompt,
        "messages": [message.model_dump(mode="json") for message in messages],
        "usage": usage.model_dump(),
        "tool_metadata": _persistable_tool_metadata(tool_metadata),
        "created_at": now,
        "summary": summary,
        "message_count": len(messages),
    }
    data = json.dumps(payload, indent=2) + "\n"

    # Both the latest.json and session-{sid}.json writes must be consistent
    # for concurrent readers; holding a per-project lock keeps the pair
    # in sync when two processes save at the same instant.
    lock_path = session_dir / ".session_write.lock"
    with exclusive_file_lock(lock_path):
        # Save as latest
        latest_path = session_dir / "latest.json"
        atomic_write_text(latest_path, data)

        # Save by session ID
        session_path = session_dir / f"session-{sid}.json"
        atomic_write_text(session_path, data)

    return latest_path


def _sanitize_snapshot_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize persisted messages for forward compatibility.

    A snapshot whose ``messages`` field is present but not a list is corrupt
    (the workbench flags it as ``session_messages_invalid``): raise ``ValueError``
    so every loader degrades to ``None`` instead of handing a non-list to the
    resume path.
    """
    if not isinstance(payload, dict):
        raise ValueError("session snapshot root must be a JSON object")
    raw_messages = payload.get("messages", [])
    if not isinstance(raw_messages, list):
        raise ValueError("session snapshot messages must be a list")
    messages = sanitize_conversation_messages(
        [ConversationMessage.model_validate(item) for item in raw_messages]
    )
    payload = dict(payload)
    payload["messages"] = [message.model_dump(mode="json") for message in messages]
    payload["message_count"] = len(messages)
    return payload


def load_session_snapshot(cwd: str | Path) -> dict[str, Any] | None:
    """Load the most recent session snapshot for the project."""
    path = resolve_project_session_dir(cwd) / "latest.json"
    # Avoid a exists()-then-read TOCTOU race: if the file is deleted or
    # replaced by a symlink between the check and the read we would either
    # raise FileNotFoundError or read attacker-controlled data.  Catch the
    # race at the read boundary instead.
    try:
        raw = path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        return None
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        log.warning("Skipping unreadable session snapshot %s", path, exc_info=True)
        return None
    try:
        return _sanitize_snapshot_payload(payload)
    except (ValueError, TypeError, KeyError, AttributeError):
        # Corrupt message entries (wrong shape/types) must not crash a resume.
        # ``AttributeError``/``KeyError`` cover a top-level JSON array/scalar
        # and a payload whose keys are not what we wrote.
        log.warning("Skipping malformed session snapshot %s", path, exc_info=True)
        return None


def _coerce_mtime(value: object, fallback: float) -> float:
    """Normalize a persisted ``created_at`` value to a sortable epoch float.

    Corrupt/foreign session files may store a string or ``None``; sorting
    mixed types later raises ``TypeError``, so every value is coerced here.
    """
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return fallback
    if number != number or number in (float("inf"), float("-inf")):  # NaN / inf
        return fallback
    return number


def _session_mtime(path: Path) -> float:
    """Best-effort mtime; foreign/racing filesystems may fail ``stat``."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _session_row_from_data(
    data: dict[str, Any],
    path: Path,
    *,
    sid: str,
    summary_fallback: str = "",
) -> dict[str, Any]:
    summary = _coerce_summary(data) or summary_fallback
    return {
        "session_id": sid,
        "summary": summary,
        "message_count": _coerce_message_count(data),
        "model": _coerce_model(data),
        "created_at": _coerce_mtime(data.get("created_at"), _session_mtime(path)),
    }


def list_session_snapshots(cwd: str | Path, limit: int = 20) -> list[dict[str, Any]]:
    """List saved sessions for the project, newest first.

    Read-only: resolves the session directory without creating it and tolerates
    every malformed field shape (``messages`` not a list, non-string summary /
    session id, block content not a list) instead of raising ``TypeError`` /
    ``AttributeError`` on a foreign snapshot.
    """
    session_dir = resolve_project_session_dir(cwd)
    sessions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    # Named session files
    for path in sorted(session_dir.glob("session-*.json"), key=_session_mtime, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        fallback_id = path.stem.replace("session-", "")
        raw_sid = data.get("session_id", fallback_id)
        sid = raw_sid.strip() if isinstance(raw_sid, str) and raw_sid.strip() else fallback_id
        seen_ids.add(sid)
        sessions.append(_session_row_from_data(data, path, sid=sid))
        if len(sessions) >= limit:
            break

    # Also include latest.json if it has no corresponding session file
    latest_path = session_dir / "latest.json"
    if len(sessions) < limit:
        latest_data: Any = None
        try:
            latest_data = json.loads(latest_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
            log.debug("Skipping unreadable latest session file %s: %s", latest_path, exc)
        except (AttributeError, TypeError, ValueError) as exc:
            log.debug("Skipping malformed latest session file %s: %s", latest_path, exc)
        if isinstance(latest_data, dict):
            raw_sid = latest_data.get("session_id", "latest")
            sid = raw_sid.strip() if isinstance(raw_sid, str) and raw_sid.strip() else "latest"
            if sid not in seen_ids:
                sessions.append(
                    _session_row_from_data(
                        latest_data,
                        latest_path,
                        sid=sid,
                        summary_fallback="(latest session)",
                    )
                )

    # Sort by created_at descending
    sessions.sort(key=lambda s: s.get("created_at", 0), reverse=True)
    return sessions[:limit]


def load_session_by_id(cwd: str | Path, session_id: str) -> dict[str, Any] | None:
    """Load a specific session by ID."""
    import re as _re
    if not _re.fullmatch(r"[a-zA-Z0-9_\-]+", session_id):
        log.warning("Invalid session_id format: %r", session_id)
        return None
    session_dir = resolve_project_session_dir(cwd)
    # Try named session first — read directly; handle the race at the
    # read boundary rather than checking exists() first.
    path = session_dir / f"session-{session_id}.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        raw = None
    if raw is not None:
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            log.warning("Skipping unreadable session file %s", path, exc_info=True)
            return None
        # A named session file that decodes but has the wrong shape used to
        # propagate whatever ``_sanitize_snapshot_payload`` raised (KeyError /
        # AttributeError / pydantic ValidationError), killing the resume
        # request instead of degrading to "no such session". ``latest.json``
        # below already catches this; the named path must too.
        try:
            return _sanitize_snapshot_payload(payload)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            log.warning("Skipping malformed session file %s: %s", path, exc, exc_info=True)
            return None
    # Fallback to latest.json if session_id matches
    latest = session_dir / "latest.json"
    try:
        raw = latest.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        return None
    try:
        data = _sanitize_snapshot_payload(json.loads(raw))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        log.warning("Skipping unreadable latest session file %s", latest, exc_info=True)
        return None
    except (ValueError, TypeError, KeyError, AttributeError):
        log.warning("Skipping malformed latest session file %s", latest, exc_info=True)
        return None
    if data.get("session_id") == session_id or session_id == "latest":
        return data
    return None


def export_session_markdown(
    *,
    cwd: str | Path,
    messages: list[ConversationMessage],
) -> Path:
    """Export the session transcript as Markdown."""
    session_dir = get_project_session_dir(cwd)
    path = session_dir / "transcript.md"
    parts: list[str] = ["# IterateHarness Session Transcript"]
    for message in messages:
        parts.append(f"\n## {message.role.capitalize()}\n")
        text = message.text.strip()
        if text:
            parts.append(text)
        for block in message.tool_uses:
            parts.append(f"\n```tool\n{block.name} {json.dumps(block.input, ensure_ascii=True)}\n```")
        for content_block in message.content:
            if isinstance(content_block, ToolResultBlock):
                parts.append(f"\n```tool-result\n{content_block.content}\n```")
    atomic_write_text(path, "\n".join(parts).strip() + "\n")
    return path
