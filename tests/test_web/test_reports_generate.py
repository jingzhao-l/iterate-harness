"""Tests for generating report artifacts from the WebUI (design §17.3 P7).

The Reports page previously only listed/downloaded files that some CLI
command had written. ``POST /reports/generate`` renders the same artifacts
from the current decision log; these tests cover every kind, the overwrite
confirmation, the empty-log errors and the audit trail.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iterate_harness.iterate.decision_log import append_entry
from iterate_harness.iterate.types import DecisionLogEntry
from iterate_harness.web.api import create_app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _entry(*, round_number: int, type: str, data: dict) -> DecisionLogEntry:
    return DecisionLogEntry(
        timestamp=f"2026-12-05T00:0{round_number}:00+00:00",
        round=round_number,
        type=type,
        data=data,
    )


def _populate(root: Path) -> None:
    append_entry(
        root,
        _entry(round_number=1, type="round_start", data={"phase": "start"}),
    )
    append_entry(
        root,
        _entry(
            round_number=1,
            type="review_result",
            data={
                "findings": [
                    {
                        "file": "app.py",
                        "line": 3,
                        "dimension": "correctness",
                        "severity": "high",
                        "summary": "off-by-one",
                        "failure_scenario": "last item skipped",
                        "suggested_fix": "use <=",
                    }
                ]
            },
        ),
    )
    append_entry(
        root,
        _entry(
            round_number=1,
            type="report",
            data={
                "verdict": "pass",
                "mode": "dry-run",
                "totalFindings": 1,
                "findings": [
                    {
                        "file": "app.py",
                        "line": 3,
                        "dimension": "correctness",
                        "severity": "high",
                        "summary": "off-by-one",
                        "failure_scenario": "last item skipped",
                        "suggested_fix": "use <=",
                    }
                ],
            },
        ),
    )


def _generate(client: TestClient, root: Path, kind: str, *, confirm: bool = True):
    return client.post(
        "/api/v1/reports/generate",
        params={"project_root": str(root), "confirm": "true" if confirm else "false"},
        json={"kind": kind},
    )


class TestGenerate:
    def test_generate_html(self, client: TestClient, tmp_path: Path):
        _populate(tmp_path)
        response = _generate(client, tmp_path, "html")
        assert response.status_code == 200
        body = response.json()
        assert body["name"] == "report.html"
        assert body["path"] == ".iterate/report.html"
        assert body["size"] > 0
        assert "HTML" in body["message"]
        target = tmp_path / ".iterate" / "report.html"
        assert target.is_file()
        assert "<!DOCTYPE html>" in target.read_text(encoding="utf-8")

    def test_generate_replay(self, client: TestClient, tmp_path: Path):
        _populate(tmp_path)
        response = _generate(client, tmp_path, "replay")
        assert response.status_code == 200
        assert response.json()["name"] == "replay.html"
        target = tmp_path / ".iterate" / "replay.html"
        assert "iterate replay" in target.read_text(encoding="utf-8")

    def test_generate_csv(self, client: TestClient, tmp_path: Path):
        _populate(tmp_path)
        response = _generate(client, tmp_path, "csv")
        assert response.status_code == 200
        assert response.json()["name"] == "report.csv"
        text = (tmp_path / ".iterate" / "report.csv").read_text(encoding="utf-8-sig")
        header = text.splitlines()[0]
        assert header == (
            "severity,dimension,file,line,summary,failure_scenario,suggested_fix"
        )
        assert "off-by-one" in text

    def test_overwrites_existing_artifact(self, client: TestClient, tmp_path: Path):
        _populate(tmp_path)
        target = tmp_path / ".iterate" / "report.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("old artifact", encoding="utf-8")
        assert _generate(client, tmp_path, "html").status_code == 200
        assert "old artifact" not in target.read_text(encoding="utf-8")

    def test_generated_file_appears_in_listing(self, client: TestClient, tmp_path: Path):
        _populate(tmp_path)
        assert client.get("/api/v1/reports", params={"project_root": str(tmp_path)}).json() == []
        assert _generate(client, tmp_path, "html").status_code == 200
        listing = client.get("/api/v1/reports", params={"project_root": str(tmp_path)}).json()
        assert [row["name"] for row in listing] == ["report.html"]

    def test_writes_audit_entry(self, client: TestClient, tmp_path: Path):
        _populate(tmp_path)
        assert _generate(client, tmp_path, "csv").status_code == 200
        audit = tmp_path / ".iterate" / "web-audit.jsonl"
        assert audit.is_file()
        assert "reports.generate" in audit.read_text(encoding="utf-8")


class TestGenerateErrors:
    def test_confirm_is_required(self, client: TestClient, tmp_path: Path):
        _populate(tmp_path)
        response = _generate(client, tmp_path, "html", confirm=False)
        assert response.status_code == 422
        assert "confirm" in response.json()["detail"]

    def test_html_requires_report_entry(self, client: TestClient, tmp_path: Path):
        response = _generate(client, tmp_path, "html")
        assert response.status_code == 400
        assert "report" in response.json()["detail"]

    def test_csv_requires_report_entry(self, client: TestClient, tmp_path: Path):
        response = _generate(client, tmp_path, "csv")
        assert response.status_code == 400

    def test_replay_requires_entries(self, client: TestClient, tmp_path: Path):
        response = _generate(client, tmp_path, "replay")
        assert response.status_code == 400
        assert "空" in response.json()["detail"]

    def test_unknown_kind_422(self, client: TestClient, tmp_path: Path):
        response = _generate(client, tmp_path, "pdf")
        assert response.status_code == 422

    def test_missing_root_404(self, client: TestClient, tmp_path: Path):
        response = _generate(client, tmp_path / "missing", "html")
        assert response.status_code == 404
