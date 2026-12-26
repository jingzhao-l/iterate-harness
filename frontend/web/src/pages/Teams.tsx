// Teams & Swarm collaboration workbench (design §17.3 P27). Persisted teams
// under `~/.iterate-harness/teams/<name>/` carry members, lead pointers,
// allowed paths, permission requests and teammate inboxes, but until this page
// none of that was visible outside the data directory. This is the console
// projection of `ih teams list|show|validate|export`: read-only inventory plus
// one narrowly-scoped action (removing a single team directory after secondary
// confirmation, audited server-side; running tasks block removal with 409).

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { useWebUi } from "../store";
import {
  TEAMS_VALIDATE_COMMAND,
  filterTeams,
  formatTeamBytes,
  formatTeamEpoch,
  memberStatusBadgeClass,
  memberStatusLabel,
  sortedTeamProblems,
  teamRemoveCommand,
  teamSeverityBadgeClass,
  teamSeverityLabel,
  teamShowCommand,
  teamStateBadgeClass,
  teamStateLabel,
  teamsHeadline,
  type TeamFilter,
} from "../teams";
import type {
  TeamDetailView,
  TeamInboxView,
  TeamMemberView,
  TeamPermissionRow,
  TeamProblem,
  TeamRow,
  TeamsView,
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

function ProblemItem({ problem }: { problem: TeamProblem }): React.JSX.Element {
  return (
    <li>
      <span className={teamSeverityBadgeClass(problem.severity)}>
        {teamSeverityLabel(problem.severity)}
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

function MemberRow({ member }: { member: TeamMemberView }): React.JSX.Element {
  return (
    <tr className={member.status === "active" ? "" : "row-dim"}>
      <td>
        <strong className="mono">{member.agent_id}</strong>
        {member.name && <div>{member.name}</div>}
        {member.issues.length > 0 && (
          <div className="chip-row">
            {member.issues.map((issue) => (
              <span key={issue} className="badge severity-medium mono">
                {issue}
              </span>
            ))}
          </div>
        )}
      </td>
      <td>
        <span className={memberStatusBadgeClass(member.status)}>
          {memberStatusLabel(member.status)}
        </span>
        <div className="muted small mono">{member.backend_type || "—"}</div>
      </td>
      <td className="mono small">
        {member.model || "—"}
        {member.mode ? ` · ${member.mode}` : ""}
      </td>
      <td className="mono small">
        {member.session_id || "—"}
        <div className="muted">joined {formatTeamEpoch(member.joined_at)}</div>
      </td>
      <td className="mono small">
        {member.worktree_path ? (
          <>
            <span
              className={
                member.worktree_exists ? "badge green" : "badge severity-medium"
              }
            >
              {member.worktree_exists ? "存在" : "缺失"}
            </span>
            <div className="muted">{member.worktree_path}</div>
          </>
        ) : (
          <span className="muted">—</span>
        )}
      </td>
    </tr>
  );
}

function PermissionTable({
  rows,
  empty,
}: {
  rows: TeamPermissionRow[];
  empty: string;
}): React.JSX.Element {
  if (rows.length === 0) return <p className="empty">{empty}</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>请求</th>
            <th>工具 / 发起者</th>
            <th>说明</th>
            <th>状态</th>
            <th>时间</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((item) => (
            <tr key={item.file_name || item.id}>
              <td>
                <strong className="mono">{item.id}</strong>
                <div className="muted small mono">{item.file_name}</div>
              </td>
              <td>
                <div className="mono small">{item.tool_name || "—"}</div>
                <div className="muted small mono">
                  {item.worker_name || item.worker_id || "—"}
                </div>
              </td>
              <td>
                {item.description || <span className="muted">—</span>}
                {item.feedback && (
                  <div className="muted small">反馈：{item.feedback}</div>
                )}
                {item.issues.length > 0 && (
                  <div className="chip-row">
                    {item.issues.map((issue) => (
                      <span key={issue} className="badge severity-medium mono">
                        {issue}
                      </span>
                    ))}
                  </div>
                )}
              </td>
              <td>
                <span
                  className={
                    item.status === "approved"
                      ? "badge green"
                      : item.status === "rejected"
                        ? "badge severity-critical"
                        : item.status === "pending"
                          ? "badge amber"
                          : "badge neutral"
                  }
                >
                  {item.status || "未知"}
                </span>
              </td>
              <td className="mono small">
                {formatTeamEpoch(item.created_at)}
                {item.resolved_at_iso && (
                  <div className="muted">resolved {item.resolved_at_iso}</div>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function InboxRow({ inbox }: { inbox: TeamInboxView }): React.JSX.Element {
  return (
    <tr className={inbox.unread > 0 ? "" : "row-dim"}>
      <td>
        <strong className="mono">{inbox.agent_id}</strong>
        <div className="muted small">
          {inbox.member_known ? "成员" : "未知成员"}
          {inbox.orphan ? " · 孤立" : ""}
        </div>
      </td>
      <td className="mono small">
        {inbox.unread} 未读 · {inbox.read} 已读 · {inbox.corrupt} 损坏
      </td>
      <td className="mono small">{formatTeamBytes(inbox.size_bytes)}</td>
      <td>
        {inbox.issues.length > 0 && (
          <div className="chip-row">
            {inbox.issues.map((issue) => (
              <span key={issue} className="badge severity-medium mono">
                {issue}
              </span>
            ))}
          </div>
        )}
        {inbox.unread_previews.length === 0 ? (
          <span className="muted small">—</span>
        ) : (
          <ul className="problem-list">
            {inbox.unread_previews.map((preview) => (
              <li key={preview.id}>
                <span className="badge neutral mono">{preview.message_type}</span>{" "}
                <strong className="mono">{preview.sender || "—"}</strong>
                {preview.timestamp_iso && (
                  <span className="muted small"> · {preview.timestamp_iso}</span>
                )}
                ：{preview.summary || "（空消息）"}
              </li>
            ))}
          </ul>
        )}
      </td>
    </tr>
  );
}

function DetailPanel({
  detail,
  loading,
  error,
  onClose,
}: {
  detail: TeamDetailView | null;
  loading: boolean;
  error: string | null;
  onClose: () => void;
}): React.JSX.Element {
  if (loading) {
    return (
      <section className="panel">
        <div className="loading-block">
          <span className="spinner" /> 加载团队详情…
        </div>
      </section>
    );
  }
  if (error) {
    return (
      <section className="panel">
        <div className="panel-head">
          <h2>团队详情</h2>
          <button className="btn small" onClick={onClose}>
            关闭
          </button>
        </div>
        <p className="error-text">读取团队详情失败：{error}</p>
      </section>
    );
  }
  if (!detail) return <></>;
  const team = detail.team;
  const problems = sortedTeamProblems(detail.problems);
  const lead = team.lead;
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>
          团队详情 <span className="mono">{team.name}</span>{" "}
          <span className={teamStateBadgeClass(team)}>{teamStateLabel(team)}</span>
        </h2>
        <button className="btn small" onClick={onClose}>
          关闭
        </button>
      </div>
      <p className="muted">{team.description || "（无描述）"}</p>
      <dl className="permission-facts">
        <div>
          <dt>团队目录</dt>
          <dd className="mono permission-path">{team.dir}</dd>
        </div>
        <div>
          <dt>team.json</dt>
          <dd className="mono permission-path">{team.team_file}</dd>
        </div>
        <div>
          <dt>有效性</dt>
          <dd>
            <span className={team.valid ? "badge green" : "badge amber"}>
              {team.valid ? "有效" : team.corrupt ? "损坏" : "有错误"}
            </span>
            {team.corrupt && <span className="badge severity-critical"> corrupt</span>}
          </dd>
        </div>
        <div>
          <dt>负责人</dt>
          <dd className="mono">
            {lead.agent_id || "—"}
            {lead.name ? `（${lead.name}）` : ""}
            {lead.present ? "" : " · 不在成员列表"}
          </dd>
        </div>
        <div>
          <dt>创建时间</dt>
          <dd className="mono">{formatTeamEpoch(team.created_at_epoch)}</dd>
        </div>
        <div>
          <dt>成员</dt>
          <dd className="mono">
            共 {team.member_count} · 活跃 {team.active_count} · 空闲 {team.idle_count} ·
            停止 {team.stopped_count}
          </dd>
        </div>
        <div>
          <dt>权限</dt>
          <dd className="mono">
            待审批 {team.pending_permission_count} · 已处理{" "}
            {team.resolved_permission_count} · 损坏{" "}
            {team.permissions.corrupt_count}
          </dd>
        </div>
        <div>
          <dt>收件箱</dt>
          <dd className="mono">
            未读 {team.unread_message_count} · 已读 {team.read_message_count} ·
            损坏 {team.corrupt_message_count}
          </dd>
        </div>
      </dl>

      <div className="remedy-row">
        <code className="remedy">{teamShowCommand(team.name)}</code>
        <CopyButton text={teamShowCommand(team.name)} label="复制查看命令" />
      </div>
      <div className="remedy-row">
        <code className="remedy">{teamRemoveCommand(team.name)}</code>
        <CopyButton
          text={teamRemoveCommand(team.name)}
          label="复制删除命令"
        />
      </div>

      <h3>问题（{problems.length}）</h3>
      {problems.length === 0 ? (
        <p className="empty">该团队没有发现问题。</p>
      ) : (
        <ul className="problem-list">
          {problems.map((problem, index) => (
            <li key={`${problem.section}:${problem.kind}:${problem.target}:${index}`}>
              <ProblemItem problem={problem} />
            </li>
          ))}
        </ul>
      )}

      <h3>成员（{team.members.length}）</h3>
      {team.members.length === 0 ? (
        <p className="empty">该团队没有登记成员。</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>成员</th>
                <th>状态 / 后端</th>
                <th>模型 / 模式</th>
                <th>会话 / 加入时间</th>
                <th>Worktree</th>
              </tr>
            </thead>
            <tbody>
              {team.members.map((member) => (
                <MemberRow key={member.agent_id} member={member} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h3>允许路径（{team.allowed_paths.length + team.team_allowed_paths.length}）</h3>
      {team.allowed_paths.length === 0 && team.team_allowed_paths.length === 0 ? (
        <p className="empty">该团队没有额外的允许路径。</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>路径</th>
                <th>来源 / 工具</th>
                <th>添加者</th>
                <th>添加时间</th>
              </tr>
            </thead>
            <tbody>
              {team.team_allowed_paths.map((rule, index) => (
                <tr key={`rule:${rule.path}:${index}`}>
                  <td className="mono permission-path">{rule.path}</td>
                  <td className="mono small">team · {rule.tool_name || "—"}</td>
                  <td className="mono small">{rule.added_by || "—"}</td>
                  <td className="mono small">{formatTeamEpoch(rule.added_at)}</td>
                </tr>
              ))}
              {team.allowed_paths.map((path, index) => (
                <tr key={`path:${path}:${index}`}>
                  <td className="mono permission-path">{path}</td>
                  <td className="mono small">allowed_paths</td>
                  <td className="muted">—</td>
                  <td className="muted">—</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h3>待审批权限（{team.permissions.pending.length}）</h3>
      <PermissionTable
        rows={team.permissions.pending}
        empty="没有待审批的权限请求。"
      />
      <h3>已处理权限（{team.permissions.resolved.length}）</h3>
      <PermissionTable
        rows={team.permissions.resolved}
        empty="没有已处理或损坏的权限请求。"
      />

      <h3>成员收件箱（{team.inboxes.length}）</h3>
      {team.inboxes.length === 0 ? (
        <p className="empty">该团队没有收件箱目录。</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>成员</th>
                <th>消息计数</th>
                <th>占用</th>
                <th>未读预览 / 问题</th>
              </tr>
            </thead>
            <tbody>
              {team.inboxes.map((inbox) => (
                <InboxRow key={inbox.agent_id} inbox={inbox} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {detail.commands && Object.keys(detail.commands).length > 0 && (
        <>
          <h3>命令</h3>
          {Object.entries(detail.commands).map(([key, command]) => (
            <div className="remedy-row" key={key}>
              <code className="remedy">{command}</code>
              <CopyButton text={command} label={`复制 ${key}`} />
            </div>
          ))}
        </>
      )}
    </section>
  );
}

export default function Teams(): React.JSX.Element {
  const projectRoot = useWebUi((state) => state.projectRoot);
  const pushToast = useWebUi((state) => state.pushToast);
  const [view, setView] = useState<TeamsView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<TeamFilter>("all");
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [detail, setDetail] = useState<TeamDetailView | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [pendingRemove, setPendingRemove] = useState<TeamRow | null>(null);
  const [removing, setRemoving] = useState(false);

  const load = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      setView(await api.teams(projectRoot));
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      setError(message);
      pushToast("error", `读取团队协作状态失败：${message}`);
    } finally {
      setLoading(false);
    }
  }, [projectRoot, pushToast]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    setSelectedName(null);
    setDetail(null);
    setDetailError(null);
  }, [projectRoot]);

  const openDetail = useCallback(
    async (name: string): Promise<void> => {
      setSelectedName(name);
      setDetail(null);
      setDetailError(null);
      setDetailLoading(true);
      try {
        setDetail(await api.teamDetail(name, projectRoot));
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
      const result = await api.removeTeam(pendingRemove.name, projectRoot);
      pushToast("success", result.message || "已删除团队");
      setPendingRemove(null);
      if (selectedName === pendingRemove.name) {
        setSelectedName(null);
        setDetail(null);
        setDetailError(null);
      }
      await load();
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      pushToast("error", `删除团队失败：${message}`);
    } finally {
      setRemoving(false);
    }
  };

  const problems = useMemo(
    () => (view ? sortedTeamProblems(view.problems) : []),
    [view],
  );
  const rows = useMemo(
    () => (view ? filterTeams(view.teams, query, filter) : []),
    [view, query, filter],
  );

  const header = (
    <div className="page-head">
      <div>
        <h1 className="page-title">团队协作</h1>
        <p className="page-sub">
          持久化团队、成员、权限请求与收件箱（与 `ih teams list` / `validate`
          同源；只读清单，不会创建团队目录）
        </p>
        {view && <p className="muted small">{teamsHeadline(view)}</p>}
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
          <span className="spinner" /> 加载团队协作状态…
        </div>
      </>
    );
  }

  if (error && !view) {
    return (
      <>
        {header}
        <section className="panel">
          <p className="empty">读取团队协作状态失败：{error}</p>
          <button className="btn primary" onClick={() => void load()}>
            重试
          </button>
        </section>
      </>
    );
  }

  if (!view) return <>{header}</>;

  const summary = view.summary;
  const validateCommand =
    view.commands.validate || TEAMS_VALIDATE_COMMAND;
  const exportCommand =
    view.commands.export || "ih teams export --format markdown";

  return (
    <>
      {header}

      {error && <p className="empty">刷新失败（显示上次结果）：{error}</p>}

      <div className="cards">
        <div className="card">
          <div className="k">持久化团队</div>
          <div className="v small mono">{summary.team_count} 个</div>
          <div className="muted card-note">
            有效 {summary.valid_team_count} · 损坏 {summary.corrupt_team_count}
          </div>
        </div>
        <div className="card">
          <div className="k">成员</div>
          <div className="v small mono">{summary.member_count} 名</div>
          <div className="muted card-note">
            活跃 {summary.active_count} · 空闲 {summary.idle_count} · 停止{" "}
            {summary.stopped_count}
            {summary.unknown_status_count > 0
              ? ` · 未知 ${summary.unknown_status_count}`
              : ""}
          </div>
        </div>
        <div className="card">
          <div className="k">权限请求</div>
          <div className="v small mono">
            {summary.pending_permission_count} 待审批
          </div>
          <div className="muted card-note">
            已处理 {summary.resolved_permission_count}
          </div>
        </div>
        <div className="card">
          <div className="k">收件箱</div>
          <div className="v small mono">
            {summary.unread_message_count} 条未读
          </div>
          <div className="muted card-note">
            已读 {summary.read_message_count} · 损坏 {summary.corrupt_message_count}
          </div>
        </div>
        <div className="card">
          <div className="k">问题</div>
          <div className="v small mono">
            {summary.error_count} 错误 / {summary.warning_count} 警告
          </div>
          <div className="muted card-note">
            {summary.problem_count === 0
              ? "团队数据完整"
              : "查看下方问题与可复制修复方法"}
          </div>
        </div>
        <div className="card">
          <div className="k">团队根目录</div>
          <div className="v small mono">
            {view.teams_root_exists ? "已存在" : "尚未创建"}
          </div>
          <div className="muted card-note mono">{view.teams_root}</div>
        </div>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2>需要处理的问题</h2>
          <span className="muted small">{view.problems.length} 项</span>
        </div>
        <p className="muted">
          损坏的 team.json、成员字段异常、权限请求或消息 JSON
          错误、孤立收件箱和过大的文件集中在这里，每条都附可复制修复方法。
        </p>
        {problems.length === 0 ? (
          <p className="empty">没有发现团队、权限或收件箱问题。</p>
        ) : (
          <ul className="problem-list">
            {problems.map((problem, index) => (
              <li key={`${problem.section}:${problem.kind}:${problem.target}:${index}`}>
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
          <h2>持久化团队</h2>
          <span className="muted small">
            {view.teams.length} 个 · 显示 {rows.length} 个
          </span>
        </div>
        <div className="filter-row">
          <input
            type="search"
            value={query}
            placeholder="按团队 / 描述 / 负责人 / 成员 / 问题搜索"
            onChange={(event) => setQuery(event.target.value)}
          />
          <select
            value={filter}
            onChange={(event) => setFilter(event.target.value as TeamFilter)}
          >
            <option value="all">全部团队</option>
            <option value="issues">有问题</option>
            <option value="live">有活跃成员</option>
            <option value="pending">有待审批权限</option>
          </select>
        </div>

        {view.teams.length === 0 ? (
          <p className="empty">
            尚未发现任何持久化团队。创建团队后，数据目录{" "}
            <code>{view.teams_root}</code> 下的团队会出现在这里。
          </p>
        ) : rows.length === 0 ? (
          <p className="empty">
            当前筛选没有匹配的团队（共 {view.teams.length} 个）。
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
                  <th>团队</th>
                  <th>状态</th>
                  <th>负责人 / 成员</th>
                  <th>权限 / 收件箱</th>
                  <th>创建时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.name} className={row.valid ? "" : "row-dim"}>
                    <td>
                      <strong className="mono">{row.name}</strong>
                      <div>{row.description || <span className="muted">（无描述）</span>}</div>
                      <div className="muted small mono">{row.team_file}</div>
                    </td>
                    <td>
                      <span className={teamStateBadgeClass(row)}>
                        {teamStateLabel(row)}
                      </span>
                      {row.issues.length > 0 && (
                        <div className="chip-row">
                          {row.issues.slice(0, 4).map((issue) => (
                            <span
                              key={issue}
                              className="badge severity-medium mono"
                            >
                              {issue}
                            </span>
                          ))}
                          {row.issues.length > 4 && (
                            <span className="muted small">
                              +{row.issues.length - 4}
                            </span>
                          )}
                        </div>
                      )}
                    </td>
                    <td>
                      <div className="mono small">
                        {row.lead.agent_id || "—"}
                        {row.lead.present ? "" : "（缺失）"}
                      </div>
                      <div className="muted small mono">
                        成员 {row.member_count} · 活跃 {row.active_count} · 空闲{" "}
                        {row.idle_count} · 停止 {row.stopped_count}
                      </div>
                    </td>
                    <td className="mono small">
                      待审批 {row.pending_permission_count} · 已处理{" "}
                      {row.resolved_permission_count}
                      <div className="muted">
                        未读 {row.unread_message_count} · 已读 {row.read_message_count}
                      </div>
                    </td>
                    <td className="mono small">
                      {formatTeamEpoch(row.created_at_epoch)}
                    </td>
                    <td>
                      <div className="chip-row">
                        <button
                          className="btn small"
                          onClick={() => void openDetail(row.name)}
                          disabled={detailLoading && selectedName === row.name}
                        >
                          {selectedName === row.name ? "已选中" : "详情"}
                        </button>
                        <CopyButton
                          text={teamShowCommand(row.name)}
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
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="muted small">
          删除只移除选中的 <code>~/.iterate-harness/teams/&lt;name&gt;/</code>{" "}
          目录，不会触碰其它团队或其他数据；符号链接、非目录路径以及仍有运行中任务的团队会被拒绝。
        </p>
      </section>

      {selectedName && (
        <DetailPanel
          detail={detail}
          loading={detailLoading}
          error={detailError}
          onClose={() => {
            setSelectedName(null);
            setDetail(null);
            setDetailError(null);
          }}
        />
      )}

      {pendingRemove && (
        <ConfirmDialog
          title="删除团队数据"
          confirmLabel={removing ? "删除中…" : "删除"}
          danger
          busy={removing}
          onCancel={() => setPendingRemove(null)}
          onConfirm={() => void confirmRemove()}
        >
          将删除团队 <code>{pendingRemove.name}</code> 的整个数据目录（
          <code>{pendingRemove.dir}</code>，包含 team.json、成员、权限请求与收件箱）。
          此操作不可撤销；仍有运行中任务时后端会拒绝删除。
        </ConfirmDialog>
      )}
    </>
  );
}
