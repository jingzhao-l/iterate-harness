// MCP server workbench (design §17.3 P21) — the console's projection of
// `ih mcp status`. It is the live counterpart of the static Capabilities page:
// an explicit "探测全部" starts each configured server once, lists the tools and
// resources it exposes, and turns a failure into a copyable remedy. Nothing is
// started until the operator asks, and every probe is bounded by a timeout.

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import {
  MCP_STATUS_FILTERS,
  filterMcpServers,
  mcpCallCommand,
  mcpHeadline,
  mcpReadCommand,
  mcpStateBadgeClass,
  mcpStateCount,
  mcpStateLabel,
  mcpStatusCommand,
  mcpTimeoutLabel,
  mcpToolSignature,
  mergeMcpServer,
  type McpStatusFilter,
} from "../mcp";
import { useWebUi } from "../store";
import type { McpServer, McpView } from "../types";

const TIMEOUT_OPTIONS = [5_000, 15_000, 60_000];

function shortTime(timestamp: string): string {
  if (!timestamp) return "—";
  return timestamp.slice(5, 19).replace("T", " ");
}

function copyText(text: string, onDone: (ok: boolean) => void): void {
  if (!navigator.clipboard?.writeText) {
    onDone(false);
    return;
  }
  void navigator.clipboard
    .writeText(text)
    .then(() => onDone(true))
    .catch(() => onDone(false));
}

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
      onClick={() =>
        copyText(text, (ok) => {
          if (!ok) {
            pushToast("error", "无法写入剪贴板，请手动选择文本");
            return;
          }
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        })
      }
      disabled={!text}
    >
      {copied ? "已复制" : label}
    </button>
  );
}

function ToolLine({
  tool,
  server,
}: {
  tool: McpServer["tools"][number];
  server: string;
}): React.JSX.Element {
  const signature = mcpToolSignature(tool);
  return (
    <li>
      <div className="mcp-tool-head">
        <span className="mcp-tool-name">{signature.signature}</span>
        <CopyButton
          text={mcpCallCommand(server, tool.name)}
          label="复制调用命令"
        />
      </div>
      {tool.description && <div className="mcp-tool-desc">{tool.description}</div>}
      <div className="mcp-meta">
        <span>必填：{signature.required || "无"}</span>
        <span>可选：{signature.optional || "无"}</span>
      </div>
    </li>
  );
}

function ResourceLine({
  resource,
  server,
}: {
  resource: McpServer["resources"][number];
  server: string;
}): React.JSX.Element {
  return (
    <li>
      <div className="mcp-tool-head">
        <span className="mcp-tool-name">{resource.name || resource.uri}</span>
        <CopyButton
          text={mcpReadCommand(server, resource.uri)}
          label="复制读取命令"
        />
      </div>
      <div className="mono mcp-target">{resource.uri}</div>
      {resource.description && (
        <div className="mcp-tool-desc">{resource.description}</div>
      )}
    </li>
  );
}

function ServerCard({
  server,
  probing,
  onProbe,
}: {
  server: McpServer;
  probing: boolean;
  onProbe: () => void;
}): React.JSX.Element {
  const timing =
    server.elapsed_ms != null ? `${server.elapsed_ms} ms` : "未探测";
  return (
    <section className="panel mcp-card">
      <div className="mcp-card-head">
        <div>
          <h2>
            <span className="mono">{server.name}</span>{" "}
            <span className={mcpStateBadgeClass(server.state)}>
              {mcpStateLabel(server.state)}
            </span>
          </h2>
          <div className="mcp-meta">
            <span>
              传输：<span className="mono">{server.transport}</span>
            </span>
            <span>来源：{server.source_label || server.source || "未知"}</span>
            <span>耗时：{timing}</span>
            {server.auth_configured && <span>已配置认证信息</span>}
          </div>
        </div>
        <div className="mcp-actions">
          <CopyButton text={mcpStatusCommand(server.name)} label="复制状态命令" />
          <button
            className="btn small"
            type="button"
            onClick={onProbe}
            disabled={probing}
          >
            {probing ? "探测中…" : "探测此服务"}
          </button>
        </div>
      </div>

      <div className="mono mcp-target mcp-server-target" title={server.target}>
        {server.target}
      </div>

      {server.issues.length > 0 && (
        <div className="mcp-problem">
          {server.issues.map((issue) => (
            <div key={issue} className="mcp-issue">
              {issue}
            </div>
          ))}
        </div>
      )}

      {server.detail && (
        <div className="mcp-detail">
          <span className="muted">详情：</span>
          <span>{server.detail}</span>
        </div>
      )}

      {server.remedy && (
        <div className="remedy-row">
          <code className="remedy">{server.remedy}</code>
          <CopyButton text={server.remedy} label="复制修复方法" />
        </div>
      )}

      {server.tools.length > 0 && (
        <>
          <h3 className="mcp-subhead">工具（{server.tools.length}）</h3>
          <ul className="mcp-tool-list">
            {server.tools.map((tool) => (
              <ToolLine key={tool.name} tool={tool} server={server.name} />
            ))}
          </ul>
        </>
      )}

      {server.resources.length > 0 && (
        <>
          <h3 className="mcp-subhead">资源（{server.resources.length}）</h3>
          <ul className="mcp-resource-list">
            {server.resources.map((resource) => (
              <ResourceLine
                key={resource.uri}
                resource={resource}
                server={server.name}
              />
            ))}
          </ul>
        </>
      )}

      {server.state === "connected" &&
        server.tools.length === 0 &&
        server.resources.length === 0 && (
          <p className="muted">
            服务器已连接，但没有声明工具或资源。检查服务端实现是否注册了 tool/resource。
          </p>
        )}
    </section>
  );
}

