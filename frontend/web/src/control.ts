// Pure presentation helpers for the cross-process control panel
// (design §11.4.3). The panel is the console's window onto a headless run
// started in another terminal, so its labels must be unambiguous: "可控制"
// is a promise that pause/stop/nudge actually reach the run, while a lease
// held by the TUI/WebUI must say "不可控制" instead of offering dead buttons.

import type { ControlPendingCommand, ControlStatus } from "./types";

export type ControlBadgeKind = "running" | "paused" | "stopped" | "idle";

export interface ControlHeadline {
  label: string;
  kind: ControlBadgeKind;
  /** True only when this channel can act on the run. */
  controllable: boolean;
}

export function controlHeadline(status: ControlStatus | null): ControlHeadline {
  if (status?.active) {
    return { label: "运行中 · 可控制", kind: "running", controllable: true };
  }
  if (status?.leaseActive) {
    return {
      label: "运行中 · 不可控制",
      kind: "paused",
      controllable: false,
    };
  }
  if (status?.stale) {
    return { label: "残留状态", kind: "stopped", controllable: false };
  }
  return { label: "无外部运行", kind: "idle", controllable: false };
}

export function formatElapsed(epochSeconds: number | null | undefined, nowMs = Date.now()): string {
  if (typeof epochSeconds !== "number" || !Number.isFinite(epochSeconds) || epochSeconds <= 0) {
    return "—";
  }
  const seconds = Math.max(0, Math.floor(nowMs / 1000 - epochSeconds));
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时 ${minutes % 60} 分`;
  const days = Math.floor(hours / 24);
  return `${days} 天 ${hours % 24} 小时`;
}

function finiteNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function finiteInt(value: unknown): number | null {
  const parsed = finiteNumber(value);
  return parsed === null ? null : Math.trunc(parsed);
}

export function formatCheckpointSummary(
  checkpoint: Record<string, unknown> | null | undefined,
): string {
  if (!checkpoint) return "暂无 checkpoint";
  const round = finiteInt(checkpoint.round);
  const findings = finiteInt(checkpoint.total_findings);
  const input = finiteInt(checkpoint.input_tokens) ?? 0;
  const output = finiteInt(checkpoint.output_tokens) ?? 0;
  const cost = finiteNumber(checkpoint.cost_usd);
  const parts: string[] = [];
  if (round !== null) parts.push(`第 ${round} 轮`);
  if (findings !== null) parts.push(`${findings} finding`);
  parts.push(`${(input + output).toLocaleString("en-US")} tokens`);
  if (cost !== null) parts.push(`$${cost.toFixed(4)}`);
  return parts.join(" · ");
}

export function pendingCommandLabel(command: ControlPendingCommand): string {
  const content = (command.content ?? "").trim();
  const kind =
    command.kind === "nudge"
      ? "督促"
      : command.kind === "pause"
        ? "暂停"
        : command.kind === "stop"
          ? "停止"
          : command.kind || "命令";
  return content ? `${kind} — ${content}` : kind;
}

export function pendingSummary(status: ControlStatus | null): string {
  const count = status?.pendingCount ?? 0;
  if (count === 0) return "无待应用命令";
  const kinds = (status?.pending ?? []).map((command) => pendingCommandLabel(command));
  return `${count} 条待应用：${kinds.join("；")}`;
}

export function controlRound(status: ControlStatus | null): string {
  const round = finiteInt(status?.checkpoint?.round);
  return round === null ? "—" : String(round);
}
