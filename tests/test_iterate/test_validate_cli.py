"""CLI tests for ``ih iterate validate`` (inventory + run).

Pins exit codes for scripts and CI: 0 pass/listed, 1 rejected/failed/timeout,
2 missing command or an incoherent flag combination.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from iterate_harness import cli


@pytest.fixture(autouse=True)
def _cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _write_config(project: Path, body: str) -> None:
    (project / "iterate.config.yaml").write_text(body, encoding="utf-8")


def _configured(project: Path) -> str:
    slow = f'{sys.executable} -c "import time; time.sleep(5)"'
    _write_config(
        project,
        "validation:\n"
        "  commands:\n"
        "    lint:\n"
        "      - echo lint-ok\n"
        "    test:\n"
        "      - echo oops >&2; exit 3\n"
        "      - "
        + json.dumps(slow)
        + "\n",
    )
    return slow


def test_list_prints_trusted_commands() -> None:
    _configured(Path.cwd())
    result = CliRunner().invoke(cli.app, ["iterate", "validate", "--list"])

    assert result.exit_code == 0
    assert "Trusted validation commands (3)" in result.stdout
    assert "[lint] echo lint-ok" in result.stdout
    assert "echo oops >&2; exit 3" in result.stdout


def test_list_json_is_machine_readable() -> None:
    _configured(Path.cwd())
    result = CliRunner().invoke(
        cli.app, ["iterate", "validate", "--list", "--json"]
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["configured"] is True
    assert payload["source"] == "override"
    assert payload["commands"][0] == {"group": "lint", "command": "echo lint-ok"}


def test_list_without_config_exits_zero_and_explains() -> None:
    result = CliRunner().invoke(cli.app, ["iterate", "validate", "--list"])

    assert result.exit_code == 0
    assert "No iterate.config.yaml" in (result.stdout + result.stderr)
    assert "validation.commands" in (result.stdout + result.stderr)


def test_missing_command_is_a_usage_error() -> None:
    result = CliRunner().invoke(cli.app, ["iterate", "validate"])

    assert result.exit_code == 2
    assert "--list" in (result.stdout + result.stderr)


def test_list_and_command_cannot_be_combined() -> None:
    result = CliRunner().invoke(
        cli.app, ["iterate", "validate", "echo lint-ok", "--list"]
    )

    assert result.exit_code == 2
    assert "Cannot combine" in (result.stdout + result.stderr)


def test_runs_exact_match() -> None:
    _configured(Path.cwd())
    result = CliRunner().invoke(cli.app, ["iterate", "validate", "echo lint-ok"])

    assert result.exit_code == 0
    assert "lint-ok" in result.stdout


def test_untrusted_command_exits_one_and_points_at_the_inventory() -> None:
    _configured(Path.cwd())
    result = CliRunner().invoke(cli.app, ["iterate", "validate", "echo lint-ok && rm -rf /"])

    assert result.exit_code == 1
    assert "exactly match" in (result.stdout + result.stderr)


def test_failing_command_preserves_its_exit_code() -> None:
    _configured(Path.cwd())
    result = CliRunner().invoke(
        cli.app, ["iterate", "validate", "echo oops >&2; exit 3"]
    )

    assert result.exit_code == 3
    assert "oops" in (result.stdout + result.stderr)


def test_timeout_exits_one_with_an_actionable_message() -> None:
    slow = _configured(Path.cwd())
    result = CliRunner().invoke(
        cli.app,
        ["iterate", "validate", slow, "--timeout-ms", "300"],
    )

    assert result.exit_code == 1
    assert "timed out" in (result.stdout + result.stderr)
    assert "process group" in (result.stdout + result.stderr)


def test_json_run_reports_rejection_and_exits_one() -> None:
    _configured(Path.cwd())
    result = CliRunner().invoke(
        cli.app, ["iterate", "validate", "echo nope", "--json"]
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["allowed"] is False
    assert payload["outcome"] == "rejected"
    assert payload["rejectReason"]
