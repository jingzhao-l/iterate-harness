"""Personalization workbench routes (local environment rules).

The store is injected into every system prompt; these tests pin the console
contract: read-only inventory, JSON/Markdown export, the 422-confirm rule on
both destructive writes, 404 for an unknown fact, and the audit trail.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iterate_harness.personalization import rules as rules_module
from iterate_harness.personalization.rules import save_facts, save_local_rules
from iterate_harness.web.api import create_app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    store = tmp_path / "local_rules"
    monkeypatch.setattr(rules_module, "_RULES_DIR", store)
    monkeypatch.setattr(rules_module, "_RULES_FILE", store / "rules.md")
    monkeypatch.setattr(rules_module, "_FACTS_FILE", store / "facts.json")
    return store


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _seed() -> None:
    save_facts(
        {
            "facts": [
                {
                    "key": "ip_address:10.0.0.1",
                    "type": "ip_address",
                    "label": "服务器地址",
                    "value": "10.0.0.1",
                    "confidence": 0.7,
                },
                {
                    "key": "data_path:/data/x",
                    "type": "data_path",
                    "label": "数据路径",
                    "value": "/data/x",
                    "confidence": 0.7,
                },
            ]
        }
    )
    save_local_rules("# Local Environment Rules\n\n- `10.0.0.1`\n- `/data/x`")


def test_inventory_lists_facts_and_summary(client: TestClient, project: Path) -> None:
    _seed()
    response = client.get(
        "/api/v1/personalization", params={"project_root": str(project)}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["project_root"] == str(project)
    assert payload["summary"]["count"] == 2
    assert payload["injected"] is True
    assert {fact["key"] for fact in payload["facts"]} == {
        "ip_address:10.0.0.1",
        "data_path:/data/x",
    }
    assert {row["type"] for row in payload["by_type"]} == {"ip_address", "data_path"}
    assert all(row["count"] == 1 for row in payload["by_type"])


def test_inventory_does_not_create_the_store(
    client: TestClient, project: Path, isolated_store: Path
) -> None:
    response = client.get(
        "/api/v1/personalization", params={"project_root": str(project)}
    )
    assert response.status_code == 200
    assert response.json()["exists"] is False
    assert not isolated_store.exists()


def test_missing_project_root_is_404(client: TestClient, tmp_path: Path) -> None:
    response = client.get(
        "/api/v1/personalization", params={"project_root": str(tmp_path / "nope")}
    )
    assert response.status_code == 404


def test_export_json_and_markdown(client: TestClient, project: Path) -> None:
    _seed()
    as_json = client.get(
        "/api/v1/personalization/export",
        params={"project_root": str(project), "format": "json"},
    )
    assert as_json.status_code == 200
    assert as_json.headers["content-type"].startswith("application/json")
    assert "attachment" in as_json.headers["content-disposition"]
    payload = json.loads(as_json.text)
    assert payload["summary"]["count"] == 2
    assert payload["project_root"] == str(project)

    as_md = client.get(
        "/api/v1/personalization/export",
        params={"project_root": str(project), "format": "md"},
    )
    assert as_md.status_code == 200
    assert as_md.headers["content-type"].startswith("text/markdown")
    assert "| ip_address |" in as_md.text

    bad = client.get(
        "/api/v1/personalization/export",
        params={"project_root": str(project), "format": "xml"},
    )
    assert bad.status_code == 422


def test_remove_fact_requires_confirm(client: TestClient, project: Path) -> None:
    _seed()
    no_confirm = client.delete(
        "/api/v1/personalization/fact",
        params={"project_root": str(project), "key": "ip_address:10.0.0.1"},
    )
    assert no_confirm.status_code == 422

    ok = client.delete(
        "/api/v1/personalization/fact",
        params={
            "project_root": str(project),
            "key": "ip_address:10.0.0.1",
            "confirm": "true",
        },
    )
    assert ok.status_code == 200
    assert ok.json()["target"] == "ip_address:10.0.0.1"

    listing = client.get(
        "/api/v1/personalization", params={"project_root": str(project)}
    ).json()
    assert [fact["key"] for fact in listing["facts"]] == ["data_path:/data/x"]

    audit = (project / ".iterate" / "web-audit.jsonl").read_text(encoding="utf-8")
    assert "personalization.remove-fact" in audit


def test_remove_unknown_fact_is_404(client: TestClient, project: Path) -> None:
    _seed()
    response = client.delete(
        "/api/v1/personalization/fact",
        params={
            "project_root": str(project),
            "key": "nope",
            "confirm": "true",
        },
    )
    assert response.status_code == 404


def test_clear_requires_confirm_and_removes_files(
    client: TestClient, project: Path
) -> None:
    _seed()
    no_confirm = client.delete(
        "/api/v1/personalization/facts", params={"project_root": str(project)}
    )
    assert no_confirm.status_code == 422

    ok = client.delete(
        "/api/v1/personalization/facts",
        params={"project_root": str(project), "confirm": "true"},
    )
    assert ok.status_code == 200
    assert ok.json()["removed"] == 2
    listing = client.get(
        "/api/v1/personalization", params={"project_root": str(project)}
    ).json()
    assert listing["facts"] == []
    assert listing["injected"] is False
    audit = (project / ".iterate" / "web-audit.jsonl").read_text(encoding="utf-8")
    assert "personalization.clear-facts" in audit


def test_non_regular_store_answers_409_with_a_remedy(
    client: TestClient, project: Path, isolated_store: Path
) -> None:
    """A path collision is a conflict, not a 500 and not a silent 404."""
    (isolated_store / "facts.json").mkdir(parents=True)

    remove = client.delete(
        "/api/v1/personalization/fact",
        params={
            "project_root": str(project),
            "key": "ip_address:10.0.0.1",
            "confirm": "true",
        },
    )
    assert remove.status_code == 409
    assert "not a regular file" in remove.json()["detail"]
    assert "mv " in remove.json()["detail"]

    clear = client.delete(
        "/api/v1/personalization/facts",
        params={"project_root": str(project), "confirm": "true"},
    )
    assert clear.status_code == 409
    assert (isolated_store / "facts.json").is_dir()

