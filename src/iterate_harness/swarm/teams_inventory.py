"""Teams & Swarm collaboration workbench: one read-only view of persisted teams.

Swarm teams are persisted under ``~/.iterate-harness/teams/<team>/``:

* ``team.json`` — lead, members, allowed paths, metadata;
* ``permissions/pending|resolved/<id>.json`` — leader approvals;
* ``agents/<agent-id>/inbox/<timestamp>_<id>.json`` — teammate mailboxes;
* member ``worktree_path`` directories.

The engine has always written these files, but the operator had no single
place to answer: which teams exist, who is active/idle/stopped, what is
waiting for approval, which inbox has unread mail, and which team file,
permission or message is corrupt. :func:`build_teams_inventory` is
**read-only**: it never creates the teams root, team directories, permission
directories or inbox directories. It is shared by ``ih teams
list|show|validate|export|remove``, the ``teams`` doctor check and
``GET /api/v1/teams``.
"""

from __future__ import annotations

import datetime
import json
import math
import shlex
from pathlib import Path
from typing import Any

from iterate_harness.swarm.mailbox import validate_agent_id, validate_team_name

UTC = datetime.timezone.utc
_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
_BACKEND_TYPES = frozenset({"subprocess", "in_process", "tmux", "iterm2"})
_MEMBER_STATUSES = frozenset({"active", "idle", "stopped"})
_PERMISSION_STATUSES = frozenset({"pending", "approved", "rejected"})
_MESSAGE_TYPES = frozenset(
    {
        "user_message",
        "permission_request",
        "permission_response",
        "sandbox_permission_request",
        "sandbox_permission_response",
        "shutdown",
        "idle_notification",
    }
)
# Same rule as ``permission_sync.validate_request_id`` — applied to filenames
# so a crafted ``../``-style id can never be treated as a valid permission row.
_REQUEST_ID_RE_MAX = 128
_MAX_PERMISSION_BYTES = 1 * 1024 * 1024
_MAX_MESSAGE_BYTES = 1 * 1024 * 1024
_MAX_PREVIEW_CHARS = 80
_MAX_UNREAD_PREVIEWS = 5
_TEAM_CORRUPT_KINDS = frozenset(
    {
        "team_file_missing",
        "team_file",
        "team_json",
        "team_shape",
        "team_name_invalid",
        "team_members_invalid",
    }
)


def teams_root() -> Path:
    """Return ``~/.iterate-harness/teams`` without creating it."""
    return Path.home() / ".iterate-harness" / "teams"


def _problem(
    kind: str,
    target: str,
    detail: str,
    remedy: str,
    *,
    severity: str = "warning",
) -> dict[str, str]:
    return {
        "section": "teams",
        "kind": kind,
        "target": target,
        "severity": severity,
        "detail": detail,
        "remedy": remedy,
    }


def _now_iso() -> str:
    return datetime.datetime.now(UTC).isoformat()


def _iso_from_epoch(epoch: float | None) -> str:
    if epoch is None or epoch <= 0 or not math.isfinite(epoch):
        return ""
    try:
        return datetime.datetime.fromtimestamp(epoch, tz=UTC).isoformat()
    except (OSError, OverflowError, ValueError):
        return ""


def _format_epoch(epoch: object) -> str:
    number = _finite_number(epoch)
    if number is None or number <= 0:
        return "unknown"
    try:
        return datetime.datetime.fromtimestamp(number, tz=UTC).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
    except (OSError, OverflowError, ValueError):
        return "unknown"


def _format_size(size_bytes: object) -> str:
    number = size_bytes if isinstance(size_bytes, int) and not isinstance(size_bytes, bool) else 0
    if number < 1024:
        return f"{number} B"
    if number < 1024 * 1024:
        return f"{number / 1024:.1f} KiB"
    return f"{number / (1024 * 1024):.1f} MiB"


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def _valid_epoch(value: object) -> float | None:
    number = _finite_number(value)
    if number is None or number <= 0:
        return None
    return number


def _single_line(value: object) -> str:
    return " ".join(str(value).split())


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _quote(value: str) -> str:
    return shlex.quote(value)


def _file_size(path: Path) -> int:
    try:
        return max(0, path.stat().st_size)
    except OSError:
        return 0


def _file_mtime(path: Path) -> float:
    try:
        return float(path.stat().st_mtime)
    except OSError:
        return 0.0


def _is_regular(path: Path) -> bool:
    return not path.is_symlink() and path.is_file()


def _read_json_object(path: Path) -> tuple[dict[str, Any] | None, str, str]:
    """Read a regular file as a JSON object; return (data, error_kind, detail)."""
    if not _is_regular(path):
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
        return None, "shape", "JSON 根必须是对象。"
    return parsed, "", ""


def _request_id_valid(stem: str) -> bool:
    if not stem or len(stem) > _REQUEST_ID_RE_MAX:
        return False
    first = stem[0]
    if not (first.isascii() and (first.isalnum())):
        return False
    return all(
        ch.isascii() and (ch.isalnum() or ch in "._-") for ch in stem
    )


def _normalise_summary(value: object, *, limit: int = _MAX_PREVIEW_CHARS) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _message_summary(payload: dict[str, Any]) -> str:
    for key in ("content", "summary", "description", "text"):
        text = _normalise_summary(payload.get(key))
        if text:
            return text
    request_id = payload.get("request_id")
    if isinstance(request_id, str) and request_id.strip():
        return f"request {request_id.strip()}"[:_MAX_PREVIEW_CHARS]
    return ""


def _alias(data: dict[str, Any], snake: str, camel: str, default: Any = "") -> Any:
    if snake in data:
        return data[snake]
    return data.get(camel, default)


