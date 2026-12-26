// Presentation helpers for the Teams & Swarm collaboration workbench
// (design §17.3 P27). Pure so headline severity, state tones, member statuses,
// filtering and copyable CLI commands are unit-tested without a DOM. A corrupt
// team must never look healthy, an empty team is never "正常", and deleting a
// team always carries the explicit-invocation command.

import type { TeamProblem, TeamRow, TeamsView } from "./types";

export type TeamFilter = "all" | "issues" | "live" | "pending";

/** One-line headline: errors first, then warnings, then team totals. */
export function teamsHeadline(view: TeamsView): string {
  const errors = view.summary.error_count ?? 0;
  const warnings = view.summary.warning_count ?? 0;
  if (errors > 0) {
    return `${errors} 个错误需要处理 · ${view.summary.team_count ?? 0} 个团队`;
  }
  if (warnings > 0) {
    return `${warnings} 条警告 · ${view.summary.valid_team_count ?? 0}/${view.summary.team_count ?? 0} 个团队有效`;
  }
  if ((view.summary.team_count ?? 0) === 0) {
    return "暂无持久化团队";
  }
  return `${view.summary.team_count} 个团队 · ${view.summary.member_count ?? 0} 名成员 · ${view.summary.pending_permission_count ?? 0} 个待审批权限`;
}

/** Human label for a problem severity. */
export function teamSeverityLabel(severity: string): string {
  switch (severity) {
    case "error":
      return "错误";
    case "warning":
      return "警告";
    case "info":
      return "提示";
    default:
      return severity;
  }
}

/** Badge class for a problem severity. */
export function teamSeverityBadgeClass(severity: string): string {
  switch (severity) {
    case "error":
      return "badge severity-critical";
    case "warning":
      return "badge severity-medium";
    default:
      return "badge neutral";
  }
}

/** Sorted problems: errors before warnings before info (stable). */
export function sortedTeamProblems(problems: TeamProblem[]): TeamProblem[] {
  const order: Record<string, number> = { error: 0, warning: 1, info: 2 };
  return [...problems].sort(
    (left, right) => (order[left.severity] ?? 3) - (order[right.severity] ?? 3),
  );
}

/** Human label for one team row's state (matches `_team_state_label`). */
export function teamStateLabel(row: TeamRow): string {
  if (row.corrupt) return "异常";
  if ((row.member_count ?? 0) === 0) return "空团队";
  if (row.issues.length > 0) return "有警告";
  return "正常";
}

/** Badge class for one team row's state. */
export function teamStateBadgeClass(row: TeamRow): string {
  if (row.corrupt) return "badge severity-critical";
  if ((row.member_count ?? 0) === 0) return "badge neutral";
  if (row.issues.length > 0) return "badge amber";
  return "badge green";
}

/** Human label for a member's lifecycle status. */
export function memberStatusLabel(status: string): string {
  switch (status) {
    case "active":
      return "活跃";
    case "idle":
      return "空闲";
    case "stopped":
      return "已停止";
    default:
      return status || "未知";
  }
}

/** Badge class for a member's lifecycle status. */
export function memberStatusBadgeClass(status: string): string {
  switch (status) {
    case "active":
      return "badge green";
    case "idle":
      return "badge neutral";
    case "stopped":
      return "badge neutral";
    default:
      return "badge severity-medium";
  }
}

/** Format a Unix epoch as deterministic UTC (empty string when invalid). */
export function formatTeamEpoch(epoch: number | null | undefined): string {
  if (epoch == null || !Number.isFinite(epoch) || epoch <= 0) return "unknown";
  const date = new Date(epoch * 1000);
  if (Number.isNaN(date.getTime())) return "unknown";
  return `${date.toISOString().slice(0, 19).replace("T", " ")} UTC`;
}

/** Format a byte count with binary units. */
export function formatTeamBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

/** Sort teams by name (stable, case-insensitive then exact). */
export function sortedTeams(rows: TeamRow[]): TeamRow[] {
  return [...rows].sort((left, right) => {
    const byLower = left.name.toLowerCase().localeCompare(right.name.toLowerCase());
    if (byLower !== 0) return byLower;
    return left.name.localeCompare(right.name);
  });
}

/** Filter teams by free-text query and a state filter. */
export function filterTeams(
  rows: TeamRow[],
  query: string,
  filter: TeamFilter,
): TeamRow[] {
  const needle = query.trim().toLowerCase();
  return sortedTeams(rows).filter((row) => {
    if (filter === "issues" && row.issues.length === 0 && !row.corrupt) {
      return false;
    }
    if (filter === "live" && row.active_count === 0) return false;
    if (filter === "pending" && row.pending_permission_count === 0) return false;
    if (!needle) return true;
    const haystack = [
      row.name,
      row.description,
      row.lead.agent_id,
      row.lead.name,
      ...row.members.map((member) => `${member.agent_id} ${member.name} ${member.model}`),
      ...row.issues,
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(needle);
  });
}

/** Shell-quote one argument for a copyable CLI command. */
export function shellQuote(value: string): string {
  if (/^[A-Za-z0-9_./:@%+=,-]+$/.test(value)) return value;
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

/** Copyable inspect command for one team. */
export function teamShowCommand(name: string): string {
  return `ih teams show ${shellQuote(name)}`;
}

/** Copyable removal command (always includes --yes; never implicit). */
export function teamRemoveCommand(name: string): string {
  return `ih teams remove ${shellQuote(name)} --yes`;
}

/** Copyable validation command for the whole teams root. */
export const TEAMS_VALIDATE_COMMAND = "ih teams validate --strict";
