// Presentation helpers for the sessions & recovery workbench (design §17.3 P26).
// Pure so headline severity, state tones, resume-mode labels, filtering and the
// copyable CLI commands are unit-tested without a DOM. A corrupt snapshot must
// never look resumable, and "no resumable session" must never look green.

import type {
  SessionProblem,
  SessionRow,
  SessionsView,
} from "./types";

export type SessionFilter = "all" | "resumable" | "issues" | "latest";

/** One-line headline: errors first, then warnings, then what can be resumed. */
export function sessionsHeadline(view: SessionsView): string {
  const errors = view.summary.error_count ?? 0;
  const warnings = view.summary.warning_count ?? 0;
  const resume = view.resume;
  const resumable = view.summary.resumable_count ?? 0;
  const state = resume.available
    ? resumeModeLabel(resume.mode)
    : "暂无可恢复内容";
  if (errors > 0) {
    return `${errors} 个错误需要处理 · ${state}`;
  }
  if (warnings > 0) {
    return `${warnings} 条警告 · ${resumable} 个可恢复会话`;
  }
  return `${resumable} 个可恢复会话 · ${state}`;
}

/** Human label for a problem severity. */
export function sessionSeverityLabel(severity: string): string {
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
export function sessionSeverityBadgeClass(severity: string): string {
  switch (severity) {
    case "error":
      return "badge severity-critical";
    case "warning":
      return "badge severity-medium";
    case "info":
      return "badge neutral";
    default:
      return "badge neutral";
  }
}

/** Sorted problems: errors before warnings before info (stable). */
export function sortedSessionProblems(
  problems: SessionProblem[],
): SessionProblem[] {
  const order: Record<string, number> = { error: 0, warning: 1, info: 2 };
  return [...problems].sort(
    (left, right) => (order[left.severity] ?? 3) - (order[right.severity] ?? 3),
  );
}

/** Human label for the preferred resume mode. */
export function resumeModeLabel(mode: string): string {
  switch (mode) {
    case "checkpoint":
      return "从检查点继续";
    case "session":
      return "恢复最近会话";
    case "none":
      return "暂无可恢复内容";
    default:
      return mode;
  }
}

/** Badge class for the resume mode (none is never green). */
export function resumeModeBadgeClass(mode: string): string {
  switch (mode) {
    case "checkpoint":
    case "session":
      return "badge green";
    default:
      return "badge neutral";
  }
}

/** Human label for the iterate checkpoint state. */
export function checkpointStateLabel(view: SessionsView): string {
  const checkpoint = view.checkpoint;
  if (!checkpoint.exists) return "未生成";
  if (checkpoint.valid) return "有效";
  return "存在但无效";
}

/** Badge class for the checkpoint state. */
export function checkpointBadgeClass(view: SessionsView): string {
  const checkpoint = view.checkpoint;
  if (!checkpoint.exists) return "badge neutral";
  if (checkpoint.valid) return "badge green";
  return "badge severity-critical";
}

/** One-line checkpoint summary (round/mode/findings or the parse error). */
export function checkpointSummary(view: SessionsView): string {
  const checkpoint = view.checkpoint;
  if (!checkpoint.exists) return "尚未写入 .iterate/checkpoint.json";
  if (!checkpoint.valid) {
    return checkpoint.error || "无法解析 checkpoint";
  }
  const parts = [
    `round ${checkpoint.round ?? "—"}`,
    `mode ${checkpoint.mode || "—"}`,
    `findings ${checkpoint.total_findings ?? "—"}`,
  ];
  if (checkpoint.converged != null) {
    parts.push(checkpoint.converged ? "已收敛" : "未收敛");
  }
  if (checkpoint.timestamp_iso) {
    parts.push(checkpoint.timestamp_iso.slice(0, 19).replace("T", " "));
  }
  return parts.join(" · ");
}

/** Human label for one session row's state. */
export function sessionStateLabel(row: SessionRow): string {
  if (row.corrupt) return "损坏";
  if (row.resumable) return "可恢复";
  if (row.issues.length > 0) return "有警告";
  return "不可恢复";
}

/** Badge class for one session row's state. */
export function sessionStateBadgeClass(row: SessionRow): string {
  if (row.corrupt) return "badge severity-critical";
  if (row.resumable) return "badge green";
  if (row.issues.length > 0) return "badge amber";
  return "badge neutral";
}

/** Format a Unix epoch as deterministic UTC (empty string when invalid). */
export function formatEpoch(epoch: number | null | undefined): string {
  if (epoch == null || !Number.isFinite(epoch) || epoch <= 0) return "unknown";
  const date = new Date(epoch * 1000);
  if (Number.isNaN(date.getTime())) return "unknown";
  return `${date.toISOString().slice(0, 19).replace("T", " ")} UTC`;
}

/** Format a byte count with binary units. */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

/** Sort sessions: latest first, then newest creation time, then id. */
export function sortedSessions(rows: SessionRow[]): SessionRow[] {
  return [...rows].sort((left, right) => {
    if (left.is_latest !== right.is_latest) return left.is_latest ? -1 : 1;
    const byTime = (right.created_at_epoch ?? 0) - (left.created_at_epoch ?? 0);
    if (byTime !== 0) return byTime;
    return left.session_id.localeCompare(right.session_id) ||
      left.file_name.localeCompare(right.file_name);
  });
}

/** Filter sessions by free-text query and a state filter. */
export function filterSessions(
  rows: SessionRow[],
  query: string,
  filter: SessionFilter,
): SessionRow[] {
  const needle = query.trim().toLowerCase();
  return sortedSessions(rows).filter((row) => {
    if (filter === "resumable" && !row.resumable) return false;
    if (filter === "issues" && row.issues.length === 0 && !row.corrupt) {
      return false;
    }
    if (filter === "latest" && !row.is_latest) return false;
    if (!needle) return true;
    const haystack = [
      row.session_id,
      row.summary,
      row.model,
      row.source,
      ...row.issues,
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(needle);
  });
}

/** Shell-quote one argument for the copyable CLI command. */
export function shellQuote(value: string): string {
  if (/^[A-Za-z0-9_./:@%+=,-]+$/.test(value)) return value;
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

/** Copyable command for one session row (resume when possible, else show). */
export function sessionResumeCommand(row: SessionRow): string {
  const sid = shellQuote(row.session_id);
  if (row.resumable) return `ih iterate resume --session ${sid}`;
  return `ih sessions show ${sid}`;
}

/** Copyable command to inspect one session's details. */
export function sessionShowCommand(sessionId: string): string {
  return `ih sessions show ${shellQuote(sessionId)}`;
}
