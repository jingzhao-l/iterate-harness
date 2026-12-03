// Helpers for the trusted-validation console page (design §17.3 P18).
// Kept pure and framework-free so the page and its tests share one source of
// truth for labels, tones, durations and command filtering.

import type {
  ValidationCommand,
  ValidationOutcome,
  ValidationRunView,
  ValidationView,
} from "./types";

export const OUTCOME_LABELS: Record<ValidationOutcome, string> = {
  passed: "通过",
  failed: "失败",
  timeout: "超时",
  rejected: "已拒绝",
};

export type ValidationTone = "ok" | "warn" | "bad" | "neutral";

/** Badge tone for a run outcome. Timeout is a warning, not a code failure. */
export function outcomeTone(outcome: ValidationOutcome): ValidationTone {
  switch (outcome) {
    case "passed":
      return "ok";
    case "timeout":
      return "warn";
    case "failed":
      return "bad";
    default:
      return "neutral";
  }
}

export function outcomeLabel(outcome: ValidationOutcome): string {
  return OUTCOME_LABELS[outcome] ?? "未知";
}

/** Human duration: 850 ms, 2.3 s, 1m 05s. */
export function formatDurationMs(ms: number): string {
  const safe = Number.isFinite(ms) ? Math.max(0, ms) : 0;
  if (safe < 1000) return `${Math.round(safe)} ms`;
  if (safe < 60_000) return `${(safe / 1000).toFixed(1)} s`;
  const minutes = Math.floor(safe / 60_000);
  const seconds = Math.round((safe % 60_000) / 1000);
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
}

export interface ValidationHeadline {
  label: string;
  tone: ValidationTone;
  detail: string;
}

/**
 * One-line summary for the inventory header. Configuration problems win over
 * everything else: a command missing from the list is a command the operator
 * cannot run, no matter how many other entries are healthy.
 */
export function validationHeadline(
  view: ValidationView | null,
): ValidationHeadline {
  if (!view) {
    return { label: "尚未加载", tone: "neutral", detail: "" };
  }
  if (view.problems.length > 0) {
    return {
      label: `${view.problems.length} 项配置问题`,
      tone: "warn",
      detail: "有命令无法被解析，可能永远不会出现在可信列表中。",
    };
  }
  if (!view.configured) {
    return {
      label: "未配置可信命令",
      tone: "bad",
      detail: view.reason || "在 iterate.config.yaml 的 validation.commands 中声明命令后才能运行。",
    };
  }
  return {
    label: `${view.commands.length} 条可信命令`,
    tone: "ok",
    detail: "只有以下命令可以在控制台执行。",
  };
}

/** Case-insensitive substring filter over group and command text. */
export function filterValidationCommands(
  commands: ValidationCommand[],
  query: string,
): ValidationCommand[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return commands;
  return commands.filter(
    (entry) =>
      entry.group.toLowerCase().includes(needle) ||
      entry.command.toLowerCase().includes(needle),
  );
}

/** Stable React key for a configured command. */
export function validationCommandKey(entry: ValidationCommand): string {
  return `${entry.group}\u0000${entry.command}`;
}

/** Short summary of a finished run, or "" when nothing has run yet. */
export function validationRunHeadline(run: ValidationRunView | null): string {
  if (!run) return "";
  const parts = [
    `${outcomeLabel(run.outcome)}（退出码 ${run.exit_code}）`,
    formatDurationMs(run.duration_ms),
  ];
  if (run.truncated) parts.push("输出已截断");
  return parts.join(" · ");
}

/**
 * Keep the tail of a stream, which is where build/test failures actually say
 * what went wrong. ``maxLines <= 0`` returns the text unchanged.
 */
export function outputTail(text: string, maxLines: number): string {
  if (maxLines <= 0) return text;
  const lines = text.split(/\r?\n/);
  if (lines.length <= maxLines) return text;
  return `… (前 ${lines.length - maxLines} 行已省略)\n${lines.slice(-maxLines).join("\n")}`;
}
