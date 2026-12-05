"""Report routes (design §17.3 P7).

Lists generated report artifacts (``report.html``, ``replay.html``, CSV)
under the project's ``.iterate`` directory, and serves the HTML content
inline for the frontend's embedded preview panel.
"""

from __future__ import annotations

import datetime
import logging
import os
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response

from ...iterate.ci_report import ReportSummary, latest_report_entry, render_csv
from ...iterate.decision_log import read_entries
from ...iterate.html_report import build_html_report, build_replay_page
from ...utils.fs import atomic_write_text
from ..security import AuditLog, allowed_roots, root_is_allowed, default_root
from ..schemas import (
    ReportGenerateRequest,
    ReportGenerateResponse,
    ReportView,
)

log = logging.getLogger(__name__)

router = APIRouter(tags=["reports"])

#: Report file types the WebUI lists and previews.
REPORT_FILENAMES = ("report.html", "replay.html", "report.csv")

#: Largest report the inline preview will buffer into a JSON response.
MAX_PREVIEW_BYTES = 8 * 1024 * 1024


def _resolve_project(project_root: str) -> Path:
    root = Path(project_root) if project_root else (default_root() or Path.cwd())
    if not root.is_dir():
        raise HTTPException(status_code=404, detail=f"Project root not found: {root}")
    # ``project_root`` is caller-controlled, so containment inside the root is
    # not enough on its own: without this the parameter *selects* the root, and
    # a valid token granted read/write over any directory on the machine.
    if not root_is_allowed(root):
        raise HTTPException(
            status_code=403,
            detail=(
                f"Project root is outside the roots this WebUI serves: {root}. "
                f"Allowed: {', '.join(sorted(allowed_roots())) or '(none)'}"
            ),
        )
    return root


def _to_modified_iso(stat: os.stat_result) -> str | None:
    """Convert a file's mtime to an ISO-8601 UTC timestamp.

    Returns ``None`` only when the mtime cannot be represented (e.g. an
    out-of-range platform value); the conversion is best-effort and logs a
    warning instead of silently swallowing the failure so the report list
    shows a usable ``modified`` for normal files.
    """
    try:
        return datetime.datetime.fromtimestamp(
            stat.st_mtime, tz=datetime.timezone.utc
        ).isoformat()
    except (OSError, OverflowError, ValueError) as exc:
        log.warning("report mtime conversion failed: %s", exc)
        return None


@router.get("/reports", response_model=list[ReportView])
def list_reports(project_root: str = "") -> list[ReportView]:
    """List generated report artifacts in the project's ``.iterate``."""
    root = _resolve_project(project_root)
    report_dir = root / ".iterate"
    out: list[ReportView] = []
    for name in REPORT_FILENAMES:
        path = report_dir / name
        try:
            if not path.is_file():
                continue
            stat = path.stat()
        except OSError as exc:
            # A raced deletion or permission change between is_file and stat
            # should not fail the whole listing — log and keep going.
            log.warning("report stat failed for %s: %s", name, exc)
            continue
        out.append(
            ReportView(
                name=name,
                path=str(path.relative_to(root)),
                size=stat.st_size,
                modified=_to_modified_iso(stat),
            )
        )
    return out


def _resolve_report_file(root: Path, name: str) -> Path:
    """Resolve one whitelisted report artifact, or raise an HTTP error.

    Path-whitelisting (``resolve_within``) prevents traversal, and the name
    check keeps the endpoint from reading any other file under ``.iterate``
    (e.g. the audit/triage journals).
    """
    from ..security import resolve_within

    try:
        resolved = resolve_within(root / ".iterate", name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if resolved.name not in REPORT_FILENAMES:
        raise HTTPException(status_code=404, detail=f"Report file not found: {name}")
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail=f"Report file not found: {name}")
    return resolved


def _report_media_type(name: str) -> str:
    """Content type for a downloaded artifact (CSV stays plain text)."""
    if name.lower().endswith(".csv"):
        return "text/csv; charset=utf-8"
    return "text/html; charset=utf-8"


@router.get("/reports/preview", response_model=dict[str, object])
def preview_report(
    project_root: str = "",
    name: str = "report.html",
) -> dict[str, object]:
    """Return the full HTML content of a report file for inline preview.

    Uses path-whitelisting (``resolve_within``) to prevent traversal: the
    report file must sit under the project's ``.iterate`` directory.
    """
    root = _resolve_project(project_root)
    resolved = _resolve_report_file(root, name)

    # A long run's report.html is routinely tens of MB. Buffering the whole
    # file into one JSON string doubled memory and hung the tab on JSON.parse,
    # so refuse politely with an actionable message instead of stalling.
    size = resolved.stat().st_size
    if size > MAX_PREVIEW_BYTES:
        raise HTTPException(
            status_code=413,
            detail=(
                f"报告过大（{size} 字节 > {MAX_PREVIEW_BYTES} 字节），无法在线预览。"
                f"请直接打开文件：{resolved}"
            ),
        )

    try:
        content = resolved.read_text(encoding="utf-8")
    except OSError as exc:
        log.warning("report preview read failed for %s: %s", resolved, exc)
        raise HTTPException(
            status_code=500, detail="Read failed (see the server log)"
        ) from exc

    return {"name": name, "content": content, "size": size}