def _inspect_team(
    team_name: str,
    team_dir: Path,
    problems: list[dict[str, str]],
) -> dict[str, Any]:
    """Inspect one team directory; append its problems to *problems*."""
    team_problem_start = len(problems)
    team_problems: list[dict[str, str]] = []
    issues: set[str] = set()

    def add(
        kind: str,
        target: str,
        detail: str,
        remedy: str,
        *,
        severity: str = "warning",
        issue_list: set[str] | None = None,
    ) -> None:
        problem = _problem(kind, target, detail, remedy, severity=severity)
        team_problems.append(problem)
        problems.append(problem)
        issues.add(kind)
        if issue_list is not None:
            issue_list.add(kind)

    team_file = team_dir / "team.json"
    file_target = f"{team_name}/team.json"
    member_ids: set[str] = set()
    members_known = False
    members: list[dict[str, Any]] = []
    team_allowed_paths: list[dict[str, Any]] = []
    allowed_paths: list[str] = []
    metadata: dict[str, Any] = {}
    hidden_pane_ids: list[str] = []
    description = ""
    created_at_epoch = 0.0
    lead: dict[str, Any] = {
        "agent_id": "",
        "session_id": "",
        "name": "",
        "present": False,
    }
    team_file_exists = team_file.exists() or team_file.is_symlink()
    data: dict[str, Any] | None = None
    if not team_file_exists:
        add(
            "team_file_missing",
            file_target,
            f"团队目录 {team_name} 缺少 team.json，成员/权限/收件箱仍可被检查，但团队配置无法加载。",
            f"若该目录是残留数据，运行 `ih teams remove {_quote(team_name)} --yes` 清理；否则从备份恢复 team.json 后重跑 `ih teams validate`。",
            severity="error",
        )
    else:
        data, error_kind, detail = _read_json_object(team_file)
        if data is None:
            kind = f"team_{error_kind}"
            add(
                kind,
                file_target,
                f"团队配置 {file_target} 无法解析：{detail}",
                "从备份恢复 team.json（或重新创建团队）；如需放弃该团队数据，运行 "
                f"`ih teams remove {_quote(team_name)} --yes` 后重跑 `ih teams validate`。",
                severity="error",
            )

    if data is not None:
        members_known = True
        raw_name = data.get("name")
        if not isinstance(raw_name, str) or not raw_name:
            add(
                "team_name_invalid",
                file_target,
                "team.json 的 name 缺失或不是非空字符串，无法确认团队身份。",
                "修复 team.json 的 name 字段使其与目录名一致，或移除损坏团队数据。",
                severity="error",
            )
        else:
            try:
                validate_team_name(raw_name)
            except ValueError as exc:
                add(
                    "team_name_invalid",
                    file_target,
                    f"team.json 的 name={raw_name!r} 不合法：{exc}",
                    "将 name 改为路径安全的团队名并与目录名一致后重跑 `ih teams validate`。",
                    severity="error",
                )
            else:
                if raw_name != team_name:
                    add(
                        "team_name_mismatch",
                        file_target,
                        f"team.json 声明团队名 {raw_name!r}，与目录名 {team_name!r} 不一致；视图按目录名展示。",
                        "让 team.json 的 name 与目录名一致（或把目录重命名）；多数团队操作按目录名寻址。",
                    )

        raw_description = data.get("description", "")
        if not isinstance(raw_description, str):
            add(
                "team_description_invalid",
                file_target,
                f"description 必须是字符串（实际 {type(raw_description).__name__}），已忽略。",
                "将 team.json 的 description 改为字符串后重跑 `ih teams validate`。",
            )
        else:
            description = raw_description

        created_at_epoch = _valid_epoch(data.get("created_at")) or 0.0
        if created_at_epoch <= 0:
            add(
                "team_created_at_invalid",
                file_target,
                f"created_at 必须是正的 Unix 时间戳（实际 {data.get('created_at')!r}），创建时间按未知展示。",
                "修复 team.json 的 created_at 字段（秒级时间戳），或重新创建团队以写入正确时间。",
            )

        raw_lead_id = data.get("lead_agent_id", "")
        lead_id = ""
        if not isinstance(raw_lead_id, str) or not raw_lead_id.strip():
            add(
                "team_lead_id_invalid",
                file_target,
                f"lead_agent_id 缺失或不是非空字符串（实际 {raw_lead_id!r}），无法定位团队负责人。",
                "在 team.json 中写入负责人的 agent_id，或通过团队注册流程重新生成团队配置。",
            )
        else:
            lead_id = raw_lead_id

        raw_lead_session = data.get("lead_session_id")
        if raw_lead_session is not None and not isinstance(raw_lead_session, str):
            add(
                "team_lead_session_invalid",
                file_target,
                f"lead_session_id 必须是字符串或 null（实际 {type(raw_lead_session).__name__}），已忽略。",
                "修复 team.json 的 lead_session_id 字段后重跑 `ih teams validate`。",
            )
            lead_session = ""
        else:
            lead_session = raw_lead_session or ""

        raw_hidden = data.get("hidden_pane_ids", [])
        if not isinstance(raw_hidden, list) or any(
            not isinstance(item, str) for item in raw_hidden
        ):
            add(
                "team_hidden_panes_invalid",
                file_target,
                "hidden_pane_ids 必须是字符串列表，非字符串条目已忽略。",
                "将 team.json 的 hidden_pane_ids 修复为 pane ID 字符串列表。",
            )
            hidden_pane_ids = (
                [item for item in raw_hidden if isinstance(item, str)]
                if isinstance(raw_hidden, list)
                else []
            )
        else:
            hidden_pane_ids = list(raw_hidden)

        raw_metadata = data.get("metadata", {})
        if not isinstance(raw_metadata, dict):
            add(
                "team_metadata_invalid",
                file_target,
                f"metadata 必须是对象（实际 {type(raw_metadata).__name__}），已忽略。",
                "将 team.json 的 metadata 修复为 JSON 对象后重跑 `ih teams validate`。",
            )
        else:
            metadata = dict(raw_metadata)

        raw_allowed = data.get("allowed_paths", [])
        if not isinstance(raw_allowed, list) or any(
            not isinstance(item, str) for item in raw_allowed
        ):
            add(
                "team_allowed_paths_invalid",
                file_target,
                "allowed_paths 必须是字符串列表，非字符串条目已忽略。",
                "将 team.json 的 allowed_paths 修复为路径字符串列表。",
            )
            allowed_paths = (
                [item for item in raw_allowed if isinstance(item, str)]
                if isinstance(raw_allowed, list)
                else []
            )
        else:
            allowed_paths = list(raw_allowed)

        raw_team_allowed = data.get("team_allowed_paths", [])
        if not isinstance(raw_team_allowed, list):
            add(
                "team_team_allowed_paths_invalid",
                file_target,
                f"team_allowed_paths 必须是列表（实际 {type(raw_team_allowed).__name__}），已忽略。",
                "将 team.json 的 team_allowed_paths 修复为 AllowedPath 对象列表。",
            )
        else:
            bad_allowed = False
            for item in raw_team_allowed:
                if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item.get("path"):
                    bad_allowed = True
                    continue
                tool_name = _alias(item, "tool_name", "toolName")
                added_by = _alias(item, "added_by", "addedBy")
                added_at = _alias(item, "added_at", "addedAt", 0)
                if not isinstance(tool_name, str) or not isinstance(added_by, str):
                    bad_allowed = True
                    continue
                added_at_number = _finite_number(added_at)
                if added_at_number is None:
                    bad_allowed = True
                    continue
                team_allowed_paths.append(
                    {
                        "path": item["path"],
                        "tool_name": tool_name,
                        "added_by": added_by,
                        "added_at": added_at_number,
                    }
                )
            if bad_allowed:
                add(
                    "team_team_allowed_paths_invalid",
                    file_target,
                    "team_allowed_paths 含无效条目（需要 path 字符串、可选 tool_name/added_by 字符串与 added_at 数字）；无效条目已忽略。",
                    "修复或删除 team.json 中无效的 team_allowed_paths 条目后重跑 `ih teams validate`。",
                )

        raw_members = data.get("members")
        members_raw: dict[str, Any] = {}
        if raw_members is None:
            add(
                "team_members_missing",
                file_target,
                "team.json 缺少 members 字典，团队按 0 个成员处理。",
                "写入 members 字典（agent_id → TeamMember），或重新创建团队配置。",
            )
        elif not isinstance(raw_members, dict):
            add(
                "team_members_invalid",
                file_target,
                f"members 必须是对象（实际 {type(raw_members).__name__}），无法加载团队成员。",
                "修复 team.json 的 members 字段为 agent_id → 成员对象的映射。",
                severity="error",
            )
        else:
            members_raw = raw_members

        for key in sorted(members_raw):
            raw_member = members_raw[key]
            row_issues: set[str] = set()
            if not isinstance(key, str) or not key:
                add(
                    "team_member_identity",
                    file_target,
                    f"members 中存在空或非字符串的 agent_id 键：{key!r}。",
                    "为每个团队成员写入非空 agent_id 键并重跑 `ih teams validate`。",
                    severity="error",
                    issue_list=row_issues,
                )
                continue
            if not isinstance(raw_member, dict):
                add(
                    "team_member_invalid",
                    file_target,
                    f"成员 {key!r} 的值必须是对象（实际 {type(raw_member).__name__}），已跳过。",
                    "修复 team.json 中该成员的字段结构，或从 members 中移除损坏条目。",
                    severity="error",
                    issue_list=row_issues,
                )
                continue
            agent_id_value = raw_member.get("agent_id")
            member_name_value = raw_member.get("name")
            joined_value = _valid_epoch(raw_member.get("joined_at"))
            missing_identity: list[str] = []
            if not isinstance(agent_id_value, str) or not agent_id_value:
                missing_identity.append("agent_id")
            if not isinstance(member_name_value, str) or not member_name_value:
                missing_identity.append("name")
            if joined_value is None:
                missing_identity.append("joined_at")
            if missing_identity:
                add(
                    "team_member_identity",
                    file_target,
                    f"成员 {key!r} 缺少有效身份字段：{', '.join(missing_identity)}。",
                    "为成员补齐 agent_id、name、joined_at，或移除该成员后重跑 `ih teams validate`。",
                    severity="error",
                    issue_list=row_issues,
                )
            if isinstance(agent_id_value, str) and agent_id_value and agent_id_value != key:
                add(
                    "team_member_id_mismatch",
                    file_target,
                    f"成员键 {key!r} 与成员内部 agent_id={agent_id_value!r} 不一致；视图按成员键寻址。",
                    "让 members 的键与成员 agent_id 保持一致后重跑 `ih teams validate`。",
                    issue_list=row_issues,
                )

            backend_raw = raw_member.get("backend_type")
            if backend_raw not in _BACKEND_TYPES:
                add(
                    "team_member_backend",
                    file_target,
                    f"成员 {key!r} 的 backend_type={backend_raw!r} 无效（可用：{'|'.join(sorted(_BACKEND_TYPES))}）。",
                    "将成员 backend_type 修复为 subprocess/in_process/tmux/iterm2 之一。",
                    issue_list=row_issues,
                )
            backend = backend_raw if isinstance(backend_raw, str) else ""

            raw_status = raw_member.get("status", "active")
            status = ""
            if not isinstance(raw_status, str) or raw_status not in _MEMBER_STATUSES:
                add(
                    "team_member_status",
                    file_target,
                    f"成员 {key!r} 的 status={raw_status!r} 无效（可用：active|idle|stopped）。",
                    "将成员 status 修复为 active/idle/stopped 之一后重跑 `ih teams validate`。",
                    issue_list=row_issues,
                )
                status = raw_status if isinstance(raw_status, str) else ""
            else:
                status = raw_status

            if joined_value is None:
                add(
                    "team_member_joined_at",
                    file_target,
                    f"成员 {key!r} 的 joined_at={raw_member.get('joined_at')!r} 不是有效时间戳，加入时间按未知展示。",
                    "修复成员 joined_at 为秒级 Unix 时间戳。",
                    issue_list=row_issues,
                )

            raw_is_active = raw_member.get("is_active", True)
            if not isinstance(raw_is_active, bool):
                add(
                    "team_member_fields",
                    file_target,
                    f"成员 {key!r} 的 is_active 必须是布尔值（实际 {type(raw_is_active).__name__}）。",
                    "修复该成员的 is_active 字段为 true/false。",
                    issue_list=row_issues,
                )
                is_active = status == "active"
            else:
                is_active = raw_is_active

            bad_fields: list[str] = []
            string_fields = ("agent_type", "model", "prompt", "color", "mode", "session_id", "cwd")
            for field_name in string_fields:
                value = raw_member.get(field_name)
                if value is not None and not isinstance(value, str):
                    bad_fields.append(field_name)
            tmux_pane = raw_member.get("tmux_pane_id", "")
            if tmux_pane is not None and not isinstance(tmux_pane, str):
                bad_fields.append("tmux_pane_id")
            worktree_raw = raw_member.get("worktree_path")
            if worktree_raw is not None and not isinstance(worktree_raw, str):
                bad_fields.append("worktree_path")
            plan_mode_raw = raw_member.get("plan_mode_required", False)
            if not isinstance(plan_mode_raw, bool):
                bad_fields.append("plan_mode_required")
            raw_subs = raw_member.get("subscriptions", [])
            if not isinstance(raw_subs, list) or any(
                not isinstance(item, str) for item in raw_subs
            ):
                bad_fields.append("subscriptions")
            raw_perms = raw_member.get("permissions", [])
            if not isinstance(raw_perms, list) or any(
                not isinstance(item, str) for item in raw_perms
            ):
                bad_fields.append("permissions")
            if bad_fields:
                add(
                    "team_member_fields",
                    file_target,
                    f"成员 {key!r} 字段类型无效：{', '.join(bad_fields)}；无效字段按默认值展示。",
                    "修复这些成员字段的类型后重跑 `ih teams validate`。",
                    issue_list=row_issues,
                )

            worktree_path = worktree_raw if isinstance(worktree_raw, str) else ""
            worktree_exists = False
            if worktree_path:
                try:
                    worktree_exists = Path(worktree_path).expanduser().is_dir()
                except OSError:
                    worktree_exists = False
                if not worktree_exists:
                    add(
                        "team_member_worktree_missing",
                        file_target,
                        f"成员 {key!r} 的 worktree_path 不存在或不是目录：{worktree_path}",
                        "重新创建该 worktree，或清理成员配置中的过期 worktree_path；如不再需要可移除团队。",
                        issue_list=row_issues,
                    )

            prompt_raw = raw_member.get("prompt")
            member_row = {
                "agent_id": key,
                "name": member_name_value if isinstance(member_name_value, str) else "",
                "backend_type": backend,
                "status": status,
                "is_active": is_active,
                "agent_type": raw_member.get("agent_type") if isinstance(raw_member.get("agent_type"), str) else "",
                "model": raw_member.get("model") if isinstance(raw_member.get("model"), str) else "",
                "mode": raw_member.get("mode") if isinstance(raw_member.get("mode"), str) else "",
                "color": raw_member.get("color") if isinstance(raw_member.get("color"), str) else "",
                "joined_at": joined_value or 0.0,
                "joined_at_iso": _iso_from_epoch(joined_value),
                "session_id": raw_member.get("session_id") if isinstance(raw_member.get("session_id"), str) else "",
                "cwd": raw_member.get("cwd") if isinstance(raw_member.get("cwd"), str) else "",
                "worktree_path": worktree_path,
                "worktree_exists": worktree_exists,
                "tmux_pane_id": tmux_pane if isinstance(tmux_pane, str) else "",
                "plan_mode_required": plan_mode_raw if isinstance(plan_mode_raw, bool) else False,
                "subscriptions": [item for item in raw_subs if isinstance(item, str)] if isinstance(raw_subs, list) else [],
                "permissions": [item for item in raw_perms if isinstance(item, str)] if isinstance(raw_perms, list) else [],
                "prompt_chars": len(prompt_raw) if isinstance(prompt_raw, str) else 0,
                "issues": sorted(row_issues),
            }
            members.append(member_row)
            member_ids.add(key)

        name_counts: dict[str, int] = {}
        for member in members:
            member_name = str(member["name"])
            if member_name:
                name_counts[member_name] = name_counts.get(member_name, 0) + 1
        duplicates = sorted(name for name, count in name_counts.items() if count > 1)
        if duplicates:
            add(
                "team_member_duplicate_name",
                file_target,
                f"团队成员名称重复：{', '.join(duplicates)}；按名称路由的消息/权限可能发错人。",
                "为每个成员设置唯一 name（成员仍用不同 agent_id 区分）。",
            )
            for member in members:
                if member["name"] in duplicates:
                    member["issues"] = sorted(set(member["issues"]) | {"team_member_duplicate_name"})

        if lead_id and lead_id not in member_ids:
            add(
                "team_lead_missing",
                file_target,
                f"lead_agent_id={lead_id!r} 不在成员列表中，负责人可能永远不会响应权限请求。",
                "将负责人加入 members，或把 lead_agent_id 改为现有成员；确认无误后重跑 `ih teams validate`。",
            )
        lead_member = next((m for m in members if m["agent_id"] == lead_id), None)
        lead = {
            "agent_id": lead_id,
            "session_id": lead_session,
            "name": str(lead_member["name"]) if lead_member else "",
            "present": lead_member is not None,
        }

    permission_result = _inspect_permissions(team_name, team_dir, problems, issues)
    inboxes = _inspect_inboxes(
        team_name,
        team_dir,
        member_ids,
        members_known,
        problems,
        issues,
    )

    members.sort(key=lambda member: (str(member["agent_id"])))
    active_count = sum(1 for member in members if member["status"] == "active")
    idle_count = sum(1 for member in members if member["status"] == "idle")
    stopped_count = sum(1 for member in members if member["status"] == "stopped")
    unread_count = sum(int(inbox["unread"]) for inbox in inboxes)
    read_count = sum(int(inbox["read"]) for inbox in inboxes)
    corrupt_message_count = sum(int(inbox["corrupt"]) for inbox in inboxes)
    corrupt = bool(issues & _TEAM_CORRUPT_KINDS)
    # Permission and inbox inspection append to the shared ``problems`` list
    # too: include every problem recorded for this team so a corrupt message or
    # permission request can never leave the team marked valid.
    team_all_problems = problems[team_problem_start:]
    has_error = any(problem["severity"] == "error" for problem in team_all_problems)
    team_file_valid = data is not None
    valid = bool(team_file_valid and not corrupt and not has_error)
    row = {
        "name": team_name,
        "dir": str(team_dir),
        "team_file": str(team_file),
        "team_file_exists": team_file_exists,
        "team_file_valid": team_file_valid,
        "valid": valid,
        "corrupt": corrupt,
        "description": description,
        "created_at": _iso_from_epoch(created_at_epoch),
        "created_at_epoch": created_at_epoch,
        "lead": lead,
        "member_count": len(members),
        "active_count": active_count,
        "idle_count": idle_count,
        "stopped_count": stopped_count,
        "pending_permission_count": permission_result["pending_count"],
        "resolved_permission_count": permission_result["resolved_count"],
        "unread_message_count": unread_count,
        "read_message_count": read_count,
        "corrupt_message_count": corrupt_message_count,
        "members": members,
        "team_allowed_paths": team_allowed_paths,
        "allowed_paths": allowed_paths,
        "permissions": permission_result,
        "inboxes": inboxes,
        "metadata": metadata,
        "hidden_pane_ids": hidden_pane_ids,
        "issues": sorted(issues),
        "commands": _team_commands(team_name),
    }
    return row


