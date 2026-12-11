// Plugins workbench (design §17.3 P22) — the console's projection of
// `ih plugins`.
//
// Plugin directories are the harness's richest extension surface, but the
// console could previously only show a count on the Capabilities page. It could
// not say whether a plugin was discovered, why the runtime ignored it, what it
// contributes, or which plugin skill is shadowing a bundled one. This page is
// read-only except for removing a user-installed plugin (secondary confirm +
// audit).

import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { ConfirmDialog } from "../components/ConfirmDialog";
import {
  contributionGroups,
  installCommand,
  pluginCanRemove,
  pluginContributionSummary,
  pluginKey,
  pluginMatches,
  pluginSourceBadgeClass,
  pluginStatus,
  pluginsHeadline,
  visiblePlugins,
} from "../plugins";
import { useWebUi } from "../store";
import type { PluginProblem, PluginRow, PluginsView } from "../types";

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

function CopyButton({ text, label = "复制" }: { text: string; label?: string }): React.JSX.Element {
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

function ProblemRows({ rows }: { rows: PluginProblem[] }): React.JSX.Element {
  return (
    <div className="table-wrap">
      <table className="data">
        <thead>
          <tr>
            <th>目标</th>
            <th>问题</th>
            <th>路径</th>
            <th>修复方法</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((problem, index) => (
            <tr
              key={`${problem.kind}:${problem.target}:${problem.path}:${index}`}
              className="row-warn"
            >
              <td className="mono strong">
                {problem.target || "—"}
                <div className="muted">{problem.kind}</div>
              </td>
              <td>{problem.detail}</td>
              <td className="mono small">{problem.path || "—"}</td>
              <td>
                {problem.remedy ? (
                  <div className="remedy-row">
                    <code className="remedy">{problem.remedy}</code>
                    <CopyButton text={problem.remedy} label="复制" />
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
  );
}

function PluginCard({
  row,
  onRemove,
}: {
  row: PluginRow;
  onRemove: (row: PluginRow) => void;
}): React.JSX.Element {
  const status = pluginStatus(row);
  const groups = contributionGroups(row);
  return (
    <section className="panel">
      <div className="page-head">
        <div>
          <h2>
            {row.name}{" "}
            {row.version && <span className="muted small">{row.version}</span>}{" "}
            <span className={pluginSourceBadgeClass(row.source)}>{row.source_label}</span>{" "}
            <span className={`badge ${status.tone === "ok" ? "ok" : status.tone === "warn" ? "warn" : "neutral"}`}>
              {status.label}
            </span>
          </h2>
          <p className="muted">{row.description || "（无描述）"}</p>
          <p className="mono small muted">
            {row.path}
            {row.directory && row.directory !== row.name ? `（目录 ${row.directory}）` : ""}
          </p>
          <p className="muted small">{row.enabled_reason}</p>
        </div>
        <div className="row-actions">
          <CopyButton text={row.path} label="复制路径" />
          {pluginCanRemove(row) ? (
            <button className="btn small danger" type="button" onClick={() => onRemove(row)}>
              删除插件
            </button>
          ) : (
            <span className="muted small">项目/额外目录：在文件系统中管理</span>
          )}
        </div>
      </div>

      {row.load_error && (
        <p className="empty">
          插件无法加载：{row.load_error} —— 运行时已完全跳过该插件。
        </p>
      )}

      <div className="cards">
        <div className="card">
          <div className="k">贡献</div>
          <div className="v small">{pluginContributionSummary(row)}</div>
          <div className="muted card-note">
            {row.enabled ? "已进入运行时" : "插件未启用，贡献不会加载"}
          </div>
        </div>
        <div className="card">
          <div className="k">状态</div>
          <div className="v small">{status.label}</div>
          <div className="muted card-note">{row.installed ? "用户级安装" : "非用户级安装"}</div>
        </div>
      </div>

      {groups.length > 0 && (
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th>类型</th>
                <th>名称</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {groups.flatMap((group) =>
                group.items.map((item, index) => (
                  <tr key={`${group.key}:${item.name}:${index}`}>
                    <td className="mono">{group.label}</td>
                    <td className="mono strong">{item.name}</td>
                    <td className="memory-desc">
                      {item.detail || item.description || "—"}
                      {item.detail && item.description ? (
                        <div className="muted small">{item.description}</div>
                      ) : null}
                    </td>
                  </tr>
                )),
              )}
            </tbody>
          </table>
        </div>
      )}

      {row.shadowed_skills.length > 0 && (
        <div className="row-warn">
          <strong>覆盖提示</strong>
          <ul>
            {row.shadowed_skills.map((shadow) => (
              <li key={`${shadow.kind}:${shadow.key}`}>{shadow.detail}</li>
            ))}
          </ul>
        </div>
      )}

      {row.problems.length > 0 && (
        <>
          <h3>问题与提示</h3>
          <ProblemRows rows={row.problems} />
        </>
      )}
    </section>
  );
}

export default function Plugins(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const pushToast = useWebUi((state) => state.pushToast);
  const [view, setView] = useState<PluginsView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("");
  const [onlyProblems, setOnlyProblems] = useState(false);
  const [pendingRemove, setPendingRemove] = useState<PluginRow | null>(null);
  const [removing, setRemoving] = useState(false);

  const load = useCallback(
    async (opts: { query?: string; source?: string } = {}): Promise<void> => {
      setLoading(true);
      setError(null);
      try {
        setView(
          await api.plugins(projectRoot, {
            query: opts.query ?? query,
            source: opts.source ?? source,
          }),
        );
      } catch (caught) {
        const message = caught instanceof Error ? caught.message : String(caught);
        setError(message);
        pushToast("error", `读取插件失败：${message}`);
      } finally {
        setLoading(false);
      }
    },
    [projectRoot, query, source, pushToast],
  );

  useEffect(() => {
    void load({ query: "", source: "" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectRoot]);

  const confirmRemove = async (): Promise<void> => {
    if (!pendingRemove) return;
    setRemoving(true);
    try {
      const result = await api.removePlugin(pendingRemove.directory || pendingRemove.name, projectRoot);
      pushToast("success", result.message);
      setPendingRemove(null);
      await load();
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      pushToast("error", `删除插件失败：${message}`);
    } finally {
      setRemoving(false);
    }
  };

  const header = (
    <div className="page-head">
      <div>
        <h1 className="page-title">插件</h1>
        <p className="page-sub">
          引擎实际发现的插件（与 `ih plugins` 同源）——启用原因、贡献清单、覆盖关系与加载问题
        </p>
      </div>
      <button className="btn" onClick={() => void load()} disabled={loading}>
        {loading ? "读取中…" : "重新读取"}
      </button>
    </div>
  );

  if (loading && !view) {
    return (
      <>
        {header}
        <div className="loading-block">
          <span className="spinner" /> 加载插件清单…
        </div>
      </>
    );
  }

  if (error && !view) {
    return (
      <>
        {header}
        <section className="panel">
          <p className="empty">读取插件失败：{error}</p>
          <button className="btn primary" onClick={() => void load()}>
            重试
          </button>
        </section>
      </>
    );
  }

  if (!view) return <>{header}</>;

  const summary = view.summary;
  const headline = pluginsHeadline(view);
  const filtered = query.trim()
    ? visiblePlugins(view, onlyProblems).filter((row) => pluginMatches(row, query))
    : visiblePlugins(view, onlyProblems);

  return (
    <>
      {header}
      {error && <p className="empty">刷新失败（显示上次结果）：{error}</p>}

      <div className="cards">
        <div className="card">
          <div className="k">状态</div>
          <div className={`v small direction-${headline.tone === "ok" ? "ok" : "warn"}`}>
            {headline.label}
          </div>
          <div className="muted card-note">{headline.detail}</div>
        </div>
        <div className="card">
          <div className="k">插件</div>
          <div className="v small mono">{summary.discovered ?? 0}</div>
          <div className="muted card-note">
            启用 {summary.enabled ?? 0} · 停用 {summary.disabled ?? 0} · 无效 {summary.invalid ?? 0}
          </div>
        </div>
        <div className="card">
          <div className="k">启用贡献</div>
          <div className="v small mono">
            {summary.skills ?? 0} / {summary.commands ?? 0} / {summary.agents ?? 0}
          </div>
          <div className="muted card-note">
            技能 / 命令 / agent · 工具 {summary.tools ?? 0} · 钩子 {summary.hooks ?? 0} · MCP{" "}
            {summary.mcp_servers ?? 0}
          </div>
        </div>
        <div className="card">
          <div className="k">问题与警告</div>
          <div className="v small mono">
            {summary.problems ?? 0} / {summary.warnings ?? 0}
          </div>
          <div className="muted card-note">
            项目插件开关：{view.allow_project_plugins ? "已允许" : "默认禁用"}
          </div>
        </div>
      </div>

      {view.notes.length > 0 && (
        <section className="panel">
          <h2>说明</h2>
          <ul>
            {view.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </section>
      )}

      {view.problems.length > 0 && (
        <section className="panel">
          <h2>需要处理（{view.problems.length}）</h2>
          <p className="muted">
            运行时已跳过这些插件（manifest 无效、目录不可读或加载失败）。修复后再重新读取即可。
          </p>
          <ProblemRows rows={view.problems} />
        </section>
      )}

      {view.warnings.length > 0 && (
        <section className="panel">
          <h2>警告（{view.warnings.length}）</h2>
          <p className="muted">
            项目插件被设置禁用、目录缺少 plugin.json，或插件技能覆盖了内置技能——不报错，但行为与预期不同。
          </p>
          <ProblemRows rows={view.warnings} />
        </section>
      )}

      <section className="panel">
        <h2>搜索路径</h2>
        <p className="muted">
          与运行时相同的发现顺序：用户目录 → 项目目录（需 allow_project_plugins）→ 额外目录。
        </p>
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th>来源</th>
                <th>路径</th>
                <th>状态</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {view.search_paths.map((entry) => (
                <tr key={entry.path}>
                  <td className="mono strong">{entry.source_label}</td>
                  <td className="mono small">{entry.path}</td>
                  <td>
                    {entry.exists ? "存在" : "不存在"}
                    {!entry.active && <span className="badge neutral">未启用</span>}
                  </td>
                  <td className="muted">{entry.note || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <div className="filter-row memory-filters">
        <input
          type="search"
          placeholder="搜索名称、描述、路径或贡献（回车执行）…"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              void load();
            }
          }}
          aria-label="搜索插件"
        />
        <select
          value={source}
          onChange={(event) => {
            setSource(event.target.value);
            void load({ source: event.target.value });
          }}
          aria-label="按来源过滤"
        >
          <option value="">全部来源</option>
          <option value="user">用户安装</option>
          <option value="project">项目目录</option>
          <option value="extra">额外目录</option>
          <option value="invalid">无效 manifest</option>
        </select>
        <button className="btn small" onClick={() => void load()} disabled={loading}>
          搜索
        </button>
        <label className="muted">
          <input
            type="checkbox"
            checked={onlyProblems}
            onChange={(event) => setOnlyProblems(event.target.checked)}
          />{" "}
          只看有问题
        </label>
        <span className="spacer" />
        <span className="muted">
          {view.query || view.source ? `匹配 ${filtered.length} 个` : `共 ${view.plugins.length} 个插件`}
        </span>
      </div>

      {filtered.length === 0 ? (
        <section className="panel">
          {view.query || view.source || onlyProblems ? (
            <p className="empty">没有插件匹配此筛选。</p>
          ) : (
            <>
              <p className="empty">
                还没有安装任何插件。插件可以一次性带来技能、命令、agent、钩子与 MCP 服务器。
              </p>
              <p className="muted">
                在终端运行下面的命令安装，或把插件目录放到 <code>~/.iterate-harness/plugins/</code>：
              </p>
              <div className="remedy-row">
                <code className="remedy">{installCommand()}</code>
                <CopyButton text={installCommand()} label="复制命令" />
              </div>
            </>
          )}
        </section>
      ) : (
        filtered.map((row) => (
          <PluginCard key={pluginKey(row)} row={row} onRemove={setPendingRemove} />
        ))
      )}

      {pendingRemove && (
        <ConfirmDialog
          title="删除用户插件"
          confirmLabel={removing ? "删除中…" : "删除插件"}
          danger
          busy={removing}
          onCancel={() => setPendingRemove(null)}
          onConfirm={() => void confirmRemove()}
        >
          将删除 <code>{pendingRemove.path}</code>
          （{pendingRemove.name}）及其全部技能/命令/钩子文件。此操作不可撤销；项目插件不会被此操作删除。
        </ConfirmDialog>
      )}
    </>
  );
}
