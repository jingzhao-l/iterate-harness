// Trusted validation (design §17.3 P18) — list the project's exact-match
// validation commands and run one without leaving the console. Before this
// page the engine could already run these commands, but only from a terminal
// inside the project; an operator watching a run had to leave the console,
// remember the exact command, and lose the result. Every run is confirmed,
// bounded by a timeout, audited server-side, and marked as truncated when the
// captured output hits the server cap.

import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../api";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { useWebUi } from "../store";
import {
  filterValidationCommands,
  formatDurationMs,
  outcomeLabel,
  outcomeTone,
  outputTail,
  validationCommandKey,
  validationHeadline,
  validationRunHeadline,
} from "../validation";
import type {
  ValidationCommand,
  ValidationRunView,
  ValidationView,
} from "../types";

const TIMEOUT_OPTIONS = [
  { value: 60_000, label: "1 分钟" },
  { value: 120_000, label: "2 分钟（默认）" },
  { value: 300_000, label: "5 分钟" },
  { value: 600_000, label: "10 分钟" },
];

const TONE_CLASS: Record<string, string> = {
  ok: "green",
  warn: "amber",
  bad: "severity-high",
  neutral: "neutral",
};

function CopyCommand({ command }: { command: string }): React.JSX.Element {
  const pushToast = useWebUi((state) => state.pushToast);
  return (
    <button
      className="btn small"
      type="button"
      onClick={() => {
        if (!navigator.clipboard?.writeText) {
          pushToast("error", "无法写入剪贴板，请手动选择命令");
          return;
        }
        void navigator.clipboard
          .writeText(command)
          .then(() => pushToast("success", "命令已复制"))
          .catch(() => pushToast("error", "无法写入剪贴板，请手动选择命令"));
      }}
    >
      复制
    </button>
  );
}

function CommandRow({
  entry,
  busy,
  onRun,
}: {
  entry: ValidationCommand;
  busy: boolean;
  onRun: (entry: ValidationCommand) => void;
}): React.JSX.Element {
  return (
    <tr>
      <td>
        <span className="badge neutral">{entry.group}</span>
      </td>
      <td className="mono strong" title={entry.command}>
        {entry.command}
      </td>
      <td>
        <div className="remedy-row">
          <CopyCommand command={entry.command} />
          <button
            className="btn small primary"
            type="button"
            disabled={busy}
            onClick={() => onRun(entry)}
          >
            运行
          </button>
        </div>
      </td>
    </tr>
  );
}

function OutputBlock({
  label,
  text,
  truncated,
}: {
  label: string;
  text: string;
  truncated: boolean;
}): React.JSX.Element | null {
  if (!text) return null;
  return (
    <div className="validation-output">
      <div className="validation-output-head">
        <strong>{label}</strong>
        {truncated && (
          <span className="badge amber">输出已截断（仅保留前 256 KiB）</span>
        )}
      </div>
      <pre className="mono validation-pre">{outputTail(text, 400)}</pre>
    </div>
  );
}

