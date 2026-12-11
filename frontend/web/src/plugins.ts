// Plugin-workbench display helpers (design §17.3 P22).
//
// The console's plugins page projects the engine's plugin discovery. These
// helpers keep presentation decisions (headline, badges, which contributions to
// show, local filtering) testable without a DOM, so the page cannot drift from
// what `ih plugins` reports.

import type { PluginContribution, PluginRow, PluginsView } from "./types";

/** Order and labels for the six contribution kinds a plugin can ship. */
export const CONTRIBUTION_KINDS: Array<{ key: string; label: string }> = [
  { key: "skills", label: "技能" },
  { key: "commands", label: "命令" },
  { key: "agents", label: "agent" },
  { key: "tools", label: "工具" },
  { key: "hooks", label: "钩子" },
  { key: "mcp_servers", label: "MCP 服务" },
];

/** A stable key for a plugin row (name can repeat across sources). */
export function pluginKey(row: PluginRow): string {
  return `${row.source}:${row.path || row.directory || row.name}`;
}

/** Client-side quick filter over one row and its contributions. */
export function pluginMatches(row: PluginRow, needle: string): boolean {
  const query = needle.trim().toLowerCase();
  if (!query) return true;
  const parts: string[] = [row.name, row.directory, row.description, row.path];
  for (const items of Object.values(row.contributions)) {
    for (const item of items) {
      parts.push(item.name, item.description, item.detail);
    }
  }
  return parts.filter(Boolean).join("\n").toLowerCase().includes(query);
}

/** Rows the page shows: everything, or only the ones with problems. */
export function visiblePlugins(view: PluginsView, onlyProblems: boolean): PluginRow[] {
  if (!onlyProblems) return view.plugins;
  return view.plugins.filter(
    (row) => row.problems.length > 0 || row.shadowed_skills.length > 0,
  );
}

/** Badge label + tone for one plugin's effective state. */
export function pluginStatus(row: PluginRow): {
  label: string;
  tone: "ok" | "warn" | "muted";
  detail: string;
} {
  if (row.load_error) {
    return { label: "无效", tone: "warn", detail: row.load_error };
  }
  if (row.enabled) {
    return { label: "已启用", tone: "ok", detail: row.enabled_reason };
  }
  if (row.source === "project") {
    return { label: "项目插件", tone: "muted", detail: row.enabled_reason };
  }
  return { label: "已停用", tone: "muted", detail: row.enabled_reason };
}

/** CSS class for a source badge (user / project / extra). */
export function pluginSourceBadgeClass(source: string): string {
  if (source === "project") return "badge warn";
  if (source === "extra") return "badge neutral";
  return "badge ok";
}

/** "技能 2 · 命令 1" — only non-empty kinds, or an explicit no-contribution note. */
export function pluginContributionSummary(row: PluginRow): string {
  const parts = CONTRIBUTION_KINDS.filter((kind) => (row.counts[kind.key] ?? 0) > 0).map(
    (kind) => `${kind.label} ${row.counts[kind.key]}`,
  );
  return parts.length > 0 ? parts.join(" · ") : "无贡献";
}

/** Non-empty contributions for the expandable detail list. */
export function contributionGroups(
  row: PluginRow,
): Array<{ key: string; label: string; items: PluginContribution[] }> {
  return CONTRIBUTION_KINDS.map((kind) => ({
    key: kind.key,
    label: kind.label,
    items: row.contributions[kind.key] ?? [],
  })).filter((group) => group.items.length > 0);
}

/** Only user-installed plugins can be removed from the console. */
export function pluginCanRemove(row: PluginRow): boolean {
  return row.installed === true;
}

/** The install command the page offers when the inventory is empty. */
export function installCommand(path = "/path/to/plugin"): string {
  return `ih plugins install ${path}`;
}

/** The headline card: the one thing the operator must know first. */
export function pluginsHeadline(view: PluginsView): {
  label: string;
  tone: "ok" | "warn";
  detail: string;
} {
  const { summary } = view;
  if (summary.problems > 0) {
    return {
      label: `需处理 ${summary.problems} 项`,
      tone: "warn",
      detail: "有插件无法加载；运行时已跳过它们，修复方法在每个插件下方",
    };
  }
  if (summary.disabled > 0 || summary.warnings > 0) {
    const disabled = summary.disabled ?? 0;
    const warnings = summary.warnings ?? 0;
    return {
      label: `注意 ${disabled + warnings} 项`,
      tone: "warn",
      detail:
        disabled > 0
          ? `${disabled} 个插件未启用${warnings > 0 ? `，${warnings} 条警告` : ""}`
          : `${warnings} 条警告（覆盖或目录问题）`,
    };
  }
  if (summary.discovered === 0) {
    return { label: "未安装插件", tone: "ok", detail: "安装后即可在运行时扩展技能、命令、agent、钩子与 MCP" };
  }
  return {
    label: "就绪",
    tone: "ok",
    detail: `${summary.enabled} 个插件已启用，未发现问题`,
  };
}
