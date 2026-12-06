// Skills-workbench display helpers (design §17.3).
//
// The console's skills page projects the engine's effective/shadowed skill
// resolution. These helpers keep the presentation decisions (which rows to
// show, how a row is flagged, the headline, local filtering) testable without
// a DOM, and stop the page from re-deriving rules the backend already owns.

import type { SkillProblem, SkillRow, SkillsView } from "./types";

/** A stable key for a row (two definitions can share a command name). */
export function skillKey(row: SkillRow): string {
  return `${row.source}:${row.path || row.name}`;
}

/** Client-side quick filter over one row (name/command/alias/description). */
export function skillMatches(row: SkillRow, needle: string): boolean {
  const query = needle.trim().toLowerCase();
  if (!query) return true;
  const haystack = [
    row.name,
    row.command_name,
    row.display_name,
    row.description,
    ...row.aliases,
  ]
    .filter(Boolean)
    .join("\n")
    .toLowerCase();
  return haystack.includes(query);
}

/** Rows the table shows: effective skills, optionally plus shadowed ones. */
export function visibleSkills(view: SkillsView, showShadowed: boolean): SkillRow[] {
  return showShadowed ? [...view.skills, ...view.shadowed] : view.skills;
}

/** Short flags explaining how (or whether) a row can be reached. */
export function skillFlags(row: SkillRow): string[] {
  const flags: string[] = [];
  if (row.shadowed_by) flags.push("已覆盖");
  if (!row.model_available) flags.push("仅手动");
  if (!row.user_invocable) flags.push("仅模型");
  if (!row.primary_available) flags.push("仅别名可达");
  return flags;
}

/** Key for a problem row in React lists (path + kind + name). */
export function problemKey(problem: SkillProblem): string {
  return `${problem.kind}:${problem.path}:${problem.name}`;
}

/** CSS badge class for a loader source. */
export function sourceBadgeClass(source: string): string {
  if (source === "bundled") return "badge neutral";
  if (source === "plugin") return "badge warn";
  if (source === "user") return "badge ok";
  return "badge neutral";
}

/** The headline card: the one thing the operator must know first. */
export function skillsHeadline(view: SkillsView): {
  label: string;
  tone: "ok" | "warn";
  detail: string;
} {
  const { summary } = view;
  if (summary.problems > 0) {
    return {
      label: `需处理 ${summary.problems} 项`,
      tone: "warn",
      detail: "有 SKILL.md 不可读或 frontmatter 损坏；引擎会退回猜测的名称/描述",
    };
  }
  if (summary.conflicts > 0) {
    return {
      label: `冲突 ${summary.conflicts} 处`,
      tone: "warn",
      detail: "多个技能抢占同一命令名，后加载的一份生效",
    };
  }
  if (summary.shadowed > 0 || summary.warnings > 0) {
    return {
      label: `注意 ${summary.shadowed + summary.warnings} 项`,
      tone: "warn",
      detail: "有技能被完全覆盖或永远无法调用",
    };
  }
  return {
    label: "就绪",
    tone: "ok",
    detail: `${summary.effective} 个生效技能，未发现冲突或损坏`,
  };
}