export default function Mcp(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const pushToast = useWebUi((state) => state.pushToast);
  const [view, setView] = useState<McpView | null>(null);
  const [loading, setLoading] = useState(true);
  const [probing, setProbing] = useState(false);
  const [probingServer, setProbingServer] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<McpStatusFilter>("all");
  const [query, setQuery] = useState("");
  const [timeoutMs, setTimeoutMs] = useState(15_000);

  const load = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      setView(await api.mcp(projectRoot));
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      setError(message);
      pushToast("error", `读取 MCP 配置失败：${message}`);
    } finally {
      setLoading(false);
    }
  }, [projectRoot, pushToast]);

  useEffect(() => {
    void load();
  }, [load]);

  const probeAll = useCallback(async (): Promise<void> => {
    setProbing(true);
    setError(null);
    try {
      setView(await api.mcp(projectRoot, { probe: true, timeoutMs }));
      pushToast("success", `已探测全部 MCP 服务（预算 ${mcpTimeoutLabel(timeoutMs)}）`);
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      setError(message);
      pushToast("error", `探测失败：${message}`);
    } finally {
      setProbing(false);
    }
  }, [projectRoot, pushToast, timeoutMs]);

  const probeOne = useCallback(
    async (name: string): Promise<void> => {
      setProbingServer(name);
      setError(null);
      try {
        const probed = await api.mcp(projectRoot, {
          probe: true,
          only: [name],
          timeoutMs,
        });
        setView((current) => (current ? mergeMcpServer(current, probed) : probed));
      } catch (caught) {
        const message = caught instanceof Error ? caught.message : String(caught);
        setError(message);
        pushToast("error", `探测 ${name} 失败：${message}`);
      } finally {
        setProbingServer(null);
      }
    },
    [projectRoot, pushToast, timeoutMs],
  );

  const headline = mcpHeadline(view);
  const servers = useMemo(
    () => filterMcpServers(view, status, query),
    [view, status, query],
  );
  const total = view?.servers.length ?? 0;

  const header = (
    <div className="page-head">
      <div>
        <h1 className="page-title">MCP 服务</h1>
        <p className="page-sub">
          启动每个已配置的 MCP 服务器一次，查看实时状态、工具与资源（与 `ih mcp status` 同源）
        </p>
      </div>
      <div className="mcp-actions">
        <label className="mcp-timeout">
          探测预算
          <select
            value={timeoutMs}
            onChange={(event) => setTimeoutMs(Number(event.target.value))}
            aria-label="探测超时时间"
          >
            {TIMEOUT_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {mcpTimeoutLabel(option)}
              </option>
            ))}
          </select>
        </label>
        <button className="btn" onClick={() => void load()} disabled={loading || probing}>
          {loading ? "读取中…" : "重新读取"}
        </button>
        <button
          className="btn primary"
          onClick={() => void probeAll()}
          disabled={loading || probing || total === 0}
        >
          {probing ? "探测中…" : "探测全部"}
        </button>
      </div>
    </div>
  );

  if (loading && !view) {
    return (
      <>
        {header}
        <div className="loading-block">
          <span className="spinner" /> 读取 MCP 配置…
        </div>
      </>
    );
  }

  if (error && !view) {
    return (
      <>
        {header}
        <section className="panel">
          <p className="empty">读取 MCP 配置失败：{error}</p>
          <button className="btn primary" onClick={() => void load()}>
            重试
          </button>
        </section>
      </>
    );
  }

  if (!view) return <>{header}</>;

  return (
    <>
      {header}

      {error && <p className="empty">刷新失败（显示上次结果）：{error}</p>}

      <div className="cards">
        <div className="card">
          <div className="k">状态</div>
          <div
            className={`v small direction-${headline.tone === "ok" ? "ok" : headline.tone === "warn" ? "warn" : "neutral"}`}
          >
            {headline.label}
          </div>
          <div className="muted card-note">{headline.detail}</div>
        </div>
        <div className="card">
          <div className="k">服务器</div>
          <div className="v small mono">{view.summary.servers ?? 0}</div>
          <div className="muted card-note">
            已连接 {view.summary.connected ?? 0} · 失败 {view.summary.failed ?? 0}
          </div>
        </div>
        <div className="card">
          <div className="k">工具</div>
          <div className="v small mono">{view.summary.tools ?? 0}</div>
          <div className="muted card-note">探测后动态发现</div>
        </div>
        <div className="card">
          <div className="k">资源</div>
          <div className="v small mono">{view.summary.resources ?? 0}</div>
          <div className="muted card-note">可通过 `ih mcp read` 读取</div>
        </div>
      </div>

      {view.problems.length > 0 && (
        <section className="panel capability-section">
          <h2>需要处理（{view.problems.length}）</h2>
          <p className="muted">
            设置文件、插件或服务器配置本身有问题。修复后点「重新读取」；探测不会启动已判定为无效的服务器。
          </p>
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th>类型</th>
                  <th>名称</th>
                  <th>问题</th>
                  <th>修复方法</th>
                </tr>
              </thead>
              <tbody>
                {view.problems.map((problem) => (
                  <tr
                    key={`${problem.kind}:${problem.name}:${problem.detail}`}
                    className="row-warn"
                  >
                    <td>
                      <span className="badge severity-medium">{problem.kind}</span>
                    </td>
                    <td className="mono strong">{problem.name}</td>
                    <td>{problem.detail}</td>
                    <td>
                      {problem.remedy ? (
                        <div className="remedy-row">
                          <code className="remedy">{problem.remedy}</code>
                          <CopyButton text={problem.remedy} label="复制修复方法" />
                        </div>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {total === 0 ? (
        <section className="panel">
          <h2>尚未配置 MCP 服务器</h2>
          <p className="muted">
            在 settings.json 的 <code className="remedy">mcp_servers</code> 或插件的{" "}
            <code className="remedy">mcp.json</code> 中添加服务器后，此页会显示实时状态、工具与资源。
            静态检查请见「能力清单」页；以下是 stdio 示例：
          </p>
          <pre className="cmd-hint">{`{
  "mcp_servers": {
    "fixture": {
      "type": "stdio",
      "command": "python3",
      "args": ["server.py"]
    }
  }
}`}</pre>
        </section>
      ) : (
        <>
          <div className="filter-row capability-filters">
            <input
              type="search"
              placeholder="搜索名称、目标、工具、资源或错误…"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              aria-label="搜索 MCP 服务"
            />
            <div className="chip-row" role="group" aria-label="MCP 服务状态">
              {MCP_STATUS_FILTERS.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  className={`chip ${status === option.value ? "active" : ""}`}
                  aria-pressed={status === option.value}
                  onClick={() => setStatus(option.value)}
                >
                  {option.label}
                  {option.value === "all"
                    ? `（${total}）`
                    : `（${mcpStateCount(view, option.value)}）`}
                </button>
              ))}
            </div>
            <span className="muted">匹配 {servers.length} 项</span>
          </div>

          {servers.length === 0 ? (
            <p className="empty">没有匹配的 MCP 服务。</p>
          ) : (
            servers.map((server) => (
              <ServerCard
                key={server.name}
                server={server}
                probing={probingServer === server.name}
                onProbe={() => void probeOne(server.name)}
              />
            ))
          )}
        </>
      )}

      <p className="muted">
        此页只读，不会修改配置或执行模型；只有点击「探测」时才会启动对应服务器，并在列出工具后立即关闭。
        生成时间 {shortTime(view.generated_at)} · 命令行等价物：
        <code className="remedy">ih mcp status</code>（`--offline` 只看静态配置，`--json` 供 CI 使用）。
      </p>
    </>
  );
}
