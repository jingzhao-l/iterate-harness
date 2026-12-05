// PreflightPanel — readiness checks shown inside the StartDialog (design
// §18.3). Purely presentational: the dialog owns fetching/refresh state.

import type { PreflightResponse } from "../types";
import {
  formatChangedFiles,
  preflightStatusLabel,
  summarizePreflight,
} from "../preflight";

interface PreflightPanelProps {
  preflight: PreflightResponse | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}

export function PreflightPanel({
  preflight,
  loading,
  error,
  onRefresh,
}: PreflightPanelProps): React.JSX.Element {
  const summary = preflight ? summarizePreflight(preflight) : null;
  return (
    <section
      className={`preflight-panel${summary ? ` ${summary.tone}` : ""}`}
      aria-live="polite"
      aria-busy={loading}
    >
      <div className="preflight-head">
        <span className="preflight-title">启动前检查</span>
        <button
          type="button"
          className="btn small"
          onClick={onRefresh}
          disabled={loading}
        >
          {loading ? "检查中…" : "重新检查"}
        </button>
      </div>

      {loading && preflight === null ? (
        <p className="muted preflight-loading">正在检查运行环境…</p>
      ) : null}

      {error ? (
        <p className="form-error preflight-error">
          检查失败：{error}（仍可尝试启动，服务端会再次校验）
        </p>
      ) : null}

      {preflight && summary ? (
        <>
          <p className={`preflight-summary ${summary.tone}`}>{summary.headline}</p>
          <ul className="preflight-checks">
            {preflight.checks.map((check) => (
              <li key={check.id} className={`preflight-check ${check.status}`}>
                <span
                  className={`preflight-dot ${check.status}`}
                  aria-hidden="true"
                />
                <div className="preflight-check-body">
                  <div className="preflight-check-title">
                    <span className={`preflight-status ${check.status}`}>
                      {preflightStatusLabel(check.status)}
                    </span>
                    <span>{check.title}</span>
                  </div>
                  {check.detail ? (
                    <div className="preflight-check-detail">{check.detail}</div>
                  ) : null}
                  {check.status !== "ok" && check.remedy ? (
                    <div className="preflight-remedy">修复：{check.remedy}</div>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>

          <div className="preflight-meta">
            {preflight.goal ? <span>goal：{preflight.goal}</span> : null}
            {preflight.rounds > 0 ? <span>轮次上限：{preflight.rounds}</span> : null}
            {preflight.changed ? (
              <span>变更文件：{preflight.changed_file_count}</span>
            ) : null}
          </div>

          {preflight.changed && preflight.changed_files.length > 0 ? (
            <p className="preflight-files mono">
              {formatChangedFiles(preflight.changed_files)}
            </p>
          ) : null}
        </>
      ) : null}
    </section>
  );
}