@router.post("/reports/generate", response_model=ReportGenerateResponse)
def generate_report(
    body: ReportGenerateRequest,
    project_root: str = "",
    confirm: bool = False,
) -> ReportGenerateResponse:
    """Render one report artifact from the project's current decision log.

    The Reports page used to be read-only: artifacts only appeared if some
    CLI command had already written them. This route invokes the same
    renderers the CLI uses, writes the canonical filename under
    ``.iterate/``, and returns the new file entry so the list can refresh
    without a reload. Requires ``confirm=true`` because it overwrites the
    previous artifact; every write is audited.
    """
    root = _resolve_project(project_root)
    if not confirm:
        raise HTTPException(
            status_code=422,
            detail="生成报告会覆盖同名产物，需要 confirm=true（二次确认）",
        )
    entries = read_entries(root)
    target_dir = root / ".iterate"
    kind = body.kind
    labels = {"html": "HTML 报告", "replay": "轮次回放页", "csv": "CSV 报告"}

    if kind == "html":
        page = build_html_report(entries)
        if page is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    "决策日志中还没有 report 条目，无法生成 HTML 报告。"
                    "请先完成一次 review / run 循环。"
                ),
            )
        name = "report.html"
        try:
            atomic_write_text(target_dir / name, page)
        except OSError as exc:
            log.warning("HTML report generation failed: %s", exc)
            raise HTTPException(
                status_code=500, detail=f"HTML 报告写入失败：{exc}"
            ) from exc
    elif kind == "replay":
        page = build_replay_page(entries)
        if page is None:
            raise HTTPException(
                status_code=400,
                detail="决策日志为空，没有可回放的轮次。请先运行一次 review / run 循环。",
            )
        name = "replay.html"
        try:
            atomic_write_text(target_dir / name, page)
        except OSError as exc:
            log.warning("replay page generation failed: %s", exc)
            raise HTTPException(
                status_code=500, detail=f"回放页写入失败：{exc}"
            ) from exc
    else:
        report_entry = latest_report_entry(entries)
        if report_entry is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    "决策日志中还没有 report 条目，无法生成 CSV。"
                    "请先完成一次 review / run 循环。"
                ),
            )
        name = "report.csv"
        summary = ReportSummary.from_entry(report_entry)
        try:
            _write_csv_atomic(summary, target_dir, name)
        except HTTPException:
            raise
        except OSError as exc:
            log.warning("CSV report generation failed: %s", exc)
            raise HTTPException(
                status_code=500, detail=f"CSV 报告写入失败：{exc}"
            ) from exc

    target = target_dir / name
    try:
        stat = target.stat()
    except OSError as exc:
        # The write above succeeded but the artifact vanished (a raced delete
        # or a read-only mount). Report the real failure instead of returning
        # a phantom success with a 0-byte size.
        raise HTTPException(
            status_code=500, detail=f"报告已写入但无法读取：{exc}"
        ) from exc
    AuditLog(root).record(
        "reports.generate",
        name,
        summary={"kind": kind, "size": stat.st_size},
    )
    return ReportGenerateResponse(
        status="ok",
        kind=kind,
        name=name,
        path=str(target.relative_to(root)),
        size=stat.st_size,
        modified=_to_modified_iso(stat),
        message=f"已生成{labels[kind]}：{name}",
    )


def _write_csv_atomic(summary: ReportSummary, target_dir: Path, name: str) -> None:
    """Render CSV to a temp file, then replace the target atomically.

    ``render_csv`` writes directly to its output path; a concurrent reader
    (preview/download) could otherwise observe a half-written file. The temp
    file lives in the same directory so ``os.replace`` stays atomic.
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target_dir, prefix=".report-", suffix=".csv")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        result = render_csv(summary, str(tmp))
        if result.startswith("error:"):
            raise HTTPException(
                status_code=500, detail=f"CSV 报告生成失败：{result}"
            )
        os.replace(tmp, target_dir / name)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


@router.get("/reports/download")
def download_report(
    project_root: str = "",
    name: str = "report.html",
) -> Response:
    """Download a report artifact as an attachment.

    Unlike the inline preview this has no size cap: a long run's report is
    routinely tens of MB, and the operator still needs the file. The same
    whitelist decides what may be read.
    """
    root = _resolve_project(project_root)
    resolved = _resolve_report_file(root, name)
    try:
        content = resolved.read_bytes()
    except OSError as exc:
        log.warning("report download read failed for %s: %s", resolved, exc)
        raise HTTPException(
            status_code=500, detail="Read failed (see the server log)"
        ) from exc
    return Response(
        content=content,
        media_type=_report_media_type(resolved.name),
        headers={
            "Content-Disposition": f'attachment; filename="{resolved.name}"',
        },
    )