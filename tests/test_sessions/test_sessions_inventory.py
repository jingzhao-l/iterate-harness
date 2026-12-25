"""Sessions & recovery workbench inventory tests (design §17.3 P26).

Pins the read-only contract (never creates the sessions directory or
``.iterate/``), the corrupt-snapshot taxonomy, latest dedupe, checkpoint
validation, interrupted-run resume selection and the detail/renderers.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from iterate_harness.api.usage import UsageSnapshot
from iterate_harness.engine.messages import ConversationMessage, TextBlock
from iterate_harness.iterate.checkpoint import resolve_checkpoint_path, save_checkpoint
from iterate_harness.services.session_storage import (
    get_project_session_dir,
    save_session_snapshot,
)
from iterate_harness.sessions.inventory import (
    build_session_detail,
    build_sessions_inventory,
    render_session_detail,
    render_sessions_inventory,
    sessions_to_markdown,
)


@pytest.fixture(autouse=True)
def isolated_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("ITERATE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))
    return data_dir


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _payload(session_id: str = "abc-123", **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "session_id": session_id,
        "cwd": "/repo",
        "model": "claude-test",
        "system_prompt": "system",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "fix the login page"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "done"}]},
        ],
        "usage": {"input_tokens": 1, "output_tokens": 2},
        "tool_metadata": {},
        "created_at": 1_700_000_000.0,
        "summary": "fix the login page",
        "message_count": 2,
    }
    base.update(overrides)
    return base


def _write_session(project: Path, name: str, payload: Any) -> Path:
    target = get_project_session_dir(project) / name
    if isinstance(payload, str):
        target.write_text(payload, encoding="utf-8")
    else:
        target.write_text(json.dumps(payload), encoding="utf-8")
    return target


def _kinds(inventory: dict[str, Any]) -> set[str]:
    return {problem["kind"] for problem in inventory["problems"]}


def test_empty_project_inventory_is_read_only(project: Path, isolated_data: Path) -> None:
    inventory = build_sessions_inventory(project)

    assert inventory["project_root"] == str(project.resolve())
    assert inventory["sessions"] == []
    assert inventory["sessions_dir_exists"] is False
    assert inventory["checkpoint"]["exists"] is False
    assert inventory["resume"]["available"] is False
    assert inventory["resume"]["mode"] == "none"
    assert inventory["resume"]["session_command"] == ""
    assert inventory["problems"] == []
    assert inventory["summary"]["severity"] == "ok"
    # Read-only: neither the data/sessions directory nor .iterate was created.
    assert not isolated_data.exists()
    assert not (project / ".iterate").exists()


def test_saved_session_is_resumable_and_marked_latest(
    project: Path, isolated_data: Path
) -> None:
    save_session_snapshot(
        cwd=project,
        model="claude-test",
        system_prompt="system",
        messages=[ConversationMessage(role="user", content=[TextBlock(text="hello world")])],
        usage=UsageSnapshot(input_tokens=1, output_tokens=2),
        session_id="sess-1",
        tool_metadata={"iterate_state": {"rounds_seen": 2, "mode": "full", "total_findings": 4}},
    )

    inventory = build_sessions_inventory(project)

    assert inventory["sessions_dir_exists"] is True
    assert len(inventory["sessions"]) == 1
    row = inventory["sessions"][0]
    assert row["session_id"] == "sess-1"
    assert row["declared_session_id"] == "sess-1"
    assert row["is_latest"] is True
    assert row["source"] == "latest"
    assert row["resumable"] is True
    assert row["corrupt"] is False
    assert row["summary"] == "hello world"
    assert row["model"] == "claude-test"
    assert row["message_count"] == 1
    assert row["has_tool_metadata"] is True
    assert row["has_iterate_state"] is True
    assert row["iterate_state"]["present"] is True
    assert row["iterate_state"]["round"] == 2
    assert row["iterate_state"]["mode"] == "full"
    assert row["iterate_state"]["total_findings"] == 4
    assert row["issues"] == []
    assert inventory["resume"]["available"] is True
    assert inventory["resume"]["mode"] == "session"
    assert inventory["resume"]["session_id"] == "sess-1"
    assert inventory["resume"]["session_command"] == "ih iterate resume --session sess-1"
    summary = inventory["summary"]
    assert summary["session_count"] == 1
    assert summary["resumable_count"] == 1
    assert summary["latest_session_id"] == "sess-1"
    assert summary["severity"] == "ok"


def test_corrupt_json_and_shape_are_errors(project: Path) -> None:
    _write_session(project, "session-badjson.json", "{not json")
    _write_session(project, "session-array.json", [1, 2, 3])

    inventory = build_sessions_inventory(project)
    by_name = {row["file_name"]: row for row in inventory["sessions"]}

    bad = by_name["session-badjson.json"]
    assert bad["corrupt"] is True
    assert bad["resumable"] is False
    assert bad["session_id"] == "badjson"
    assert "session_json" in bad["issues"]
    arr = by_name["session-array.json"]
    assert arr["corrupt"] is True
    assert arr["resumable"] is False
    assert "session_shape" in arr["issues"]
    assert {"session_json", "session_shape"} <= _kinds(inventory)
    assert inventory["summary"]["corrupt_count"] == 2
    assert inventory["summary"]["severity"] == "error"
    assert inventory["resume"]["available"] is False
    assert all(p["remedy"] for p in inventory["problems"])


def test_messages_not_list_is_error_and_not_resumable(project: Path) -> None:
    _write_session(project, "session-nomsgs.json", _payload("nomsgs", messages="oops"))

    inventory = build_sessions_inventory(project)
    row = inventory["sessions"][0]
    assert row["corrupt"] is True
    assert row["resumable"] is False
    assert "session_messages_invalid" in row["issues"]
    problem = next(p for p in inventory["problems"] if p["kind"] == "session_messages_invalid")
    assert problem["severity"] == "error"
    assert problem["section"] == "sessions"


def test_malformed_message_entries_are_warnings_but_block_resume(project: Path) -> None:
    payload = _payload(
        "malformed",
        messages=[
            {"role": "user", "content": "plain string is not a block list"},
            {"role": "system", "content": [{"type": "text", "text": "role"}]},
        ],
        message_count=2,
    )
    _write_session(project, "session-malformed.json", payload)

    inventory = build_sessions_inventory(project)
    row = inventory["sessions"][0]
    assert row["corrupt"] is False
    assert row["resumable"] is False
    assert "session_message_malformed" in row["issues"]
    problem = next(p for p in inventory["problems"] if p["kind"] == "session_message_malformed")
    assert problem["severity"] == "warning"
    assert "2" in problem["detail"]
    assert inventory["summary"]["severity"] == "warning"


def test_missing_id_blocks_resume_but_is_not_corrupt(project: Path) -> None:
    payload = _payload("foo")
    payload.pop("session_id")
    _write_session(project, "session-noid.json", payload)

    inventory = build_sessions_inventory(project)
    row = inventory["sessions"][0]
    assert row["session_id"] == "noid"
    assert row["declared_session_id"] == ""
    assert row["corrupt"] is False
    assert row["resumable"] is False
    assert "session_id_missing" in row["issues"]
    assert "session_id_missing" in _kinds(inventory)


def test_id_mismatch_warns_and_keeps_filename_as_addressable_id(project: Path) -> None:
    _write_session(project, "session-fileid.json", _payload("other-id"))

    inventory = build_sessions_inventory(project)
    row = inventory["sessions"][0]
    assert row["session_id"] == "fileid"
    assert row["declared_session_id"] == "other-id"
    assert row["resumable"] is True
    assert row["corrupt"] is False
    assert "session_id_mismatch" in row["issues"]
    assert inventory["resume"]["session_command"] == "ih iterate resume --session fileid"


def test_invalid_filename_is_not_resumable(project: Path) -> None:
    _write_session(project, "session-bad name.json", _payload("ok"))

    inventory = build_sessions_inventory(project)
    row = inventory["sessions"][0]
    assert row["session_id"] == "bad name"
    assert row["resumable"] is False
    assert "session_filename_invalid" in row["issues"]
    assert inventory["resume"]["available"] is False


def test_message_count_mismatch_and_invalid_are_warnings(project: Path) -> None:
    _write_session(
        project,
        "session-mismatch.json",
        _payload("mismatch", message_count=9),
    )
    _write_session(
        project,
        "session-badcount.json",
        _payload("badcount", message_count="two"),
    )

    inventory = build_sessions_inventory(project)
    by_id = {row["session_id"]: row for row in inventory["sessions"]}

    mismatch = by_id["mismatch"]
    assert mismatch["resumable"] is True
    assert mismatch["message_count"] == 2
    assert "session_message_count_mismatch" in mismatch["issues"]
    badcount = by_id["badcount"]
    assert badcount["resumable"] is True
    assert badcount["message_count"] == 2
    assert "session_message_count_invalid" in badcount["issues"]
    assert {"session_message_count_mismatch", "session_message_count_invalid"} <= _kinds(
        inventory
    )
    assert inventory["summary"]["error_count"] == 0
    assert inventory["summary"]["warning_count"] >= 2


def test_oversized_session_is_flagged(project: Path) -> None:
    huge = _payload("huge", pad="x" * (5 * 1024 * 1024 + 128))
    _write_session(project, "session-huge.json", huge)

    inventory = build_sessions_inventory(project)
    row = inventory["sessions"][0]
    assert row["resumable"] is True
    assert "session_large" in row["issues"]
    assert row["size_bytes"] > 5 * 1024 * 1024
    problem = next(p for p in inventory["problems"] if p["kind"] == "session_large")
    assert problem["severity"] == "warning"


def test_latest_only_snapshot_is_flagged_but_resumable(project: Path) -> None:
    target = get_project_session_dir(project) / "latest.json"
    target.write_text(json.dumps(_payload("only-latest")), encoding="utf-8")

    inventory = build_sessions_inventory(project)
    assert len(inventory["sessions"]) == 1
    row = inventory["sessions"][0]
    assert row["session_id"] == "only-latest"
    assert row["source"] == "latest"
    assert row["is_latest"] is True
    assert row["resumable"] is True
    assert "session_latest_only" in row["issues"]
    problem = next(p for p in inventory["problems"] if p["kind"] == "session_latest_only")
    assert problem["severity"] == "warning"
    assert inventory["resume"]["mode"] == "session"


def test_matching_latest_dedupes_into_named_row(project: Path) -> None:
    _write_session(project, "session-dup.json", _payload("dup"))
    latest = get_project_session_dir(project) / "latest.json"
    latest.write_text(json.dumps(_payload("dup")), encoding="utf-8")

    inventory = build_sessions_inventory(project)
    assert len(inventory["sessions"]) == 1
    row = inventory["sessions"][0]
    assert row["session_id"] == "dup"
    assert row["is_latest"] is True
    assert row["source"] == "latest"
    assert row["resumable"] is True
    assert inventory["problems"] == []


def test_matching_latest_with_bad_messages_is_an_error(project: Path) -> None:
    _write_session(project, "session-dup.json", _payload("dup"))
    latest = get_project_session_dir(project) / "latest.json"
    latest.write_text(json.dumps(_payload("dup", messages="broken")), encoding="utf-8")

    inventory = build_sessions_inventory(project)
    assert len(inventory["sessions"]) == 1
    row = inventory["sessions"][0]
    assert row["is_latest"] is True
    assert row["resumable"] is True  # named snapshot still loads by id
    assert "latest_messages_invalid" in _kinds(inventory)
    problem = next(p for p in inventory["problems"] if p["kind"] == "latest_messages_invalid")
    assert problem["severity"] == "error"
    assert inventory["summary"]["severity"] == "error"


def test_corrupt_latest_reports_error_without_crashing(project: Path) -> None:
    _write_session(project, "session-good.json", _payload("good"))
    latest = get_project_session_dir(project) / "latest.json"
    latest.write_text("{broken", encoding="utf-8")

    inventory = build_sessions_inventory(project)
    assert len(inventory["sessions"]) == 1
    assert inventory["sessions"][0]["session_id"] == "good"
    assert inventory["sessions"][0]["resumable"] is True
    assert "latest_json" in _kinds(inventory)


def test_latest_non_object_is_shape_error(project: Path) -> None:
    target = get_project_session_dir(project) / "latest.json"
    target.write_text(json.dumps(["nope"]), encoding="utf-8")

    inventory = build_sessions_inventory(project)
    assert "latest_shape" in _kinds(inventory)
    assert inventory["sessions"] == []


def test_latest_without_valid_id_produces_latest_row(project: Path) -> None:
    target = get_project_session_dir(project) / "latest.json"
    payload = _payload("x")
    payload.pop("session_id")
    target.write_text(json.dumps(payload), encoding="utf-8")

    inventory = build_sessions_inventory(project)
    row = inventory["sessions"][0]
    assert row["session_id"] == "latest"
    assert row["source"] == "latest"
    assert row["resumable"] is False
    assert {"session_id_missing", "session_latest_only"} <= set(row["issues"])


def test_sessions_dir_symlink_is_refused(project: Path, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    sessions_root = data_dir / "sessions"
    sessions_root.mkdir(parents=True)
    from iterate_harness.services.session_storage import resolve_project_session_dir

    resolved = resolve_project_session_dir(project)
    real = tmp_path / "elsewhere"
    real.mkdir()
    resolved.symlink_to(real, target_is_directory=True)

    inventory = build_sessions_inventory(project)
    assert "sessions_dir_invalid" in _kinds(inventory)
    assert inventory["sessions"] == []
    problem = next(p for p in inventory["problems"] if p["kind"] == "sessions_dir_invalid")
    assert problem["severity"] == "error"


def test_valid_checkpoint_is_reported(project: Path) -> None:
    save_checkpoint(
        project,
        round=3,
        new_findings=1,
        total_findings=5,
        per_dimension={"code_review": 5},
        converged=False,
        input_tokens=100,
        output_tokens=200,
        cost_usd=0.2,
        mode="full",
    )

    inventory = build_sessions_inventory(project)
    checkpoint = inventory["checkpoint"]
    assert checkpoint["exists"] is True
    assert checkpoint["valid"] is True
    assert checkpoint["round"] == 3
    assert checkpoint["mode"] == "full"
    assert checkpoint["converged"] is False
    assert checkpoint["total_findings"] == 5
    assert checkpoint["timestamp"] > 0
    assert checkpoint["timestamp_iso"]
    assert inventory["summary"]["checkpoint_exists"] is True
    assert inventory["summary"]["checkpoint_valid"] is True
    assert inventory["problems"] == []


@pytest.mark.parametrize(
    ("raw", "kind"),
    [
        ("{broken", "checkpoint_json"),
        ("[]", "checkpoint_shape"),
        (json.dumps({"round": "x", "mode": ""}), "checkpoint_fields"),
        (json.dumps({"round": 1}), "checkpoint_fields"),
        (json.dumps({"round": 1, "mode": "full"}), None),
    ],
)
def test_checkpoint_validation_taxonomy(project: Path, raw: str, kind: str | None) -> None:
    target = resolve_checkpoint_path(project)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(raw, encoding="utf-8")

    inventory = build_sessions_inventory(project)
    if kind is None:
        assert inventory["checkpoint"]["valid"] is True
        assert inventory["problems"] == []
        return
    assert inventory["checkpoint"]["exists"] is True
    assert inventory["checkpoint"]["valid"] is False
    assert inventory["checkpoint"]["error"]
    assert kind in _kinds(inventory)


def test_checkpoint_directory_is_reported(project: Path) -> None:
    target = resolve_checkpoint_path(project)
    target.mkdir(parents=True)
    try:
        inventory = build_sessions_inventory(project)
        assert inventory["checkpoint"]["exists"] is True
        assert inventory["checkpoint"]["valid"] is False
        assert "checkpoint_file" in _kinds(inventory)
    finally:
        target.rmdir()


def test_interrupted_run_selects_checkpoint_resume(project: Path) -> None:
    log_dir = project / ".iterate"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "decision-log.jsonl").write_text(
        json.dumps({"timestamp": "t0", "round": 1, "type": "review_result", "data": {"findings": []}})
        + "\n",
        encoding="utf-8",
    )
    save_checkpoint(
        project,
        round=2,
        new_findings=1,
        total_findings=3,
        per_dimension={"code_review": 3},
        converged=False,
        input_tokens=10,
        output_tokens=20,
        cost_usd=0.1,
        mode="normal",
    )
    _write_session(project, "session-resumable.json", _payload("resumable"))

    inventory = build_sessions_inventory(project)
    assert inventory["last_run"] is not None
    assert inventory["last_run"]["interrupted"] is True
    assert inventory["summary"]["interrupted"] is True
    resume = inventory["resume"]
    assert resume["available"] is True
    assert resume["mode"] == "checkpoint"
    assert resume["interrupted"] is True
    assert resume["run_command"] == "ih iterate resume --run"
    assert resume["session_command"] == "ih iterate resume --session resumable"
    assert resume["latest_session_command"] == "ih iterate resume"


def test_build_session_detail_counts_roles_tools_and_previews() -> None:
    snapshot = {
        "session_id": "detail-1",
        "model": "claude-test",
        "system_prompt": "s" * 12,
        "created_at": 1_700_000_000.0,
        "cwd": "/repo",
        "summary": "",
        "usage": {"input_tokens": 3},
        "tool_metadata": {
            "iterate_state": {"rounds_seen": 4, "phase": "review", "converged": True},
            "other": 1,
        },
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "first question"}]},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "answer"},
                    {"type": "tool_use", "name": "bash", "input": {}},
                    {"type": "tool_use", "name": "read", "input": {}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "content": "ok"},
                    {"type": "image", "source": {}},
                ],
            },
            "not-a-dict",
        ],
    }

    detail = build_session_detail(snapshot)

    assert detail["session_id"] == "detail-1"
    assert detail["summary"] == "first question"
    assert detail["model"] == "claude-test"
    assert detail["message_count"] == 4
    assert detail["roles"] == {"user": 2, "assistant": 1}
    assert len(detail["messages"]) == 3
    assert detail["tool_call_count"] == 2
    assert detail["tool_result_count"] == 1
    assert detail["image_count"] == 1
    assert detail["text_chars"] == len("first question") + len("answer")
    assert detail["system_prompt_chars"] == 12
    assert detail["tool_metadata_keys"] == ["iterate_state", "other"]
    assert detail["iterate_state"]["present"] is True
    assert detail["iterate_state"]["round"] == 4
    assert detail["iterate_state"]["phase"] == "review"
    assert detail["iterate_state"]["converged"] is True
    assert detail["resumable"] is True
    assert detail["resume_command"] == "ih iterate resume --session detail-1"
    assert detail["show_command"] == "ih sessions show detail-1"
    assert detail["preview_truncated"] is False
    assert detail["messages"][1]["tool_calls"] == ["bash", "read"]
    assert detail["messages"][2]["tool_results"] == 1
    assert detail["messages"][2]["images"] == 1


def test_build_session_detail_falls_back_and_truncates() -> None:
    messages = [
        {"role": "user", "content": [{"type": "text", "text": f"message {index}"}]}
        for index in range(55)
    ]
    detail = build_session_detail({"messages": messages}, session_id="fallback")
    assert detail["session_id"] == "fallback"
    assert detail["message_count"] == 55
    assert len(detail["messages"]) == 50
    assert detail["preview_truncated"] is True
    assert detail["resume_command"] == "ih iterate resume --session fallback"
    assert detail["summary"] == "message 0"
    assert build_session_detail({})["session_id"] == ""
    assert build_session_detail({})["resumable"] is False
    assert build_session_detail({})["resume_command"] == ""


def test_renderers_include_resume_and_problems(project: Path) -> None:
    _write_session(project, "session-good.json", _payload("good"))
    _write_session(project, "session-bad.json", "{broken")
    save_checkpoint(
        project,
        round=1,
        new_findings=0,
        total_findings=0,
        per_dimension={},
        converged=True,
        input_tokens=0,
        output_tokens=0,
        cost_usd=0.0,
        mode="full",
    )
    inventory = build_sessions_inventory(project)

    text = render_sessions_inventory(inventory)
    assert "会话与恢复工作台" in text
    assert "ih iterate resume --session good" in text
    assert "session_json" in text
    assert "修复:" in text

    md = sessions_to_markdown(inventory)
    assert "# 会话与恢复" in md
    assert "| `good` |" in md
    assert "session_json" in md
    assert md.endswith("\n")

    detail = build_session_detail(_payload("good"), session_id="good")
    rendered = render_session_detail(detail)
    assert "会话 good" in rendered
    assert "恢复命令: ih iterate resume --session good" in rendered
    assert "消息预览" in rendered


def test_symlinked_snapshot_and_latest_are_flagged_not_resumable(
    project: Path, tmp_path: Path
) -> None:
    target = tmp_path / "outside.json"
    target.write_text(json.dumps(_payload("linked")), encoding="utf-8")
    session_dir = get_project_session_dir(project)
    (session_dir / "session-linked.json").symlink_to(target)
    (session_dir / "latest.json").symlink_to(target)

    inventory = build_sessions_inventory(project)

    assert inventory["summary"]["session_count"] == 1
    assert inventory["summary"]["resumable_count"] == 0
    assert inventory["summary"]["corrupt_count"] == 1
    row = inventory["sessions"][0]
    assert row["session_id"] == "linked"
    assert row["resumable"] is False
    assert row["corrupt"] is True
    assert "session_file" in row["issues"]
    assert "session_file" in _kinds(inventory)
    assert "latest_file" in _kinds(inventory)
    assert inventory["resume"]["mode"] == "none"
