"""CLI tests for ``ih sandbox`` (status/check/validate/export)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from iterate_harness.cli import app
from iterate_harness.sandbox import inventory as inventory_module

runner = CliRunner()

ENV_KEYS = (
    "ITERATE_SANDBOX_ENABLED",
    "ITERATE_SANDBOX_FAIL_IF_UNAVAILABLE",
    "ITERATE_SANDBOX_BACKEND",
    "ITERATE_SANDBOX_DOCKER_IMAGE",
)


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    monkeypatch.setattr(inventory_module, "get_platform", lambda: "macos")
    return config


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "main.py").write_text("print('hi')", encoding="utf-8")
    return root


def _write_settings(config: Path, sandbox: dict[str, object]) -> None:
    config.mkdir(parents=True, exist_ok=True)
    (config / "settings.json").write_text(
        json.dumps({"sandbox": sandbox}), encoding="utf-8"
    )


def test_status_json_is_read_only_and_renders(
    isolated_config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        inventory_module.shutil,
        "which",
        lambda name: {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"}.get(
            name
        ),
    )
    result = runner.invoke(app, ["sandbox", "status", "--json", "--no-probe"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["active"]["state"] == "disabled"
    assert payload["probe"] is False
    assert [row["name"] for row in payload["backends"]] == ["srt", "docker"]
    assert not (isolated_config / "settings.json").exists()


def test_bare_sandbox_renders_text(
    isolated_config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(inventory_module.shutil, "which", lambda name: None)
    result = runner.invoke(app, ["sandbox", "--project-root", str(isolated_config.parent)])
    assert result.exit_code == 0, result.output
    assert "沙箱工作台" in result.output
    assert "未启用" in result.output


def test_status_reports_enabled_srt_active(
    isolated_config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(isolated_config, {"enabled": True, "backend": "srt"})
    monkeypatch.setattr(
        inventory_module.shutil,
        "which",
        lambda name: {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"}.get(
            name
        ),
    )
    result = runner.invoke(app, ["sandbox", "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["active"]["state"] == "active"
    assert payload["active"]["backend"] == "srt"
    assert payload["summary"]["severity"] == "ok"


def test_validate_exit_codes_and_strict(
    isolated_config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(inventory_module.shutil, "which", lambda name: None)
    clean = runner.invoke(app, ["sandbox", "validate", "--no-probe"])
    assert clean.exit_code == 0, clean.output
    assert "OK:" in clean.output

    # Docker + domain rules is a warning: passes by default, fails with --strict.
    _write_settings(
        isolated_config,
        {
            "enabled": False,
            "backend": "docker",
            "network": {"allowed_domains": ["github.com"]},
        },
    )
    relaxed = runner.invoke(app, ["sandbox", "validate", "--no-probe"])
    assert relaxed.exit_code == 0, relaxed.output
    assert "docker_domains_not_enforced" in relaxed.output
    assert "warning" in relaxed.output

    strict = runner.invoke(app, ["sandbox", "validate", "--no-probe", "--strict"])
    assert strict.exit_code == 1
    assert "FAILED" in strict.output

    strict_json = runner.invoke(
        app, ["sandbox", "validate", "--no-probe", "--strict", "--json"]
    )
    assert strict_json.exit_code == 1
    payload = json.loads(strict_json.output)
    assert payload["ok"] is False
    assert payload["problems"][0]["kind"] == "docker_domains_not_enforced"


def test_validate_reports_errors(
    isolated_config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(
        isolated_config,
        {
            "enabled": True,
            "fail_if_unavailable": True,
            "backend": "srt",
            "filesystem": {"allow_read": ["x"], "deny_read": ["x"]},
        },
    )
    monkeypatch.setattr(inventory_module.shutil, "which", lambda name: None)

    result = runner.invoke(app, ["sandbox", "validate", "--json"])
    assert result.exit_code == 1
    payload = json.loads(result.output)
    kinds = {problem["kind"] for problem in payload["problems"]}
    assert {"backend_unavailable", "filesystem_rule_overlap"} <= kinds


def test_check_allows_and_denies_with_exit_codes(project: Path) -> None:
    allowed = runner.invoke(
        app, ["sandbox", "check", "src/main.py", "--project-root", str(project), "--json"]
    )
    assert allowed.exit_code == 0, allowed.output
    payload = json.loads(allowed.output)
    assert payload["allowed"] is True
    assert payload["rule_source"] == "project_root"

    denied = runner.invoke(
        app,
        [
            "sandbox",
            "check",
            "../outside.txt",
            "--project-root",
            str(project),
            "--mode",
            "write",
            "--json",
        ],
    )
    assert denied.exit_code == 1
    assert json.loads(denied.output)["allowed"] is False

    human = runner.invoke(
        app, ["sandbox", "check", "src/main.py", "--project-root", str(project)]
    )
    assert human.exit_code == 0
    assert "允许:" in human.output
    assert "项目根目录" in human.output


def test_check_rejects_bad_mode_and_empty_path(project: Path) -> None:
    bad_mode = runner.invoke(
        app,
        ["sandbox", "check", "x", "--project-root", str(project), "--mode", "execute"],
    )
    assert bad_mode.exit_code == 2
    empty = runner.invoke(app, ["sandbox", "check", "  ", "--project-root", str(project)])
    assert empty.exit_code == 2


def test_export_markdown_and_file(
    isolated_config: Path, project: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        inventory_module.shutil,
        "which",
        lambda name: {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"}.get(
            name
        ),
    )
    _write_settings(
        isolated_config,
        {"enabled": True, "backend": "srt", "docker": {"extra_env": {"TOKEN": "hidden"}}},
    )
    md = runner.invoke(
        app,
        ["sandbox", "export", "--format", "md", "--project-root", str(project)],
    )
    assert md.exit_code == 0, md.output
    assert "# 沙箱 / Sandbox" in md.output
    assert "hidden" not in md.output
    assert "TOKEN" in md.output

    out = tmp_path / "sandbox.md"
    written = runner.invoke(
        app,
        [
            "sandbox",
            "export",
            "--format",
            "markdown",
            "--output",
            str(out),
            "--project-root",
            str(project),
        ],
    )
    assert written.exit_code == 0, written.output
    assert "已写入" in written.output
    assert out.read_text(encoding="utf-8").startswith("# 沙箱 / Sandbox")
