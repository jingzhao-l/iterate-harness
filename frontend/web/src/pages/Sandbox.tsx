// Sandbox workbench (design §17.3 P24). Sandboxing is configured under
// settings.sandbox, but was effectively invisible: doctor only probed Docker
// and reported an enabled srt sandbox as "not enabled", domain rules silently
// did nothing on Docker, and asking "would this path be inside the boundary?"
// meant triggering a tool failure. This page is the console projection of
// `ih sandbox`: backend availability with remedies, effective policy,
// sanitized Docker config, problems, and a read-only path-boundary simulator.

import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import {
  backendAvailabilityBadgeClass,
  backendAvailabilityLabel,
  backendProbeLabel,
  ruleSourceLabel,
  sandboxCheckCommand,
  sandboxHeadline,
  sandboxSeverityBadgeClass,
  sandboxSeverityLabel,
  sandboxStateBadgeClass,
  sandboxStateLabel,
  sortedProblems,
} from "../sandbox";
import { useWebUi } from "../store";
import type {
  SandboxPathCheckView,
  SandboxProblem,
  SandboxView,
} from "../types";

function CopyButton({
  text,
  label = "复制",
}: {
  text: string;
  label?: string;
}): React.JSX.Element {
  const pushToast = useWebUi((state) => state.pushToast);
  const [copied, setCopied] = useState(false);
  return (
    <button
      className="btn small"
      type="button"
      onClick={() => {
        if (!navigator.clipboard?.writeText) {
          pushToast("error", "无法写入剪贴板，请手动选择文本");
          return;
        }
        void navigator.clipboard
          .writeText(text)
          .then(() => {
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          })
          .catch(() => pushToast("error", "无法写入剪贴板，请手动选择文本"));
      }}
      disabled={!text}
    >
      {copied ? "已复制" : label}
    </button>
  );
}

function ChipList({
  values,
  empty,
  tone = "neutral",
}: {
  values: string[];
  empty: string;
  tone?: string;
}): React.JSX.Element {
  if (values.length === 0) return <span className="muted">{empty}</span>;
  return (
    <div className="chip-row">
      {values.map((value) => (
        <span key={value} className={`badge ${tone} mono`}>
          {value}
        </span>
      ))}
    </div>
  );
}

function ProblemItem({ problem }: { problem: SandboxProblem }): React.JSX.Element {
  return (
    <li>
      <span className={sandboxSeverityBadgeClass(problem.severity)}>
        {sandboxSeverityLabel(problem.severity)}
      </span>{" "}
      <strong>
        {problem.section}/{problem.kind}
      </strong>
      {problem.target && <span className="mono muted"> · {problem.target}</span>}
      ：{problem.detail}
      {problem.remedy && (
        <div className="remedy-row">
          <code className="remedy">{problem.remedy}</code>
          <CopyButton text={problem.remedy} label="复制修复方法" />
        </div>
      )}
    </li>
  );
}

function PathResultCard({
  result,
}: {
  result: SandboxPathCheckView;
}): React.JSX.Element {
  const command = sandboxCheckCommand(result.path, result.mode);
  return (
    <div
      className={`permission-result verdict-${
        result.allowed ? "allowed" : "denied"
      }`}
    >
      <div className="permission-result-head">
        <span className={`badge ${result.allowed ? "green" : "severity-critical"}`}>
          {result.allowed ? "允许" : "拒绝"}
        </span>
        <span className="strong">
          {result.mode === "write" ? "写入检查" : "读取检查"}
        </span>
        <span className="muted mono permission-path">{result.resolved_path}</span>
      </div>
      <p className="permission-reason">{result.reason}</p>
      <dl className="permission-facts">
        <div>
          <dt>命中规则</dt>
          <dd>{ruleSourceLabel(result.rule_source)}</dd>
        </div>
        {result.rule_pattern && (
          <div>
            <dt>规则模式</dt>
            <dd className="mono">{result.rule_pattern}</dd>
          </div>
        )}
        <div>
          <dt>项目根目录</dt>
          <dd className="mono permission-path">{result.project_root}</dd>
        </div>
        <div>
          <dt>输入路径</dt>
          <dd className="mono permission-path">{result.path}</dd>
        </div>
        <div>
          <dt>后端</dt>
          <dd className="mono">{result.backend || "—"}</dd>
        </div>
      </dl>
      {result.enforcement_note && (
        <p className="warn-text small">{result.enforcement_note}</p>
      )}
      <div className="remedy-row">
        <code className="remedy">{command}</code>
        <CopyButton text={command} label="复制等价命令" />
      </div>
    </div>
  );
}

