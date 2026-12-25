// Sessions & recovery workbench (design §17.3 P26). Saved REPL sessions and
// iterate checkpoints are the two ways to pick up interrupted work, but there
// was no single place to see which snapshots exist, which are resumable, which
// are corrupt, or which exact command resumes them. This page is the console
// projection of `ih sessions list|show|validate|export`: read-only inventory
// plus one narrowly-scoped action (removing a single snapshot after secondary
// confirmation, audited server-side).

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { ConfirmDialog } from "../components/ConfirmDialog";
import {
  checkpointBadgeClass,
  checkpointStateLabel,
  checkpointSummary,
  filterSessions,
  formatBytes,
  formatEpoch,
  resumeModeBadgeClass,
  resumeModeLabel,
  sessionResumeCommand,
  sessionSeverityBadgeClass,
  sessionSeverityLabel,
  sessionShowCommand,
  sessionStateBadgeClass,
  sessionStateLabel,
  sessionsHeadline,
  sortedSessionProblems,
  type SessionFilter,
} from "../sessions";
import { useWebUi } from "../store";
import type {
  SessionDetailView,
  SessionProblem,
  SessionRow,
  SessionsView,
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

function ProblemItem({ problem }: { problem: SessionProblem }): React.JSX.Element {
  return (
    <li>
      <span className={sessionSeverityBadgeClass(problem.severity)}>
        {sessionSeverityLabel(problem.severity)}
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

function DetailPanel({
  detail,
  loading,
  error,
  onClose,
}: {
  detail: SessionDetailView | null;
  loading: boolean;
  error: string | null;
  onClose: () => void;
}): React.JSX.Element {
  if (loading) {
    return (
      <section className="panel">
        <div className="loading-block">
          <span className="spinner" /> 加载会话详情…
        </div>
      </section>
    );
  }
  if (error) {
    return (
      <section className="panel">
        <div className="panel-head">
          <h2>会话详情</h2>
          <button className="btn small" onClick={onClose}>
            关闭
          </button>
        </div>
        <p className="error-text">读取会话详情失败：{error}</p>
      </section>
    );
  }
  if (!detail) return <></>;
  const roles = Object.entries(detail.roles).sort(([left], [right]) =>
    left.localeCompare(right),
  );
  const state = detail.iterate_state;
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>
          会话详情 <span className="mono">{detail.session_id}</span>
        </h2>
        <button className="btn small" onClick={onClose}>
          关闭
        </button>
      </div>
      <p className="muted">{detail.summary || "（无摘要）"}</p>
      <dl className="permission-facts">
        <div>
          <dt>模型</dt>
          <dd className="mono">{detail.model || "—"}</dd>
        </div>
        <div>
          <dt>创建时间</dt>
          <dd className="mono">{formatEpoch(detail.created_at_epoch)}</dd>
        </div>
        <div>
          <dt>项目目录</dt>
          <dd className="mono permission-path">{detail.cwd || "—"}</dd>
        </div>
        <div>
          <dt>消息</dt>
          <dd className="mono">
            {detail.message_count}
            {roles.length > 0
              ? `（${roles.map(([role, count]) => `${role}=${count}`).join("、")}）`
              : ""}
          </dd>
        </div>
        <div>
          <dt>工具 / 图片</dt>
          <dd className="mono">
            调用 {detail.tool_call_count} · 结果 {detail.tool_result_count} · 图片{" "}
            {detail.image_count}
          </dd>
        </div>
        <div>
          <dt>文本字符</dt>
          <dd className="mono">
            {detail.text_chars} · system_prompt {detail.system_prompt_chars}
          </dd>
        </div>
        <div>
          <dt>可恢复</dt>
          <dd>
            <span className={detail.resumable ? "badge green" : "badge amber"}>
              {detail.resumable ? "可恢复" : "不可恢复"}
            </span>
          </dd>
        </div>
        <div>
          <dt>tool_metadata</dt>
          <dd className="mono permission-path">
            {detail.tool_metadata_keys.length > 0
              ? detail.tool_metadata_keys.join(", ")
              : "（无）"}
          </dd>
        </div>
        {state.present && (
          <div>
            <dt>iterate_state</dt>
            <dd className="mono">
              round {state.round ?? "—"} · mode {state.mode || "—"} · findings{" "}
              {state.total_findings ?? "—"} · converged{" "}
              {state.converged == null ? "—" : String(state.converged)}
            </dd>
          </div>
        )}
      </dl>
      {detail.resume_command ? (
        <div className="remedy-row">
          <code className="remedy">{detail.resume_command}</code>
          <CopyButton text={detail.resume_command} label="复制恢复命令" />
        </div>
      ) : (
        <p className="warn-text small">该会话缺少 session_id，无法生成恢复命令。</p>
      )}
      <div className="remedy-row">
        <code className="remedy">{detail.show_command}</code>
        <CopyButton text={detail.show_command} label="复制查看命令" />
      </div>
      <h3>消息预览</h3>
      {detail.messages.length === 0 ? (
        <p className="empty">该会话没有可预览的消息。</p>
      ) : (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>角色</th>
                  <th>内容预览</th>
                  <th>工具 / 图片</th>
                </tr>
              </thead>
              <tbody>
                {detail.messages.map((message, index) => (
                  <tr key={index}>
                    <td className="mono">{index + 1}</td>
                    <td>
                      <span className="badge neutral mono">{message.role}</span>
                    </td>
                    <td>
                      {message.preview || <span className="muted">（空）</span>}
                    </td>
                    <td className="mono small">
                      {message.tool_calls.length > 0
                        ? message.tool_calls.join(", ")
                        : "—"}
                      {message.tool_results > 0
                        ? ` · 结果 ${message.tool_results}`
                        : ""}
                      {message.images > 0 ? ` · 图片 ${message.images}` : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {detail.preview_truncated && (
            <p className="muted small">
              仅展示前 {detail.messages.length} 条消息（共 {detail.message_count}{" "}
              条）；完整内容请用上方命令查看。
            </p>
          )}
        </>
      )}
    </section>
  );
}

export default function Sessions(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const pushToast = useWebUi((state) => state.pushToast);
  const [view, setView] = useState<SessionsView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<SessionFilter>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<SessionDetailView | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [pendingRemove, setPendingRemove] = useState<SessionRow | null>(null);
  const [removing, setRemoving] = useState(false);

  const load = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      setView(await api.sessions(projectRoot));
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      setError(message);
      pushToast("error", `读取会话与恢复状态失败：${message}`);
    } finally {
      setLoading(false);
    }
  }, [projectRoot, pushToast]);

  useEffect(() => {
    void load();
  }, [load]);

  // Clear the detail selection when the project root changes (detail ids are
  // project-scoped and must never bleed across projects).
  useEffect(() => {
    setSelectedId(null);
    setDetail(null);
    setDetailError(null);
  }, [projectRoot]);

  const openDetail = useCallback(
    async (sessionId: string): Promise<void> => {
      setSelectedId(sessionId);
      setDetail(null);
      setDetailError(null);
      setDetailLoading(true);
      try {
        setDetail(await api.sessionDetail(sessionId, projectRoot));
      } catch (caught) {
        const message = caught instanceof Error ? caught.message : String(caught);
        setDetailError(message);
      } finally {
        setDetailLoading(false);
      }
    },
    [projectRoot],
  );

  const confirmRemove = async (): Promise<void> => {
    if (!pendingRemove) return;
    setRemoving(true);
    try {
      const result = await api.removeSession(pendingRemove.session_id, projectRoot);
      pushToast("success", result.message || "已删除会话快照");
      setPendingRemove(null);
      if (selectedId === pendingRemove.session_id) {
        setSelectedId(null);
        setDetail(null);
        setDetailError(null);
      }
      await load();
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      pushToast("error", `删除会话失败：${message}`);
    } finally {
      setRemoving(false);
    }
  };

  const problems = useMemo(
    () => (view ? sortedSessionProblems(view.problems) : []),
    [view],
  );
  const rows = useMemo(
    () => (view ? filterSessions(view.sessions, query, filter) : []),
    [view, query, filter],
  );

  const header = (
    <div className="page-head">
      <div>
        <h1 className="page-title">会话与恢复</h1>
        <p className="page-sub">
          会话快照、checkpoint 与恢复入口（与 `ih sessions list` / `validate`
          同源；只读清单，不会创建会话目录或 `.iterate`）
        </p>
        {view && <p className="muted small">{sessionsHeadline(view)}</p>}
      </div>
      <div className="page-actions">
        <button className="btn" onClick={() => void load()} disabled={loading}>
          {loading ? "读取中…" : "刷新"}
        </button>
      </div>
    </div>
  );

  if (loading && !view) {
    return (
      <>
        {header}
        <div className="loading-block">
          <span className="spinner" /> 加载会话与恢复状态…
        </div>
      </>
    );
  }

  if (error && !view) {
    return (
      <>
        {header}
        <section className="panel">
          <p className="empty">读取会话与恢复状态失败：{error}</p>
          <button className="btn primary" onClick={() => void load()}>
            重试
          </button>
        </section>
      </>
    );
  }

  if (!view) return <>{header}</>;

  const summary = view.summary;
  const checkpoint = view.checkpoint;
  const resume = view.resume;
  const validateCommand = "ih sessions validate --strict";
  const exportCommand = "ih sessions export --format markdown";

  return (
    <>
      {header}

      {error && <p className="empty">刷新失败（显示上次结果）：{error}</p>}

      <div className="cards">
        <div className="card">
          <div className="k">会话快照</div>
          <div className="v small mono">{summary.session_count} 个</div>
          <div className="muted card-note">
            可恢复 {summary.resumable_count} · 损坏 {summary.corrupt_count} · 消息{" "}
            {summary.total_messages}
          </div>
        </div>
        <div className="card">
          <div className="k">最近会话</div>
          <div className="v small mono">{summary.latest_session_id || "—"}</div>
          <div className="muted card-note">
            {view.sessions_dir_exists ? "会话目录已就绪" : "会话目录尚未创建"}
          </div>
        </div>
        <div className="card">
          <div className="k">检查点</div>
          <div className="v small">
            <span className={checkpointBadgeClass(view)}>
              {checkpointStateLabel(view)}
            </span>
          </div>
          <div className="muted card-note">{checkpointSummary(view)}</div>
        </div>
        <div className="card">
          <div className="k">恢复入口</div>
          <div className="v small">
            <span className={resumeModeBadgeClass(resume.mode)}>
              {resumeModeLabel(resume.mode)}
            </span>
          </div>
          <div className="muted card-note">
            {summary.interrupted
              ? "上次 iterate 运行被中断，可从检查点继续"
              : resume.available
                ? `可恢复会话 ${resume.session_id}`
                : "没有可恢复的会话或中断运行"}
          </div>
        </div>
        <div className="card">
          <div className="k">上次运行</div>
          <div className="v small mono">
            {view.last_run ? String(view.last_run.status ?? "unknown") : "无记录"}
          </div>
          <div className="muted card-note">
            {view.last_run
              ? `interrupted=${String(Boolean(view.last_run.interrupted))}`
              : "尚未发现运行记录"}
          </div>
        </div>
        <div className="card">
          <div className="k">问题</div>
          <div className="v small mono">
            {summary.error_count} 错误 / {summary.warning_count} 警告
          </div>
          <div className="muted card-note">
            {summary.problem_count === 0
              ? "会话快照与检查点正常"
              : "查看下方问题与可复制修复方法"}
          </div>
        </div>
      </div>

      <section className="panel">
        <h2>恢复入口</h2>
        <p className="muted">
          根据最近一次运行与可恢复会话给出确切命令；运行
          <code> ih iterate resume </code>前可先确认会话详情。
        </p>
        <dl className="permission-facts">
          <div>
            <dt>推荐方式</dt>
            <dd>
              <span className={resumeModeBadgeClass(resume.mode)}>
                {resumeModeLabel(resume.mode)}
              </span>
            </dd>
          </div>
          <div>
            <dt>上次运行中断</dt>
            <dd>{resume.interrupted ? "是" : "否"}</dd>
          </div>
          <div>
            <dt>可恢复会话</dt>
            <dd className="mono">{resume.session_id || "—"}</dd>
          </div>
          <div>
            <dt>Checkpoint 文件</dt>
            <dd className="mono permission-path">{checkpoint.path}</dd>
          </div>
          <div>
            <dt>会话目录</dt>
            <dd className="mono permission-path">{view.sessions_dir}</dd>
          </div>
        </dl>
        {resume.interrupted && (
          <div className="remedy-row">
            <code className="remedy">{resume.run_command}</code>
            <CopyButton text={resume.run_command} label="复制继续运行命令" />
          </div>
        )}
        {resume.session_command && (
          <div className="remedy-row">
            <code className="remedy">{resume.session_command}</code>
            <CopyButton text={resume.session_command} label="复制恢复会话命令" />
          </div>
        )}
        {resume.available && (
          <div className="remedy-row">
            <code className="remedy">{resume.latest_session_command}</code>
            <CopyButton
              text={resume.latest_session_command}
              label="复制恢复最新会话命令"
            />
          </div>
        )}
        {!resume.available && (
          <p className="empty">
            暂无可恢复内容：还没有保存的会话或中断的 iterate 运行。
          </p>
        )}
        <p className="muted small">
          提示：无参数 <code>ih iterate resume</code> 恢复 latest.json
          指向的最新会话；按 ID 恢复不受损坏的 latest.json 影响。
        </p>
      </section>

      <section className="panel">
        <h2>需要处理的问题</h2>
        <p className="muted">
          损坏的 JSON、字段结构错误、session_id
          缺失或与文件名不一致、消息结构无效、过大的快照以及无效 checkpoint
          集中在这里，每条都附可复制修复方法。
        </p>
        {problems.length === 0 ? (
          <p className="empty">没有发现会话快照或检查点问题。</p>
        ) : (
          <ul className="problem-list">
            {problems.map((problem, index) => (
              <li
                key={`${problem.section}:${problem.kind}:${problem.target}:${index}`}
              >
                <ProblemItem problem={problem} />
              </li>
            ))}
          </ul>
        )}
        <div className="remedy-row">
          <code className="remedy">{validateCommand}</code>
          <CopyButton text={validateCommand} label="复制校验命令" />
        </div>
        <div className="remedy-row">
          <code className="remedy">{exportCommand}</code>
          <CopyButton text={exportCommand} label="复制导出命令" />
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>会话快照</h2>
          <span className="muted small">
            {view.sessions.length} 个 · 显示 {rows.length} 个
          </span>
        </div>
        <div className="filter-row">
          <input
            type="search"
            value={query}
            placeholder="按会话 ID / 摘要 / 模型 / 问题搜索"
            onChange={(event) => setQuery(event.target.value)}
          />
          <select
            value={filter}
            onChange={(event) => setFilter(event.target.value as SessionFilter)}
          >
            <option value="all">全部会话</option>
            <option value="resumable">可恢复</option>
            <option value="issues">有问题</option>
            <option value="latest">最近会话</option>
          </select>
        </div>

        {view.sessions.length === 0 ? (
          <p className="empty">
            尚未保存任何会话。运行一次 <code>ih</code> 或{" "}
            <code>ih iterate</code> 后会话快照会出现在这里。
          </p>
        ) : rows.length === 0 ? (
          <p className="empty">
            当前筛选没有匹配的会话（共 {view.sessions.length} 个）。
            <button
              className="btn small"
              onClick={() => {
                setQuery("");
                setFilter("all");
              }}
            >
              清除筛选
            </button>
          </p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>会话</th>
                  <th>状态</th>
                  <th>模型 / 消息</th>
                  <th>创建时间</th>
                  <th>问题</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const command = sessionResumeCommand(row);
                  return (
                    <tr
                      key={row.file_name}
                      className={row.resumable ? "" : "row-dim"}
                    >
                      <td>
                        <strong className="mono">{row.session_id}</strong>{" "}
                        {row.is_latest && <span className="badge neutral">最近</span>}
                        <div>{row.summary || <span className="muted">（无摘要）</span>}</div>
                        <div className="muted small mono">
                          {row.source} · {row.file_name}
                        </div>
                      </td>
                      <td>
                        <span className={sessionStateBadgeClass(row)}>
                          {sessionStateLabel(row)}
                        </span>
                        {row.has_iterate_state && (
                          <div className="muted small mono">
                            round {row.iterate_state.round ?? "—"} ·{" "}
                            {row.iterate_state.mode || "—"}
                          </div>
                        )}
                      </td>
                      <td>
                        <div className="mono small">{row.model || "—"}</div>
                        <div className="muted small mono">
                          {row.message_count} 条 · {formatBytes(row.size_bytes)}
                        </div>
                      </td>
                      <td className="mono small">
                        {formatEpoch(row.created_at_epoch)}
                      </td>
                      <td>
                        {row.issues.length === 0 ? (
                          <span className="muted">—</span>
                        ) : (
                          <div className="chip-row">
                            {row.issues.map((issue) => (
                              <span
                                key={issue}
                                className="badge severity-medium mono"
                              >
                                {issue}
                              </span>
                            ))}
                          </div>
                        )}
                      </td>
                      <td>
                        <div className="chip-row">
                          <button
                            className="btn small"
                            onClick={() => void openDetail(row.session_id)}
                            disabled={detailLoading && selectedId === row.session_id}
                          >
                            {selectedId === row.session_id ? "已选中" : "详情"}
                          </button>
                          <CopyButton
                            text={command}
                            label={row.resumable ? "复制恢复命令" : "复制查看命令"}
                          />
                          <CopyButton
                            text={sessionShowCommand(row.session_id)}
                            label="复制 show"
                          />
                          <button
                            className="btn small danger"
                            onClick={() => setPendingRemove(row)}
                          >
                            删除
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <p className="muted small">
          删除只移除选中的 session-&lt;id&gt;.json（以及指向同一会话的
          latest.json），不会触碰其它快照；符号链接与非普通文件会被拒绝。
        </p>
      </section>

      {selectedId && (
        <DetailPanel
          detail={detail}
          loading={detailLoading}
          error={detailError}
          onClose={() => {
            setSelectedId(null);
            setDetail(null);
            setDetailError(null);
          }}
        />
      )}

      {pendingRemove && (
        <ConfirmDialog
          title="删除会话快照"
          confirmLabel={removing ? "删除中…" : "删除"}
          danger
          busy={removing}
          onCancel={() => setPendingRemove(null)}
          onConfirm={() => void confirmRemove()}
        >
          将删除会话 <code>{pendingRemove.session_id}</code> 的快照文件（
          <code>{pendingRemove.file_name}</code>
          {pendingRemove.is_latest ? "，以及指向它的 latest.json" : ""}
          ）。此操作不可撤销。
        </ConfirmDialog>
      )}
    </>
  );
}
