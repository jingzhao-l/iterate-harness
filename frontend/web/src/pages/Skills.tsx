// Skills workbench (design §17.3) — the console's projection of `ih skills`.
//
// Before this page the only places a skill was visible were the flat capability
// list and the REPL's `/skills` command. Neither answered the questions that
// matter when a custom skill "does not work": which definition is effective,
// which one lost a name collision, what is actually in the file, and whether a
// SKILL.md is malformed. This page is read-only: it never executes a skill.

import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { useWebUi } from "../store";
import {
  problemKey,
  skillFlags,
  skillKey,
  skillsHeadline,
  sourceBadgeClass,
  visibleSkills,
} from "../skills";
import type { SkillDetail, SkillProblem, SkillsView } from "../types";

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

function ProblemRows({ rows }: { rows: SkillProblem[] }): React.JSX.Element {
  return (
    <div className="table-wrap">
      <table className="data">
        <thead>
          <tr>
            <th>技能</th>
            <th>问题</th>
            <th>路径</th>
            <th>修复方法</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((problem) => (
            <tr key={problemKey(problem)} className="row-warn">
              <td className="mono strong">
                {problem.name}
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

export default function Skills(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const pushToast = useWebUi((state) => state.pushToast);
  const [view, setView] = useState<SkillsView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("");
  const [showShadowed, setShowShadowed] = useState(true);
  const [detail, setDetail] = useState<SkillDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const load = useCallback(
    async (opts: { query?: string; source?: string } = {}): Promise<void> => {
      setLoading(true);
      setError(null);
      try {
        setView(
          await api.skills(projectRoot, {
            query: opts.query ?? query,
            source: opts.source ?? source,
          }),
        );
      } catch (caught) {
        const message = caught instanceof Error ? caught.message : String(caught);
        setError(message);
        pushToast("error", `读取技能失败：${message}`);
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

  const runSearch = (): void => {
    void load();
  };

  const openDetail = async (name: string, includeShadowed: boolean): Promise<void> => {
    setDetailLoading(true);
    setDetail(null);
    try {
      setDetail(await api.skillDetail(name, projectRoot, includeShadowed));
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      pushToast("error", `读取技能内容失败：${message}`);
    } finally {
      setDetailLoading(false);
    }
  };

  const rows = view ? visibleSkills(view, showShadowed) : [];
  const summary = view?.summary;
  const headline = view ? skillsHeadline(view) : { label: "—", tone: "ok" as const, detail: "" };
  const header = (
    <div className="page-head">
      <div>
        <h1 className="page-title">技能</h1>
        <p className="page-sub">
          引擎实际加载的技能（与 `ih skills` 同源）——生效定义、被覆盖定义、名称冲突与文件问题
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
          <span className="spinner" /> 加载技能清单…
        </div>
      </>
    );
  }

  if (error && !view) {
    return (
      <>
        {header}
        <section className="panel">
          <p className="empty">读取技能失败：{error}</p>
          <button className="btn primary" onClick={() => void load()}>
            重试
          </button>
        </section>
      </>
    );
  }

  if (!view || !summary) return <>{header}</>;

  const bySource = summary.by_source ?? {};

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
          <div className="k">生效技能</div>
          <div className="v small mono">{summary.effective}</div>
          <div className="muted card-note">
            共加载 {summary.available} 份定义（{summary.shadowed} 份被覆盖）
          </div>
        </div>
        <div className="card">
          <div className="k">来源</div>
          <div className="v small mono">
            {Object.entries(bySource)
              .map(([key, count]) => `${key} ${count}`)
              .join(" · ") || "—"}
          </div>
          <div className="muted card-note">内置 / 用户 / 插件 / 扩展目录</div>
        </div>
        <div className="card">
          <div className="k">问题与冲突</div>
          <div className="v small mono">
            {summary.problems} / {summary.conflicts}
          </div>
          <div className="muted card-note">
            {summary.warnings} 条警告 · 问题优先于警告
          </div>
        </div>
      </div>

      {view.problems.length > 0 && (
        <section className="panel">
          <h2>需要处理（{view.problems.length}）</h2>
          <p className="muted">
            这些 SKILL.md 不可读、编码不是 UTF-8，或 frontmatter 无法解析——运行时会让技能带着猜测的名称/描述继续加载。
          </p>
          <ProblemRows rows={view.problems} />
        </section>
      )}

      {view.warnings.length > 0 && (
        <section className="panel">
          <h2>警告（{view.warnings.length}）</h2>
          <p className="muted">
            被完全覆盖、命令名不可用，或永远不会被调用的技能。它们不会报错，但也不会按预期工作。
          </p>
          <ProblemRows rows={view.warnings} />
        </section>
      )}

      {view.conflicts.length > 0 && (
        <section className="panel">
          <h2>名称冲突（{view.conflicts.length}）</h2>
          <p className="muted">
            同一个命令/名称被多份定义抢占；表格中列出的生效技能是最终胜出者。
          </p>
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th>键</th>
                  <th>生效</th>
                  <th>被覆盖</th>
                </tr>
              </thead>
              <tbody>
                {view.conflicts.map((conflict) => (
                  <tr key={`${conflict.key}:${conflict.loser.path}`}>
                    <td className="mono strong">{conflict.key}</td>
                    <td>
                      {conflict.winner.name}{" "}
                      <span className={sourceBadgeClass(conflict.winner.source)}>
                        {conflict.winner.source_label}
                      </span>
                    </td>
                    <td>
                      {conflict.loser.name}{" "}
                      <span className={sourceBadgeClass(conflict.loser.source)}>
                        {conflict.loser.source_label}
                      </span>
                      <div className="mono small muted">{conflict.loser.path}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <div className="filter-row memory-filters">
        <input
          type="search"
          placeholder="搜索名称、命令、别名或描述（回车执行）…"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              runSearch();
            }
          }}
          aria-label="搜索技能"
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
          <option value="bundled">内置</option>
          <option value="user">用户</option>
          <option value="plugin">插件</option>
          <option value="extra">扩展目录</option>
        </select>
        <button className="btn small" onClick={runSearch} disabled={loading}>
          搜索
        </button>
        <label className="muted">
          <input
            type="checkbox"
            checked={showShadowed}
            onChange={(event) => setShowShadowed(event.target.checked)}
          />{" "}
          显示被覆盖定义
        </label>
        <span className="spacer" />
        <span className="muted">
          {view.query ? `匹配 ${summary.matched} 条` : `共 ${summary.effective} 条生效`}
        </span>
      </div>

      <section className="panel">
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th>命令</th>
                <th>来源</th>
                <th>调用</th>
                <th>描述</th>
                <th>字符</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr>
                  <td colSpan={6} className="empty">
                    {view.query || view.source
                      ? "没有技能匹配此筛选。"
                      : "没有加载到任何技能——检查内置技能包是否随安装写入。"}
                  </td>
                </tr>
              )}
              {rows.map((row) => {
                const flags = skillFlags(row);
                return (
                  <tr key={skillKey(row)} className={row.shadowed_by ? "row-warn" : undefined}>
                    <td className="mono strong">
                      {row.command_name || row.name}
                      {row.display_name && row.display_name !== row.name ? (
                        <div className="muted small">{row.display_name}</div>
                      ) : null}
                    </td>
                    <td>
                      <span className={sourceBadgeClass(row.source)}>{row.source_label}</span>
                      <div className="muted small">{row.layer_label}</div>
                    </td>
                    <td className="mono small">
                      {row.invocation || "—"}
                      {flags.length > 0 && <div className="muted">{flags.join(" · ")}</div>}
                    </td>
                    <td className="memory-desc">{row.description || <span className="muted">—</span>}</td>
                    <td className="mono">{row.content_chars}</td>
                    <td className="row-actions">
                      <button
                        className="btn small"
                        type="button"
                        onClick={() => void openDetail(row.command_name || row.name, !row.shadowed_by)}
                        disabled={detailLoading}
                      >
                        内容
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {detail && (
        <section className="panel">
          <div className="page-head">
            <div>
              <h2>
                {detail.command_name || detail.name}{" "}
                <span className={sourceBadgeClass(detail.source)}>{detail.source_label}</span>
              </h2>
              <p className="muted">
                {detail.effective ? "生效定义" : "被覆盖定义（运行时不会加载）"} ·{" "}
                {detail.invocation || "无 /命令"} · {detail.content_chars} 字符
                {detail.content_truncated ? "（内容已截断显示）" : ""}
              </p>
              <p className="mono small muted">{detail.path || "—"}</p>
            </div>
            <div className="row-actions">
              <CopyButton text={detail.path} label="复制路径" />
              <CopyButton text={detail.content} label="复制内容" />
              <button className="btn small" onClick={() => setDetail(null)}>
                关闭
              </button>
            </div>
          </div>
          {detail.problems.length > 0 && (
            <p className="muted warn-text">
              {detail.problems.map((problem) => problem.detail).join("；")}
            </p>
          )}
          <pre className="memory-content mono">{detail.content}</pre>
        </section>
      )}

      {detailLoading && !detail && <p className="muted">读取技能内容…</p>}
    </>
  );
}