def _team_commands(team_name: str) -> dict[str, str]:
    quoted = _quote(team_name)
    return {
        "show": f"ih teams show {quoted}",
        "remove": f"ih teams remove {quoted} --yes",
    }


def _permission_field_hint(team_name: str, sub: str, file_name: str) -> str:
    return (
        f"修复或删除 {team_name}/permissions/{sub}/{file_name}，或运行 "
        f"`ih teams validate` 查看完整问题；必要时 `ih teams remove {_quote(team_name)} --yes` 清理整个团队数据。"
    )


def _inspect_permissions(
    team_name: str,
    team_dir: Path,
    problems: list[dict[str, str]],
    issues: set[str],
) -> dict[str, Any]:
    pending_rows: list[dict[str, Any]] = []
    resolved_rows: list[dict[str, Any]] = []
    corrupt_count = 0

    def add(
        kind: str,
        target: str,
        detail: str,
        remedy: str,
        *,
        severity: str = "warning",
        issue_list: set[str] | None = None,
    ) -> None:
        problems.append(_problem(kind, target, detail, remedy, severity=severity))
        issues.add(kind)
        if issue_list is not None:
            issue_list.add(kind)

    permissions_dir = team_dir / "permissions"
    if not (permissions_dir.exists() or permissions_dir.is_symlink()):
        return {
            "pending": pending_rows,
            "resolved": resolved_rows,
            "pending_count": 0,
            "resolved_count": 0,
            "corrupt_count": 0,
        }
    if permissions_dir.is_symlink() or not permissions_dir.is_dir():
        add(
            "permissions_dir_invalid",
            f"{team_name}/permissions",
            f"权限目录不是普通目录：{permissions_dir}",
            "把损坏的 permissions 路径移走后重跑 `ih teams validate`；不要通过符号链接共享权限目录。",
            severity="error",
        )
        return {
            "pending": [],
            "resolved": [],
            "pending_count": 0,
            "resolved_count": 0,
            "corrupt_count": 0,
        }

    for sub in ("pending", "resolved"):
        sub_dir = permissions_dir / sub
        sub_target = f"{team_name}/permissions/{sub}"
        if not (sub_dir.exists() or sub_dir.is_symlink()):
            continue
        if sub_dir.is_symlink() or not sub_dir.is_dir():
            add(
                "permission_subdir_invalid",
                sub_target,
                f"权限子目录不是普通目录：{sub_dir}",
                f"把 {sub_target} 移走后重跑 `ih teams validate`；引擎会按需重建目录。",
                severity="error",
            )
            continue
        try:
            entries = sorted(sub_dir.iterdir(), key=lambda item: item.name)
        except OSError as exc:
            add(
                "permission_subdir_invalid",
                sub_target,
                f"无法读取权限子目录：{exc}",
                f"检查 {sub_target} 的权限与属主后重跑 `ih teams validate`。",
                severity="error",
            )
            continue
        for path in entries:
            file_name = path.name
            if file_name.startswith(".") or not file_name.endswith(".json"):
                continue
            rel_target = f"{team_name}/permissions/{sub}/{file_name}"
            stem = file_name[: -len(".json")]
            row_issues: set[str] = set()
            if not _request_id_valid(stem):
                add(
                    "permission_id_invalid",
                    rel_target,
                    f"权限文件名 {file_name} 的请求 ID 不合法（需以字母/数字开头，仅含字母、数字、.、_、-，最长 128 字符）。",
                    _permission_field_hint(team_name, sub, file_name),
                    issue_list=row_issues,
                )
            if path.is_symlink() or not path.is_file():
                corrupt_count += 1
                add(
                    "permission_file",
                    rel_target,
                    f"权限文件路径不是普通文件（符号链接、目录或设备）：{rel_target}",
                    _permission_field_hint(team_name, sub, file_name),
                    severity="error",
                    issue_list=row_issues,
                )
                continue
            size_bytes = _file_size(path)
            if size_bytes > _MAX_PERMISSION_BYTES:
                add(
                    "permission_large",
                    rel_target,
                    f"权限请求文件较大（{_format_size(size_bytes)}，超过 1 MiB），读取与处理可能较慢。",
                    _permission_field_hint(team_name, sub, file_name),
                    issue_list=row_issues,
                )
            try:
                raw_text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                corrupt_count += 1
                kind = "permission_json" if sub == "pending" else "resolved_permission_json"
                add(
                    kind,
                    rel_target,
                    f"权限请求文件无法读取或不是 UTF-8：{exc}",
                    _permission_field_hint(team_name, sub, file_name),
                    severity="error" if sub == "pending" else "warning",
                    issue_list=row_issues,
                )
                continue
            try:
                parsed = json.loads(raw_text)
            except (json.JSONDecodeError, ValueError) as exc:
                corrupt_count += 1
                kind = "permission_json" if sub == "pending" else "resolved_permission_json"
                add(
                    kind,
                    rel_target,
                    f"权限请求 JSON 解析失败：{exc}",
                    _permission_field_hint(team_name, sub, file_name),
                    severity="error" if sub == "pending" else "warning",
                    issue_list=row_issues,
                )
                continue
            if not isinstance(parsed, dict):
                corrupt_count += 1
                add(
                    "permission_shape",
                    rel_target,
                    f"权限请求 JSON 根必须是对象（实际 {type(parsed).__name__}）。",
                    _permission_field_hint(team_name, sub, file_name),
                    severity="error",
                    issue_list=row_issues,
                )
                continue

            raw_id = parsed.get("id")
            if not isinstance(raw_id, str) or not raw_id.strip():
                add(
                    "permission_id_missing",
                    rel_target,
                    "权限请求缺少有效的字符串 id。",
                    _permission_field_hint(team_name, sub, file_name),
                    severity="error",
                    issue_list=row_issues,
                )
            elif raw_id != stem:
                add(
                    "permission_id_mismatch",
                    rel_target,
                    f"权限请求声明的 id={raw_id!r} 与文件名 {file_name} 不一致。",
                    "让文件名与请求 id 一致，或重新生成该权限请求。",
                    issue_list=row_issues,
                )

            raw_status = parsed.get("status", "pending")
            if not isinstance(raw_status, str) or raw_status not in _PERMISSION_STATUSES:
                add(
                    "permission_status_invalid",
                    rel_target,
                    f"权限请求 status={raw_status!r} 无效（可用：pending|approved|rejected）。",
                    _permission_field_hint(team_name, sub, file_name),
                    issue_list=row_issues,
                )
                status = raw_status if isinstance(raw_status, str) else ""
            else:
                status = raw_status
                if sub == "pending" and status != "pending":
                    add(
                        "permission_status_mismatch",
                        rel_target,
                        f"pending/ 目录中的请求 status={status!r}（应为 pending）。",
                        "把已决议请求移到 resolved/，或重新写入该请求。",
                        issue_list=row_issues,
                    )
                elif sub == "resolved" and status not in {"approved", "rejected"}:
                    add(
                        "permission_status_mismatch",
                        rel_target,
                        f"resolved/ 目录中的请求 status={status!r}（应为 approved 或 rejected）。",
                        "重新决议该请求，或修复 status 后重跑 `ih teams validate`。",
                        issue_list=row_issues,
                    )

            raw_created_at = _alias(parsed, "created_at", "createdAt", None)
            created_at = _valid_epoch(raw_created_at)
            if created_at is None:
                add(
                    "permission_created_at_invalid",
                    rel_target,
                    f"created_at={raw_created_at!r} 不是有效 Unix 时间戳，已按文件修改时间展示。",
                    _permission_field_hint(team_name, sub, file_name),
                    issue_list=row_issues,
                )
                created_at = _valid_epoch(_file_mtime(path)) or 0.0
            resolved_at = _alias(parsed, "resolved_at", "resolvedAt", None)
            resolved_at_number: float | None = None
            if resolved_at is not None:
                resolved_at_number = _finite_number(resolved_at)
                if resolved_at_number is None or resolved_at_number <= 0:
                    add(
                        "permission_fields",
                        rel_target,
                        f"resolved_at={resolved_at!r} 必须是正数时间戳或 null。",
                        _permission_field_hint(team_name, sub, file_name),
                        issue_list=row_issues,
                    )
                    resolved_at_number = None

            field_errors: list[str] = []
            string_required = ("worker_id", "worker_name", "team_name", "tool_name", "tool_use_id", "description")
            for field_name in string_required:
                camel = "".join(
                    part if index == 0 else part.capitalize()
                    for index, part in enumerate(field_name.split("_"))
                )
                value = _alias(parsed, field_name, camel, "")
                if not isinstance(value, str):
                    field_errors.append(field_name)
            for field_name, camel in (
                ("feedback", "feedback"),
                ("resolved_by", "resolvedBy"),
            ):
                value = _alias(parsed, field_name, camel, None)
                if value is not None and not isinstance(value, str):
                    field_errors.append(field_name)
            if not isinstance(parsed.get("input", {}), dict):
                field_errors.append("input")
            suggestions = _alias(parsed, "permission_suggestions", "permissionSuggestions", [])
            if not isinstance(suggestions, list):
                field_errors.append("permission_suggestions")
            updated_input = _alias(parsed, "updated_input", "updatedInput", None)
            if updated_input is not None and not isinstance(updated_input, dict):
                field_errors.append("updated_input")
            updates = _alias(parsed, "permission_updates", "permissionUpdates", None)
            if updates is not None and not isinstance(updates, list):
                field_errors.append("permission_updates")
            if field_errors:
                add(
                    "permission_fields",
                    rel_target,
                    f"权限请求字段类型无效：{', '.join(field_errors)}；无效字段按默认值展示。",
                    _permission_field_hint(team_name, sub, file_name),
                    issue_list=row_issues,
                )

            tool_name = _alias(parsed, "tool_name", "toolName", "")
            worker_id = _alias(parsed, "worker_id", "workerId", "")
            worker_name = _alias(parsed, "worker_name", "workerName", "")
            description = parsed.get("description")
            resolved_by = _alias(parsed, "resolved_by", "resolvedBy", None)
            feedback = parsed.get("feedback")
            suggestions_value = _alias(parsed, "permission_suggestions", "permissionSuggestions", [])
            row = {
                "id": raw_id if isinstance(raw_id, str) else stem,
                "file_name": file_name,
                "tool_name": tool_name if isinstance(tool_name, str) else "",
                "worker_id": worker_id if isinstance(worker_id, str) else "",
                "worker_name": worker_name if isinstance(worker_name, str) else "",
                "description": description if isinstance(description, str) else "",
                "status": status,
                "created_at": created_at,
                "created_at_iso": _iso_from_epoch(created_at),
                "resolved_at": resolved_at_number,
                "resolved_at_iso": _iso_from_epoch(resolved_at_number),
                "resolved_by": resolved_by if isinstance(resolved_by, str) else "",
                "feedback": feedback if isinstance(feedback, str) else "",
                "updated_input_present": isinstance(updated_input, dict) and bool(updated_input),
                "permission_suggestions_count": len(suggestions_value) if isinstance(suggestions_value, list) else 0,
                "issues": sorted(row_issues),
            }
            if sub == "pending":
                pending_rows.append(row)
            else:
                resolved_rows.append(row)

    pending_rows.sort(key=lambda row: (float(row["created_at"]), str(row["id"])))
    resolved_rows.sort(key=lambda row: (float(row["created_at"]), str(row["id"])), reverse=True)
    return {
        "pending": pending_rows,
        "resolved": resolved_rows,
        "pending_count": len(pending_rows),
        "resolved_count": len(resolved_rows),
        "corrupt_count": corrupt_count,
    }


