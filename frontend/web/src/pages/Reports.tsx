// Reports (design §17.3 P7) — list generated report artifacts and preview
// their HTML inline (sandboxed iframe) with a replay entry point.

import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, downloadReport } from "../api";
import { downloadTextFile } from "../download";
import { REPORT_GENERATE_OPTIONS, reportGenerateMessage } from "../reportGenerate";
import { useWebUi } from "../store";
import type {
  ReportGenerateKind,
  ReportPreview,
  ReportView,
} from "../types";

export function formatSize(bytes: number): string {
  if (bytes >= 1_048_576) return `${(bytes / 1_048_576).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} kB`;
  return `${bytes} B`;
}

export default function Reports(): React.JSX.Element {
  const [reports, setReports] = useState<ReportView[]>([]);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [selected, setSelected] = useState<ReportPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  // The report we last asked to preview, kept apart from `selected` so a
  // failed preview can offer a retry against the same target.
  const [previewTarget, setPreviewTarget] = useState<string | null>(null);
  // Name of the artifact currently being downloaded (row buttons and the
  // preview header share this so a double click cannot start two saves).
  const [downloading, setDownloading] = useState<string | null>(null);
  // Artifact kind currently being generated from the decision log. One at a
  // time: each generation rewrites a canonical filename, and overlapping
  // writes would race.
  const [generating, setGenerating] = useState<ReportGenerateKind | null>(null);
  const [generateError, setGenerateError] = useState<string | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const pushToast = useWebUi((state) => state.pushToast);
  const projectRoot = useWebUi((state) => state.projectRoot);

  const loadReports = useCallback(async () => {
    setLoading(true);
    setListError(null);
    try {
      setReports(await api.reports(projectRoot));
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setListError(message);
      pushToast("error", message);
    } finally {
      setLoading(false);
    }
  }, [pushToast, projectRoot]);

  useEffect(() => {
    void loadReports();
  }, [loadReports]);

  const openPreview = useCallback(
    async (name: string): Promise<void> => {
      setPreviewLoading(true);
      setPreviewTarget(name);
      setPreviewError(null);
      setSelected(null);
      try {
        const preview = await api.reportPreview(name, projectRoot);
        setSelected(preview);
        setSearchParams({ name }, { replace: true });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        setPreviewError(message);
        pushToast("error", message);
      } finally {
        setPreviewLoading(false);
      }
    },
    [pushToast, setSearchParams, projectRoot],
  );

  const download = useCallback(
    async (name: string): Promise<void> => {
      setDownloading(name);
      try {
        const result = await downloadReport(name, projectRoot);
        downloadTextFile(result.filename, result.text, result.contentType);
        pushToast("success", `已下载 ${result.filename}`);
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        pushToast("error", message);
      } finally {
        setDownloading(null);
      }
    },
    [projectRoot, pushToast],
  );

  // Render a fresh artifact from the current decision log, then refresh the
  // list and preview it. Before this the page could only open files that a
  // CLI command had already written.
  const generate = useCallback(
    async (kind: ReportGenerateKind): Promise<void> => {
      setGenerating(kind);
      setGenerateError(null);
      try {
        const result = await api.generateReport(kind, projectRoot);
        pushToast("success", reportGenerateMessage(result));
        await loadReports();
        void openPreview(result.name);
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        setGenerateError(message);
        pushToast("error", `生成失败：${message}`);
      } finally {
        setGenerating(null);
      }
    },
    [loadReports, openPreview, projectRoot, pushToast],
  );

  // Auto-open a report when arriving with ?name= (e.g. from the dashboard).
  useEffect(() => {
    const requested = searchParams.get("name");
    if (requested && reports.length > 0 && !selected && !previewLoading && !previewError) {
      void openPreview(requested);
    }
  }, [reports, searchParams, selected, previewLoading, previewError, openPreview]);

  return (
    <>
      <h1 className="page-title">报告</h1>
      <p className="page-sub">生成的 HTML / CSV 报告产物与内嵌预览</p>

      <section className="panel reports-generate">
        <div className="reports-generate-copy">
          <h2>生成报告</h2>
          <p className="muted">
            从当前决策日志生成产物；同名文件会被覆盖（服务端要求二次确认）。
          </p>
          {generateError ? <p className="form-error">生成失败：{generateError}</p> : null}
        </div>
        <div className="reports-generate-actions">
          {REPORT_GENERATE_OPTIONS.map((option) => (
            <button
              key={option.kind}
              className="btn"
              title={option.description}
              onClick={() => void generate(option.kind)}
              disabled={generating !== null}
            >
              {generating === option.kind ? "生成中…" : option.label}
            </button>
          ))}
        </div>
      </section>

      {loading ? (
        <div className="loading-block">
          <span className="spinner" /> 加载报告列表…
        </div>
      ) : listError ? (
        <section className="panel">
          <p className="empty">加载报告列表失败：{listError}</p>
          <div style={{ marginTop: 12 }}>
            <button className="btn primary" onClick={() => void loadReports()}>
              重试
            </button>
          </div>
        </section>
      ) : reports.length === 0 ? (
        <section className="panel">
          <p className="empty">暂无报告产物；可先在上方生成。</p>
        </section>
      ) : (
        <div className="reports-layout">
          <section className="panel reports-side">
            <h2>产物列表</h2>
            <table className="data">
              <thead>
                <tr>
                  <th>文件</th>
                  <th>大小</th>
                  <th>更新时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {reports.map((report) => (
                  <tr key={report.name} className={selected?.name === report.name ? "row-active" : ""}>
                    <td>
                      <button
                        className="link-btn"
                        onClick={() => void openPreview(report.name)}
                      >
                        {report.name}
                      </button>
                    </td>
                    <td className="mono">{formatSize(report.size)}</td>
                    <td className="mono muted">
                      {report.modified ? report.modified.slice(5, 19) : "—"}
                    </td>
                    <td>
                      <button
                        className="btn small"
                        onClick={() => void download(report.name)}
                        disabled={downloading !== null}
                      >
                        {downloading === report.name ? "下载中…" : "下载"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="muted" style={{ fontSize: 12, marginBottom: 0 }}>
              报告文件位于项目 <code>.iterate</code> 目录，受路径白名单保护。
            </p>
          </section>

          <section className="panel reports-main">
            <h2>预览</h2>
            {previewLoading ? (
              <div className="loading-block">
                <span className="spinner" /> 加载预览…
              </div>
            ) : previewError ? (
              <div>
                <p className="empty">预览加载失败：{previewError}</p>
                {previewTarget && (
                  <button
                    className="btn primary"
                    onClick={() => void openPreview(previewTarget)}
                  >
                    重试
                  </button>
                )}
              </div>
            ) : selected ? (
              <>
                <div
                  className="muted mono"
                  style={{
                    marginTop: 0,
                    display: "flex",
                    alignItems: "center",
                    gap: 12,
                  }}
                >
                  <span>
                    {selected.name} · {formatSize(selected.size)}
                  </span>
                  <button
                    className="btn small"
                    onClick={() => void download(selected.name)}
                    disabled={downloading !== null}
                  >
                    {downloading === selected.name ? "下载中…" : "下载"}
                  </button>
                </div>
                <iframe
                  className="report-frame"
                  title={selected.name}
                  // Scripts run, but deliberately WITHOUT allow-same-origin: the
                  // report HTML is derived from model output, so it must never
                  // gain same-origin access to the WebUI API. The report is a
                  // self-contained offline page, so it needs no same-origin
                  // capabilities. (allow-same-origin + allow-scripts together
                  // would silently void the sandbox.)
                  sandbox="allow-scripts"
                  srcDoc={selected.content}
                />
              </>
            ) : (
              <p className="empty">从左侧选择一个报告以预览</p>
            )}
          </section>
        </div>
      )}
    </>
  );
}
