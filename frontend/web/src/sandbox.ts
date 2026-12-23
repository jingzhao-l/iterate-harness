// Presentation helpers for the sandbox workbench (design §17.3 P24). Kept
// pure so state tone/labels, severity sorting semantics and the path-check
// command are unit-tested without a DOM: an unknown state must never look
// green, Docker ignoring domain rules must stay visible as a warning, and a
// denied path must say why.

import type {
  SandboxBackendRow,
  SandboxProblem,
  SandboxView,
} from "./types";

/** One-line headline: errors first, then warnings, then the active state. */
export function sandboxHeadline(view: SandboxView): string {
  const errors = view.summary.error_count ?? 0;
  const warnings = view.summary.warning_count ?? 0;
  if (errors > 0) {
    return `${errors} 个错误需要处理 · ${view.active.headline}`;
  }
  if (warnings > 0) {
    return `${warnings} 条警告 · ${view.active.headline}`;
  }
  return view.active.headline;
}

/** Human label for the active sandbox state. */
export function sandboxStateLabel(state: string): string {
  switch (state) {
    case "active":
      return "已生效";
    case "disabled":
      return "未启用";
    case "unavailable":
      return "不可用";
    case "unknown":
      return "未探测";
    default:
      return state;
  }
}

/** Badge class for the active sandbox state (unknown is never green). */
export function sandboxStateBadgeClass(state: string): string {
  switch (state) {
    case "active":
      return "badge green";
    case "unavailable":
      return "badge severity-critical";
    case "unknown":
      return "badge amber";
    case "disabled":
      return "badge gray";
    default:
      return "badge neutral";
  }
}

/** Availability label for one backend row (tri-state: true/false/null). */
export function backendAvailabilityLabel(row: SandboxBackendRow): string {
  if (row.available === true) return "可用";
  if (row.available === false) return "不可用";
  return "未探测";
}

/** Badge class for one backend row. */
export function backendAvailabilityBadgeClass(row: SandboxBackendRow): string {
  if (row.available === true) return "badge green";
  if (row.available === false) return "badge severity-critical";
  return "badge amber";
}

/** Label for a backend row's probing mode. */
export function backendProbeLabel(row: SandboxBackendRow): string {
  return row.probed ? "已探测" : "已跳过探测";
}

/** Human label for a problem severity. */
export function sandboxSeverityLabel(severity: string): string {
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
export function sandboxSeverityBadgeClass(severity: string): string {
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

/** Shell-quote one argument for the copyable CLI command. */
function shellQuote(value: string): string {
  if (/^[A-Za-z0-9_./:@%+=,-]+$/.test(value)) return value;
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

/** Copyable equivalent CLI command for a path-boundary check. */
export function sandboxCheckCommand(path: string, mode: string): string {
  const target = path.trim() || ".";
  return `ih sandbox check ${shellQuote(target)} --mode ${mode}`;
}

/** Sorted problems: errors before warnings before info (stable). */
export function sortedProblems(problems: SandboxProblem[]): SandboxProblem[] {
  const order: Record<string, number> = { error: 0, warning: 1, info: 2 };
  return [...problems].sort(
    (left, right) =>
      (order[left.severity] ?? 3) - (order[right.severity] ?? 3),
  );
}

/** Label for a path rule source (deny_read / allow_write / project_root...). */
export function ruleSourceLabel(source: string | null): string {
  switch (source) {
    case "project_root":
      return "项目根目录边界";
    case "allow_read":
      return "allow_read 规则";
    case "deny_read":
      return "deny_read 规则";
    case "allow_write":
      return "allow_write 规则";
    case "deny_write":
      return "deny_write 规则";
    default:
      return source ?? "无";
  }
}