def _agent_id_valid(value: str) -> bool:
    if not value or any(ord(ch) < 32 or ch == "\x7f" for ch in value):
        return False
    try:
        validate_agent_id(value)
    except ValueError:
        return False
    return True


def _inspect_inboxes(
    team_name: str,
    team_dir: Path,
    member_ids: set[str],
    members_known: bool,
    problems: list[dict[str, str]],
    issues: set[str],
) -> list[dict[str, Any]]:
    inboxes: list[dict[str, Any]] = []

    def add(
        kind: str,
        target: str,
        detail: str,
        remedy: str,
        *,
        severity: str = "warning",
        issue_list: set[str] | None = None,
    ) -> None:
        problems.append(_problem(kind, target, detail, remedy, severity=severity))
        issues.add(kind)
        if issue_list is not None:
            issue_list.add(kind)

    agents_dir = team_dir / "agents"
    if not (agents_dir.exists() or agents_dir.is_symlink()):
        return inboxes
    if agents_dir.is_symlink() or not agents_dir.is_dir():
        add(
            "agents_dir_invalid",
            f"{team_name}/agents",
            f"agents 目录不是普通目录：{agents_dir}",
            "把损坏的 agents 路径移走后重跑 `ih teams validate`；不要通过符号链接共享收件箱。",
            severity="error",
        )
        return inboxes
    try:
        agent_entries = sorted(agents_dir.iterdir(), key=lambda item: item.name)
    except OSError as exc:
        add(
            "agents_dir_invalid",
            f"{team_name}/agents",
            f"无法读取 agents 目录：{exc}",
            "检查该目录权限与属主后重跑 `ih teams validate`。",
            severity="error",
        )
        return inboxes

    for agent_dir in agent_entries:
        if agent_dir.name.startswith("."):
            continue
        agent_id = agent_dir.name
        agent_target = f"{team_name}/agents/{agent_id}"
        inbox_issues: set[str] = set()
        if agent_dir.is_symlink() or not agent_dir.is_dir():
            add(
                "agent_dir_invalid",
                agent_target,
                f"agents 下的条目不是普通目录（符号链接或文件）：{agent_id}",
                f"移走 {agent_target} 或创建真实目录后重跑 `ih teams validate`。",
                severity="error",
            )
            continue
        if not _agent_id_valid(agent_id):
            add(
                "agent_id_invalid",
                agent_target,
                f"agent 目录名 {agent_id!r} 不是合法 agent id。",
                "把该目录重命名为合法的 agent id，或移走后重跑 `ih teams validate`。",
                issue_list=inbox_issues,
            )
        orphan = bool(members_known and agent_id not in member_ids)
        if orphan:
            add(
                "inbox_orphan_agent",
                agent_target,
                f"agent 目录 {agent_id} 不在 team.json 的成员列表中（孤儿收件箱）。",
                f"确认是否仍有 worker 使用该邮箱；不再需要时删除 {agent_target}，或把 agent 加回团队成员。",
                issue_list=inbox_issues,
            )
        inbox = agent_dir / "inbox"
        inbox_target = f"{agent_target}/inbox"
        inbox_exists = inbox.exists() or inbox.is_symlink()
        unread_count = 0
        read_count = 0
        corrupt_count = 0
        size_bytes = 0
        previews: list[dict[str, Any]] = []
        if inbox_exists:
            if inbox.is_symlink() or not inbox.is_dir():
                add(
                    "inbox_dir_invalid",
                    inbox_target,
                    f"收件箱路径不是普通目录：{inbox}",
                    f"移走损坏的 {inbox_target}，引擎会按需重建收件箱。",
                    severity="error",
                    issue_list=inbox_issues,
                )
            else:
                try:
                    message_entries = sorted(inbox.iterdir(), key=lambda item: item.name)
                except OSError as exc:
                    add(
                        "inbox_dir_invalid",
                        inbox_target,
                        f"无法读取收件箱目录：{exc}",
                        f"检查 {inbox_target} 的权限与属主后重跑 `ih teams validate`。",
                        severity="error",
                        issue_list=inbox_issues,
                    )
                    message_entries = []
                for message_path in message_entries:
                    message_name = message_path.name
                    if message_name.startswith(".") or not message_name.endswith(".json"):
                        continue
                    message_target = f"{inbox_target}/{message_name}"
                    message_issues: set[str] = set()
                    if message_path.is_symlink() or not message_path.is_file():
                        corrupt_count += 1
                        add(
                            "message_file",
                            message_target,
                            "消息文件路径不是普通文件（符号链接、目录或设备），已跳过。",
                            f"移走损坏的消息文件 {message_target} 后重跑 `ih teams validate`。",
                            severity="error",
                            issue_list=message_issues,
                        )
                        inbox_issues.update(message_issues)
                        continue
                    message_size = _file_size(message_path)
                    size_bytes += message_size
                    if message_size > _MAX_MESSAGE_BYTES:
                        add(
                            "message_large",
                            message_target,
                            f"消息文件较大（{_format_size(message_size)}，超过 1 MiB），读取可能较慢。",
                            f"如消息不再需要，可删除 {message_target}；否则保留并在归档后清理。",
                            issue_list=message_issues,
                        )
                    try:
                        raw_message = message_path.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError) as exc:
                        corrupt_count += 1
                        add(
                            "message_json",
                            message_target,
                            f"消息文件无法读取或不是 UTF-8：{exc}",
                            f"移走损坏的消息文件 {message_target} 后重跑 `ih teams validate`。",
                            severity="error",
                            issue_list=message_issues,
                        )
                        inbox_issues.update(message_issues)
                        continue
                    try:
                        parsed = json.loads(raw_message)
                    except (json.JSONDecodeError, ValueError) as exc:
                        corrupt_count += 1
                        add(
                            "message_json",
                            message_target,
                            f"消息 JSON 解析失败：{exc}",
                            f"移走损坏的消息文件 {message_target} 后重跑 `ih teams validate`。",
                            severity="error",
                            issue_list=message_issues,
                        )
                        inbox_issues.update(message_issues)
                        continue
                    if not isinstance(parsed, dict):
                        corrupt_count += 1
                        add(
                            "message_shape",
                            message_target,
                            f"消息 JSON 根必须是对象（实际 {type(parsed).__name__}）。",
                            f"移走损坏的消息文件 {message_target} 后重跑 `ih teams validate`。",
                            severity="error",
                            issue_list=message_issues,
                        )
                        inbox_issues.update(message_issues)
                        continue
                    shape_bad: list[str] = []
                    message_id = parsed.get("id")
                    sender = parsed.get("sender")
                    recipient = parsed.get("recipient")
                    payload = parsed.get("payload", {})
                    timestamp = _valid_epoch(parsed.get("timestamp"))
                    read_value = parsed.get("read", False)
                    if not isinstance(message_id, str) or not message_id:
                        shape_bad.append("id")
                    if not isinstance(sender, str):
                        shape_bad.append("sender")
                    if not isinstance(recipient, str):
                        shape_bad.append("recipient")
                    if not isinstance(payload, dict):
                        shape_bad.append("payload")
                    if timestamp is None:
                        shape_bad.append("timestamp")
                    if not isinstance(read_value, bool):
                        shape_bad.append("read")
                    if shape_bad:
                        corrupt_count += 1
                        add(
                            "message_shape",
                            message_target,
                            f"消息字段无效：{', '.join(shape_bad)}。",
                            f"移走损坏的消息文件 {message_target} 后重跑 `ih teams validate`。",
                            severity="error",
                            issue_list=message_issues,
                        )
                        inbox_issues.update(message_issues)
                        continue
                    message_type = parsed.get("type")
                    if not isinstance(message_type, str) or message_type not in _MESSAGE_TYPES:
                        corrupt_count += 1
                        add(
                            "message_type_invalid",
                            message_target,
                            f"消息 type={message_type!r} 不在支持列表中：{'|'.join(sorted(_MESSAGE_TYPES))}。",
                            "保留可识别的消息类型；若文件已损坏可移走后重跑 `ih teams validate`。",
                            severity="error",
                            issue_list=message_issues,
                        )
                        inbox_issues.update(message_issues)
                        continue
                    assert isinstance(message_id, str)
                    assert isinstance(sender, str)
                    assert isinstance(payload, dict)
                    assert timestamp is not None
                    if read_value:
                        read_count += 1
                    else:
                        unread_count += 1
                        previews.append(
                            {
                                "id": message_id,
                                "message_type": message_type,
                                "sender": sender,
                                "summary": _message_summary(payload),
                                "timestamp_iso": _iso_from_epoch(timestamp),
                            }
                        )
                    inbox_issues.update(message_issues)
        previews.sort(
            key=lambda item: (str(item["timestamp_iso"]), str(item["id"])),
            reverse=True,
        )
        inbox_row = {
            "agent_id": agent_id,
            "dir": str(inbox),
            "member_known": agent_id in member_ids,
            "inbox_exists": inbox_exists,
            "unread": unread_count,
            "read": read_count,
            "total": unread_count + read_count,
            "corrupt": corrupt_count,
            "orphan": orphan,
            "size_bytes": size_bytes,
            "issues": sorted(inbox_issues),
            "unread_previews": previews[:_MAX_UNREAD_PREVIEWS],
        }
        inboxes.append(inbox_row)

    inboxes.sort(key=lambda row: str(row["agent_id"]))
    return inboxes


