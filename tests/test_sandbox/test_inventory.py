"""Tests for the sandbox workbench inventory and path-boundary simulation."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from iterate_harness.config.settings import (
    DockerSandboxSettings,
    SandboxFilesystemSettings,
    SandboxNetworkSettings,
    SandboxSettings,
    Settings,
)
from iterate_harness.sandbox import inventory as inventory_module
from iterate_harness.sandbox.inventory import (
    build_sandbox_inventory,
    evaluate_sandbox_path,
    render_sandbox_inventory,
    sandbox_to_markdown,
)

ENV_KEYS = (
    "ITERATE_SANDBOX_ENABLED",
    "ITERATE_SANDBOX_FAIL_IF_UNAVAILABLE",
    "ITERATE_SANDBOX_BACKEND",
    "ITERATE_SANDBOX_DOCKER_IMAGE",
)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    return config


def _settings(**sandbox: Any) -> Settings:
    return Settings(sandbox=SandboxSettings(**sandbox))


def _macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inventory_module, "get_platform", lambda: "macos")


def _linux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inventory_module, "get_platform", lambda: "linux")


def _which(
    monkeypatch: pytest.MonkeyPatch, mapping: dict[str, str | None]
) -> None:
    monkeypatch.setattr(
        inventory_module.shutil, "which", lambda name: mapping.get(name)
    )


def test_disabled_inventory_shape_and_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"})

    inv = build_sandbox_inventory(settings=Settings())

    assert inv["active"]["state"] == "disabled"
    assert inv["active"]["headline"] == "未启用"
    assert inv["active"]["backend"] == "srt"
    assert inv["active"]["backend_valid"] is True
    assert inv["platform"]["name"] == "macos"
    assert [row["name"] for row in inv["backends"]] == ["srt", "docker"]
    srt_row = inv["backends"][0]
    docker_row = inv["backends"][1]
    assert srt_row["selected"] is True and srt_row["available"] is True
    assert docker_row["selected"] is False and docker_row["available"] is False
    assert inv["problems"] == []
    assert inv["summary"]["severity"] == "ok"
    assert inv["summary"]["problem_count"] == 0
    assert inv["filesystem"]["allow_write"] == ["."]
    assert inv["docker"]["image"] == "iterate_harness-sandbox:latest"
    assert inv["docker"]["extra_env_values_redacted"] is True
    assert inv["settings_exists"] is False


def test_srt_enabled_available(monkeypatch: pytest.MonkeyPatch) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"})
    settings = _settings(enabled=True, backend="srt")

    inv = build_sandbox_inventory(settings=settings)

    assert inv["active"]["state"] == "active"
    assert "srt" in inv["active"]["headline"]
    assert inv["summary"]["severity"] == "ok"
    assert inv["summary"]["active_available"] is True
    assert "srt" in inv["summary"]["available_backends"]
    assert inv["problems"] == []


def test_srt_missing_cli_is_warning_and_reports_remedy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {})
    settings = _settings(enabled=True, backend="srt")

    inv = build_sandbox_inventory(settings=settings)

    assert inv["active"]["state"] == "unavailable"
    assert inv["summary"]["warning_count"] == 1
    assert inv["summary"]["error_count"] == 0
    [problem] = inv["problems"]
    assert problem["kind"] == "backend_unavailable"
    assert problem["severity"] == "warning"
    assert "not found" in problem["detail"]
    assert "npm install -g @anthropic-ai/sandbox-runtime" in problem["remedy"]
    assert "本机执行" in problem["remedy"]


def test_srt_unavailable_with_fail_if_unavailable_is_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {})
    settings = _settings(enabled=True, backend="srt", fail_if_unavailable=True)

    inv = build_sandbox_inventory(settings=settings)

    [problem] = inv["problems"]
    assert problem["severity"] == "error"
    assert "fail_if_unavailable=true" in problem["remedy"]
    assert inv["summary"]["severity"] == "error"
    assert inv["summary"]["error_count"] == 1


def test_srt_linux_requires_bwrap(monkeypatch: pytest.MonkeyPatch) -> None:
    _linux(monkeypatch)
    _which(monkeypatch, {"srt": "/usr/bin/srt"})

    inv = build_sandbox_inventory(settings=_settings(enabled=True, backend="srt"))

    srt_row = inv["backends"][0]
    assert srt_row["available"] is False
    assert srt_row["command"] == "/usr/bin/srt"
    assert "bubblewrap" in srt_row["reason"]
    assert "bwrap" in srt_row["remedy"]


def test_srt_linux_available_with_bwrap(monkeypatch: pytest.MonkeyPatch) -> None:
    _linux(monkeypatch)
    _which(monkeypatch, {"srt": "/usr/bin/srt", "bwrap": "/usr/bin/bwrap"})

    inv = build_sandbox_inventory(settings=_settings(enabled=True, backend="srt"))

    assert inv["active"]["state"] == "active"
    assert inv["backends"][0]["available"] is True


def test_native_windows_reports_unsupported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inventory_module, "get_platform", lambda: "windows")

    inv = build_sandbox_inventory(settings=_settings(enabled=True, backend="srt"))

    assert inv["active"]["state"] == "unavailable"
    srt_row, docker_row = inv["backends"]
    assert srt_row["supported"] is False and srt_row["available"] is False
    assert "native Windows" in srt_row["reason"]
    assert docker_row["supported"] is False and docker_row["available"] is False
    assert "not supported on platform windows" in docker_row["reason"]


def test_enabled_platforms_restriction_and_unknown_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"})
    settings = _settings(
        enabled=True,
        backend="srt",
        enabled_platforms=["linux", "solaris"],
    )

    inv = build_sandbox_inventory(settings=settings)

    assert inv["active"]["state"] == "unavailable"
    assert "disabled for platform macos" in inv["backends"][0]["reason"]
    kinds = {problem["kind"] for problem in inv["problems"]}
    assert "enabled_platforms_unknown" in kinds
    assert "backend_unavailable" in kinds


def test_docker_probe_success_and_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"docker": "/usr/local/bin/docker"})
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(inventory_module.subprocess, "run", fake_run)
    settings = _settings(enabled=True, backend="docker")

    inv = build_sandbox_inventory(settings=settings)

    assert inv["active"]["state"] == "active"
    assert "Docker" in inv["active"]["headline"]
    assert calls and calls[0][0] == ["/usr/local/bin/docker", "info"]
    assert calls[0][1]["timeout"] == 5
    assert calls[0][1]["check"] is True
    assert inv["problems"] == []


def test_docker_daemon_failure_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"docker": "/usr/local/bin/docker"})

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr(inventory_module.subprocess, "run", fake_run)

    inv = build_sandbox_inventory(settings=_settings(enabled=True, backend="docker"))

    assert inv["active"]["state"] == "unavailable"
    [problem] = inv["problems"]
    assert problem["kind"] == "backend_unavailable"
    assert "not running" in problem["detail"]
    assert "启动 Docker" in problem["remedy"]


def test_probe_false_marks_docker_unknown_without_running_info(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"docker": "/usr/local/bin/docker"})

    def fail_run(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("docker info must not run when probe=False")

    monkeypatch.setattr(inventory_module.subprocess, "run", fail_run)

    inv = build_sandbox_inventory(
        settings=_settings(enabled=True, backend="docker"), probe=False
    )

    assert inv["probe"] is False
    docker_row = inv["backends"][1]
    assert docker_row["available"] is None
    assert docker_row["probed"] is False
    assert inv["active"]["state"] == "unknown"
    assert "状态未知" in inv["active"]["headline"]
    kinds = [problem["kind"] for problem in inv["problems"]]
    assert kinds == ["backend_probe_skipped"]
    assert inv["summary"]["error_count"] == 0


def test_docker_missing_cli_is_unavailable_even_without_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {})

    inv = build_sandbox_inventory(
        settings=_settings(enabled=True, backend="docker"), probe=False
    )

    assert inv["backends"][1]["available"] is False
    assert inv["active"]["state"] == "unavailable"


def test_docker_domains_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"docker": "/usr/local/bin/docker"})
    monkeypatch.setattr(
        inventory_module.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, "", ""),
    )
    settings = _settings(
        enabled=True,
        backend="docker",
        network=SandboxNetworkSettings(
            allowed_domains=["github.com", "pypi.org"],
            denied_domains=["evil.example"],
        ),
    )

    inv = build_sandbox_inventory(settings=settings)

    assert inv["active"]["state"] == "active"
    assert inv["network"]["docker_ignores_domains"] is True
    assert inv["network"]["enforced_by"] == "docker-network-none"
    [problem] = inv["problems"]
    assert problem["kind"] == "docker_domains_not_enforced"
    assert problem["severity"] == "warning"
    assert "3 条" in problem["detail"]
    assert "srt" in problem["remedy"]


def test_invalid_backend_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"})
    settings = _settings(enabled=True, backend="Docker")

    inv = build_sandbox_inventory(settings=settings)

    assert inv["active"]["backend_valid"] is False
    assert inv["active"]["state"] == "unavailable"
    invalid = [p for p in inv["problems"] if p["kind"] == "invalid_backend"]
    assert invalid and invalid[0]["severity"] == "error"
    assert "Docker" in invalid[0]["detail"]
    # Invalid backend while disabled is still flagged by validate/status.
    disabled = build_sandbox_inventory(settings=_settings(enabled=False, backend="podman"))
    assert any(p["kind"] == "invalid_backend" for p in disabled["problems"])
    assert disabled["active"]["state"] == "disabled"


def test_filesystem_allow_deny_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"})
    settings = _settings(
        filesystem=SandboxFilesystemSettings(
            allow_read=["shared", "docs"],
            deny_read=["shared"],
            allow_write=[".", "/tmp/work"],
            deny_write=["/tmp/work"],
        )
    )

    inv = build_sandbox_inventory(settings=settings)

    overlaps = {
        p["target"] for p in inv["problems"] if p["kind"] == "filesystem_rule_overlap"
    }
    assert overlaps == {"shared", "/tmp/work"}
    assert inv["summary"]["warning_count"] == 2


def test_docker_config_problems_and_env_values_are_redacted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"})
    settings = _settings(
        docker=DockerSandboxSettings(
            cpu_limit=-1,
            memory_limit="lots",
            extra_mounts=["/data"],
            extra_env={"BAD-KEY": "super-secret-value", "API_TOKEN": "another-secret"},
        )
    )

    inv = build_sandbox_inventory(settings=settings)

    kinds = {p["kind"] for p in inv["problems"]}
    assert {
        "docker_cpu_limit_invalid",
        "docker_memory_limit_invalid",
        "docker_mount_invalid",
        "docker_env_key_invalid",
    } <= kinds
    assert inv["docker"]["extra_env_keys"] == ["API_TOKEN", "BAD-KEY"]
    assert inv["docker"]["extra_env_count"] == 2
    rendered = render_sandbox_inventory(inv) + sandbox_to_markdown(inv) + json.dumps(inv)
    assert "super-secret-value" not in rendered
    assert "another-secret" not in rendered
    assert "API_TOKEN" in rendered


def test_docker_zero_and_blank_config_is_clean(monkeypatch: pytest.MonkeyPatch) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"})
    settings = _settings(
        docker=DockerSandboxSettings(
            cpu_limit=0,
            memory_limit="",
            extra_mounts=["/data:/data:ro"],
            extra_env={"SAFE_KEY": "x"},
        )
    )

    inv = build_sandbox_inventory(settings=settings)

    assert inv["problems"] == []


def test_settings_file_is_parsed_read_only(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"})
    # No settings file: the inspector must not create the config directory.
    inv = build_sandbox_inventory(project_root=Path("/tmp"))
    assert inv["settings_exists"] is False
    assert not isolated_env.exists()

    isolated_env.mkdir(parents=True)
    path = isolated_env / "settings.json"
    path.write_text(
        json.dumps({"sandbox": {"enabled": True, "backend": "srt"}}),
        encoding="utf-8",
    )
    before = path.read_text(encoding="utf-8")
    inv = build_sandbox_inventory()
    assert inv["settings_exists"] is True
    assert inv["active"]["enabled"] is True
    assert inv["active"]["state"] == "active"
    assert path.read_text(encoding="utf-8") == before


def test_invalid_sandbox_section_reports_error_without_leaking_values(
    isolated_env: Path,
) -> None:
    isolated_env.mkdir(parents=True)
    path = isolated_env / "settings.json"
    # enabled must be a bool; the raw invalid value must not be echoed back.
    path.write_text(
        json.dumps({"sandbox": {"enabled": "not-a-bool", "backend": "docker"}}),
        encoding="utf-8",
    )

    inv = build_sandbox_inventory()

    problem = next(p for p in inv["problems"] if p["kind"] == "settings_sandbox_invalid")
    assert problem["severity"] == "error"
    assert "enabled" in problem["detail"]
    assert "not-a-bool" not in problem["detail"]
    assert inv["active"]["enabled"] is False
    assert inv["active"]["state"] == "disabled"


def test_broken_settings_json_is_reported_read_only(isolated_env: Path) -> None:
    isolated_env.mkdir(parents=True)
    path = isolated_env / "settings.json"
    path.write_text("{ broken", encoding="utf-8")

    inv = build_sandbox_inventory()

    problem = next(p for p in inv["problems"] if p["kind"] == "settings_json")
    assert problem["severity"] == "error"
    assert inv["active"]["state"] == "disabled"
    # No quarantine copy is written by the read-only inspector.
    assert list(isolated_env.iterdir()) == [path]


def test_env_overrides_are_applied_and_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {})
    monkeypatch.setenv("ITERATE_SANDBOX_ENABLED", "true")
    monkeypatch.setenv("ITERATE_SANDBOX_BACKEND", "docker")
    monkeypatch.setenv("ITERATE_SANDBOX_FAIL_IF_UNAVAILABLE", "1")
    monkeypatch.setenv("ITERATE_SANDBOX_DOCKER_IMAGE", "custom/image:1")

    inv = build_sandbox_inventory()

    assert inv["active"]["enabled"] is True
    assert inv["active"]["backend"] == "docker"
    assert inv["active"]["fail_if_unavailable"] is True
    assert inv["docker"]["image"] == "custom/image:1"
    assert inv["active"]["env_overrides"] == list(ENV_KEYS)
    assert inv["active"]["state"] == "unavailable"
    assert inv["problems"][0]["severity"] == "error"


def test_render_and_markdown_cover_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    _macos(monkeypatch)
    _which(monkeypatch, {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"})
    inv = build_sandbox_inventory(settings=_settings(enabled=True, backend="srt"))

    text = render_sandbox_inventory(inv)
    markdown = sandbox_to_markdown(inv)

    assert "沙箱工作台" in text
    assert "后端可用性" in text
    assert "网络策略" in text
    assert "文件系统策略" in text
    assert "没有发现问题" in text
    assert "状态" in markdown
    assert "## 后端可用性" in markdown
    assert "| `allow_write` | `.` |" in markdown


# ---------------------------------------------------------------------------
# Path boundary simulation
# ---------------------------------------------------------------------------


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "main.py").write_text("print('hi')", encoding="utf-8")
    (root / ".env").write_text("SECRET=1", encoding="utf-8")
    return root


def test_read_inside_project_is_allowed(project: Path) -> None:
    result = evaluate_sandbox_path("src/main.py", project, settings=Settings())

    assert result["allowed"] is True
    assert result["rule_type"] == "boundary"
    assert result["rule_source"] == "project_root"
    assert result["resolved_path"] == str((project / "src" / "main.py").resolve())


def test_read_outside_project_is_denied(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("x", encoding="utf-8")

    result = evaluate_sandbox_path(str(outside), project, settings=Settings())

    assert result["allowed"] is False
    assert "outside the sandbox boundary" in result["reason"]


def test_dotdot_and_symlink_escape_denied(project: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("x", encoding="utf-8")
    link = project / "link.txt"
    link.symlink_to(secret)

    traversal = evaluate_sandbox_path("../secret.txt", project, settings=Settings())
    symlink = evaluate_sandbox_path("link.txt", project, settings=Settings())

    assert traversal["allowed"] is False
    assert symlink["allowed"] is False
    assert traversal["resolved_path"] == str(secret.resolve())


def test_relative_allow_rule_resolves_against_cwd(
    project: Path, tmp_path: Path
) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    target = shared / "data.csv"
    target.write_text("a,b", encoding="utf-8")
    settings = _settings(
        filesystem=SandboxFilesystemSettings(allow_read=["../shared"])
    )

    result = evaluate_sandbox_path(target, project, settings=settings)

    assert result["allowed"] is True
    assert result["rule_source"] == "allow_read"
    assert result["rule_pattern"] == "../shared"


def test_deny_rule_overrides_project_boundary(project: Path) -> None:
    settings = _settings(
        filesystem=SandboxFilesystemSettings(deny_read=[".env"])
    )

    result = evaluate_sandbox_path(".env", project, settings=settings)

    assert result["allowed"] is False
    assert result["rule_type"] == "deny"
    assert result["rule_source"] == "deny_read"
    assert result["rule_pattern"] == ".env"


def test_write_defaults_allow_project_root(project: Path) -> None:
    inside = evaluate_sandbox_path("new.txt", project, settings=Settings(), mode="write")
    outside = evaluate_sandbox_path(
        str(project.parent / "other.txt"), project, settings=Settings(), mode="write"
    )

    assert inside["allowed"] is True
    assert inside["rule_source"] == "allow_write"
    assert outside["allowed"] is False
    assert "allow_write" in outside["reason"]


def test_write_requires_allow_write_and_respects_deny(
    project: Path, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    settings = _settings(
        filesystem=SandboxFilesystemSettings(
            allow_write=[str(out)],
            deny_write=[str(out / "secret")],
        )
    )

    allowed = evaluate_sandbox_path(out / "notes.md", project, settings=settings, mode="write")
    denied = evaluate_sandbox_path(
        out / "secret" / "key.txt", project, settings=settings, mode="write"
    )
    project_write = evaluate_sandbox_path(
        project / "src" / "main.py", project, settings=settings, mode="write"
    )

    assert allowed["allowed"] is True
    assert denied["allowed"] is False and denied["rule_source"] == "deny_write"
    assert project_write["allowed"] is False


def test_empty_allow_write_fails_closed(project: Path) -> None:
    settings = _settings(filesystem=SandboxFilesystemSettings(allow_write=[]))

    result = evaluate_sandbox_path("src/main.py", project, settings=settings, mode="write")

    assert result["allowed"] is False
    assert result["mode"] == "write"


def test_docker_backend_adds_enforcement_note(project: Path) -> None:
    settings = _settings(backend="docker")

    result = evaluate_sandbox_path("src/main.py", project, settings=settings)

    assert result["backend"] == "docker"
    assert "Docker" in result["enforcement_note"]


def test_path_evaluation_validates_arguments(project: Path) -> None:
    with pytest.raises(ValueError, match="mode"):
        evaluate_sandbox_path("src/main.py", project, settings=Settings(), mode="execute")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="empty"):
        evaluate_sandbox_path("   ", project, settings=Settings())
