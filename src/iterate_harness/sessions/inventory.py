"""Sessions & recovery workbench: one read-only view of snapshots and resume state.

Saved REPL sessions (``~/.iterate-harness/data/sessions/<project>-<hash>/``)
and iterate-loop checkpoints (``.iterate/checkpoint.json``) are the two ways a
user can pick up interrupted work, yet there was no single place to answer:

* which session snapshots exist for this project, which one is latest, how
  many messages/tools they hold, and which ones are actually resumable;
* whether a snapshot, ``latest.json`` or the checkpoint is corrupt (bad JSON,
  wrong shape, missing/invalid fields, id/filename mismatch, malformed message
  entries, oversized snapshot);
* whether the last iterate run is interrupted (checkpoint newer than report)
  and which exact command resumes it (``ih iterate resume --run`` vs
  ``ih iterate resume --session <id>``).

:func:`build_sessions_inventory` is **read-only**: it never creates the
sessions directory, never creates ``.iterate/`` and never calls the writable
``get_project_session_dir`` / ``get_sessions_dir`` / ``checkpoint_path``
helpers. It is shared by ``ih sessions list|show|validate|export|remove``, the doctor
check and ``GET /api/v1/sessions``.
"""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any

from iterate_harness.iterate.checkpoint import resolve_checkpoint_path
from iterate_harness.iterate.last_state import summarize_last_run
from iterate_harness.services.session_storage import resolve_project_session_dir

UTC = datetime.timezone.utc
_SESSION_ID_RE = re.compile(r"[A-Za-z0-9_\-]+")
_MAX_SESSION_BYTES = 5 * 1024 * 1024
_MESSAGE_PREVIEW_LIMIT = 50
_PREVIEW_CHARS = 200
_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


def _problem(
    section: str,
    kind: str,
    target: str,
    detail: str,
    remedy: str,
    *,
    severity: str = "warning",
) -> dict[str, str]:
    return {
        "section": section,
        "kind": kind,
        "target": target,
        "severity": severity,
        "detail": detail,
        "remedy": remedy,
    }


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _now_iso() -> str:
    return datetime.datetime.now(UTC).isoformat()


def _iso_from_epoch(epoch: float | None) -> str:
    if epoch is None or epoch <= 0:
        return ""
    try:
        return datetime.datetime.fromtimestamp(epoch, tz=UTC).isoformat()
    except (OSError, OverflowError, ValueError):
        return ""


def _coerce_epoch(value: object, fallback: float) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return fallback
    if number != number or number in (float("inf"), float("-inf")):
        return fallback
    return number