export default function Validation(): React.JSX.Element {
  const [view, setView] = useState<ValidationView | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [timeoutMs, setTimeoutMs] = useState(120_000);
  const [pending, setPending] = useState<ValidationCommand | null>(null);
  const [running, setRunning] = useState(false);
  const [run, setRun] = useState<ValidationRunView | null>(null);
  const pushToast = useWebUi((state) => state.pushToast);
  const projectRoot = useWebUi((state) => state.projectRoot);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      setView(await api.validation(projectRoot));
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setLoadError(message);
      pushToast("error", message);
    } finally {
      setLoading(false);
    }
  }, [projectRoot, pushToast]);

  useEffect(() => {
    void load();
  }, [load]);

  const filtered = useMemo(
    () => filterValidationCommands(view?.commands ?? [], query),
    [view, query],
  );

  const headline = validationHeadline(view);

  const execute = async (): Promise<void> => {
    if (!pending) return;
    setRunning(true);
    try {
      const result = await api.runValidation(pending.command, timeoutMs, projectRoot);
      setRun(result);
      if (result.outcome === "passed") {
        pushToast("success", `验证通过：${pending.command}`);
      } else if (result.outcome === "rejected") {
        pushToast("error", result.reject_reason || "该命令未被信任，未执行");
      } else {
        pushToast("error", `验证${outcomeLabel(result.outcome)}：${pending.command}`);
      }
    } catch (error) {
      const message =
        error instanceof ApiError ? String(error.detail ?? error.message) : String(error);
      pushToast("error", message);
    } finally {
      setRunning(false);
      setPending(null);
      void load();
    }
  };

  return (
    <>
      <h1 className="page-title">验证</h1>
      <p className="page-sub">
        列出并在控制台运行 iterate.config.yaml 中声明的可信验证命令（精确匹配，不会执行任意命令）
      </p>

      {loading ? (
        <div className="loading-block">
          <span className="spinner" /> 加载验证命令…
        </div>
      ) : !view ? (
        <section className="panel">
          <p className="muted">无法加载验证命令{loadError ? `：${loadError}` : ""}</p>
          <button className="btn primary" onClick={() => void load()}>
            重试
          </button>
        </section>
      ) : (
        <>
          <div className="cards">
            <div className="card">
              <div className="k">可信命令</div>
              <div className="v small">{view.commands.length}</div>
            </div>
            <div className="card">
              <div className="k">配置来源</div>
              <div className="v small">
                {view.source === "override" ? "项目配置" : "内置默认（无命令）"}
              </div>
            </div>
            <div className="card">
              <div className="k">配置问题</div>
              <div className="v small">{view.problems.length}</div>
            </div>
            <div className="card">
              <div className="k">状态</div>
              <div className="v small">
                <span className={`badge ${TONE_CLASS[headline.tone] ?? "neutral"}`}>
                  {headline.label}
                </span>
              </div>
            </div>
          </div>

          {view.problems.length > 0 && (
            <section className="panel">
              <h2>配置问题</h2>
              <p className="muted">
                这些条目无法被解析，因此不会出现在可运行列表中。修正 iterate.config.yaml 后重新加载。
              </p>
              <ul>
                {view.problems.map((problem) => (
                  <li key={problem} className="mono">
                    {problem}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {!view.configured ? (
            <section className="panel">
              <h2>尚未配置可信命令</h2>
              <p className="muted">{view.reason}</p>
              <pre className="mono validation-pre">{[
                "validation:",
                "  commands:",
                "    checks:",
                "      - pytest tests/ -q",
                "      - ruff check src tests",
              ].join("\n")}</pre>
              <p className="muted">
                把上面的片段写入项目根目录的 <code>iterate.config.yaml</code> 后点击重新加载。
                终端中等价命令：<code>ih iterate validate --list</code>
              </p>
            </section>
          ) : (
            <section className="panel">
              <h2>可信命令</h2>
              <div className="validation-toolbar">
                <input
                  className="search-input"
                  type="search"
                  value={query}
                  placeholder="按分组或命令筛选…"
                  aria-label="筛选验证命令"
                  onChange={(event) => setQuery(event.target.value)}
                />
                <label className="validation-timeout">
                  超时
                  <select
                    value={timeoutMs}
                    onChange={(event) => setTimeoutMs(Number(event.target.value))}
                  >
                    {TIMEOUT_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </label>
                <button className="btn small" onClick={() => void load()}>
                  重新加载
                </button>
              </div>
              {filtered.length > 0 ? (
                <table className="data">
                  <thead>
                    <tr>
                      <th>分组</th>
                      <th>命令</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filtered.map((entry) => (
                      <CommandRow
                        key={validationCommandKey(entry)}
                        entry={entry}
                        busy={running}
                        onRun={setPending}
                      />
                    ))}
                  </tbody>
                </table>
              ) : (
                <p className="empty">没有匹配“{query}”的命令</p>
              )}
            </section>
          )}

          <section className="panel">
            <h2>最近一次运行</h2>
            {run ? (
              <>
                <p>
                  <span className={`badge ${TONE_CLASS[outcomeTone(run.outcome)]}`}>
                    {outcomeLabel(run.outcome)}
                  </span>{" "}
                  <span className="mono">{run.command}</span>
                  <span className="muted"> — {validationRunHeadline(run)}</span>
                </p>
                {run.outcome === "rejected" && run.reject_reason && (
                  <p className="muted">{run.reject_reason}</p>
                )}
                {run.outcome === "timeout" && (
                  <p className="muted">
                    命令在 {formatDurationMs(timeoutMs)} 后被终止，整个进程组已清理；输出可能不完整。
                  </p>
                )}
                <OutputBlock
                  label="标准输出"
                  text={run.stdout}
                  truncated={run.truncated}
                />
                <OutputBlock
                  label="标准错误"
                  text={run.stderr}
                  truncated={run.truncated}
                />
                {!run.stdout && !run.stderr && run.allowed && (
                  <p className="empty">命令没有产生输出</p>
                )}
              </>
            ) : (
              <p className="empty">尚未在控制台运行任何验证命令</p>
            )}
          </section>
        </>
      )}

      {pending && (
        <ConfirmDialog
          title="运行验证命令"
          confirmLabel="运行"
          busy={running}
          onConfirm={() => void execute()}
          onCancel={() => setPending(null)}
        >
          将在 <code>{view?.project_root || projectRoot || "当前项目"}</code> 中执行{" "}
          <code>{pending.command}</code>，超时 {formatDurationMs(timeoutMs)}。
          这会真实运行项目命令并写入审计日志。
        </ConfirmDialog>
      )}
    </>
  );
}