def build_teams_inventory() -> dict[str, Any]:
    """Return the read-only Teams & Swarm workbench inventory (never creates dirs)."""
    root = teams_root()
    problems: list[dict[str, str]] = []
    rows: list[dict[str, Any]] = []
    root_exists = False
    if root.is_symlink():
        problems.append(
            _problem(
                "teams_root_symlink",
                str(root),
                f"团队根目录是符号链接，拒绝跟随：{root}",
                "把团队数据移到真实目录（例如 `~/.iterate-harness/teams`），移除符号链接后重跑 `ih teams validate`。",
                severity="error",
            )
        )
    elif root.exists() and not root.is_dir():
        problems.append(
            _problem(
                "teams_root_not_dir",
                str(root),
                f"团队根路径不是目录：{root}",
                "把该路径移走后重新创建团队，或让 `~/.iterate-harness/teams` 成为普通目录。",
                severity="error",
            )
        )
    elif root.is_dir():
        root_exists = True
        try:
            entries = sorted(root.iterdir(), key=lambda item: item.name)
        except OSError as exc:
            problems.append(
                _problem(
                    "teams_root_unreadable",
                    str(root),
                    f"无法读取团队根目录：{exc}",
                    "检查 `~/.iterate-harness/teams` 的权限与属主后重跑 `ih teams validate`。",
                    severity="error",
                )
            )
            entries = []
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_symlink():
                problems.append(
                    _problem(
                        "team_dir_invalid",
                        entry.name,
                        f"团队目录是符号链接，拒绝跟随：{entry}",
                        f"把真实团队数据移到 teams/{entry.name} 并移除符号链接后重跑 `ih teams validate`。",
                        severity="error",
                    )
                )
                continue
            if not entry.is_dir():
                problems.append(
                    _problem(
                        "team_entry_not_dir",
                        entry.name,
                        f"团队根目录下的条目不是普通目录：{entry.name}",
                        f"移走或归档该条目（{entry}）后重跑 `ih teams validate`；团队数据必须是 teams/<name>/ 目录。",
                    )
                )
                continue
            rows.append(_inspect_team(entry.name, entry, problems))

    rows.sort(key=lambda row: str(row["name"]))
    problems.sort(
        key=lambda problem: (
            _SEVERITY_ORDER.get(problem.get("severity", "warning"), 3),
            problem.get("kind", ""),
            problem.get("target", ""),
        )
    )
    error_count = sum(1 for problem in problems if problem["severity"] == "error")
    warning_count = sum(1 for problem in problems if problem["severity"] == "warning")
    unknown_status_count = sum(
        1
        for row in rows
        for member in row["members"]
        if member["status"] not in _MEMBER_STATUSES
    )
    summary = {
        "team_count": len(rows),
        "valid_team_count": sum(1 for row in rows if row["valid"]),
        "corrupt_team_count": sum(1 for row in rows if row["corrupt"]),
        "member_count": sum(int(row["member_count"]) for row in rows),
        "active_count": sum(int(row["active_count"]) for row in rows),
        "idle_count": sum(int(row["idle_count"]) for row in rows),
        "stopped_count": sum(int(row["stopped_count"]) for row in rows),
        "unknown_status_count": unknown_status_count,
        "pending_permission_count": sum(
            int(row["pending_permission_count"]) for row in rows
        ),
        "resolved_permission_count": sum(
            int(row["resolved_permission_count"]) for row in rows
        ),
        "unread_message_count": sum(
            int(row["unread_message_count"]) for row in rows
        ),
        "read_message_count": sum(int(row["read_message_count"]) for row in rows),
        "corrupt_message_count": sum(
            int(row["corrupt_message_count"]) for row in rows
        ),
        "problem_count": len(problems),
        "error_count": error_count,
        "warning_count": warning_count,
        "severity": "error" if error_count else ("warning" if warning_count else "ok"),
    }
    return {
        "generated_at": _now_iso(),
        "teams_root": str(root),
        "teams_root_exists": root_exists,
        "teams": rows,
        "problems": problems,
        "summary": summary,
        "commands": {
            "list": "ih teams list",
            "validate": "ih teams validate",
            "export": "ih teams export --format markdown",
        },
    }


