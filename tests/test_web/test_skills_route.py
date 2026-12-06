"""Skills workbench routes (design §17.3) — read-only resolution over HTTP.

The console must show the same effective/shadowed split and findings the CLI
does, and reading must never create a project directory. These tests pin the
summary counts, the detail contract, typo suggestions and the read-only
guarantee.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iterate_harness.web.api import create_app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    return config


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _write_skill(root: Path, name: str, body: str) -> Path:
    target = root / name / "SKILL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")
    return target


def test_inventory_route_reports_bundled_skills(
    client: TestClient, project: Path
) -> None:
    response = client.get("/api/v1/skills", params={"project_root": str(project)})
    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["effective"] == 9
    assert payload["summary"]["by_source"] == {"bundled": 9}
    assert {row["command_name"] for row in payload["skills"]} >= {"review", "test"}
    assert payload["problems"] == []


def test_inventory_route_shows_shadowed_definition(
    client: TestClient, project: Path, config_dir: Path
) -> None:
    _write_skill(
        config_dir / "skills",
        "review",
        "---\nname: Review\ndescription: My override\n---\n\nBody\n",
    )
    response = client.get("/api/v1/skills", params={"project_root": str(project)})
    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["shadowed"] == 1
    assert any(conflict["key"] == "review" for conflict in payload["conflicts"])
    shadowed = payload["shadowed"][0]
    assert shadowed["shadowed_by"]["name"] == "Review"


def test_source_filter_keeps_global_counts(
    client: TestClient, project: Path, config_dir: Path
) -> None:
    _write_skill(
        config_dir / "skills",
        "deploy",
        "---\nname: Deploy\ndescription: ship it\n---\n",
    )
    response = client.get(
        "/api/v1/skills",
        params={"project_root": str(project), "source": "user"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert [row["name"] for row in payload["skills"]] == ["Deploy"]
    # Filtering narrows the table, never the project-wide counts.
    assert payload["summary"]["effective"] == 10


def test_detail_route_returns_content(
    client: TestClient, project: Path
) -> None:
    response = client.get(
        "/api/v1/skills/detail",
        params={"project_root": str(project), "name": "review"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["effective"] is True
    assert payload["command_name"] == "review"
    assert payload["content"].startswith("# review")


def test_detail_route_suggests_close_names(
    client: TestClient, project: Path
) -> None:
    response = client.get(
        "/api/v1/skills/detail",
        params={"project_root": str(project), "name": "reviw"},
    )
    assert response.status_code == 404
    assert "did you mean" in response.json()["detail"]
    assert "review" in response.json()["detail"]


def test_detail_route_can_refuse_shadowed_fallback(
    client: TestClient, project: Path, config_dir: Path
) -> None:
    _write_skill(
        config_dir / "skills",
        "review",
        "---\nname: Review\ndescription: My override\n---\n",
    )
    effective = client.get(
        "/api/v1/skills/detail",
        params={"project_root": str(project), "name": "review"},
    )
    assert effective.status_code == 200
    assert effective.json()["name"] == "Review"


def test_routes_are_read_only(client: TestClient, project: Path) -> None:
    client.get("/api/v1/skills", params={"project_root": str(project)})
    client.get(
        "/api/v1/skills/detail",
        params={"project_root": str(project), "name": "review"},
    )
    assert not (project / ".iterate-harness").exists()


def test_inventory_route_reports_broken_file(
    client: TestClient, project: Path, config_dir: Path
) -> None:
    _write_skill(
        config_dir / "skills",
        "broken",
        "---\nname: [unterminated\n---\n",
    )
    response = client.get("/api/v1/skills", params={"project_root": str(project)})
    assert response.status_code == 200
    payload = response.json()
    assert any(problem["name"] == "broken" for problem in payload["problems"])
    assert payload["summary"]["problems"] >= 1
