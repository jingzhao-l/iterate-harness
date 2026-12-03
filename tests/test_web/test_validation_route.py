"""Trusted validation web routes (design §17.3 P18).

Pins the console contract: the inventory is the same exact-match set the CLI
lists, rejected commands never execute, every run requires ``confirm=true``,
timeouts are bounded, output is capped, and every attempt is audited.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iterate_harness.web import security
from iterate_harness.web.api import create_app
from iterate_harness.web.routes import validation as validation_route


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    security.set_allowed_roots([root])
    yield root
    security.set_allowed_roots(None)


def _write_config(project: Path, body: str) -> None:
    (project / "iterate.config.yaml").write_text(body, encoding="utf-8")


def _commands(project: Path) -> None:
    _write_config(
        project,
        "validation:\n"
        "  commands:\n"
        "    lint:\n"
        "      - echo lint-ok\n"
        "    test:\n"
        "      - echo oops >&2; exit 3\n"
        "      - \""
        + sys.executable
        + " -c \\\"import time; time.sleep(5)\\\"\"\n",
    )


def test_inventory_matches_configured_commands(client: TestClient, project: Path) -> None:
    _commands(project)

    payload = client.get(
        "/api/v1/validation", params={"project_root": str(project)}
    ).json()

    assert payload["project_root"] == str(project.resolve())
    assert payload["source"] == "override"
    assert payload["configured"] is True
    assert payload["reason"] == ""
    assert [(row["group"], row["command"]) for row in payload["commands"]][0] == (
        "lint",
        "echo lint-ok",
    )
    assert len(payload["commands"]) == 3


def test_inventory_without_config_explains_the_remedy(
    client: TestClient, project: Path
) -> None:
    payload = client.get(
        "/api/v1/validation", params={"project_root": str(project)}
    ).json()

    assert payload["configured"] is False
    assert payload["commands"] == []
    assert "No iterate.config.yaml" in payload["reason"]


def test_inventory_reports_malformed_entries(client: TestClient, project: Path) -> None:
    _write_config(
        project,
        "validation:\n  commands:\n    lint: echo not-a-list\n",
    )
    payload = client.get(
        "/api/v1/validation", params={"project_root": str(project)}
    ).json()
    assert payload["configured"] is False
    assert any("must be a list" in problem for problem in payload["problems"])


def test_run_requires_confirmation(client: TestClient, project: Path) -> None:
    _commands(project)
    response = client.post(
        "/api/v1/validation/run",
        params={"project_root": str(project)},
        json={"command": "echo lint-ok"},
    )
    assert response.status_code == 422
    assert "confirm=true" in response.json()["detail"]


def test_run_executes_trusted_command_and_audits(
    client: TestClient, project: Path
) -> None:
    _commands(project)
    response = client.post(
        "/api/v1/validation/run",
        params={"project_root": str(project), "confirm": "true"},
        json={"command": "echo lint-ok", "timeout_ms": 5000},
    )
    payload = response.json()

    assert response.status_code == 200
    assert payload["allowed"] is True
    assert payload["outcome"] == "passed"
    assert payload["exit_code"] == 0
    assert payload["stdout"].strip() == "lint-ok"
    assert payload["truncated"] is False

    audit = project / ".iterate" / "web-audit.jsonl"
    entries = [json.loads(line) for line in audit.read_text().splitlines()]
    assert entries[-1]["action"] == "validation.run"
    assert entries[-1]["target"] == "echo lint-ok"
    assert entries[-1]["summary"]["outcome"] == "passed"


def test_run_rejects_untrusted_command_without_executing(
    client: TestClient, project: Path
) -> None:
    _commands(project)
    marker = project / "pwned.txt"
    # The prefix matches a configured command prefix but not the whole entry.
    response = client.post(
        "/api/v1/validation/run",
        params={"project_root": str(project), "confirm": "true"},
        json={"command": f"touch {marker}", "timeout_ms": 5000},
    )
    payload = response.json()

    assert response.status_code == 200
    assert payload["allowed"] is False
    assert payload["outcome"] == "rejected"
    assert payload["reject_reason"]
    assert payload["stdout"] == ""
    assert not marker.exists()


def test_run_reports_nonzero_exit(client: TestClient, project: Path) -> None:
    _commands(project)
    payload = client.post(
        "/api/v1/validation/run",
        params={"project_root": str(project), "confirm": "true"},
        json={"command": "echo oops >&2; exit 3", "timeout_ms": 5000},
    ).json()

    assert payload["allowed"] is True
    assert payload["outcome"] == "failed"
    assert payload["exit_code"] == 3
    assert payload["stderr"].strip() == "oops"


def test_run_times_out_and_reports_it(client: TestClient, project: Path) -> None:
    _commands(project)
    slow = f'{sys.executable} -c "import time; time.sleep(5)"'
    payload = client.post(
        "/api/v1/validation/run",
        params={"project_root": str(project), "confirm": "true"},
        json={"command": slow, "timeout_ms": 300},
    ).json()

    assert payload["allowed"] is True
    assert payload["outcome"] == "timeout"
    assert payload["timed_out"] is True
    assert payload["exit_code"] == -1


def test_run_caps_output_and_flags_truncation(
    client: TestClient, project: Path
) -> None:
    command = f"{sys.executable} -c \"print('z' * 400000)\""
    _write_config(
        project,
        "validation:\n  commands:\n    test:\n      - " + json.dumps(command) + "\n",
    )
    payload = client.post(
        "/api/v1/validation/run",
        params={"project_root": str(project), "confirm": "true"},
        json={"command": command, "timeout_ms": 10_000},
    ).json()

    assert payload["outcome"] == "passed"
    assert payload["truncated"] is True
    assert len(payload["stdout"]) < validation_route.WEB_OUTPUT_BYTES + 200


def test_second_run_is_rejected_while_one_is_active(
    client: TestClient, project: Path
) -> None:
    _commands(project)
    # Hold the single-run lock the same way an in-flight command does.
    assert validation_route._RUN_LOCK.acquire(blocking=False)
    validation_route._RUNNING_COMMAND = "pytest tests/ -q"
    try:
        response = client.post(
            "/api/v1/validation/run",
            params={"project_root": str(project), "confirm": "true"},
            json={"command": "echo lint-ok", "timeout_ms": 5000},
        )
    finally:
        validation_route._RUNNING_COMMAND = ""
        validation_route._RUN_LOCK.release()

    assert response.status_code == 409
    assert "already running" in response.json()["detail"]
    assert "pytest tests/ -q" in response.json()["detail"]


def test_project_root_outside_allowlist_is_forbidden(
    client: TestClient, project: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    response = client.get(
        "/api/v1/validation", params={"project_root": str(outside)}
    )
    assert response.status_code == 403
