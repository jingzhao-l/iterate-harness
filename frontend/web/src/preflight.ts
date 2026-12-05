// Pure presentation helpers for the launch preflight panel (design §18.3).
// Keeping the wording/decision logic out of the component makes it testable
// in the project's node-only vitest setup (no DOM library).

import type { PreflightResponse, PreflightStatus } from "./types";

export type PreflightTone = "ok" | "warn" | "block";

const STATUS_LABELS: Record<PreflightStatus, string> = {
  ok: "就绪",
  warn: "注意",
  block: "阻塞",
};

/** Human label for one check status. */
export function preflightStatusLabel(status: PreflightStatus): string {
  return STATUS_LABELS[status] ?? status;
}

/**
 * Whether the launch button may be enabled.
 *
 * A missing report (still loading / probe failed) must not block launch: the
 * server re-validates anyway, and a flaky read-only probe should not make the
 * console unusable. Only an explicit blocker from a successful check does.
 */
export function preflightCanStart(preflight: PreflightResponse | null): boolean {
  return preflight === null || preflight.ok;
}

export interface PreflightSummary {
  headline: string;
  tone: PreflightTone;
}

/** One-line verdict shown above the check list. */
export function summarizePreflight(preflight: PreflightResponse): PreflightSummary {
  if (!preflight.ok) {
    const suffix = preflight.warnings > 0 ? `，另有 ${preflight.warnings} 项提醒` : "";
    return {
      headline: `${preflight.blockers} 项阻塞${suffix}；修复后即可启动`,
      tone: "block",
    };
  }
  if (preflight.warnings > 0) {
    return {
      headline: `${preflight.warnings} 项提醒，不影响启动`,
      tone: "warn",
    };
  }
  return { headline: "检查通过，可以启动", tone: "ok" };
}

/** Compact changed-file preview: first three names plus a total. */
export function formatChangedFiles(files: string[]): string {
  if (files.length === 0) return "";
  const shown = files.slice(0, 3).join("、");
  return files.length > 3 ? `${shown} 等 ${files.length} 个文件` : shown;
}
