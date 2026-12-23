"""Sandbox workbench HTTP routes (design §17.3 P24).

Pins the console contract: read-only inventory, honest ``unknown`` when
probing is disabled, path-boundary simulation with 422 validation, and no
side effects on the filesystem (no settings/config dir created on read).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iterate_harness.sandbox import inventory as inventory_module
from iterate_harness.web.api import create_app

ENV_KEYS = (
    "ITERATE_SANDBOX_ENABLED",
    "ITERATE_SANDBOX_FAIL_IF_UNAVAILABLE",
    "ITERATE_SANDBOX_BACKEND",
    "ITERATE_SANDBOX_DOCKER_IMAGE",
)


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    monkeypatch.setattr(inventory_module, "get_platform", lambda: "macos")
    monkeypatch.setattr(
        inventory_module.shutil,
        "which",
        lambda name: {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"}.get(
            name
        ),
    )
    return config


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "main.py").write_text("print('hi')", encoding="utf-8")
    return root


def _settings(config: Path, sandbox: dict[str, object]) -> None:
    config.mkdir(parents=True, exist_ok=True)
    (config / "settings.json").write_text(
        json.dumps({"sandbox": sandbox}), encoding="utf-8"
    )


def test_inventory_route_is_read_only(
    client: TestClient, project: Path, isolated_env: Path
) -> None:
    response = client.get(
        "/api/v1/sandbox", params={"project_root": str(project), "probe": "false"}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["project_root"] == str(project.resolve())
    assert payload["active"]["state"] == "disabled"
    assert payload["probe"] is False
    assert [row["name"] for row in payload["backends"]] == ["srt", "docker"]
    assert payload["problems"] == []
    assert not isolated_env.exists()


def test_inventory_route_reports_enabled_srt(
    client: TestClient, project: Path, isolated_env: Path
) -> None:
    _settings(isolated_env, {"enabled": True, "backend": "srt"})

    response = client.get("/api/v1/sandbox", params={"project_root": str(project)})

    assert response.status_code == 200
    payload = response.json()
    assert payload["active"]["state"] == "active"
    assert payload["active"]["enabled"] is True
    assert payload["summary"]["severity"] == "ok"


def test_inventory_route_surfaces_domains_warning(
    client: TestClient, project: Path, isolated_env: Path
) -> None:
    _settings(
        isolated_env,
        {
            "enabled": False,
            "backend": "docker",
            "network": {"denied_domains": ["example.com"]},
            "docker": {"extra_env": {"SECRET_TOKEN": "do-not-leak"}},
        },
    )

    response = client.get(
        "/api/v1/sandbox", params={"project_root": str(project), "probe": "false"}
    )

    assert response.status_code == 200
    payload = response.json()
    kinds = [problem["kind"] for problem in payload["problems"]]
    assert "docker_domains_not_enforced" in kinds
    assert payload["docker"]["extra_env_keys"] == ["SECRET_TOKEN"]
    assert "do-not-leak" not in response.text


def test_probe_false_reports_docker_unknown_without_running_info(
    client: TestClient,
    project: Path,
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        inventory_module.shutil,
        "which",
        lambda name: "/usr/local/bin/docker" if name == "docker" else None,
    )

    def fail_run(*args: object, **kwargs: object) -> None:
        raise AssertionError("docker info must not run for probe=false")

    monkeypatch.setattr(inventory_module.subprocess, "run", fail_run)
    _settings(isolated_env, {"enabled": True, "backend": "docker"})

    response = client.get(
        "/api/v1/sandbox", params={"project_root": str(project), "probe": "false"}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["active"]["state"] == "unknown"
    assert payload["backends"][1]["available"] is None
    assert payload["backends"][1]["probed"] is False
    assert payload["problems"][0]["kind"] == "backend_probe_skipped"


def test_probe_true_runs_docker_info(
    client: TestClient,
    project: Path,
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        inventory_module.shutil,
        "which",
        lambda name: "/usr/local/bin/docker" if name == "docker" else None,
    )
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(inventory_module.subprocess, "run", fake_run)
    _settings(isolated_env, {"enabled": True, "backend": "docker"})

    response = client.get(
        "/api/v1/sandbox", params={"project_root": str(project), "probe": "true"}
    )

    assert response.status_code == 200
    assert calls == [["/usr/local/bin/docker", "info"]]
    assert response.json()["active"]["state"] == "active"


def test_sandbox_route_missing_root_is_404(
    client: TestClient, tmp_path: Path
) -> None:
    response = client.get(
        "/api/v1/sandbox", params={"project_root": str(tmp_path / "nope")}
    )
    assert response.status_code == 404


def test_path_check_allows_read_inside_project(
    client: TestClient, project: Path
) -> None:
    response = client.get(
        "/api/v1/sandbox/check",
        params={"project_root": str(project), "path": "src/main.py", "mode": "read"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is True
    assert payload["rule_source"] == "project_root"
    assert payload["resolved_path"] == str((project / "src" / "main.py").resolve())


def test_path_check_denies_write_outside_and_honors_rules(
    client: TestClient, project: Path, isolated_env: Path, tmp_path: Path
) -> None:
    _settings(
        isolated_env,
        {
            "filesystem": {
                "allow_write": ["."],
                "deny_write": ["src/main.py"],
            }
        },
    )
    denied_write = client.get(
        "/api/v1/sandbox/check",
        params={"project_root": str(project), "path": "src/main.py", "mode": "write"},
    )
    assert denied_write.status_code == 200
    assert denied_write.json()["allowed"] is False
    assert denied_write.json()["rule_source"] == "deny_write"

    outside = client.get(
        "/api/v1/sandbox/check",
        params={
            "project_root": str(project),
            "path": str(tmp_path / "other.txt"),
            "mode": "read",
        },
    )
    assert outside.status_code == 200
    assert outside.json()["allowed"] is False
    assert "outside the sandbox boundary" in outside.json()["reason"]


def test_path_check_validation_errors(client: TestClient, project: Path) -> None:
    bad_mode = client.get(
        "/api/v1/sandbox/check",
        params={"project_root": str(project), "path": "x", "mode": "execute"},
    )
    assert bad_mode.status_code == 422

    empty = client.get(
        "/api/v1/sandbox/check",
        params={"project_root": str(project), "path": ""},
    )
    assert empty.status_code == 422

    missing_root = client.get(
        "/api/v1/sandbox/check",
        params={"project_root": str(project / "missing"), "path": "x"},
    )
    assert missing_root.status_code == 404