def build_team_detail(team_name: str) -> dict[str, Any] | None:
    """Return one team plus its problems, or ``None`` when the team is unknown."""
    if not isinstance(team_name, str) or not team_name:
        return None
    inventory = build_teams_inventory()
    team = next(
        (row for row in inventory["teams"] if row["name"] == team_name),
        None,
    )
    if team is None:
        return None
    prefix = f"{team_name}/"
    problems = [
        problem
        for problem in inventory["problems"]
        if problem["target"] == team_name or problem["target"].startswith(prefix)
    ]
    quoted = _quote(team_name)
    return {
        "generated_at": _now_iso(),
        "teams_root": inventory["teams_root"],
        "team": team,
        "problems": problems,
        "commands": {
            "show": f"ih teams show {quoted}",
            "remove": f"ih teams remove {quoted} --yes",
            "validate": "ih teams validate",
            "export": "ih teams export --format markdown",
        },
    }


def _severity_label(severity: str) -> str:
    return {"error": "错误", "warning": "警告", "info": "提示"}.get(severity, severity)


def _team_state_label(row: dict[str, Any]) -> str:
    if row.get("corrupt"):
        return "异常"
    if int(row.get("member_count") or 0) == 0:
        return "空团队"
    if row.get("issues"):
        return "有警告"
    return "正常"