def _file_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _float_or_none(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _text_blocks_text(content: Any) -> str:
    """Extract text from a message ``content`` field, tolerating any shape."""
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
    if not isinstance(messages, list):
        return ""
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        summary = _text_blocks_text(message.get("content"))[:80]
        if summary:
            return summary
    return ""


def _payload_summary(data: dict[str, Any]) -> str:
    raw = data.get("summary")
    summary = raw.strip() if isinstance(raw, str) else ""
    if summary:
        return summary
    return _summary_from_messages(data.get("messages"))


def _payload_model(data: dict[str, Any]) -> str:
    raw = data.get("model")
    return raw if isinstance(raw, str) else ""


def _payload_message_count(
    data: dict[str, Any], list_len: int | None
) -> int:
    """Actual message list length is authoritative; `message_count` is a hint."""
    if list_len is not None:
        return list_len
    raw = data.get("message_count")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw if raw >= 0 else 0
    return 0


def _iterate_state_summary(tool_metadata: Any) -> dict[str, Any]:
    """Summarize ``tool_metadata.iterate_state`` without trusting its shape."""
    metadata: dict[str, Any] = tool_metadata if isinstance(tool_metadata, dict) else {}
    raw = metadata.get("iterate_state")
    state: dict[str, Any] = raw if isinstance(raw, dict) else {}
    present = bool(state)
    rounds = _int_or_none(state.get("rounds_seen"))
    if rounds is None:
        rounds = _int_or_none(state.get("round"))
    total_findings = _int_or_none(state.get("total_findings"))
    converged_raw = state.get("converged")
    converged = converged_raw if isinstance(converged_raw, bool) else None
    mode_raw = state.get("mode")
    phase_raw = state.get("phase")
    return {
        "present": present,
        "round": rounds,
        "mode": mode_raw if isinstance(mode_raw, str) else "",
        "phase": phase_raw if isinstance(phase_raw, str) else "",
        "total_findings": total_findings,
        "converged": converged,
        "keys": sorted(str(key) for key in state) if present else [],
    }


def _read_payload(path: Path) -> tuple[dict[str, Any] | None, str, str]:
    """Return ``(payload, error_kind, detail)``; error_kind is '', file, json or shape."""
    if path.is_symlink() or not path.is_file():
        return None, "file", f"路径不是普通文件（符号链接、目录或设备）：{path.name}"
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, "json", f"无法读取或不是 UTF-8：{exc}"
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "json", f"JSON 解析失败：{exc}"
    if not isinstance(parsed, dict):
        return None, "shape", "快照根必须是 JSON 对象。"
    return parsed, "", ""


def _inspect_payload(
    path: Path,
    data: dict[str, Any],
    *,
    source: str,
    stem_id: str,
    is_latest: bool,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Build one session row + its problems from an already-parsed payload."""
    problems: list[dict[str, str]] = []
    issues: list[str] = []
    file_name = path.name

    raw_declared = data.get("session_id")
    declared = raw_declared.strip() if isinstance(raw_declared, str) else ""
    declared_valid = bool(declared and _SESSION_ID_RE.fullmatch(declared))

    if source == "session":
        sid = stem_id
        if not _SESSION_ID_RE.fullmatch(stem_id):
            issues.append("session_filename_invalid")
            problems.append(
                _problem(
                    "sessions",
                    "session_filename_invalid",
                    file_name,
                    f"会话文件名 {file_name} 不是合法的 session-<id>.json（id 只能包含字母、数字、-、_）。",
                    "先运行 `ih sessions export` 备份，再把文件重命名为合法的 session-<id>.json 或移走。",
                )
            )
        if not declared_valid:
            issues.append("session_id_missing")
            problems.append(
                _problem(
                    "sessions",
                    "session_id_missing",
                    file_name,
                    f"会话快照 {file_name} 缺少有效的 session_id（字符串），恢复时会因缺少会话 ID 失败。",
                    f"运行 `ih sessions export` 备份后删除该快照（`ih sessions remove {stem_id} --yes`），或在原项目中重新保存会话。",
                )
            )
        elif declared != stem_id:
            issues.append("session_id_mismatch")
            problems.append(
                _problem(
                    "sessions",
                    "session_id_mismatch",
                    file_name,
                    f"文件 {file_name} 声明的 session_id 为 {declared!r}，与文件名不一致（按文件名地址化 ID 为 {stem_id!r}）。",
                    f"以文件名为准仍可运行 `ih iterate resume --session {stem_id}` 恢复；如需修复，重新保存会话，或 `ih sessions export` 备份后清理重复快照。",
                )
            )
    else:
        sid = declared if declared_valid else "latest"
        if not declared_valid:
            issues.append("session_id_missing")
            problems.append(
                _problem(
                    "sessions",
                    "session_id_missing",
                    file_name,
                    "latest.json 缺少有效的 session_id，无法按 ID 恢复（无参数 `ih iterate resume` 也会拒绝不完整快照）。",
                    "删除损坏的 `latest.json`（`ih sessions remove <会话ID> --yes` 只清理对应会话），然后在原项目中重新保存一次会话。",
                )
            )

    messages = data.get("messages")
    messages_list: list[Any] | None = messages if isinstance(messages, list) else None
    messages_ok = messages_list is not None
    list_len = len(messages_list) if messages_list is not None else None
    malformed_messages = 0
    if messages_list is not None:
        for item in messages_list:
            if not isinstance(item, dict) or item.get("role") not in ("user", "assistant"):
                malformed_messages += 1
                continue
            content = item.get("content")
            if content is not None and not isinstance(content, list):
                malformed_messages += 1
    if not messages_ok:
        issues.append("session_messages_invalid")
        problems.append(
            _problem(
                "sessions",
                "session_messages_invalid",
                file_name,
                f"会话快照 {file_name} 的 messages 字段不是列表（实际为 {type(messages).__name__}），无法恢复。",
                f"运行 `ih sessions remove {sid} --yes` 删除该损坏快照，或在原项目中重新保存会话。",
                severity="error",
            )
        )
    elif malformed_messages:
        issues.append("session_message_malformed")
        problems.append(
            _problem(
                "sessions",
                "session_message_malformed",
                file_name,
                f"会话快照 {file_name} 中有 {malformed_messages} 条消息结构无效（role 不是 user/assistant 或 content 不是列表），恢复会被拒绝。",
                f"运行 `ih sessions export` 备份后删除该快照（`ih sessions remove {sid} --yes`），或重新保存会话。",
            )
        )

    raw_count = data.get("message_count")
    if raw_count is not None:
        if isinstance(raw_count, int) and not isinstance(raw_count, bool) and raw_count >= 0:
            if list_len is not None and raw_count != list_len:
                issues.append("session_message_count_mismatch")
                problems.append(
                    _problem(
                        "sessions",
                        "session_message_count_mismatch",
                        file_name,
                        f"message_count={raw_count} 与消息列表实际长度 {list_len} 不一致；列表按实际消息数展示，恢复不受影响。",
                        "重新保存一次会话即可修正计数；无需删除快照。",
                    )
                )
        else:
            issues.append("session_message_count_invalid")
            problems.append(
                _problem(
                    "sessions",
                    "session_message_count_invalid",
                    file_name,
                    f"message_count 字段无效（{raw_count!r}），已按实际消息列表长度展示。",
                    "重新保存一次会话即可修正计数；无需删除快照。",
                )
            )

    tool_metadata = data.get("tool_metadata")
    has_tool_metadata = isinstance(tool_metadata, dict) and bool(tool_metadata)
    iterate_state = _iterate_state_summary(tool_metadata)

    try:
        size_bytes = path.stat().st_size
    except OSError:
        size_bytes = 0
    if size_bytes > _MAX_SESSION_BYTES:
        issues.append("session_large")
        problems.append(
            _problem(
                "sessions",
                "session_large",
                file_name,
                f"会话快照体积较大（{size_bytes / (1024 * 1024):.1f} MiB，超过 5 MiB），读取与恢复可能较慢。",
                f"如不再需要，运行 `ih sessions remove {sid} --yes` 清理；需要保留可先 `ih sessions export` 备份。",
            )
        )

    epoch = _coerce_epoch(data.get("created_at"), _file_mtime(path))
    summary = _payload_summary(data)
    if source == "latest" and not summary:
        summary = "(latest session)"
    issue_set = set(issues)
    corrupt = bool(
        issue_set
        & {
            "session_file",
            "session_json",
            "session_shape",
            "session_messages_invalid",
        }
    )
    addressable = source == "latest" or "session_filename_invalid" not in issue_set
    resumable = bool(
        addressable
        and declared_valid
        and messages_ok
        and malformed_messages == 0
        and not corrupt
    )

    row = {
        "session_id": sid,
        "declared_session_id": declared,
        "file": str(path),
        "file_name": file_name,
        "source": source,
        "summary": summary,
        "model": _payload_model(data),
        "created_at": _iso_from_epoch(epoch),
        "created_at_epoch": epoch,
        "message_count": _payload_message_count(data, list_len),
        "size_bytes": size_bytes,
        "is_latest": is_latest,
        "resumable": resumable,
        "has_tool_metadata": has_tool_metadata,
        "has_iterate_state": bool(iterate_state["present"]),
        "iterate_state": iterate_state,
        "issues": sorted(issue_set),
        "corrupt": corrupt,
    }
    return row, problems


def _read_sessions(
    project_root: Path, problems: list[dict[str, str]]
) -> tuple[Path, list[dict[str, Any]]]:
    session_dir = resolve_project_session_dir(project_root)
    rows: list[dict[str, Any]] = []
    if session_dir.is_symlink() or (session_dir.exists() and not session_dir.is_dir()):
        problems.append(
            _problem(
                "sessions",
                "sessions_dir_invalid",
                str(session_dir),
                f"会话目录路径不是普通目录：{session_dir}",
                f"先把 {session_dir} 移走（例如 `mv {session_dir} {session_dir}.bak`），再重新运行会话。",
                severity="error",
            )
        )
        return session_dir, rows
    if not session_dir.is_dir():
        return session_dir, rows

    rows_by_stem: dict[str, dict[str, Any]] = {}
    try:
        entries = sorted(session_dir.iterdir(), key=lambda item: item.name)
    except OSError as exc:
        problems.append(
            _problem(
                "sessions",
                "sessions_dir_unreadable",
                str(session_dir),
                f"无法读取会话目录：{exc}",
                f"检查 {session_dir} 的权限与属主后重试 `ih sessions validate`。",
                severity="error",
            )
        )
        return session_dir, rows

    named_paths = [
        path
        for path in entries
        if path.name.startswith("session-")
        and path.name.endswith(".json")
        and len(path.name) > len("session-.json")
    ]
    for path in named_paths:
        stem_id = path.name[len("session-") : -len(".json")]
        data, error_kind, detail = _read_payload(path)
        if data is None:
            issue_kind = f"session_{error_kind}"
            issues = [issue_kind]
            if not _SESSION_ID_RE.fullmatch(stem_id):
                issues.append("session_filename_invalid")
            issues.sort()
            problems.append(
                _problem(
                    "sessions",
                    issue_kind,
                    path.name,
                    f"会话快照 {path.name} 无法解析：{detail}",
                    f"先运行 `ih sessions export` 备份其它会话，再移走或删除该文件（{path}）；"
                    + (
                        f"若文件是普通文件，也可运行 `ih sessions remove {stem_id} --yes` 仅删除该快照。"
                        if _SESSION_ID_RE.fullmatch(stem_id)
                        else "文件名不是合法的 session-<id>.json，请直接移走。"
                    ),
                    severity="error",
                )
            )
            row: dict[str, Any] = {
                "session_id": stem_id,
                "declared_session_id": "",
                "file": str(path),
                "file_name": path.name,
                "source": "session",
                "summary": "",
                "model": "",
                "created_at": _iso_from_epoch(_file_mtime(path)),
                "created_at_epoch": _file_mtime(path),
                "message_count": 0,
                "size_bytes": 0,
                "is_latest": False,
                "resumable": False,
                "has_tool_metadata": False,
                "has_iterate_state": False,
                "iterate_state": _iterate_state_summary({}),
                "issues": issues,
                "corrupt": True,
            }
            rows.append(row)
            rows_by_stem[stem_id] = row
            continue
        row, row_problems = _inspect_payload(
            path, data, source="session", stem_id=stem_id, is_latest=False
        )
        problems.extend(row_problems)
        rows.append(row)
        rows_by_stem[stem_id] = row

    latest_path = session_dir / "latest.json"
    if latest_path.exists() or latest_path.is_symlink():
        data, error_kind, detail = _read_payload(latest_path)
        if data is None:
            issue_kind = f"latest_{error_kind}"
            problems.append(
                _problem(
                    "sessions",
                    issue_kind,
                    latest_path.name,
                    f"最新会话指针 latest.json 无法解析：{detail}",
                    "移走损坏的 latest.json（或修复其 JSON）后重试 `ih sessions validate`；按 ID 保存的会话快照不受影响。",
                    severity="error",
                )
            )
        else:
            raw_declared = data.get("session_id")
            declared = raw_declared.strip() if isinstance(raw_declared, str) else ""
            declared_valid = bool(declared and _SESSION_ID_RE.fullmatch(declared))
            existing = rows_by_stem.get(declared) if declared_valid else None
            if existing is not None and not existing["corrupt"]:
                existing["is_latest"] = True
                existing["source"] = "latest"
                # A matching latest.json that is missing messages or has an
                # invalid shape still deserves a warning, but do not duplicate
                # the row: keep the named snapshot as the addressable session.
                if not isinstance(data.get("messages"), list):
                    problems.append(
                        _problem(
                            "sessions",
                            "latest_messages_invalid",
                            latest_path.name,
                            "latest.json 的 messages 字段不是列表；按 ID 的会话快照仍可恢复，但无参数恢复最新会话会失败。",
                            f"用 `ih iterate resume --session {existing['session_id']}` 恢复，并在原项目中重新保存一次会话以重写 latest.json。",
                            severity="error",
                        )
                    )
            else:
                row, row_problems = _inspect_payload(
                    latest_path,
                    data,
                    source="latest",
                    stem_id=declared if declared_valid else "latest",
                    is_latest=True,
                )
                issues = list(row["issues"])
                issues.append("session_latest_only")
                row["issues"] = sorted(set(issues))
                row["corrupt"] = row["corrupt"] or (
                    existing is not None and existing["corrupt"]
                )
                problems.extend(row_problems)
                target_id = row["session_id"]
                problems.append(
                    _problem(
                        "sessions",
                        "session_latest_only",
                        latest_path.name,
                        (
                            f"latest.json 指向的会话 {target_id!r} 没有对应的 session-{target_id}.json 快照。"
                            if target_id != "latest"
                            else "latest.json 只有最新会话一份副本且缺少有效 session_id。"
                        ),
                        "仍可用无参数 `ih iterate resume` 恢复最新会话；建议在原项目中重新保存一次会话以生成按 ID 的快照。",
                    )
                )
                rows.append(row)

    rows.sort(
        key=lambda row: (-float(row.get("created_at_epoch") or 0.0), row["session_id"], row["file_name"])
    )
    return session_dir, rows


def _read_checkpoint(project_root: Path, problems: list[dict[str, str]]) -> dict[str, Any]:
    path = resolve_checkpoint_path(project_root)
    section: dict[str, Any] = {
        "path": str(path),
        "exists": False,
        "valid": False,
        "error": "",
        "round": None,
        "mode": "",
        "converged": None,
        "total_findings": None,
        "timestamp": None,
        "timestamp_iso": "",
    }
    exists = path.exists() or path.is_symlink()
    if not exists:
        return section
    section["exists"] = True
    if not path.is_file():
        section["error"] = "checkpoint path is not a regular file"
        problems.append(
            _problem(
                "checkpoint",
                "checkpoint_file",
                str(path),
                f"checkpoint 路径不是普通文件：{path}",
                f"把 {path} 移走（例如 `mv {path} {path}.bak`），再重新运行 iterate 循环。",
                severity="error",
            )
        )
        return section
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        section["error"] = str(exc)
        problems.append(
            _problem(
                "checkpoint",
                "checkpoint_json",
                str(path),
                f"checkpoint 无法读取或不是 UTF-8：{exc}",
                "删除 `.iterate/checkpoint.json` 后重跑被中断的运行；下一次收敛会写入新的 checkpoint。",
                severity="error",
            )
        )
        return section
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        section["error"] = str(exc)
        problems.append(
            _problem(
                "checkpoint",
                "checkpoint_json",
                str(path),
                f"checkpoint JSON 无法解析：{exc}",
                "如仍能读取 `.iterate/decision-log.jsonl`，可删除损坏的 `.iterate/checkpoint.json` 后重新运行；`ih iterate resume --run` 仍可从最后 report 继续。",
                severity="error",
            )
        )
        return section
    if not isinstance(parsed, dict):
        section["error"] = "checkpoint root must be a JSON object"
        problems.append(
            _problem(
                "checkpoint",
                "checkpoint_shape",
                str(path),
                "checkpoint 根必须是 JSON 对象。",
                "删除 `.iterate/checkpoint.json` 后重跑被中断的运行。",
                severity="error",
            )
        )
        return section

    round_value = _int_or_none(parsed.get("round"))
    mode_raw = parsed.get("mode")
    mode = mode_raw.strip() if isinstance(mode_raw, str) else ""
    converged_raw = parsed.get("converged")
    timestamp = _float_or_none(parsed.get("timestamp"))
    section.update(
        {
            "round": round_value,
            "mode": mode,
            "converged": converged_raw if isinstance(converged_raw, bool) else None,
            "total_findings": _int_or_none(parsed.get("total_findings")),
            "timestamp": timestamp,
            "timestamp_iso": _iso_from_epoch(timestamp),
        }
    )
    bad_fields: list[str] = []
    if round_value is None or round_value < 0:
        bad_fields.append("round")
    if not mode:
        bad_fields.append("mode")
    if bad_fields:
        section["error"] = "invalid checkpoint fields: " + ", ".join(bad_fields)
        problems.append(
            _problem(
                "checkpoint",
                "checkpoint_fields",
                str(path),
                f"checkpoint 字段无效：{', '.join(bad_fields)}（round 需为非负整数，mode 需为非空字符串）；无法确认恢复点。",
                "删除 `.iterate/checkpoint.json` 后重跑被中断的运行；下一次收敛会写入新的 checkpoint。",
                severity="warning",
            )
        )
        return section
    section["valid"] = True
    return section


def _read_last_run(project_root: Path) -> dict[str, Any] | None:
    try:
        summary = summarize_last_run(str(project_root))
    except Exception:  # noqa: BLE001 - inventory must never crash on a broken log
        return None
    return summary if isinstance(summary, dict) else None


def build_sessions_inventory(project_root: str | Path) -> dict[str, Any]:
    """Return the read-only sessions & recovery inventory (never creates dirs)."""
    root = Path(project_root).expanduser().resolve()
    problems: list[dict[str, str]] = []
    session_dir, rows = _read_sessions(root, problems)
    checkpoint = _read_checkpoint(root, problems)
    last_run = _read_last_run(root)
    interrupted = bool(last_run and last_run.get("interrupted"))

    resumable_rows = [row for row in rows if row["resumable"]]
    resumable_session = resumable_rows[0] if resumable_rows else None
    if interrupted:
        mode = "checkpoint"
    elif resumable_session is not None:
        mode = "session"
    else:
        mode = "none"
    session_id = str(resumable_session["session_id"]) if resumable_session else ""
    resume = {
        "available": bool(interrupted or resumable_session is not None),
        "mode": mode,
        "session_id": session_id,
        "run_command": "ih iterate resume --run",
        "session_command": (
            f"ih iterate resume --session {session_id}" if session_id else ""
        ),
        "latest_session_command": "ih iterate resume",
        "interrupted": interrupted,
        "run_available": last_run is not None,
    }

    problems.sort(
        key=lambda problem: (
            _SEVERITY_ORDER.get(problem.get("severity", "warning"), 3),
            problem.get("section", ""),
            problem.get("kind", ""),
            problem.get("target", ""),
        )
    )
    error_count = sum(1 for p in problems if p.get("severity") == "error")
    warning_count = sum(1 for p in problems if p.get("severity") == "warning")
    latest_session_id = next(
        (str(row["session_id"]) for row in rows if row["is_latest"]),
        str(rows[0]["session_id"]) if rows else "",
    )
    summary = {
        "session_count": len(rows),
        "resumable_count": len(resumable_rows),
        "corrupt_count": sum(1 for row in rows if row["corrupt"]),
        "total_messages": sum(int(row["message_count"]) for row in rows),
        "latest_session_id": latest_session_id,
        "checkpoint_exists": bool(checkpoint["exists"]),
        "checkpoint_valid": bool(checkpoint["valid"]),
        "interrupted": interrupted,
        "problem_count": len(problems),
        "error_count": error_count,
        "warning_count": warning_count,
        "severity": "error" if error_count else ("warning" if warning_count else "ok"),
    }
    return {
        "project_root": str(root),
        "generated_at": _now_iso(),
        "sessions_dir": str(session_dir),
        "sessions_dir_exists": bool(session_dir.is_dir()),
        "sessions": rows,
        "checkpoint": checkpoint,
        "last_run": last_run,
        "resume": resume,
        "problems": problems,
        "summary": summary,
    }


def build_session_detail(
    snapshot: dict[str, Any], *, session_id: str = ""
) -> dict[str, Any]:
    """Describe one loaded snapshot (roles, tools, preview, resume command)."""
    data = snapshot if isinstance(snapshot, dict) else {}
    raw_sid = data.get("session_id")
    sid = raw_sid.strip() if isinstance(raw_sid, str) and raw_sid.strip() else session_id
    messages = data.get("messages")
    message_list = messages if isinstance(messages, list) else []
    roles: dict[str, int] = {}
    previews: list[dict[str, Any]] = []
    tool_call_count = 0
    tool_result_count = 0
    image_count = 0
    text_chars = 0
    first_user_text = ""
    for message in message_list:
        if not isinstance(message, dict):
            continue
        role_raw = message.get("role")
        role = (
            role_raw
            if isinstance(role_raw, str) and _safe_role(role_raw)
            else "unknown"
        )
        roles[role] = roles.get(role, 0) + 1
        content = message.get("content")
        blocks = content if isinstance(content, list) else []
        texts: list[str] = []
        tool_names: list[str] = []
        results = 0
        images = 0
        for block in blocks:
            if not isinstance(block, dict):
                continue
            block_type = block.get("type")
            if block_type == "text":
                text = block.get("text")
                if isinstance(text, str):
                    texts.append(text)
                    text_chars += len(text)
            elif block_type == "tool_use":
                tool_call_count += 1
                name = block.get("name")
                tool_names.append(name if isinstance(name, str) else "?")
            elif block_type == "tool_result":
                tool_result_count += 1
                results += 1
            elif block_type == "image":
                image_count += 1
                images += 1
        joined = " ".join(" ".join(texts).split())
        if role == "user" and not first_user_text and joined:
            first_user_text = joined[:80]
        if len(previews) < _MESSAGE_PREVIEW_LIMIT:
            previews.append(
                {
                    "role": role,
                    "preview": joined[:_PREVIEW_CHARS],
                    "text_chars": sum(len(text) for text in texts),
                    "tool_calls": tool_names,
                    "tool_results": results,
                    "images": images,
                }
            )
    raw_model = data.get("model")
    raw_summary = data.get("summary")
    summary = raw_summary.strip() if isinstance(raw_summary, str) else ""
    if not summary:
        summary = first_user_text
    system_prompt = data.get("system_prompt")
    epoch = _coerce_epoch(data.get("created_at"), 0.0)
    usage = data.get("usage")
    tool_metadata = data.get("tool_metadata")
    metadata_dict = tool_metadata if isinstance(tool_metadata, dict) else {}
    raw_cwd = data.get("cwd")
    return {
        "session_id": sid,
        "summary": summary,
        "model": raw_model if isinstance(raw_model, str) else "",
        "cwd": raw_cwd if isinstance(raw_cwd, str) else "",
        "created_at": _iso_from_epoch(epoch),
        "created_at_epoch": epoch,
        "message_count": len(message_list),
        "roles": roles,
        "tool_call_count": tool_call_count,
        "tool_result_count": tool_result_count,
        "image_count": image_count,
        "text_chars": text_chars,
        "system_prompt_chars": len(system_prompt) if isinstance(system_prompt, str) else 0,
        "usage": usage if isinstance(usage, dict) else {},
        "tool_metadata_keys": sorted(str(key) for key in metadata_dict),
        "iterate_state": _iterate_state_summary(metadata_dict),
        "resumable": bool(sid and isinstance(messages, list)),
        "resume_command": f"ih iterate resume --session {sid}" if sid else "",
        "show_command": f"ih sessions show {sid}" if sid else "",
        "preview_truncated": len(message_list) > _MESSAGE_PREVIEW_LIMIT,
        "messages": previews,
    }


def _safe_role(role: str) -> bool:
    """Roles are short identifiers; reject control characters for display safety."""
    return 0 < len(role) <= 32 and all(ch.isprintable() and ch not in "|\n\r" for ch in role)


def _severity_label(severity: str) -> str:
    return {"error": "错误", "warning": "警告", "info": "提示"}.get(severity, severity)


def _format_epoch(epoch: object) -> str:
    number = _float_or_none(epoch)
    if number is None or number <= 0:
        return "unknown"
    try:
        return datetime.datetime.fromtimestamp(number, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    except (OSError, OverflowError, ValueError):
        return "unknown"


def _format_size(size_bytes: object) -> str:
    number = _int_or_none(size_bytes) or 0
    if number < 1024:
        return f"{number} B"
    if number < 1024 * 1024:
        return f"{number / 1024:.1f} KiB"
    return f"{number / (1024 * 1024):.1f} MiB"


def render_sessions_inventory(
    inventory: dict[str, Any], *, limit: int | None = None
) -> str:
    """Render the sessions & recovery inventory as copyable terminal text."""
    summary = inventory.get("summary") or {}
    checkpoint = inventory.get("checkpoint") or {}
    resume = inventory.get("resume") or {}
    rows = inventory.get("sessions") or []
    shown = rows[:limit] if limit is not None and limit > 0 else rows

    lines = ["会话与恢复工作台（会话快照 / checkpoint / 恢复入口）"]
    lines.append(f"项目根目录: {inventory.get('project_root', '')}")
    lines.append(
        f"会话目录: {inventory.get('sessions_dir', '')}"
        f"（{'存在' if inventory.get('sessions_dir_exists') else '不存在'}）"
    )
    if checkpoint.get("exists"):
        if checkpoint.get("valid"):
            lines.append(
                f"Checkpoint: round {checkpoint.get('round')} · mode {checkpoint.get('mode')} · "
                f"converged={checkpoint.get('converged')} · findings={checkpoint.get('total_findings')} · "
                f"写入 {checkpoint.get('timestamp_iso') or '未知'}"
            )
        else:
            lines.append(
                f"Checkpoint: 存在但无效（{checkpoint.get('error') or '未知错误'}）"
            )
    else:
        lines.append("Checkpoint: 不存在")
    if resume.get("available"):
        lines.append(f"恢复入口: mode={resume.get('mode')}")
        if resume.get("interrupted"):
            lines.append(f"  继续中断的 iterate 运行: {resume.get('run_command')}")
        if resume.get("session_command"):
            lines.append(f"  恢复最近的会话: {resume.get('session_command')}")
    else:
        lines.append("恢复入口: 暂无可恢复内容")

    lines.append("")
    if rows:
        header = f"会话快照（{len(rows)} 个"
        if limit is not None and limit > 0 and len(shown) < len(rows):
            header += f"，显示前 {len(shown)} 个"
        header += "）："
        lines.append(header)
        for index, row in enumerate(shown, start=1):
            marker = "*" if row.get("is_latest") else "-"
            state = "可恢复" if row.get("resumable") else "不可恢复"
            source = "latest" if row.get("source") == "latest" else "session"
            lines.append(
                f" {index}. {marker} [{row.get('session_id')}] {row.get('summary') or '(无摘要)'}"
            )
            lines.append(
                f"    {state} · {source} · model={row.get('model') or '?'} · "
                f"messages={row.get('message_count', 0)} · {_format_size(row.get('size_bytes'))} · "
                f"{_format_epoch(row.get('created_at_epoch'))}"
            )
            if row.get("has_iterate_state"):
                state_row = row.get("iterate_state") or {}
                lines.append(
                    f"    iterate_state: round={state_row.get('round')} mode={state_row.get('mode') or '—'}"
                )
            if row.get("issues"):
                lines.append("    问题: " + "、".join(row["issues"]))
            if row.get("resumable"):
                lines.append(f"    恢复: ih iterate resume --session {row.get('session_id')}")
    else:
        lines.append("会话快照（0 个）：尚无已保存的会话。")

    problems = inventory.get("problems") or []
    lines.append("")
    if problems:
        lines.append(f"需要处理的问题（{len(problems)}）：")
        for problem in problems:
            lines.append(
                f"- [{_severity_label(problem.get('severity', 'warning'))}] "
                f"{problem.get('section', '?')}/{problem.get('kind', '?')}"
                + (f" ({problem.get('target')})" if problem.get("target") else "")
                + f": {problem.get('detail', '')}"
            )
            if problem.get("remedy"):
                lines.append(f"  修复: {problem['remedy']}")
    else:
        lines.append("没有发现问题。")
    lines.append(
        f"摘要: severity={summary.get('severity')} sessions={summary.get('session_count', 0)} "
        f"resumable={summary.get('resumable_count', 0)} corrupt={summary.get('corrupt_count', 0)} "
        f"messages={summary.get('total_messages', 0)} "
        f"problems={summary.get('problem_count', 0)} "
        f"(errors={summary.get('error_count', 0)}, warnings={summary.get('warning_count', 0)})"
    )
    return "\n".join(lines)


def sessions_to_markdown(
    inventory: dict[str, Any], *, limit: int | None = None
) -> str:
    """Render the inventory as a portable Markdown document."""
    summary = inventory.get("summary") or {}
    checkpoint = inventory.get("checkpoint") or {}
    resume = inventory.get("resume") or {}
    rows = inventory.get("sessions") or []
    shown = rows[:limit] if limit is not None and limit > 0 else rows
    lines = [
        "# 会话与恢复 / Sessions & Recovery",
        "",
        f"- 项目根目录：`{inventory.get('project_root', '')}`",
        f"- 会话目录：`{inventory.get('sessions_dir', '')}`"
        f"（{'存在' if inventory.get('sessions_dir_exists') else '不存在'}）",
        f"- 检查点：`{checkpoint.get('path', '')}`"
        f"（{'有效' if checkpoint.get('valid') else ('存在但无效' if checkpoint.get('exists') else '不存在')}）",
    ]
    if checkpoint.get("valid"):
        lines.append(
            f"- 检查点状态：round `{checkpoint.get('round')}` · mode `{checkpoint.get('mode')}` · "
            f"converged `{checkpoint.get('converged')}` · findings `{checkpoint.get('total_findings')}`"
        )
    if resume.get("available"):
        lines.append(f"- 恢复入口：`{resume.get('mode')}`")
        if resume.get("interrupted"):
            lines.append(f"  - 继续中断运行：`{resume.get('run_command')}`")
        if resume.get("session_command"):
            lines.append(f"  - 恢复最近会话：`{resume.get('session_command')}`")
    lines.extend(
        [
            "",
            "## 会话快照",
            "",
            "| Session | 摘要 | 来源 | 当前 | 可恢复 | 模型 | 消息 | 大小 | 创建时间 | 问题 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in shown:
        lines.append(
            f"| `{_cell(row.get('session_id'))}` | {_cell(row.get('summary'))} | "
            f"{_cell(row.get('source'))} | {'是' if row.get('is_latest') else ''} | "
            f"{'是' if row.get('resumable') else '否'} | `{_cell(row.get('model'))}` | "
            f"{row.get('message_count', 0)} | {_format_size(row.get('size_bytes'))} | "
            f"{_format_epoch(row.get('created_at_epoch'))} | "
            f"{_cell('、'.join(row.get('issues') or []))} |"
        )
    if not shown:
        lines.append("| （无） | | | | | | | | | |")
    problems = inventory.get("problems") or []
    lines.extend(["", "## 问题", ""])
    if not problems:
        lines.append("没有发现问题。")
    else:
        for problem in problems:
            lines.append(
                f"- [{_cell(problem.get('severity'))}] "
                f"`{_cell(problem.get('section'))}/{_cell(problem.get('kind'))}` "
                f"({_cell(problem.get('target'))}): {_cell(problem.get('detail'))}"
            )
            if problem.get("remedy"):
                lines.append(f"  - 修复：{_cell(problem.get('remedy'))}")
    lines.extend(
        [
            "",
            "## 摘要",
            "",
            f"- severity: `{summary.get('severity')}`",
            f"- sessions: {summary.get('session_count', 0)} · "
            f"resumable: {summary.get('resumable_count', 0)} · "
            f"corrupt: {summary.get('corrupt_count', 0)} · "
            f"messages: {summary.get('total_messages', 0)}",
            f"- checkpoint: exists={summary.get('checkpoint_exists')} "
            f"valid={summary.get('checkpoint_valid')} interrupted={summary.get('interrupted')}",
            f"- problems: {summary.get('problem_count', 0)} "
            f"(errors: {summary.get('error_count', 0)}, "
            f"warnings: {summary.get('warning_count', 0)})",
        ]
    )
    return "\n".join(lines) + "\n"


def render_session_detail(detail: dict[str, Any]) -> str:
    """Render one session detail as copyable terminal text."""
    lines = [f"会话 {detail.get('session_id', '')}"]
    lines.append(f"  摘要: {detail.get('summary') or '(无摘要)'}")
    lines.append(
        f"  模型: {detail.get('model') or '—'} · 创建时间: {detail.get('created_at') or '未知'}"
    )
    if detail.get("cwd"):
        lines.append(f"  项目目录: {detail.get('cwd')}")
    roles = detail.get("roles") or {}
    roles_text = "、".join(f"{key}={value}" for key, value in sorted(roles.items())) or "—"
    lines.append(
        f"  消息: {detail.get('message_count', 0)}（{roles_text}） · "
        f"工具调用: {detail.get('tool_call_count', 0)} · "
        f"工具结果: {detail.get('tool_result_count', 0)} · "
        f"图片: {detail.get('image_count', 0)} · 文本字符: {detail.get('text_chars', 0)}"
    )
    lines.append(
        f"  system_prompt: {detail.get('system_prompt_chars', 0)} 字符 · "
        f"tool_metadata: {', '.join(detail.get('tool_metadata_keys') or []) or '（无）'}"
    )
    state = detail.get("iterate_state") or {}
    if state.get("present"):
        lines.append(
            f"  iterate_state: round={state.get('round')} mode={state.get('mode') or '—'} "
            f"total_findings={state.get('total_findings')} converged={state.get('converged')}"
        )
    if detail.get("resume_command"):
        lines.append(f"  恢复命令: {detail.get('resume_command')}")
    else:
        lines.append("  恢复命令: （缺少 session_id，无法恢复）")
    previews = detail.get("messages") or []
    if previews:
        lines.append("")
        lines.append(f"消息预览（显示 {len(previews)} 条）：")
        for index, entry in enumerate(previews, start=1):
            extras: list[str] = []
            if entry.get("tool_calls"):
                extras.append("tools=" + ",".join(entry["tool_calls"]))
            if entry.get("tool_results"):
                extras.append(f"results={entry['tool_results']}")
            if entry.get("images"):
                extras.append(f"images={entry['images']}")
            suffix = f" ({'; '.join(extras)})" if extras else ""
            lines.append(
                f"  {index:>2}. [{entry.get('role')}]{suffix} "
                f"{entry.get('preview') or '(空)'}"
            )
        if detail.get("preview_truncated"):
            lines.append("  … 其余消息未展示")
    return "\n".join(lines)


__all__ = [
    "build_session_detail",
    "build_sessions_inventory",
    "render_session_detail",
    "render_sessions_inventory",
    "sessions_to_markdown",
]
