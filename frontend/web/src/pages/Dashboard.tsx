// Dashboard (design §17.3 P1) — runtime status cards, convergence curve,
// latest run summary, report entries and recent audit log. Data comes from
// the shared store (kept fresh by the SSE stream + periodic refresh).

import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { ConvergenceChart } from "../components/ConvergenceChart";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { StartDialog } from "../components/StartDialog";
import {
  controlHeadline,
  controlRound,
  formatCheckpointSummary,
  formatElapsed,
  pendingCommandLabel,
} from "../control";
import { useWebUi } from "../store";
import type { ControlChannelAction, ControlStatus } from "../types";
import { formatSize } from "./Reports";

const SEVERITY_LABELS: Record<string, string> = {
  critical: "严重",
  high: "高",
  medium: "中",
  low: "低",
};

function formatTokens(value: number): string {
  if (!Number.isFinite(value)) return "0";
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
  return String(Math.round(value));
}

function formatUsd(value: number): string {
  if (!Number.isFinite(value)) return "$0.0000";
  return `$${value.toFixed(4)}`;
}

export default function Dashboard(): React.JSX.Element {
  const status = useWebUi((state) => state.status);
  const statusLoading = useWebUi((state) => state.statusLoading);
  const lastError = useWebUi((state) => state.lastError);
  const refreshStatus = useWebUi((state) => state.refreshStatus);
  const chatStatus = useWebUi((state) => state.chatStatus);
  const chatLoading = useWebUi((state) => state.chatLoading);
  const pushToast = useWebUi((state) => state.pushToast);
  const [showStart, setShowStart] = useState(false);
  const [confirmStop, setConfirmStop] = useState(false);
  const [controlling, setControlling] = useState(false);
  // Cross-process control channel (design §11.4.3): a headless run started in
  // a terminal publishes its own state, so the dashboard can show it and act
  // on it even though this server owns no run.
  const [control, setControl] = useState<ControlStatus | null>(null);
  const [controlError, setControlError] = useState<string | null>(null);
  const [nudgeText, setNudgeText] = useState("");
  const [externalBusy, setExternalBusy] = useState(false);
  const [confirmExternalStop, setConfirmExternalStop] = useState(false);
  const [confirmExternalClear, setConfirmExternalClear] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());

  useEffect(() => {
    if (!status && !lastError) void refreshStatus();
  }, [status, lastError, refreshStatus]);

  const controlRoot = status?.project_root ?? "";

  const refreshControl = useCallback(async (): Promise<void> => {
    if (!controlRoot) return;
    try {
      const next = await api.controlStatus(controlRoot);
      setControl(next);
      setControlError(null);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setControlError(message);
    }
  }, [controlRoot]);

  // Poll the tiny control files rather than relying on SSE: the run lives in
  // another process, so no stream event exists for "it moved to the next
  // round". Five seconds keeps elapsed/pending fresh without measurable load.
  useEffect(() => {
    if (!controlRoot) return;
    void refreshControl();
    const timer = window.setInterval(() => {
      void refreshControl();
      setNowMs(Date.now());
    }, 5000);
    return () => window.clearInterval(timer);
  }, [controlRoot, refreshControl]);

  const runExternalControl = async (
    action: ControlChannelAction,
    content = "",
    confirm = false,
  ): Promise<void> => {
    if (!controlRoot) return;
    setExternalBusy(true);
    try {
      const result = await api.controlCommand(
        { action, content, confirm },
        controlRoot,
      );
      pushToast("success", result.message);
      if (action === "nudge") setNudgeText("");
      await refreshControl();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      pushToast("error", `外部运行控制失败：${message}`);
    } finally {
      setExternalBusy(false);
      setConfirmExternalStop(false);
      setConfirmExternalClear(false);
    }
  };

  // Pause / resume / stop the live run straight from the dashboard banner
  // (design §17 UX: the dashboard is the operation console, controls live
  // here rather than only inside the chat panel). "stop" requires a
  // secondary confirmation because it is destructive.
  const handleControl = async (action: "pause" | "resume" | "stop"): Promise<void> => {
    setControlling(true);
    try {
      const result = await api.chatControl(action);
      if (result.message) pushToast("info", result.message);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      pushToast("error", `控制失败：${message}`);
    } finally {
      setControlling(false);
      setConfirmStop(false);
    }
  };

  if (statusLoading && !status) {
    return (
      <div className="loading-block">
        <span className="spinner" /> 加载运行状态…
      </div>
    );
  }

  if (lastError && !status) {
    return (
      <>
        <h1 className="page-title">仪表盘</h1>
        <p className="page-sub">iterate-harness 本地管理台</p>
        <section className="panel">
          <p className="muted">无法连接后端服务：{lastError}</p>
          <button className="btn primary" onClick={() => void refreshStatus()}>
            重试
          </button>
        </section>
      </>
    );
  }

  if (!status) return <div className="empty">暂无数据</div>;

  const { budget, config } = status;
  const lastRun = status.last_run;
  // The run manager is a process singleton, so a live run may belong to a
  // DIFFERENT project than the one selected in the sidebar. Only treat it as
  // "this project is running" when the roots agree; otherwise the banner says
  // which project the panel is bound to (see below) and the start button is
  // not disabled with a claim about *this* project that is false.
  const panelRoot = chatStatus?.project_root || "";
  const selectedRoot = status.project_root || "";
  const panelOnThisProject =
    !panelRoot || !selectedRoot || panelRoot === selectedRoot;
  const runState = chatStatus?.state;
  const runActive =
    panelOnThisProject &&
    (runState === "running" || runState === "starting" || runState === "paused");
  // Another process owns this project's loop (the console, typically). We must
  // not offer to start a competing run, and we must say who is driving rather
  // than showing a misleading "空闲".
  const driver = chatStatus?.driver ?? null;
  const runLocked = runActive || driver !== null;
  // While the chat status is still loading we can't tell whether a run is
  // active — keep the launch button disabled instead of risking a duplicate
  // run that would bounce off the backend's "already running" guard.
  const runUnknown = !chatStatus && chatLoading;

  // Persistent run-status banner, decoupled from the chat panel: it reads the
  // real status source (store.status converged + store.chatStatus run state fed
  // by the SSE run-state/progress-update events and the REST poll fallback).
  const liveConverged = status.converged === true || chatStatus?.converged === true;
  const chatState = chatStatus?.state;
  const waitingForInput =
    chatStatus?.waiting_for === "permission" ||
    chatStatus?.waiting_for === "user_select" ||
    chatStatus?.waiting_for === "user_prompt";
  // Precedence is by RECENCY, not by severity: a stale ``error`` from a run
  // that already ended must not mask a live driver or a run the operator just
  // started (it is only cleared by the next start/reset, so it could
  // otherwise read "运行失败" forever).
  let bannerLabel = "空闲 · 等待启动";
  let bannerKind = "idle";
  if (chatState === "running" || chatState === "starting") {
    bannerLabel = chatState === "starting" ? "启动中" : "运行中";
    bannerKind = chatState === "starting" ? "starting" : "running";
  } else if (chatState === "paused") {
    bannerLabel = "暂停 · 等待输入";
    bannerKind = "paused";
  } else if (chatState === "pausing") {
    bannerLabel = "暂停中 · 将在下一轮边界生效";
    bannerKind = "paused";
  } else if (chatState === "stopping") {
    bannerLabel = "停止中…";
    bannerKind = "stopped";
  } else if (driver && !runActive) {
    bannerLabel =
      driver.role === "console" ? "控制台迭代中" : `另一通道运行中（${driver.role}）`;
    bannerKind = "running";
  } else if (liveConverged) {
    bannerLabel = "已收敛";
    bannerKind = "converged";
  } else if (chatStatus?.error) {
    bannerLabel = "上次运行失败";
    bannerKind = "failed";
  } else if (chatState === "stopped") {
    bannerLabel = "已停止";
    bannerKind = "stopped";
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">仪表盘</h1>
          <p className="page-sub mono">{status.project_root}</p>
        </div>
        <button
          className="btn primary start-run-btn"
          onClick={() => setShowStart(true)}
          disabled={runLocked || runUnknown}
          title={
            runActive
              ? "已有运行中的 iterate 循环"
              : driver
                ? `另一个进程正在迭代本项目（${driver.role} pid ${driver.pid}@${driver.host}）。辅助通道不能并发启动第二个循环。`
                : runUnknown
                  ? "正在读取运行状态…"
                  : "启动一次 iterate 循环"
          }
        >
          {runActive ? "运行中…" : driver ? "控制台运行中" : runUnknown ? "读取中…" : "启动迭代"}
        </button>
      </div>

      {/* Persistent run status (decoupled from the chat panel). */}
      <section className={`run-banner ${bannerKind}`}>
        <span className={`state-badge state-${bannerKind}`}>{bannerLabel}</span>
        {driver && !runActive && (
          <span className="waiting-tag" title={`pid ${driver.pid}@${driver.host}`}>
            由{driver.role === "console" ? "控制台" : "另一通道"}驱动
          </span>
        )}
        {waitingForInput && <span className="waiting-tag">需要你的输入</span>}
        {chatStatus?.run_id && (
          <span className="muted mono run-banner-id">
            运行 #{chatStatus.run_id}
            {chatStatus.project_root ? ` · ${chatStatus.project_root}` : ""}
          </span>
        )}
        <div className="run-banner-controls">
          {chatState === "running" && !waitingForInput && (
            <button
              className="btn"
              onClick={() => void handleControl("pause")}
              disabled={controlling}
              title="暂停运行，在下一轮边界停止"
            >
              暂停
            </button>
          )}
          {chatState === "paused" && (
            <button
              className="btn"
              onClick={() => void handleControl("resume")}
              disabled={controlling || chatStatus?.waiting_for !== "user_select"}
              title={
                chatStatus?.waiting_for === "user_select"
                  ? "恢复运行"
                  : "当前是提问/权限请求，请直接在下方回答（继续仅用于选择菜单）"
              }
            >
              继续
            </button>
          )}
          {(chatState === "running" ||
            chatState === "starting" ||
            chatState === "paused" ||
            chatState === "pausing" ||
            chatState === "stopping") && (
            <button
              className="btn danger"
              onClick={() => setConfirmStop(true)}
              disabled={controlling || chatState === "stopping"}
              title="停止运行（保留决策日志，可 resume）"
            >
              {chatState === "stopping" ? "停止中…" : "停止"}
            </button>
          )}
        </div>
      </section>

      {control && (control.active || control.leaseActive || control.stale) && (
        <section className="panel external-control" aria-labelledby="external-control-title">
          <div className="external-control-head">
            <h2 id="external-control-title">外部运行控制</h2>
            <span className={`state-badge state-${controlHeadline(control).kind}`}>
              {controlHeadline(control).label}
            </span>
            <button
              className="btn small"
              type="button"
              onClick={() => void refreshControl()}
              title="重新读取 .iterate/run-control.*"
            >
              刷新
            </button>
          </div>

          {controlError && (
            <p className="form-error" role="alert">
              读取控制通道失败：{controlError}
            </p>
          )}

          {control.active && control.run ? (
            <>
              <p className="muted mono external-control-meta">
                {control.run.role} pid={control.run.pid} · run {control.run.run_id.slice(0, 12)} ·
                已运行 {formatElapsed(control.run.started_at, nowMs)}
              </p>
              <div className="cards external-control-cards">
                <div className="card">
                  <div className="k">当前轮次</div>
                  <div className="v small">{controlRound(control)}</div>
                </div>
                <div className="card">
                  <div className="k">待应用命令</div>
                  <div className="v small">{control.pendingCount}</div>
                </div>
                <div className="card">
                  <div className="k">最近决策</div>
                  <div className="v small">
                    {control.lastEntry
                      ? `${control.lastEntry.type ?? "?"} · r${control.lastEntry.round ?? "?"}`
                      : "—"}
                  </div>
                </div>
                <div className="card">
                  <div className="k">最近 checkpoint</div>
                  <div className="v small">{formatCheckpointSummary(control.checkpoint)}</div>
                </div>
              </div>

              {control.pending.length > 0 && (
                <div className="external-control-pending">
                  <div className="external-control-pending-head">
                    <strong>排队中的命令</strong>
                    <button
                      className="btn small"
                      type="button"
                      disabled={externalBusy}
                      onClick={() => setConfirmExternalClear(true)}
                    >
                      清空排队
                    </button>
                  </div>
                  <ul>
                    {control.pending.map((command) => (
                      <li key={command.id || `${command.kind}-${command.line}`}>
                        {pendingCommandLabel(command)}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <form
                className="external-control-nudge"
                onSubmit={(event) => {
                  event.preventDefault();
                  const text = nudgeText.trim();
                  if (!text || externalBusy) return;
                  void runExternalControl("nudge", text);
                }}
              >
                <label htmlFor="external-nudge">追加指令（下一轮开始时注入）</label>
                <div className="external-control-row">
                  <input
                    id="external-nudge"
                    type="text"
                    value={nudgeText}
                    maxLength={4000}
                    placeholder="例如：下一轮优先检查鉴权分支"
                    autoComplete="off"
                    onChange={(event) => setNudgeText(event.target.value)}
                  />
                  <button
                    className="btn primary"
                    type="submit"
                    disabled={externalBusy || !nudgeText.trim()}
                  >
                    发送督促
                  </button>
                </div>
              </form>

              <div className="external-control-actions">
                <button
                  className="btn"
                  type="button"
                  disabled={externalBusy}
                  onClick={() => void runExternalControl("pause", "paused from WebUI")}
                  title="当前轮结束后优雅收尾，checkpoint 保留"
                >
                  暂停
                </button>
                <button
                  className="btn danger"
                  type="button"
                  disabled={externalBusy}
                  onClick={() => setConfirmExternalStop(true)}
                  title="当前轮结束后优雅收尾，checkpoint 保留"
                >
                  停止
                </button>
                <span className="muted">
                  暂停/停止都在下一轮边界生效；保留 checkpoint，可用
                  <code> ih iterate resume --run </code>
                  续跑。
                </span>
              </div>
            </>
          ) : control.leaseActive ? (
            <p className="muted">
              另一个前端（TUI/WebUI）持有本项目的运行租约，控制通道不可用；请在那个界面暂停或停止。
            </p>
          ) : (
            <p className="muted">
              上一次无头运行已结束，但留下了未清理的控制状态（进程已不在）。这不影响新的运行；
              启动下一次运行会覆盖它。
            </p>
          )}
        </section>
      )}

      <div className="cards">
        <div className="card">
          <div className="k">运行模式</div>
          <div className="v small">{lastRun?.mode ?? config.mode ?? "—"}</div>
        </div>
        <div className="card">
          <div className="k">最新判定</div>
          <div className="v small">
            {lastRun?.verdict ?? "—"}
          </div>
        </div>
        <div className="card">
          <div className="k">决策条目</div>
          <div className="v">{status.entry_count}</div>
        </div>
        <div className="card">
          <div className="k">已完成轮次</div>
          <div className="v">{status.latest_round}</div>
        </div>
        <div className="card">
          <div className="k">累计 Tokens</div>
          <div className="v small">{formatTokens(budget.usedTokens)}</div>
        </div>
        <div className="card">
          <div className="k">累计成本</div>
          <div className="v small">{formatUsd(budget.usedUsd)}</div>
        </div>
      </div>

      <section className="panel">
        <h2>收敛曲线（每轮 findings 数）</h2>
        <ConvergenceChart values={status.convergence} />
      </section>

      {lastRun && (
        <section className="panel">
          <h2>最近一次运行</h2>
          <p className="muted mono" style={{ margin: "0 0 10px" }}>
            {lastRun.timestamp ?? "—"} · 模式 {lastRun.mode ?? "—"} · 轮次{" "}
            {lastRun.rounds ?? "—"}
            {lastRun.interrupted ? " · 中断" : ""}
          </p>
          {lastRun.totalFindings !== undefined && (
            <p>
              共 {lastRun.totalFindings} 个 findings：
              {Object.entries(lastRun.severity ?? {}).map(([severity, count]) => (
                <span key={severity} style={{ marginLeft: 12 }}>
                  <span className={`badge severity-${severity}`}>
                    {SEVERITY_LABELS[severity] ?? severity}
                  </span>{" "}
                  {String(count)}
                </span>
              ))}
            </p>
          )}
          {lastRun.preview && lastRun.preview.length > 0 && (
            <table className="data">
              <thead>
                <tr>
                  <th>严重度</th>
                  <th>文件</th>
                  <th>维度</th>
                  <th>摘要</th>
                </tr>
              </thead>
              <tbody>
                {lastRun.preview.map((finding, index) => (
                  <tr key={index}>
                    <td>
                      <span className={`badge severity-${finding.severity}`}>
                        {SEVERITY_LABELS[finding.severity] ?? finding.severity}
                      </span>
                    </td>
                    <td className="mono">{finding.file}</td>
                    <td>{finding.dimension}</td>
                    <td>{finding.summary}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      <div className="panels-grid">
        <section className="panel" style={{ margin: "16px 0 0" }}>
          <h2>最近报告</h2>
          {status.reports.length === 0 ? (
            <p className="empty">暂无报告产物</p>
          ) : (
            <table className="data">
              <thead>
                <tr>
                  <th>文件</th>
                  <th>大小</th>
                </tr>
              </thead>
              <tbody>
                {status.reports.map((report) => (
                  <tr key={report.name}>
                    <td>
                      <Link to={`/reports?name=${encodeURIComponent(report.name)}`}>
                        {report.name}
                      </Link>
                    </td>
                    <td className="mono">{formatSize(report.size)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        <section className="panel" style={{ margin: "16px 0 0" }}>
          <h2>最近审计记录</h2>
          {status.audit_recent.length === 0 ? (
            <p className="empty">暂无写操作记录</p>
          ) : (
            <table className="data">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>操作</th>
                  <th>目标</th>
                </tr>
              </thead>
              <tbody>
                {status.audit_recent.map((entry, index) => (
                  <tr key={index}>
                    <td className="mono" style={{ whiteSpace: "nowrap" }}>
                      {entry.timestamp.slice(5, 19)}
                    </td>
                    <td className="mono">{entry.action}</td>
                    <td>{entry.target}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>

      {showStart && (
        <StartDialog
          onClose={() => setShowStart(false)}
          onStarted={() => {
            setShowStart(false);
            pushToast("success", "迭代已启动，可在右下角对话面板查看进度");
          }}
        />
      )}

      {confirmStop && (
        <ConfirmDialog
          title="停止迭代"
          confirmLabel="确认停止"
          danger
          busy={controlling}
          onCancel={() => setConfirmStop(false)}
          onConfirm={() => void handleControl("stop")}
        >
          将停止当前运行的迭代循环。已完成的轮次结果会保留在决策日志中，可稍后通过
          <code> /iterate resume</code> 恢复。确定停止吗？
        </ConfirmDialog>
      )}

      {confirmExternalStop && (
        <ConfirmDialog
          title="停止外部运行"
          confirmLabel="确认停止"
          danger
          busy={externalBusy}
          onCancel={() => setConfirmExternalStop(false)}
          onConfirm={() => void runExternalControl("stop", "stopped from WebUI", true)}
        >
          将请求控制台启动的无头运行在下一轮边界优雅收尾。checkpoint 会保留，可稍后用
          <code> ih iterate resume --run </code>
          续跑。确定停止吗？
        </ConfirmDialog>
      )}

      {confirmExternalClear && (
        <ConfirmDialog
          title="清空排队命令"
          confirmLabel="确认清空"
          danger
          busy={externalBusy}
          onCancel={() => setConfirmExternalClear(false)}
          onConfirm={() => void runExternalControl("clear", "", true)}
        >
          将丢弃尚未被运行消费的督促/暂停/停止命令。已生效的命令不受影响。确定清空吗？
        </ConfirmDialog>
      )}
    </>
  );
}