def _problem_lines(problems: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for problem in problems:
        lines.append(
            f" [{problem.get('severity')}] teams/{problem.get('kind')} "
            f"{problem.get('target')}: {problem.get('detail')}"
        )
        if problem.get("remedy"):
            lines.append(f"   remedy: {problem.get('remedy')}")
    return lines


def render_teams_inventory(
    inventory: dict[str, Any], *, limit: int | None = None
) -> str:
    """Render the Teams & Swarm inventory as copyable terminal text."""
    summary = inventory.get("summary") or {}
    rows = inventory.get("teams") or []
    shown = rows[:limit] if limit is not None and limit > 0 else rows
    lines = ["团队协作工作台（Teams & Swarm：团队 / 成员 / 权限审批 / 收件箱）"]
    lines.append(
        f"团队根目录: {inventory.get('teams_root', '')}"
        f"（{'存在' if inventory.get('teams_root_exists') else '不存在'}）"
    )
    lines.append(
        f"摘要: severity={summary.get('severity')} teams={summary.get('team_count', 0)} "
        f"valid={summary.get('valid_team_count', 0)} corrupt={summary.get('corrupt_team_count', 0)} "
        f"members={summary.get('member_count', 0)} "
        f"(active={summary.get('active_count', 0)}, idle={summary.get('idle_count', 0)}, "
        f"stopped={summary.get('stopped_count', 0)}) "
        f"pending={summary.get('pending_permission_count', 0)} "
        f"unread={summary.get('unread_message_count', 0)} "
        f"problems={summary.get('problem_count', 0)}"
    )
    lines.append("")
    if rows:
        header = f"团队（{len(rows)} 个"
        if limit is not None and limit > 0 and len(shown) < len(rows):
            header += f"，显示前 {len(shown)} 个"
        header += "）："
        lines.append(header)
        for index, row in enumerate(shown, start=1):
            lead = row.get("lead") or {}
            lines.append(
                f" {index}. [{row.get('name')}] {_team_state_label(row)} · "
                f"{_single_line(row.get('description')) or '(无描述)'}"
            )
            lines.append(
                f"    成员 {row.get('member_count', 0)} "
                f"(active={row.get('active_count', 0)}, idle={row.get('idle_count', 0)}, "
                f"stopped={row.get('stopped_count', 0)}) · "
                f"待审批权限 {row.get('pending_permission_count', 0)} · "
                f"已解决 {row.get('resolved_permission_count', 0)} · "
                f"未读消息 {row.get('unread_message_count', 0)} · "
                f"负责人 {lead.get('name') or lead.get('agent_id') or '—'}"
                f"{'' if lead.get('present') else '（缺失）'}"
            )
            lines.append(
                f"    团队文件: {row.get('team_file')} · "
                f"创建时间: {_format_epoch(row.get('created_at_epoch'))}"
            )
            if row.get("issues"):
                lines.append("    问题: " + "、".join(row["issues"]))
            lines.append(
                f"    命令: {row['commands']['show']} | {row['commands']['remove']}"
            )
    else:
        lines.append("团队（0 个）：尚未创建任何持久化团队。")

    problems = inventory.get("problems") or []
    lines.append("")
    if problems:
        lines.append(f"需要处理的问题（{len(problems)}）：")
        lines.extend(_problem_lines(problems))
    else:
        lines.append("没有发现问题。")

    lines.append("")
    lines.append(
        "命令: "
        + " | ".join(str(value) for value in (inventory.get("commands") or {}).values())
    )
    return "\n".join(lines)


def teams_to_markdown(
    inventory: dict[str, Any], *, limit: int | None = None
) -> str:
    """Render the Teams & Swarm inventory as a portable Markdown document."""
    summary = inventory.get("summary") or {}
    rows = inventory.get("teams") or []
    shown = rows[:limit] if limit is not None and limit > 0 else rows
    lines = [
        "# 团队协作 / Teams & Swarm",
        "",
        f"- 团队根目录：`{inventory.get('teams_root', '')}`"
        f"（{'存在' if inventory.get('teams_root_exists') else '不存在'}）",
        f"- 摘要：`severity={summary.get('severity')}` · "
        f"teams {summary.get('team_count', 0)} · "
        f"members {summary.get('member_count', 0)} · "
        f"pending {summary.get('pending_permission_count', 0)} · "
        f"unread {summary.get('unread_message_count', 0)}",
        "",
        "## 团队",
        "",
        "| 团队 | 状态 | 描述 | 成员 | 待审批权限 | 未读消息 | 创建时间 | 问题 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in shown:
        lines.append(
            f"| `{_cell(row.get('name'))}` | {_cell(_team_state_label(row))} | "
            f"{_cell(row.get('description'))} | "
            f"{row.get('member_count', 0)} (active {row.get('active_count', 0)} / "
            f"idle {row.get('idle_count', 0)} / stopped {row.get('stopped_count', 0)}) | "
            f"{row.get('pending_permission_count', 0)} | "
            f"{row.get('unread_message_count', 0)} | "
            f"{_format_epoch(row.get('created_at_epoch'))} | "
            f"{_cell('、'.join(row.get('issues') or []))} |"
        )
    if not shown:
        lines.append("| （无） | | | | | | | |")
    problems = inventory.get("problems") or []
    lines.extend(["", "## 问题", ""])
    if not problems:
        lines.append("没有发现问题。")
    else:
        for problem in problems:
            lines.append(
                f"- [{_cell(problem.get('severity'))}] "
                f"`teams/{_cell(problem.get('kind'))}` "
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
            f"- teams: {summary.get('team_count', 0)} · "
            f"valid: {summary.get('valid_team_count', 0)} · "
            f"corrupt: {summary.get('corrupt_team_count', 0)}",
            f"- members: {summary.get('member_count', 0)} · "
            f"active: {summary.get('active_count', 0)} · "
            f"idle: {summary.get('idle_count', 0)} · "
            f"stopped: {summary.get('stopped_count', 0)}",
            f"- permissions: pending {summary.get('pending_permission_count', 0)} · "
            f"resolved {summary.get('resolved_permission_count', 0)}",
            f"- messages: unread {summary.get('unread_message_count', 0)} · "
            f"read {summary.get('read_message_count', 0)} · "
            f"corrupt {summary.get('corrupt_message_count', 0)}",
            f"- problems: {summary.get('problem_count', 0)} "
            f"(errors: {summary.get('error_count', 0)}, "
            f"warnings: {summary.get('warning_count', 0)})",
        ]
    )
    return "\n".join(lines) + "\n"


def render_team_detail(detail: dict[str, Any]) -> str:
    """Render one team detail as copyable terminal text."""
    team = detail.get("team") or {}
    lead = team.get("lead") or {}
    lines = [f"团队 {team.get('name', '')} — {_team_state_label(team)}"]
    lines.append(f"  目录: {team.get('dir', '')}")
    lines.append(f"  描述: {_single_line(team.get('description')) or '(无描述)'}")
    lines.append(
        f"  创建时间: {_format_epoch(team.get('created_at_epoch'))} · "
        f"团队文件有效={'是' if team.get('team_file_valid') else '否'}"
    )
    lines.append(
        f"  负责人: {lead.get('name') or '—'} ({lead.get('agent_id') or '—'}) · "
        f"会话 {lead.get('session_id') or '—'} · "
        f"{'在成员中' if lead.get('present') else '不在成员中'}"
    )
    lines.append(
        f"  成员: {team.get('member_count', 0)} "
        f"(active={team.get('active_count', 0)}, idle={team.get('idle_count', 0)}, "
        f"stopped={team.get('stopped_count', 0)})"
    )
    lines.append(
        f"  权限: 待审批 {team.get('pending_permission_count', 0)} · "
        f"已解决 {team.get('resolved_permission_count', 0)} · "
        f"损坏 {int((team.get('permissions') or {}).get('corrupt_count') or 0)}"
    )
    lines.append(
        f"  消息: 未读 {team.get('unread_message_count', 0)} · "
        f"已读 {team.get('read_message_count', 0)} · "
        f"损坏 {team.get('corrupt_message_count', 0)}"
    )
    allowed = team.get("allowed_paths") or []
    team_allowed = team.get("team_allowed_paths") or []
    if allowed or team_allowed:
        lines.append("  允许路径:")
        for path in allowed:
            lines.append(f"    - {path}")
        for item in team_allowed:
            lines.append(
                f"    - {item.get('path')} ({item.get('tool_name') or '—'}, by {item.get('added_by') or '—'})"
            )
    metadata = team.get("metadata") or {}
    if metadata:
        lines.append("  metadata keys: " + ", ".join(sorted(str(key) for key in metadata)))

    members = team.get("members") or []
    lines.append("")
    lines.append(f"成员（{len(members)}）：")
    if members:
        for member in members:
            worktree = member.get("worktree_path") or ""
            worktree_text = (
                f" · worktree {worktree}{'' if member.get('worktree_exists') else '（不存在）'}"
                if worktree
                else ""
            )
            lines.append(
                f"  - {member.get('agent_id')} / {member.get('name') or '—'} · "
                f"{member.get('status') or 'unknown'} · {member.get('backend_type') or '—'} · "
                f"model={member.get('model') or '—'}{worktree_text}"
            )
            if member.get("issues"):
                lines.append("    问题: " + "、".join(member["issues"]))
    else:
        lines.append("  （无成员）")

    permissions = team.get("permissions") or {}
    for sub, label in (("pending", "待审批权限"), ("resolved", "已解决权限")):
        rows = permissions.get(sub) or []
        lines.append("")
        lines.append(f"{label}（{len(rows)}）：")
        if rows:
            for row in rows:
                lines.append(
                    f"  - [{row.get('id')}] {row.get('tool_name') or '—'} · "
                    f"{row.get('status') or '—'} · by {row.get('worker_name') or row.get('worker_id') or '—'} · "
                    f"{row.get('created_at_iso') or '未知时间'} · {row.get('description') or ''}"
                )
                if row.get("issues"):
                    lines.append("    问题: " + "、".join(row["issues"]))
        else:
            lines.append("  （无）")

    inboxes = team.get("inboxes") or []
    lines.append("")
    lines.append(f"收件箱（{len(inboxes)}）：")
    if inboxes:
        for inbox in inboxes:
            extra = " · 孤儿" if inbox.get("orphan") else ""
            lines.append(
                f"  - {inbox.get('agent_id')} · 未读 {inbox.get('unread', 0)} · "
                f"已读 {inbox.get('read', 0)} · 损坏 {inbox.get('corrupt', 0)} · "
                f"{_format_size(inbox.get('size_bytes'))}{extra}"
            )
            for preview in inbox.get("unread_previews") or []:
                lines.append(
                    f"      · [{preview.get('message_type')}] {preview.get('sender')}: "
                    f"{preview.get('summary') or '(无摘要)'} "
                    f"({preview.get('timestamp_iso') or '未知时间'})"
                )
            if inbox.get("issues"):
                lines.append("    问题: " + "、".join(inbox["issues"]))
    else:
        lines.append("  （无）")

    problems = detail.get("problems") or []
    lines.append("")
    if problems:
        lines.append(f"问题（{len(problems)}）：")
        lines.extend(_problem_lines(problems))
    else:
        lines.append("没有发现问题。")
    commands = detail.get("commands") or {}
    if commands:
        lines.append("")
        lines.append("命令: " + " | ".join(str(value) for value in commands.values()))
    return "\n".join(lines)


__all__ = [
    "build_team_detail",
    "build_teams_inventory",
    "render_team_detail",
    "render_teams_inventory",
    "teams_root",
    "teams_to_markdown",
]