export default function Sandbox(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const pushToast = useWebUi((state) => state.pushToast);
  const [view, setView] = useState<SandboxView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [probe, setProbe] = useState(true);

  const [path, setPath] = useState("src/main.py");
  const [mode, setMode] = useState<"read" | "write">("read");
  const [checkResult, setCheckResult] = useState<SandboxPathCheckView | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState<string | null>(null);

  const load = useCallback(
    async (shouldProbe: boolean): Promise<void> => {
      setLoading(true);
      setError(null);
      try {
        setView(await api.sandbox(projectRoot, shouldProbe));
      } catch (caught) {
        const message = caught instanceof Error ? caught.message : String(caught);
        setError(message);
        pushToast("error", `读取沙箱配置失败：${message}`);
      } finally {
        setLoading(false);
      }
    },
    [projectRoot, pushToast],
  );

  useEffect(() => {
    void load(probe);
    // Re-read when the project root changes; the probe toggle triggers load
    // explicitly so flipping it only probes once.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectRoot]);

  const runCheck = useCallback(
    async (nextPath = path, nextMode = mode): Promise<void> => {
      const target = nextPath.trim();
      if (!target) {
        setCheckError("请填写要检查的路径");
        return;
      }
      setChecking(true);
      setCheckError(null);
      try {
        setCheckResult(
          await api.checkSandboxPath({
            path: target,
            mode: nextMode,
            projectRoot,
          }),
        );
      } catch (caught) {
        setCheckResult(null);
        setCheckError(caught instanceof Error ? caught.message : String(caught));
      } finally {
        setChecking(false);
      }
    },
    [path, mode, projectRoot],
  );

  const toggleProbe = (next: boolean): void => {
    setProbe(next);
    void load(next);
  };

  const applyExample = (nextPath: string, nextMode: "read" | "write"): void => {
    setPath(nextPath);
    setMode(nextMode);
    void runCheck(nextPath, nextMode);
  };

  const header = (
    <div className="page-head">
      <div>
        <h1 className="page-title">沙箱</h1>
        <p className="page-sub">
          沙箱后端、网络与文件系统策略、Docker 配置以及路径边界预演（与 `ih sandbox` 同源）
        </p>
        {view && <p className="muted small">{sandboxHeadline(view)}</p>}
      </div>
      <div className="page-actions">
        <label className="muted small">
          <input
            type="checkbox"
            checked={probe}
            onChange={(event) => toggleProbe(event.target.checked)}
            disabled={loading}
          />{" "}
          探测 Docker 守护进程
        </label>
        <button className="btn" onClick={() => void load(probe)} disabled={loading}>
          {loading ? "读取中…" : "重新探测"}
        </button>
      </div>
    </div>
  );

  if (loading && !view) {
    return (
      <>
        {header}
        <div className="loading-block">
          <span className="spinner" /> 加载沙箱配置…
        </div>
      </>
    );
  }

  if (error && !view) {
    return (
      <>
        {header}
        <section className="panel">
          <p className="empty">读取沙箱配置失败：{error}</p>
          <button className="btn primary" onClick={() => void load(probe)}>
            重试
          </button>
        </section>
      </>
    );
  }

  if (!view) return <>{header}</>;

  const problems = sortedProblems(view.problems);
  const active = view.active;
  const docker = view.docker;
  const checksDisabled = checking || loading;

  return (
    <>
      {header}

      {error && <p className="empty">刷新失败（显示上次结果）：{error}</p>}

      <div className="cards">
        <div className="card">
          <div className="k">状态</div>
          <div className="v small">
            <span className={sandboxStateBadgeClass(active.state)}>
              {sandboxStateLabel(active.state)}
            </span>
          </div>
          <div className="muted card-note">
            {active.headline} · 平台 {view.platform.name}
          </div>
        </div>
        <div className="card">
          <div className="k">当前后端</div>
          <div className="v small mono">{active.backend}</div>
          <div className="muted card-note">
            {active.backend_valid ? "有效" : "无效（仅支持 srt / docker）"} ·{" "}
            {active.enabled ? "已启用" : "未启用"}
            {active.fail_if_unavailable ? " · 严格模式" : ""}
          </div>
        </div>
        <div className="card">
          <div className="k">可用后端</div>
          <div className="v small mono">
            {view.summary.available_backends.length > 0
              ? view.summary.available_backends.join(" / ")
              : "无"}
          </div>
          <div className="muted card-note">
            {view.probe ? "已探测 Docker 守护进程" : "已跳过 Docker 探测（状态可能未知）"}
          </div>
        </div>
        <div className="card">
          <div className="k">问题</div>
          <div className="v small mono">
            {view.summary.error_count} 错误 / {view.summary.warning_count} 警告
          </div>
          <div className="muted card-note">
            {view.summary.problem_count === 0
              ? "配置与可用性正常"
              : "查看下方问题与可复制修复方法"}
          </div>
        </div>
        <div className="card">
          <div className="k">环境变量覆盖</div>
          <div className="v small mono">
            {active.env_overrides.length > 0 ? active.env_overrides.length : "无"}
          </div>
          <div className="muted card-note">
            {active.env_overrides.length > 0
              ? active.env_overrides.join("、")
              : `设置文件：${view.settings_exists ? "已读取" : "不存在（默认值）"}`}
          </div>
        </div>
        <div className="card">
          <div className="k">Docker 会话</div>
          <div className="v small mono">{docker.session_active ? "运行中" : "未运行"}</div>
          <div className="muted card-note">
            {docker.container_name ?? docker.image}
          </div>
        </div>
      </div>

      <section className="panel">
        <h2>配置问题</h2>
        <p className="muted">
          沙箱配置里会静默失效或被运行时忽略的部分集中在这里：无效后端、Docker
          忽略域名规则、允许/拒绝路径冲突、非法 Docker 限制。每条都附带可复制的修复方法。
        </p>
        {problems.length === 0 ? (
          <p className="empty">没有发现沙箱配置问题。</p>
        ) : (
          <ul className="problem-list">
            {problems.map((problem, index) => (
              <li key={`${problem.section}:${problem.kind}:${problem.target}:${index}`}>
                <ProblemItem problem={problem} />
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="panel">
        <h2>后端可用性</h2>
        <p className="muted">
          运行时只识别小写 <code>srt</code> 与 <code>docker</code>；每个后端独立探测，失败原因与修复方法如下。
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>后端</th>
                <th>状态</th>
                <th>原因</th>
                <th>命令 / 修复</th>
              </tr>
            </thead>
            <tbody>
              {view.backends.map((row) => (
                <tr key={row.name} className={row.selected ? "" : "row-dim"}>
                  <td>
                    <strong>{row.label}</strong>
                    <div className="muted small mono">{row.name}</div>
                    {row.selected && <span className="badge neutral">当前</span>}
                  </td>
                  <td>
                    <span className={backendAvailabilityBadgeClass(row)}>
                      {backendAvailabilityLabel(row)}
                    </span>
                    <div className="muted small">{backendProbeLabel(row)}</div>
                    {!row.supported && (
                      <div className="warn-text small">当前平台不支持</div>
                    )}
                  </td>
                  <td>{row.reason}</td>
                  <td>
                    {row.command && (
                      <div className="mono small permission-path">{row.command}</div>
                    )}
                    {row.remedy ? (
                      <div className="remedy-row">
                        <code className="remedy">{row.remedy}</code>
                        <CopyButton text={row.remedy} label="复制修复方法" />
                      </div>
                    ) : (
                      <span className="muted">—</span>
                    )}
                    {row.install_hint && row.available !== true && (
                      <div className="muted small">安装说明：{row.install_hint}</div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel">
        <h2>路径边界预演</h2>
        <p className="muted">
          按当前沙箱配置回答「这个路径在读取/写入时会不会越界」。只做规则推演：不读写目标路径、不执行工具、不改配置；相对路径与相对规则都按项目根目录解析，拒绝规则优先。
        </p>

        <div className="chip-row permission-presets">
          <button
            className="btn small"
            type="button"
            onClick={() => applyExample("src/main.py", "read")}
            disabled={checksDisabled}
          >
            读取项目源码
          </button>
          <button
            className="btn small"
            type="button"
            onClick={() => applyExample(".env", "read")}
            disabled={checksDisabled}
          >
            读取 .env
          </button>
          <button
            className="btn small"
            type="button"
            onClick={() => applyExample("../outside.txt", "write")}
            disabled={checksDisabled}
          >
            写入项目外路径
          </button>
        </div>

        <form
          className="permission-form"
          onSubmit={(event) => {
            event.preventDefault();
            void runCheck();
          }}
        >
          <label className="permission-wide">
            路径
            <input
              type="text"
              value={path}
              onChange={(event) => setPath(event.target.value)}
              placeholder="src/main.py / .env / ../outside.txt / /tmp/out.txt"
              autoComplete="off"
            />
          </label>
          <label>
            模式
            <select
              value={mode}
              onChange={(event) => setMode(event.target.value as "read" | "write")}
            >
              <option value="read">读取（read）</option>
              <option value="write">写入（write）</option>
            </select>
          </label>
          <div className="permission-actions">
            <button className="btn primary" type="submit" disabled={checksDisabled}>
              {checking ? "检查中…" : "检查路径边界"}
            </button>
          </div>
        </form>

        {checkError && <p className="empty">检查失败：{checkError}</p>}
        {checkResult ? (
          <PathResultCard result={checkResult} />
        ) : (
          !checkError && (
            <p className="empty">
              尚未检查。填写路径后点「检查路径边界」，或选择上面的示例。
            </p>
          )
        )}
      </section>

      <section className="panel">
        <h2>网络与文件系统策略</h2>
        <p className="muted">
          当前生效方式：<code>{view.network.enforced_by}</code>。{view.network.docker_ignores_domains && (
            <span className="warn-text">
              Docker 后端始终以 <code>--network none</code> 运行，下面的域名规则不会生效。
            </span>
          )}
        </p>
        <p className="muted">允许域名</p>
        <ChipList
          values={view.network.allowed_domains}
          empty="（无）"
          tone="green"
        />
        <p className="muted">拒绝域名</p>
        <ChipList
          values={view.network.denied_domains}
          empty="（无）"
          tone="severity-high"
        />

        <h3>文件系统规则</h3>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>规则</th>
                <th>路径（相对项按项目根目录解析）</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>
                  <span className="badge green">allow_read</span>
                </td>
                <td>
                  <ChipList values={view.filesystem.allow_read} empty="（无）" tone="green" />
                </td>
              </tr>
              <tr>
                <td>
                  <span className="badge severity-high">deny_read</span>
                </td>
                <td>
                  <ChipList
                    values={view.filesystem.deny_read}
                    empty="（无）"
                    tone="severity-high"
                  />
                </td>
              </tr>
              <tr>
                <td>
                  <span className="badge green">allow_write</span>
                </td>
                <td>
                  <ChipList values={view.filesystem.allow_write} empty="（无，写入全部拒绝）" tone="green" />
                </td>
              </tr>
              <tr>
                <td>
                  <span className="badge severity-high">deny_write</span>
                </td>
                <td>
                  <ChipList
                    values={view.filesystem.deny_write}
                    empty="（无）"
                    tone="severity-high"
                  />
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p className="muted small">项目根目录：{view.filesystem.project_root}</p>
      </section>

      <section className="panel">
        <h2>Docker 配置</h2>
        <dl className="permission-facts">
          <div>
            <dt>镜像</dt>
            <dd className="mono permission-path">{docker.image}</dd>
          </div>
          <div>
            <dt>自动构建镜像</dt>
            <dd>{docker.auto_build_image ? "是" : "否"}</dd>
          </div>
          <div>
            <dt>CPU 限制</dt>
            <dd className="mono">{docker.cpu_limit > 0 ? docker.cpu_limit : "（不限制）"}</dd>
          </div>
          <div>
            <dt>内存限制</dt>
            <dd className="mono">{docker.memory_limit || "（不限制）"}</dd>
          </div>
          <div>
            <dt>额外挂载</dt>
            <dd className="mono permission-path">
              {docker.extra_mounts.length > 0 ? docker.extra_mounts.join(", ") : "（无）"}
            </dd>
          </div>
          <div>
            <dt>额外环境变量</dt>
            <dd className="mono permission-path">
              {docker.extra_env_keys.length > 0
                ? `${docker.extra_env_keys.join(", ")}（仅显示键名，值已隐藏）`
                : "（无）"}
            </dd>
          </div>
          <div>
            <dt>活动会话</dt>
            <dd>{docker.session_active ? "运行中" : "未运行"}</dd>
          </div>
          <div>
            <dt>容器名</dt>
            <dd className="mono">{docker.container_name ?? "—"}</dd>
          </div>
        </dl>
        <p className="muted small">
          设置文件：{view.settings_path} · 读取时间 {view.generated_at.slice(0, 19).replace("T", " ")}
        </p>
      </section>
    </>
  );
}
