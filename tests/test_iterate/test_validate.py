"""Tests for iterate_harness.iterate.validate (port of the validate tool core)."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

from iterate_harness.iterate.validate import (
    TRUNCATION_MARKER_PREFIX,
    list_validation_commands,
    run_command,
    run_validation,
    validation_outcome,
)


def write_config(project: Path, content: str) -> None:
    project.mkdir(parents=True, exist_ok=True)
    (project / "iterate.config.yaml").write_text(content, encoding="utf-8")


class TestRunCommand:
    def test_captures_stdout_exit_code_and_duration(self, tmp_path):
        result = run_command("echo hello", str(tmp_path), 30_000)
        assert result.exit_code == 0
        assert result.stdout.strip() == "hello"
        assert result.stderr == ""
        assert result.timed_out is False
        assert result.duration_ms >= 0

    def test_captures_nonzero_exit_and_stderr(self, tmp_path):
        result = run_command("echo oops >&2; exit 3", str(tmp_path), 30_000)
        assert result.exit_code == 3
        assert result.stderr.strip() == "oops"

    def test_reports_timeout_without_raising(self, tmp_path):
        slow_cmd = f'"{sys.executable}" -c "import time; time.sleep(5)"'
        result = run_command(slow_cmd, str(tmp_path), 300)
        assert result.timed_out is True
        assert result.exit_code == -1


class TestRunValidationSecurityGate:
    def test_rejects_when_no_config_file_exists(self, tmp_path):
        result = run_validation("pytest tests/", tmp_path)
        assert result.allowed is False
        assert result.exit_code == -1
        assert result.reject_reason is not None
        assert "No iterate.config.yaml" in result.reject_reason

    def test_rejects_when_config_has_no_commands(self, tmp_path):
        write_config(tmp_path, 'goal: "g"\n')
        result = run_validation("pytest tests/", tmp_path)
        assert result.allowed is False
        assert "No validation.commands configured" in (result.reject_reason or "")

    def test_rejects_non_exact_command_match(self, tmp_path):
        write_config(
            tmp_path,
            "validation:\n  commands:\n    python:\n      - 'pytest tests/ -x -q'\n",
        )
        # Prefix is NOT enough.
        result = run_validation("pytest", tmp_path)
        assert result.allowed is False
        assert "exactly match" in (result.reject_reason or "")
        # Suffix injection is NOT allowed either.
        result = run_validation("pytest tests/ -x -q --evil-flag", tmp_path)
        assert result.allowed is False

    def test_allows_and_runs_exact_match_with_trim(self, tmp_path):
        write_config(
            tmp_path,
            "validation:\n  commands:\n    python:\n      - 'echo ok-from-config'\n",
        )
        result = run_validation("  echo ok-from-config  ", tmp_path)
        assert result.allowed is True
        assert result.reject_reason is None
        assert result.exit_code == 0
        assert result.stdout.strip() == "ok-from-config"

    def test_injection_cannot_reuse_whitelisted_prefix(self, tmp_path):
        write_config(
            tmp_path,
            "validation:\n  commands:\n    python:\n      - 'python3 -c \"print(1)\"'\n",
        )
        result = run_validation('python3 -c "import os; os.system(\'rm -rf /\')"', tmp_path)
        assert result.allowed is False


class TestValidationInventory:
    def test_defaults_are_empty_and_explain_the_remedy(self, tmp_path):
        inventory = list_validation_commands(tmp_path)
        assert inventory.source == "defaults"
        assert inventory.commands == []
        assert inventory.configured is False
        assert "No iterate.config.yaml" in inventory.reason

    def test_lists_configured_commands_in_order_with_groups(self, tmp_path):
        write_config(
            tmp_path,
            "validation:\n"
            "  commands:\n"
            "    lint:\n"
            "      - ruff check src\n"
            "      - ' ruff format --check src '\n"
            "    test:\n"
            "      - pytest tests/ -q\n",
        )
        inventory = list_validation_commands(tmp_path)
        assert inventory.source == "override"
        assert inventory.configured is True
        assert inventory.reason == ""
        assert [(entry.group, entry.command) for entry in inventory.commands] == [
            ("lint", "ruff check src"),
            ("lint", "ruff format --check src"),
            ("test", "pytest tests/ -q"),
        ]

    def test_reports_malformed_entries_instead_of_dropping_them(self, tmp_path):
        write_config(
            tmp_path,
            "validation:\n"
            "  commands:\n"
            "    lint: ruff check src\n"
            "    test:\n"
            "      - ''\n"
            "      - 42\n"
            "      - pytest tests/ -q\n",
        )
        inventory = list_validation_commands(tmp_path)
        assert [entry.command for entry in inventory.commands] == ["pytest tests/ -q"]
        assert any("must be a list" in problem for problem in inventory.problems)
        assert any("empty or not a string" in problem for problem in inventory.problems)


class TestValidationOutcome:
    def test_classifies_rejected_timeout_and_exit_codes(self):
        assert validation_outcome(allowed=False, timed_out=False, exit_code=-1) == "rejected"
        assert validation_outcome(allowed=True, timed_out=True, exit_code=-1) == "timeout"
        assert validation_outcome(allowed=True, timed_out=False, exit_code=0) == "passed"
        assert validation_outcome(allowed=True, timed_out=False, exit_code=2) == "failed"


class TestBoundedOutput:
    def test_stream_past_the_cap_is_truncated_with_a_marker(self, tmp_path):
        command = f'"{sys.executable}" -c "print(\'x\' * 200000)"'
        result = run_command(command, str(tmp_path), 30_000, max_output_bytes=1024)
        assert result.exit_code == 0
        assert result.stdout.startswith("x" * 1024)
        assert TRUNCATION_MARKER_PREFIX in result.stdout
        assert "truncated at 1024 bytes" in result.stdout
        # The cap bounds the retained payload, not just the final string.
        assert len(result.stdout) < 1200

    def test_run_validation_surfaces_truncation(self, tmp_path):
        command = f"{sys.executable} -c \"print('y' * 200000)\""
        write_config(
            tmp_path,
            "validation:\n  commands:\n    test:\n      - "
            + json.dumps(command)
            + "\n",
        )
        result = run_validation(command, tmp_path, max_output_bytes=512)
        assert result.allowed is True
        assert result.truncated is True
        assert TRUNCATION_MARKER_PREFIX in result.stdout


@pytest.mark.skipif(os.name != "posix", reason="POSIX process-group semantics")
class TestProcessGroupTimeout:
    def test_timeout_kills_descendants_not_just_the_shell(self, tmp_path):
        survivor = tmp_path / "survivor.txt"
        script = tmp_path / "spawn_slow_child.py"
        script.write_text(
            "import subprocess, sys, time\n"
            "subprocess.Popen([\n"
            "    sys.executable,\n"
            "    '-c',\n"
            "    \"import pathlib, time; time.sleep(1.5); \"\n"
            "    \"pathlib.Path('survivor.txt').write_text('alive')\",\n"
            "])\n"
            "time.sleep(30)\n",
            encoding="utf-8",
        )
        result = run_command(f'"{sys.executable}" "{script}"', str(tmp_path), 800)
        assert result.timed_out is True
        # Give the would-be survivor more than its 1.5 s delay to write. If the
        # group kill only reached the shell (or the parent python), the
        # grandchild keeps running and creates the file.
        time.sleep(2.2)
        assert not survivor.exists(), "a descendant outlived the validation timeout"
