"""Tests for the Teams & Swarm inventory (design §17.3 P27).

Pins the read-only projection shared by ``ih teams list|show|validate|export``,
the ``teams`` doctor check and ``GET /api/v1/teams``: persisted team layout,
healthy counts, every integrity classification with severity and remedy, and
the text/Markdown/terminal renderers. Every test redirects ``Path.home`` so the
real ``~/.iterate-harness/teams`` is never read or created.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from iterate_harness.swarm.teams_inventory import (
    build_team_detail,
    build_teams_inventory,
    render_team_detail,
    render_teams_inventory,
    teams_root,
    teams_to_markdown,
)

MICRO = "\u00b5"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))
    return tmp_path


def _teams_root(home: Path) -> Path:
    return home / ".iterate-harness" / "teams"


def _write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    path.write_text(text, encoding="utf-8")
    return path


def _member(
    agent_id: str,
    name: str,
    *,
    status: str = "active",
    backend_type: str = "in_process",
    **overrides: Any,
) -> dict[str, Any]:
    member: dict[str, Any] = {
        "agent_id": agent_id,
        "name": name,
        "backend_type": backend_type,
        "status": status,
        "is_active": status == "active",
        "agent_type": "general",
        "model": "claude-test",
        "mode": "default",
        "color": "blue",
        "joined_at": 1_700_000_100.0,
        "session_id": f"session-{name}",
        "cwd": "/repo",
        "worktree_path": None,
        "prompt": "do the work",
        "plan_mode_required": False,
        "tmux_pane_id": "",
        "subscriptions": [],
        "permissions": [],
    }
    member.update(overrides)
    return member


def _team(name: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "description": "alpha delivery",
        "created_at": 1_700_000_000.0,
        "lead_agent_id": f"lead@{name}",
        "lead_session_id": "lead-session",
        "hidden_pane_ids": [],
        "members": {
            f"lead@{name}": _member(f"lead@{name}", "lead"),
            f"worker@{name}": _member(f"worker@{name}", "worker", status="idle"),
        },
        "team_allowed_paths": [
            {
                "path": "/repo/src",
                "tool_name": "Edit",
                "added_by": f"lead@{name}",
                "added_at": 1_700_000_010.0,
            }
        ],
        "allowed_paths": ["/repo/docs"],
        "metadata": {"repo": "demo"},
    }
    payload.update(overrides)
    return payload


def _permission(request_id: str, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": request_id,
        "worker_id": "worker@alpha",
        "worker_name": "worker",
        "team_name": "alpha",
        "tool_name": "Bash",
        "tool_use_id": "toolu_1",
        "description": "run the test suite",
        "input": {"command": "pytest"},
        "permission_suggestions": [],
        "worker_color": None,
        "status": "pending",
        "resolved_by": None,
        "resolved_at": None,
        "feedback": None,
        "updated_input": None,
        "permission_updates": None,
        "created_at": 1_700_000_200.0,
    }
    row.update(overrides)
    return row


def _message(message_id: str, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": message_id,
        "type": "user_message",
        "sender": "lead@alpha",
        "recipient": "worker@alpha",
        "payload": {"content": "please check the build"},
        "timestamp": 1_700_000_300.0,
        "read": False,
    }
    row.update(overrides)
    return row


def _make_healthy_team(home: Path, name: str = "alpha") -> Path:
    """Create a complete, warning-free team under *home*."""
    team_dir = _teams_root(home) / name
    _write_json(team_dir / "team.json", _team(name))
    _write_json(
        team_dir / "permissions" / "pending" / "req-1.json",
        _permission("req-1"),
    )
    _write_json(
        team_dir / "permissions" / "resolved" / "req-0.json",
        _permission(
            "req-0",
            status="approved",
            resolved_by="leader",
            resolved_at=1_700_000_250.0,
            feedback="ok",
        ),
    )
    _write_json(
        team_dir / "agents" / f"worker@{name}" / "inbox" / "m-unread.json",
        _message("m-unread"),
    )
    _write_json(
        team_dir / "agents" / f"worker@{name}" / "inbox" / "m-read.json",
        _message("m-read", read=True, timestamp=1_700_000_100.0),
    )
    return team_dir


def _kinds(inventory: dict[str, Any]) -> list[str]:
    return [problem["kind"] for problem in inventory["problems"]]


def _find_problem(inventory: dict[str, Any], kind: str) -> dict[str, Any]:
    matches = [p for p in inventory["problems"] if p["kind"] == kind]
    assert matches, f"no problem {kind!r}; got {_kinds(inventory)}"
    return matches[0]


# ---------------------------------------------------------------------------
# Empty / read-only baseline
# ---------------------------------------------------------------------------


def test_empty_inventory_is_read_only_and_healthy(isolated_home: Path) -> None:
    root = teams_root()
    assert root == _teams_root(isolated_home)
    assert not root.exists()

    inventory = build_teams_inventory()

    assert inventory["teams_root"] == str(root)
    assert inventory["teams_root_exists"] is False
    assert inventory["teams"] == []
    assert inventory["problems"] == []
    assert inventory["generated_at"]
    summary = inventory["summary"]
    assert summary["team_count"] == 0
    assert summary["member_count"] == 0
    assert summary["pending_permission_count"] == 0
    assert summary["unread_message_count"] == 0
    assert summary["problem_count"] == 0
    assert summary["severity"] == "ok"
    assert inventory["commands"] == {
        "list": "ih teams list",
        "validate": "ih teams validate",
        "export": "ih teams export --format markdown",
    }
    # Read-only: listing never materialises ~/.iterate-harness or any subdir.
    assert not (isolated_home / ".iterate-harness").exists()
    assert not (isolated_home / "data").exists()
    assert build_team_detail("alpha") is None


def test_empty_renders_text_markdown_and_detail(isolated_home: Path) -> None:
    inventory = build_teams_inventory()

    text = render_teams_inventory(inventory)
    assert "团队协作工作台" in text
    assert "不存在" in text
    assert "severity=ok teams=0" in text
    assert "尚未创建任何持久化团队" in text
    assert "没有发现问题" in text
    assert "ih teams list | ih teams validate | ih teams export --format markdown" in text

    markdown = teams_to_markdown(inventory)
    assert markdown.startswith("# 团队协作 / Teams & Swarm")
    assert "| （无） |" in markdown
    assert "没有发现问题。" in markdown
    assert "- severity: `ok`" in markdown
    assert not _teams_root(isolated_home).exists()


# ---------------------------------------------------------------------------
# Healthy inventory
# ---------------------------------------------------------------------------


def test_healthy_team_inventory_counts_and_detail(isolated_home: Path) -> None:
    _make_healthy_team(isolated_home)

    inventory = build_teams_inventory()

    assert inventory["teams_root_exists"] is True
    assert inventory["problems"] == []
    summary = inventory["summary"]
    assert summary["team_count"] == 1
    assert summary["valid_team_count"] == 1
    assert summary["corrupt_team_count"] == 0
    assert summary["member_count"] == 2
    assert summary["active_count"] == 1
    assert summary["idle_count"] == 1
    assert summary["stopped_count"] == 0
    assert summary["pending_permission_count"] == 1
    assert summary["resolved_permission_count"] == 1
    assert summary["unread_message_count"] == 1
    assert summary["read_message_count"] == 1
    assert summary["corrupt_message_count"] == 0
    assert summary["problem_count"] == 0
    assert summary["severity"] == "ok"

    row = inventory["teams"][0]
    assert row["name"] == "alpha"
    assert row["valid"] is True
    assert row["corrupt"] is False
    assert row["team_file_exists"] is True
    assert row["team_file_valid"] is True
    assert row["description"] == "alpha delivery"
    assert row["created_at"] == "2023-11-14T22:13:20+00:00"
    assert row["created_at_epoch"] == 1_700_000_000.0
    assert row["lead"] == {
        "agent_id": "lead@alpha",
        "session_id": "lead-session",
        "name": "lead",
        "present": True,
    }
    assert row["member_count"] == 2
    assert row["issues"] == []
    assert row["hidden_pane_ids"] == []
    assert row["metadata"] == {"repo": "demo"}
    assert row["allowed_paths"] == ["/repo/docs"]
    assert row["team_allowed_paths"] == [
        {
            "path": "/repo/src",
            "tool_name": "Edit",
            "added_by": "lead@alpha",
            "added_at": 1_700_000_010.0,
        }
    ]
    assert row["commands"] == {
        "show": "ih teams show alpha",
        "remove": "ih teams remove alpha --yes",
    }
    members = {m["agent_id"]: m for m in row["members"]}
    assert set(members) == {"lead@alpha", "worker@alpha"}
    assert members["worker@alpha"]["status"] == "idle"
    assert members["worker@alpha"]["is_active"] is False
    assert members["worker@alpha"]["prompt_chars"] == len("do the work")
    assert members["worker@alpha"]["worktree_exists"] is False
    assert members["worker@alpha"]["issues"] == []

    pending = row["permissions"]["pending"]
    assert [p["id"] for p in pending] == ["req-1"]
    assert pending[0]["status"] == "pending"
    assert pending[0]["tool_name"] == "Bash"
    assert pending[0]["worker_name"] == "worker"
    assert pending[0]["created_at_iso"] == "2023-11-14T22:16:40+00:00"
    assert pending[0]["issues"] == []
    resolved = row["permissions"]["resolved"]
    assert [p["id"] for p in resolved] == ["req-0"]
    assert resolved[0]["status"] == "approved"
    assert resolved[0]["resolved_by"] == "leader"
    assert resolved[0]["resolved_at"] == 1_700_000_250.0
    assert resolved[0]["resolved_at_iso"] == "2023-11-14T22:17:30+00:00"
    assert resolved[0]["feedback"] == "ok"

    inboxes = row["inboxes"]
    assert len(inboxes) == 1
    inbox = inboxes[0]
    assert inbox["agent_id"] == "worker@alpha"
    assert inbox["member_known"] is True
    assert inbox["orphan"] is False
    assert inbox["inbox_exists"] is True
    assert inbox["unread"] == 1
    assert inbox["read"] == 1
    assert inbox["total"] == 2
    assert inbox["corrupt"] == 0
    assert inbox["issues"] == []
    assert inbox["unread_previews"] == [
        {
            "id": "m-unread",
            "message_type": "user_message",
            "sender": "lead@alpha",
            "summary": "please check the build",
            "timestamp_iso": "2023-11-14T22:18:20+00:00",
        }
    ]

    detail = build_team_detail("alpha")
    assert detail is not None
    assert detail["team"]["name"] == "alpha"
    assert detail["problems"] == []
    assert detail["commands"] == {
        "show": "ih teams show alpha",
        "remove": "ih teams remove alpha --yes",
        "validate": "ih teams validate",
        "export": "ih teams export --format markdown",
    }
    assert build_team_detail("missing") is None
    assert build_team_detail("") is None


def test_listed_team_names_are_sorted_and_limited(isolated_home: Path) -> None:
    for name in ("zeta", "alpha", "middle"):
        _write_json(_teams_root(isolated_home) / name / "team.json", _team(name))

    inventory = build_teams_inventory()
    assert [row["name"] for row in inventory["teams"]] == ["alpha", "middle", "zeta"]

    text = render_teams_inventory(inventory, limit=1)
    assert "显示前 1 个" in text
    assert "[alpha]" in text
    assert "[zeta]" not in text
    markdown = teams_to_markdown(inventory, limit=2)
    assert "`alpha`" in markdown and "`middle`" in markdown
    assert "`zeta`" not in markdown
    # limit <= 0 is treated as "no limit" rather than an empty view.
    assert "[zeta]" in render_teams_inventory(inventory, limit=0)


def test_commands_quote_team_names_with_spaces(isolated_home: Path) -> None:
    name = "team one"
    _write_json(_teams_root(isolated_home) / name / "team.json", _team(name))
    inventory = build_teams_inventory()
    row = inventory["teams"][0]
    assert row["commands"]["show"] == "ih teams show 'team one'"
    assert row["commands"]["remove"] == "ih teams remove 'team one' --yes"
    detail = build_team_detail(name)
    assert detail is not None
    assert detail["commands"]["show"] == "ih teams show 'team one'"
    assert detail["commands"]["remove"] == "ih teams remove 'team one' --yes"


def test_lazy_missing_subdirs_are_not_problems(isolated_home: Path) -> None:
    _write_json(
        _teams_root(isolated_home) / "alpha" / "team.json",
        _team(
            "alpha",
            members={"lead@alpha": _member("lead@alpha", "lead")},
        ),
    )
    inventory = build_teams_inventory()
    assert inventory["problems"] == []
    row = inventory["teams"][0]
    assert row["valid"] is True
    assert row["permissions"]["pending"] == []
    assert row["inboxes"] == []


def test_dot_entries_are_ignored_everywhere(isolated_home: Path) -> None:
    team_dir = _make_healthy_team(isolated_home)
    root = _teams_root(isolated_home)
    (root / ".DS_Store").write_text("junk", encoding="utf-8")
    (root / ".hidden-team").mkdir()
    (team_dir / "permissions" / "pending" / ".lock").write_text("", encoding="utf-8")
    (team_dir / "permissions" / "pending" / ".hidden.json").write_text(
        "{broken", encoding="utf-8"
    )
    (team_dir / "agents" / ".tmp-agent").mkdir()
    inbox = team_dir / "agents" / "worker@alpha" / "inbox"
    (inbox / ".lock").write_text("", encoding="utf-8")
    (inbox / ".hidden.json").write_text("{broken", encoding="utf-8")
    (inbox / "notes.txt").write_text("not a message", encoding="utf-8")

    inventory = build_teams_inventory()

    assert [row["name"] for row in inventory["teams"]] == ["alpha"]
    assert inventory["problems"] == []
    assert [i["agent_id"] for i in inventory["teams"][0]["inboxes"]] == [
        "worker@alpha"
    ]
    assert inventory["summary"]["corrupt_message_count"] == 0


def test_unread_previews_are_capped_newest_first_and_sanitized(
    isolated_home: Path,
) -> None:
    team_dir = _make_healthy_team(isolated_home)
    worker = team_dir / "agents" / "worker@alpha"
    # Remove the baseline messages and add six unread ones plus a read one.
    for path in (worker / "inbox").glob("*.json"):
        path.unlink()
    inbox = worker / "inbox"
    (inbox / "m-read.json").unlink(missing_ok=True)
    _write_json(inbox / "read.json", _message("read", read=True, timestamp=1_700_000_500.0))
    for index in range(6):
        _write_json(
            inbox / f"u{index}.json",
            _message(
                f"u{index}",
                timestamp=1_700_000_300.0 + index,
                payload={
                    "content": "  line one\n line two " + "x" * 200,
                    "summary": "ignored when content present",
                },
            ),
        )
    # request_id fallback and a message without any textual payload.
    _write_json(
        inbox / "fallback.json",
        _message(
            "fallback",
            timestamp=1_700_000_400.0,
            payload={"request_id": "req-9"},
        ),
    )
    _write_json(
        inbox / "empty.json",
        _message("empty", timestamp=1_700_000_400.0, payload={}),
    )
    _write_json(
        inbox / "alt.json",
        _message(
            "alt",
            timestamp=1_700_000_401.0,
            payload={"description": "  desc   text  "},
        ),
    )

    inventory = build_teams_inventory()
    row = inventory["teams"][0]
    inbox_row = row["inboxes"][0]
    assert inbox_row["unread"] == 9
    assert inbox_row["read"] == 1
    previews = inbox_row["unread_previews"]
    assert len(previews) == 5
    # Newest first: alt (..401), fallback + empty (400), then u5 (305).
    assert previews[0] == {
        "id": "alt",
        "message_type": "user_message",
        "sender": "lead@alpha",
        "summary": "desc text",
        "timestamp_iso": "2023-11-14T22:20:01+00:00",
    }
    assert previews[1]["summary"] == "request req-9"
    assert previews[2]["summary"] == ""
    assert previews[3]["summary"].startswith("line one line two")
    assert len(previews[3]["summary"]) == 80
    assert previews[4]["id"] == "u4"


def test_preview_summary_falls_back_to_other_keys_and_truncates() -> None:
    from iterate_harness.swarm.teams_inventory import _message_summary

    assert _message_summary({"content": "  a\n b "}) == "a b"
    assert _message_summary({"summary": "s" * 120}) == "s" * 80
    assert _message_summary({"text": "txt"}) == "txt"
    assert _message_summary({"description": "desc"}) == "desc"
    assert _message_summary({"request_id": "  req-1  "}) == "request req-1"
    assert _message_summary({"content": "   "}) == ""
    assert _message_summary({"content": 42}) == ""


# ---------------------------------------------------------------------------
# teams root & team directory problems
# ---------------------------------------------------------------------------


def test_teams_root_symlink_is_refused(isolated_home: Path, tmp_path: Path) -> None:
    real = tmp_path / "elsewhere"
    _write_json(real / "alpha" / "team.json", _team("alpha"))
    root = _teams_root(isolated_home)
    root.parent.mkdir(parents=True, exist_ok=True)
    root.symlink_to(real, target_is_directory=True)

    inventory = build_teams_inventory()

    assert inventory["teams"] == []
    assert inventory["teams_root_exists"] is False
    assert _kinds(inventory) == ["teams_root_symlink"]
    problem = inventory["problems"][0]
    assert problem["severity"] == "error"
    assert problem["target"] == str(root)
    assert problem["section"] == "teams"
    assert problem["remedy"]
    assert inventory["summary"]["severity"] == "error"
    assert render_teams_inventory(inventory).count("[error] teams/teams_root_symlink") == 1


def test_teams_root_not_a_directory(isolated_home: Path) -> None:
    root = _teams_root(isolated_home)
    root.parent.mkdir(parents=True, exist_ok=True)
    root.write_text("not a directory", encoding="utf-8")

    inventory = build_teams_inventory()

    assert inventory["teams_root_exists"] is False
    assert _kinds(inventory) == ["teams_root_not_dir"]
    assert inventory["problems"][0]["severity"] == "error"


def test_teams_root_unreadable_is_reported(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _teams_root(isolated_home)
    root.mkdir(parents=True)
    original = Path.iterdir

    def fake_iterdir(self: Path):
        if self == root:
            raise PermissionError("denied")
        return original(self)

    monkeypatch.setattr(Path, "iterdir", fake_iterdir)

    inventory = build_teams_inventory()

    assert _kinds(inventory) == ["teams_root_unreadable"]
    assert inventory["problems"][0]["severity"] == "error"
    assert "denied" in inventory["problems"][0]["detail"]


def test_root_entries_that_are_not_team_dirs(isolated_home: Path, tmp_path: Path) -> None:
    root = _teams_root(isolated_home)
    root.mkdir(parents=True)
    (root / "stray.txt").write_text("oops", encoding="utf-8")
    real = tmp_path / "real-team"
    _write_json(real / "team.json", _team("linked"))
    (root / "linked").symlink_to(real, target_is_directory=True)

    inventory = build_teams_inventory()

    assert inventory["teams"] == []
    kinds = _kinds(inventory)
    assert kinds == ["team_dir_invalid", "team_entry_not_dir"]
    linked = _find_problem(inventory, "team_dir_invalid")
    assert linked["severity"] == "error"
    assert linked["target"] == "linked"
    stray = _find_problem(inventory, "team_entry_not_dir")
    assert stray["severity"] == "warning"
    assert stray["target"] == "stray.txt"
    assert inventory["summary"]["warning_count"] == 1
    assert inventory["summary"]["error_count"] == 1


# ---------------------------------------------------------------------------
# team.json problems
# ---------------------------------------------------------------------------


def test_missing_team_json_keeps_checking_children_without_orphan_flag(
    isolated_home: Path,
) -> None:
    team_dir = _teams_root(isolated_home) / "leftover"
    _write_json(
        team_dir / "permissions" / "pending" / "req-1.json",
        _permission("req-1", team_name="leftover", worker_id="ghost@leftover"),
    )
    _write_json(
        team_dir / "agents" / "ghost@leftover" / "inbox" / "m.json",
        _message("m"),
    )

    inventory = build_teams_inventory()

    row = inventory["teams"][0]
    assert row["name"] == "leftover"
    assert row["team_file_exists"] is False
    assert row["team_file_valid"] is False
    assert row["valid"] is False
    assert row["corrupt"] is True
    missing = _find_problem(inventory, "team_file_missing")
    assert missing["severity"] == "error"
    assert missing["target"] == "leftover/team.json"
    assert "leftover" in missing["remedy"]
    # Child data is still counted, but orphan inboxes require a parseable team.
    assert row["pending_permission_count"] == 1
    assert row["inboxes"][0]["orphan"] is False
    assert row["inboxes"][0]["member_known"] is False
    assert "team_file_missing" in row["issues"]
    assert _kinds(inventory) == ["team_file_missing"]
    assert build_team_detail("leftover") is not None


def test_corrupt_team_json_classifications(isolated_home: Path) -> None:
    _write_json(_teams_root(isolated_home) / "bad-json" / "team.json", "{broken")
    _write_json(_teams_root(isolated_home) / "bad-shape" / "team.json", [1, 2, 3])
    _write_json(_teams_root(isolated_home) / "non-utf8" / "team.json", "")
    (_teams_root(isolated_home) / "non-utf8" / "team.json").write_bytes(b"\xff\xfe")
    linked_target = _write_json(
        _teams_root(isolated_home) / "elsewhere.json", _team("linked")
    )
    linked_dir = _teams_root(isolated_home) / "linked"
    linked_dir.mkdir()
    (linked_dir / "team.json").symlink_to(linked_target)

    inventory = build_teams_inventory()

    rows = {row["name"]: row for row in inventory["teams"]}
    for name in ("bad-json", "bad-shape", "non-utf8", "linked"):
        assert rows[name]["team_file_valid"] is False
        assert rows[name]["valid"] is False
        assert rows[name]["corrupt"] is True
        assert rows[name]["members"] == []
    by_kind_target = {
        (p["kind"], p["target"]): p for p in inventory["problems"]
    }
    assert by_kind_target[("team_json", "bad-json/team.json")]["severity"] == "error"
    assert "JSON" in by_kind_target[("team_json", "bad-json/team.json")]["detail"]
    assert by_kind_target[("team_shape", "bad-shape/team.json")]["severity"] == "error"
    assert by_kind_target[("team_json", "non-utf8/team.json")]["severity"] == "error"
    assert by_kind_target[("team_file", "linked/team.json")]["severity"] == "error"
    assert inventory["summary"]["corrupt_team_count"] == 4
    assert inventory["summary"]["severity"] == "error"


def test_team_metadata_warnings_and_errors(isolated_home: Path) -> None:
    payload = _team(
        "other",
        description=123,
        created_at=-5,
        lead_agent_id="",
        lead_session_id=42,
        hidden_pane_ids=["pane-1", 2],
        metadata="nope",
        allowed_paths=["/ok", 7],
        team_allowed_paths=[
            {"path": "/good", "tool_name": "Edit", "added_by": "x", "added_at": 1},
            {"path": "", "tool_name": "Edit", "added_by": "x", "added_at": 1},
            {"path": "/no-tool", "tool_name": 3, "added_by": "x", "added_at": 1},
            {"path": "/bad-time", "tool_name": "Edit", "added_by": "x", "added_at": "x"},
            "not-an-object",
        ],
        members={
            "lead@alpha": _member("lead@alpha", "lead"),
        },
    )
    _write_json(_teams_root(isolated_home) / "declared" / "team.json", payload)

    inventory = build_teams_inventory()

    kinds = set(_kinds(inventory))
    assert {
        "team_name_mismatch",
        "team_description_invalid",
        "team_created_at_invalid",
        "team_lead_id_invalid",
        "team_lead_session_invalid",
        "team_hidden_panes_invalid",
        "team_metadata_invalid",
        "team_allowed_paths_invalid",
        "team_team_allowed_paths_invalid",
    } <= kinds
    row = inventory["teams"][0]
    assert row["name"] == "declared"
    assert row["description"] == ""
    assert row["created_at_epoch"] == 0.0
    assert row["created_at"] == ""
    assert row["hidden_pane_ids"] == ["pane-1"]
    assert row["metadata"] == {}
    assert row["allowed_paths"] == ["/ok"]
    assert row["team_allowed_paths"] == [
        {
            "path": "/good",
            "tool_name": "Edit",
            "added_by": "x",
            "added_at": 1.0,
        }
    ]
    # All of these are warnings: the team still loads and is not corrupt.
    assert row["valid"] is True
    assert row["corrupt"] is False
    assert inventory["summary"]["error_count"] == 0
    assert inventory["summary"]["warning_count"] == len(inventory["problems"])
    assert "declared" in render_teams_inventory(inventory)
    detail = build_team_detail("declared")
    assert detail is not None
    assert _kinds(detail) == _kinds(inventory)


def test_invalid_team_name_inside_team_json(isolated_home: Path) -> None:
    payload = _team("other")
    payload["name"] = "../escape"
    _write_json(_teams_root(isolated_home) / "alpha" / "team.json", payload)

    inventory = build_teams_inventory()

    problem = _find_problem(inventory, "team_name_invalid")
    assert problem["severity"] == "error"
    assert problem["target"] == "alpha/team.json"
    row = inventory["teams"][0]
    assert row["valid"] is False
    assert row["corrupt"] is True


def test_missing_and_invalid_members_containers(isolated_home: Path) -> None:
    missing = _team("missing")
    del missing["members"]
    _write_json(_teams_root(isolated_home) / "missing" / "team.json", missing)
    invalid = _team("invalid")
    invalid["members"] = ["lead@invalid"]
    _write_json(_teams_root(isolated_home) / "invalid" / "team.json", invalid)

    inventory = build_teams_inventory()

    rows = {row["name"]: row for row in inventory["teams"]}
    assert rows["missing"]["valid"] is True
    assert rows["missing"]["member_count"] == 0
    assert rows["missing"]["corrupt"] is False
    assert "team_members_missing" in rows["missing"]["issues"]
    assert rows["missing"]["lead"]["present"] is False
    # lead_agent_id points at a member that does not exist.
    assert "team_lead_missing" in rows["missing"]["issues"]

    assert rows["invalid"]["valid"] is False
    assert rows["invalid"]["corrupt"] is True
    assert rows["invalid"]["member_count"] == 0
    problem = _find_problem(inventory, "team_members_invalid")
    assert problem["severity"] == "error"
    assert problem["target"] == "invalid/team.json"


def test_lead_missing_when_not_in_members(isolated_home: Path) -> None:
    payload = _team("alpha")
    payload["lead_agent_id"] = "ghost@alpha"
    _write_json(_teams_root(isolated_home) / "alpha" / "team.json", payload)

    inventory = build_teams_inventory()

    row = inventory["teams"][0]
    assert row["lead"] == {
        "agent_id": "ghost@alpha",
        "session_id": "lead-session",
        "name": "",
        "present": False,
    }
    problem = _find_problem(inventory, "team_lead_missing")
    assert problem["severity"] == "warning"
    assert row["valid"] is True
    assert render_team_detail(build_team_detail("alpha") or {}).count("不在成员中") == 1


# ---------------------------------------------------------------------------
# member problems
# ---------------------------------------------------------------------------


def test_member_defects_and_issue_rollups(isolated_home: Path, tmp_path: Path) -> None:
    missing_worktree = tmp_path / "gone-worktree"
    existing_worktree = tmp_path / "live-worktree"
    existing_worktree.mkdir()
    payload = _team(
        "alpha",
        lead_agent_id="lead@alpha",
        members={
            "lead@alpha": _member(
                "lead@alpha",
                "lead",
                status="active",
                worktree_path=str(existing_worktree),
            ),
            "idle@alpha": _member(
                "idle@alpha",
                "worker",
                status="idle",
                worktree_path=str(missing_worktree),
            ),
            "stopped@alpha": _member("stopped@alpha", "stopped", status="stopped"),
            "mismatch@alpha": _member("other-inner", "worker"),
            "broken@alpha": "not-an-object",
            "rows@alpha": _member(
                "rows@alpha",
                "rows",
                backend_type="carrier-pigeon",
                status="paused",
                joined_at="yesterday",
                is_active="yes",
                model=5,
                prompt=["x"],
                cwd=7,
                session_id=3,
                tmux_pane_id=9,
                worktree_path=12,
                plan_mode_required="no",
                subscriptions=["ok", 3],
                permissions=[1],
                agent_type=4,
                mode=6,
                color=8,
            ),
            "identity@alpha": {
                "agent_id": "",
                "name": "",
                "joined_at": 0,
            },
        },
    )
    _write_json(_teams_root(isolated_home) / "alpha" / "team.json", payload)

    inventory = build_teams_inventory()

    row = inventory["teams"][0]
    members = {m["agent_id"]: m for m in row["members"]}
    assert set(members) == {
        "lead@alpha",
        "idle@alpha",
        "stopped@alpha",
        "mismatch@alpha",
        "rows@alpha",
        "identity@alpha",
    }
    assert row["member_count"] == 6
    assert row["active_count"] == 3
    assert row["idle_count"] == 1
    assert row["stopped_count"] == 1  # "paused" is neither active/idle/stopped
    assert inventory["summary"]["unknown_status_count"] == 1
    assert row["valid"] is False
    # Only team-file-level corruption is counted as ``corrupt``; member errors
    # make the team invalid (and corrupt_team_count stays 0).
    assert row["corrupt"] is False

    assert members["lead@alpha"]["worktree_exists"] is True
    assert members["idle@alpha"]["worktree_exists"] is False
    assert "team_member_worktree_missing" in members["idle@alpha"]["issues"]
    assert "team_member_id_mismatch" in members["mismatch@alpha"]["issues"]
    assert "team_member_duplicate_name" in members["idle@alpha"]["issues"]
    assert "team_member_duplicate_name" in members["mismatch@alpha"]["issues"]

    rows_member = members["rows@alpha"]
    assert rows_member["backend_type"] == "carrier-pigeon"
    assert rows_member["status"] == "paused"
    assert rows_member["is_active"] is False
    assert rows_member["model"] == ""
    assert rows_member["prompt_chars"] == 0
    assert rows_member["tmux_pane_id"] == ""
    assert rows_member["subscriptions"] == ["ok"]
    assert rows_member["permissions"] == []
    for issue in (
        "team_member_backend",
        "team_member_status",
        "team_member_identity",
        "team_member_joined_at",
        "team_member_fields",
    ):
        assert issue in rows_member["issues"]

    assert "team_member_identity" in members["identity@alpha"]["issues"]
    assert "team_member_joined_at" in members["identity@alpha"]["issues"]

    kinds = set(_kinds(inventory))
    assert {
        "team_member_invalid",
        "team_member_identity",
        "team_member_id_mismatch",
        "team_member_backend",
        "team_member_status",
        "team_member_joined_at",
        "team_member_fields",
        "team_member_worktree_missing",
        "team_member_duplicate_name",
    } <= kinds
    assert _find_problem(inventory, "team_member_invalid")["severity"] == "error"
    assert _find_problem(inventory, "team_member_identity")["severity"] == "error"
    assert _find_problem(inventory, "team_member_id_mismatch")["severity"] == "warning"
    assert _find_problem(inventory, "team_member_worktree_missing")["severity"] == "warning"
    assert _find_problem(inventory, "team_member_duplicate_name")["target"] == "alpha/team.json"


def test_member_key_with_empty_identity_is_rejected(isolated_home: Path) -> None:
    payload = _team("alpha", members={"": _member("", "nameless")})
    _write_json(_teams_root(isolated_home) / "alpha" / "team.json", payload)

    inventory = build_teams_inventory()

    problem = _find_problem(inventory, "team_member_identity")
    assert problem["severity"] == "error"
    row = inventory["teams"][0]
    assert row["members"] == []
    assert row["corrupt"] is False
    assert row["valid"] is False


def test_member_joined_at_zero_is_flagged(isolated_home: Path) -> None:
    payload = _team(
        "alpha",
        members={
            "lead@alpha": _member("lead@alpha", "lead", joined_at=0),
        },
    )
    _write_json(_teams_root(isolated_home) / "alpha" / "team.json", payload)

    inventory = build_teams_inventory()

    row = inventory["teams"][0]
    member = row["members"][0]
    assert member["joined_at"] == 0.0
    assert member["joined_at_iso"] == ""
    assert "team_member_joined_at" in member["issues"]
    assert "team_member_identity" in row["issues"]


# ---------------------------------------------------------------------------
# permission problems
# ---------------------------------------------------------------------------


def test_pending_and_resolved_permission_corruption(isolated_home: Path) -> None:
    team_dir = _teams_root(isolated_home) / "alpha"
    _write_json(team_dir / "team.json", _team("alpha"))
    pending = team_dir / "permissions" / "pending"
    resolved = team_dir / "permissions" / "resolved"

    _write_json(pending / "good.json", _permission("good", created_at=300.0))
    _write_json(pending / "bad-json.json", "{broken")
    _write_json(pending / "bad-shape.json", "[1]")
    _write_json(pending / "no-id.json", _permission("no-id", id=""))
    _write_json(pending / "wrong-id.json", _permission("wrong-id", id="other-id"))
    _write_json(
        pending / "bad-status.json",
        _permission(
            "bad-status",
            status="maybe",
            created_at="not-time",
            resolved_at="not-time",
            worker_id=7,
            tool_name=8,
            description=9,
            input="not-dict",
            permission_suggestions="not-list",
            updated_input="not-dict",
            permission_updates="not-list",
            feedback=5,
            resolved_by=6,
        ),
    )
    _write_json(
        pending / "approved-in-pending.json",
        _permission("approved-in-pending", status="approved"),
    )
    _write_json(
        pending / "camel.json",
        {
            "id": "camel",
            "workerId": "worker@alpha",
            "workerName": "worker",
            "teamName": "alpha",
            "toolName": "Edit",
            "toolUseId": "toolu_2",
            "description": "edit",
            "input": {},
            "createdAt": 10.0,
            "status": "pending",
            "updatedInput": {"path": "/repo/a"},
            "permissionSuggestions": [{"type": "rule"}],
            "resolvedAt": 20.0,
            "resolvedBy": "leader",
        },
    )
    # Invalid request id in the file name.
    _write_json(pending / "-bad-name.json", _permission("-bad-name"))
    # A symlink and a directory are not regular files.
    victim = isolated_home / "victim.json"
    _write_json(victim, _permission("linked"))
    (pending / "linked.json").symlink_to(victim)
    (pending / "dir.json").mkdir()
    # Oversized pending request (> 1 MiB) with valid JSON.
    _write_json(
        pending / "huge.json",
        _permission("huge", input={"blob": "x" * (1024 * 1024 + 16)}),
    )

    _write_json(
        resolved / "done.json",
        _permission(
            "done",
            status="rejected",
            resolved_by="leader",
            resolved_at=500.0,
            feedback="no",
            updated_input={"path": "/repo/b"},
            permission_updates=[{"rule": "x"}],
        ),
    )
    _write_json(resolved / "resolved-bad-json.json", "{broken")
    _write_json(
        resolved / "resolved-wrong-status.json",
        _permission("resolved-wrong-status", status="pending"),
    )

    inventory = build_teams_inventory()

    row = inventory["teams"][0]
    permissions = row["permissions"]
    assert permissions["pending_count"] == 8
    assert permissions["resolved_count"] == 2
    assert permissions["corrupt_count"] == 5
    # Sorted oldest-first by created_at then id; invalid created_at falls back
    # to the file mtime (recent), so it lands last.
    pending_ids = [p["id"] for p in permissions["pending"]]
    assert pending_ids[0] == "camel"
    assert pending_ids[-1] == "bad-status"
    assert set(pending_ids) == {
        "camel",
        "",
        "-bad-name",
        "approved-in-pending",
        "good",
        "huge",
        "other-id",
        "bad-status",
    }
    assert [p["id"] for p in permissions["resolved"]] == [
        "resolved-wrong-status",
        "done",
    ]
    resolved_wrong = permissions["resolved"][0]
    assert resolved_wrong["status"] == "pending"
    assert "permission_status_mismatch" in resolved_wrong["issues"]
    done = permissions["resolved"][1]
    assert done["status"] == "rejected"
    assert done["updated_input_present"] is True
    assert done["permission_suggestions_count"] == 0
    assert done["issues"] == []

    camel = permissions["pending"][0]
    assert camel["worker_id"] == "worker@alpha"
    assert camel["worker_name"] == "worker"
    assert camel["tool_name"] == "Edit"
    assert camel["resolved_by"] == "leader"
    assert camel["resolved_at"] == 20.0
    assert camel["updated_input_present"] is True
    assert camel["permission_suggestions_count"] == 1
    assert camel["issues"] == []

    by_file = {p["file_name"]: p for p in permissions["pending"]}
    good = by_file["good.json"]
    assert good["status"] == "pending"
    assert good["issues"] == []

    wrong_id = by_file["wrong-id.json"]
    assert wrong_id["id"] == "other-id"
    assert "permission_id_mismatch" in wrong_id["issues"]

    no_id = by_file["no-id.json"]
    assert no_id["id"] == ""
    assert "permission_id_missing" in no_id["issues"]

    bad_status = by_file["bad-status.json"]
    assert bad_status["status"] == "maybe"
    for issue in (
        "permission_status_invalid",
        "permission_created_at_invalid",
        "permission_fields",
    ):
        assert issue in bad_status["issues"]
    assert bad_status["created_at"] > 0  # fallback to file mtime

    approved = by_file["approved-in-pending.json"]
    assert "permission_status_mismatch" in approved["issues"]

    invalid_name = by_file["-bad-name.json"]
    assert "permission_id_invalid" in invalid_name["issues"]

    huge = by_file["huge.json"]
    assert "permission_large" in huge["issues"]

    assert "resolved_permission_json" in _kinds(inventory)
    assert "permission_large" in _kinds(inventory)
    for kind in (
        "permission_json",
        "permission_shape",
        "permission_id_missing",
        "permission_id_mismatch",
        "permission_id_invalid",
        "permission_status_invalid",
        "permission_status_mismatch",
        "permission_created_at_invalid",
        "permission_fields",
        "permission_file",
        "permission_large",
    ):
        assert kind in _kinds(inventory), kind
    by_kind = {}
    for problem in inventory["problems"]:
        by_kind.setdefault(problem["kind"], []).append(problem)
    assert by_kind["permission_json"][0]["severity"] == "error"
    assert by_kind["resolved_permission_json"][0]["severity"] == "warning"
    assert by_kind["permission_file"][0]["severity"] == "error"
    assert len(by_kind["permission_file"]) == 2  # symlink + directory
    assert by_kind["permission_large"][0]["severity"] == "warning"
    assert by_kind["permission_id_invalid"][0]["severity"] == "warning"
    assert any(
        p["target"] == "alpha/permissions/pending/linked.json"
        for p in by_kind["permission_file"]
    )
    assert row["valid"] is False
    # Permission corruption has its own counters and does not mark the team
    # config corrupt; the hard permission errors make it invalid.
    assert row["corrupt"] is False
    assert inventory["summary"]["corrupt_team_count"] == 0


def test_permission_directories_must_be_regular_dirs(isolated_home: Path) -> None:
    alpha = _teams_root(isolated_home) / "alpha"
    _write_json(alpha / "team.json", _team("alpha"))
    real = isolated_home / "real-permissions"
    real.mkdir()
    (alpha / "permissions").symlink_to(real, target_is_directory=True)

    beta = _teams_root(isolated_home) / "beta"
    _write_json(beta / "team.json", _team("beta"))
    (beta / "permissions").mkdir()
    (beta / "permissions" / "pending").write_text("not a dir", encoding="utf-8")
    (beta / "permissions" / "resolved").write_text("also not a dir", encoding="utf-8")

    inventory = build_teams_inventory()

    rows = {row["name"]: row for row in inventory["teams"]}
    assert rows["alpha"]["permissions"]["pending"] == []
    assert rows["alpha"]["permissions"]["pending_count"] == 0
    assert "permissions_dir_invalid" in rows["alpha"]["issues"]
    assert "permissions_dir_invalid" in _kinds(inventory)
    assert _kinds(inventory).count("permission_subdir_invalid") == 2
    assert rows["beta"]["permissions"]["pending"] == []
    assert "permission_subdir_invalid" in rows["beta"]["issues"]
    assert "permissions_dir_invalid" not in rows["beta"]["issues"]


def test_permission_id_validation_rules() -> None:
    from iterate_harness.swarm.teams_inventory import _request_id_valid

    assert _request_id_valid("a")
    assert _request_id_valid("abc.DEF_1-2")
    assert _request_id_valid("9lives")
    assert not _request_id_valid("")
    assert not _request_id_valid("-leading")
    assert not _request_id_valid(".leading")
    assert not _request_id_valid("_leading")
    assert not _request_id_valid("has space")
    assert not _request_id_valid("a" * 129)
    assert _request_id_valid("a" * 128)


# ---------------------------------------------------------------------------
# inbox problems
# ---------------------------------------------------------------------------


def test_agents_and_inbox_directories_must_be_regular_dirs(
    isolated_home: Path, tmp_path: Path
) -> None:
    alpha = _teams_root(isolated_home) / "alpha"
    _write_json(alpha / "team.json", _team("alpha"))
    real = tmp_path / "real-agents"
    real.mkdir()
    (alpha / "agents").symlink_to(real, target_is_directory=True)

    beta = _teams_root(isolated_home) / "beta"
    _write_json(beta / "team.json", _team("beta"))
    agents = beta / "agents"
    agents.mkdir(parents=True)
    (agents / "stray-file").write_text("oops", encoding="utf-8")
    outside = tmp_path / "outside-agent"
    outside.mkdir()
    (agents / "linked-agent").symlink_to(outside, target_is_directory=True)
    (agents / "lead@beta" / "inbox").mkdir(parents=True)
    (agents / "lead@beta" / "inbox").rmdir()
    (agents / "lead@beta" / "inbox").write_text("not a dir", encoding="utf-8")

    inventory = build_teams_inventory()

    rows = {row["name"]: row for row in inventory["teams"]}
    assert rows["alpha"]["inboxes"] == []
    assert "agents_dir_invalid" in rows["alpha"]["issues"]

    beta_inboxes = {row["agent_id"]: row for row in rows["beta"]["inboxes"]}
    assert beta_inboxes["lead@beta"]["inbox_exists"] is True
    assert "inbox_dir_invalid" in beta_inboxes["lead@beta"]["issues"]
    assert "agent_dir_invalid" in _kinds(inventory)
    assert _kinds(inventory).count("agent_dir_invalid") == 2
    assert "inbox_dir_invalid" in _kinds(inventory)
    assert "agents_dir_invalid" in _kinds(inventory)


def test_orphan_and_invalid_agent_directories(isolated_home: Path) -> None:
    team_dir = _make_healthy_team(isolated_home)
    agents = team_dir / "agents"
    orphan_inbox = agents / "ghost@alpha" / "inbox"
    _write_json(orphan_inbox / "m.json", _message("m"))
    # Backslash is a path separator rejected by validate_agent_id.
    invalid_agent = agents / "bad\\id" / "inbox"
    _write_json(invalid_agent / "m.json", _message("m2"))

    inventory = build_teams_inventory()

    row = inventory["teams"][0]
    inboxes = {inbox["agent_id"]: inbox for inbox in row["inboxes"]}
    ghost = inboxes["ghost@alpha"]
    assert ghost["orphan"] is True
    assert ghost["member_known"] is False
    assert "inbox_orphan_agent" in ghost["issues"]
    bad = inboxes["bad\\id"]
    assert "agent_id_invalid" in bad["issues"]
    assert bad["orphan"] is True
    assert "inbox_orphan_agent" in bad["issues"]
    assert _find_problem(inventory, "inbox_orphan_agent")["severity"] == "warning"
    assert _find_problem(inventory, "agent_id_invalid")["severity"] == "warning"
    # Orphan/invalid agent dirs are warnings, not config corruption.
    assert row["valid"] is True
    assert row["corrupt"] is False


def test_message_file_defects_and_counts(isolated_home: Path, tmp_path: Path) -> None:
    team_dir = _make_healthy_team(isolated_home)
    inbox = team_dir / "agents" / "worker@alpha" / "inbox"
    for path in inbox.glob("*.json"):
        path.unlink()
    _write_json(inbox / "good.json", _message("good"))
    _write_json(inbox / "bad-json.json", "{broken")
    _write_json(inbox / "bad-shape.json", "42")
    _write_json(
        inbox / "invalid-fields.json",
        {
            "id": 1,
            "type": "user_message",
            "sender": 2,
            "recipient": 3,
            "payload": [],
            "timestamp": "now",
            "read": "no",
        },
    )
    _write_json(
        inbox / "bad-type.json",
        _message("bad-type", type="carrier_pigeon"),
    )
    _write_json(inbox / "non-utf8.json", "")
    (inbox / "non-utf8.json").write_bytes(b"\xff\xfe")
    victim = tmp_path / "victim-message.json"
    _write_json(victim, _message("linked"))
    (inbox / "linked.json").symlink_to(victim)
    (inbox / "dir.json").mkdir()
    _write_json(
        inbox / "huge.json",
        _message("huge", payload={"content": "y" * (1024 * 1024 + 32)}),
    )

    inventory = build_teams_inventory()

    row = inventory["teams"][0]
    inbox_row = row["inboxes"][0]
    # Valid: good + huge (large warning still a parsed message). 7 corrupt.
    assert inbox_row["unread"] == 2
    assert inbox_row["read"] == 0
    assert inbox_row["corrupt"] == 7
    assert row["corrupt_message_count"] == 7
    assert row["unread_message_count"] == 2
    assert len(inbox_row["unread_previews"]) == 2
    kinds = _kinds(inventory)
    for kind in (
        "message_json",
        "message_shape",
        "message_type_invalid",
        "message_file",
        "message_large",
    ):
        assert kind in kinds, kind
    assert kinds.count("message_json") == 2  # bad JSON + non-UTF-8
    assert kinds.count("message_file") == 2  # symlink + directory
    assert _find_problem(inventory, "message_type_invalid")["severity"] == "error"
    assert _find_problem(inventory, "message_large")["severity"] == "warning"
    assert _find_problem(inventory, "message_json")["severity"] == "error"
    assert "message_file" in inbox_row["issues"]
    assert "message_large" in inbox_row["issues"]
    assert "inbox" in _find_problem(inventory, "message_file")["target"]
    # Message corruption makes the team invalid but does not mark team.json
    # corrupt; the corrupt counter is separate.
    assert row["valid"] is False
    assert row["corrupt"] is False


def test_large_but_valid_resolved_permission_is_only_a_warning(
    isolated_home: Path,
) -> None:
    team_dir = _teams_root(isolated_home) / "alpha"
    _write_json(team_dir / "team.json", _team("alpha"))
    _write_json(
        team_dir / "permissions" / "resolved" / "big.json",
        _permission(
            "big",
            status="approved",
            resolved_by="leader",
            resolved_at=10.0,
            updated_input={"blob": "z" * (1024 * 1024 + 16)},
        ),
    )
    inventory = build_teams_inventory()
    assert _kinds(inventory) == ["permission_large"]
    row = inventory["teams"][0]
    assert row["valid"] is True
    assert any(
        p["id"] == "big" and p["issues"] == ["permission_large"]
        for p in row["permissions"]["resolved"]
    )


# ---------------------------------------------------------------------------
# ordering, severity and rendering
# ---------------------------------------------------------------------------


def test_problem_ordering_errors_before_warnings_then_kind_and_target(
    isolated_home: Path,
) -> None:
    _write_json(
        _teams_root(isolated_home) / "alpha" / "permissions" / "pending" / "z.json",
        "{broken",
    )
    _write_json(
        _teams_root(isolated_home) / "alpha" / "permissions" / "pending" / "a.json",
        "{broken",
    )
    _write_json(
        _teams_root(isolated_home) / "alpha" / "team.json",
        _team("other-name"),
    )
    _write_json(
        _teams_root(isolated_home) / "beta" / "team.json",
        _team("beta", lead_agent_id="ghost@beta"),
    )

    inventory = build_teams_inventory()

    ordered = [
        (p["severity"], p["kind"], p["target"]) for p in inventory["problems"]
    ]
    assert ordered == sorted(
        ordered,
        key=lambda item: (
            {"error": 0, "warning": 1, "info": 2}[item[0]],
            item[1],
            item[2],
        ),
    )
    severities = [p["severity"] for p in inventory["problems"]]
    assert severities == sorted(
        severities, key=lambda s: {"error": 0, "warning": 1, "info": 2}[s]
    )
    assert severities[0] == "error" and severities[-1] == "warning"
    # Same kind/target collision (two invalid permission files) sorts by target.
    json_problems = [p for p in inventory["problems"] if p["kind"] == "permission_json"]
    assert [p["target"] for p in json_problems] == [
        "alpha/permissions/pending/a.json",
        "alpha/permissions/pending/z.json",
    ]
    assert inventory["summary"]["severity"] == "error"
    assert inventory["summary"]["error_count"] == 2
    assert inventory["summary"]["warning_count"] == 2


def test_detail_filters_problems_to_one_team(isolated_home: Path) -> None:
    _write_json(
        _teams_root(isolated_home) / "alpha" / "team.json",
        _team("alpha", lead_agent_id="ghost@alpha"),
    )
    _write_json(
        _teams_root(isolated_home) / "beta" / "team.json",
        "{broken",
    )
    _write_json(_teams_root(isolated_home) / "stray.txt", "x")

    detail = build_team_detail("alpha")
    assert detail is not None
    assert detail["problems"]
    assert all(p["target"].startswith("alpha") for p in detail["problems"])
    assert {p["kind"] for p in detail["problems"]} == {"team_lead_missing"}


def test_text_and_markdown_rendering_of_rich_team(isolated_home: Path, tmp_path: Path) -> None:
    missing = tmp_path / "missing-worktree"
    payload = _team(
        "alpha",
        description="pipe | and\nnewline",
        members={
            "lead@alpha": _member("lead@alpha", "lead"),
            "worker@alpha": _member(
                "worker@alpha",
                "worker",
                status="idle",
                worktree_path=str(missing),
                model="claude-test",
            ),
        },
    )
    team_dir = _teams_root(isolated_home) / "alpha"
    _write_json(team_dir / "team.json", payload)
    _write_json(team_dir / "permissions" / "pending" / "req-1.json", _permission("req-1"))
    _write_json(
        team_dir / "agents" / "worker@alpha" / "inbox" / "m1.json",
        _message("m1"),
    )
    _write_json(
        team_dir / "agents" / "ghost@alpha" / "inbox" / "m2.json",
        _message("m2", payload={"content": "orphan note"}),
    )

    inventory = build_teams_inventory()
    detail = build_team_detail("alpha")
    assert detail is not None

    text = render_teams_inventory(inventory)
    assert "团队（1 个）：" in text
    assert "[alpha] 有警告 · pipe | and newline" in text
    assert "负责人 lead" in text
    assert "待审批权限 1" in text
    assert "未读消息 2" in text
    assert "待审批权限（1）" not in text  # list text stays compact
    assert "ghost@alpha" in text
    assert "[warning] teams/team_member_worktree_missing alpha/team.json" in text
    assert "remedy:" in text
    assert "[warning] teams/inbox_orphan_agent alpha/agents/ghost@alpha" in text

    markdown = teams_to_markdown(inventory)
    assert "| `alpha` | 有警告 | pipe \\| and newline |" in markdown
    assert "修复：" in markdown
    assert "## 摘要" in markdown
    assert "pending 1" in markdown

    detail_text = render_team_detail(detail)
    assert "团队 alpha — 有警告" in detail_text
    assert "描述: pipe | and" in detail_text
    assert "允许路径:" in detail_text
    assert "/repo/docs" in detail_text
    assert "/repo/src (Edit, by lead@alpha)" in detail_text
    assert "metadata keys: repo" in detail_text
    assert "worktree" in detail_text and "（不存在）" in detail_text
    assert "待审批权限（1）：" in detail_text
    assert "[req-1] Bash · pending · by worker" in detail_text
    assert "收件箱（2）：" in detail_text
    assert "orphan note" in detail_text
    assert "孤儿" in detail_text
    assert "问题（" in detail_text
    assert "命令: ih teams show alpha" in detail_text


def test_detail_rendering_of_empty_team(isolated_home: Path) -> None:
    payload = _team(
        "empty",
        description="",
        members={},
        allowed_paths=[],
        team_allowed_paths=[],
        metadata={},
    )
    _write_json(_teams_root(isolated_home) / "empty" / "team.json", payload)

    inventory = build_teams_inventory()
    row = inventory["teams"][0]
    assert row["issues"] == ["team_lead_missing"]
    assert "空团队" in render_teams_inventory(inventory)
    detail = build_team_detail("empty")
    assert detail is not None
    text = render_team_detail(detail)
    assert "团队 empty — 空团队" in text
    assert "（无成员）" in text
    assert text.count("（无）") >= 3
    assert "允许路径" not in text
    assert "metadata keys" not in text
    assert "没有发现问题。" not in text
    assert "[warning] teams/team_lead_missing empty/team.json" in text


def test_severity_labels_and_state_labels() -> None:
    from iterate_harness.swarm.teams_inventory import _format_size, _severity_label, _team_state_label

    assert _severity_label("error") == "错误"
    assert _severity_label("warning") == "警告"
    assert _severity_label("info") == "提示"
    assert _severity_label("weird") == "weird"
    assert _team_state_label({"corrupt": True, "issues": [], "member_count": 0}) == "异常"
    assert _team_state_label({"corrupt": False, "issues": ["x"], "member_count": 0}) == "空团队"
    assert _team_state_label({"corrupt": False, "issues": ["x"], "member_count": 1}) == "有警告"
    assert _team_state_label({"corrupt": False, "issues": [], "member_count": 2}) == "正常"
    assert _format_size(10) == "10 B"
    assert _format_size(2048) == "2.0 KiB"
    assert _format_size(2 * 1024 * 1024) == "2.0 MiB"
    assert _format_size(True) == "0 B"


def test_utf8_team_description_survives_round_trip(isolated_home: Path) -> None:
    _write_json(
        _teams_root(isolated_home) / "alpha" / "team.json",
        _team("alpha", description=MICRO + " 团队"),
    )
    inventory = build_teams_inventory()
    assert inventory["teams"][0]["description"] == MICRO + " 团队"
    assert MICRO + " 团队" in teams_to_markdown(inventory)


def test_worktree_expanduser_points_at_home(isolated_home: Path) -> None:
    worktree = isolated_home / "worktrees" / "worker"
    worktree.mkdir(parents=True)
    payload = _team(
        "alpha",
        members={
            "lead@alpha": _member("lead@alpha", "lead"),
            "worker@alpha": _member(
                "worker@alpha",
                "worker",
                worktree_path="~/worktrees/worker",
            ),
        },
    )
    _write_json(_teams_root(isolated_home) / "alpha" / "team.json", payload)
    inventory = build_teams_inventory()
    member = next(
        m for m in inventory["teams"][0]["members"] if m["agent_id"] == "worker@alpha"
    )
    assert member["worktree_path"] == "~/worktrees/worker"
    assert member["worktree_exists"] is True
    assert "team_member_worktree_missing" not in member["issues"]


def test_teams_root_returns_path_without_creating(isolated_home: Path) -> None:
    root = teams_root()
    assert root == isolated_home / ".iterate-harness" / "teams"
    assert not root.exists()
    assert os.path.lexists(root) is False
