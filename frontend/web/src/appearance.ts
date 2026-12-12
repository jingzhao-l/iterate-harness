// Presentation helpers for the appearance & input workbench. Kept pure so the
// headline/filter/voice rules are unit-tested without a DOM: problems must
// come first, an active-but-missing theme must never look healthy, and a key
// that only one UI honours must say so instead of pretending it works
// everywhere.

import type { CSSProperties } from "react";

import type {
  AppearanceBindingRow,
  AppearanceThemeRow,
  AppearanceView,
} from "./types";

/** One-line headline with problems first, then the active appearance. */
export function appearanceHeadline(view: AppearanceView): string {
  if (view.problems.length > 0) {
    return `${view.problems.length} 个问题需要处理 · 主题 ${view.active.theme}`;
  }
  const parts = [
    `主题 ${view.active.theme}`,
    `样式 ${view.active.output_style}`,
    `${view.summary.bindings ?? 0} 个按键`,
  ];
  return parts.join(" · ");
}

/** Human label for a problem kind (fallback keeps future kinds readable). */
export function problemLabel(kind: string): string {
  switch (kind) {
    case "theme_json":
      return "主题 JSON 损坏";
    case "theme_schema":
      return "主题字段不合法";
    case "theme_name":
      return "主题缺少名称";
    case "theme_name_mismatch":
      return "文件名与主题名不一致";
    case "theme_duplicate":
      return "主题名重复";
    case "themes_dir":
      return "主题目录异常";
    case "active_theme_missing":
      return "当前主题不存在";
    case "style_unreadable":
      return "样式文件不可读";
    case "style_empty":
      return "样式文件为空";
    case "style_override":
      return "自定义样式覆盖内置样式";
    case "styles_dir":
      return "样式目录异常";
    case "active_style_missing":
      return "当前输出样式不存在";
    case "keybindings_file":
      return "按键配置不是普通文件";
    case "keybindings_io":
      return "按键配置不可读";
    case "keybindings_json":
      return "按键配置 JSON 损坏";
    case "keybinding_key":
      return "按键格式不合法";
    case "keybinding_action":
      return "按键动作未知";
    case "keybinding_reserved":
      return "按键被界面保留";
    case "voice_unavailable":
      return "语音模式不可用";
    case "settings_file":
      return "设置路径异常";
    case "settings_json":
      return "设置文件损坏";
    default:
      return kind;
  }
}

/** Keys for one action, or a stable placeholder. */
export function bindingKeys(row: AppearanceBindingRow): string {
  return row.keys.length > 0 ? row.keys.join(" / ") : "未绑定";
}

/** Which UIs honour an action (``textual`` is the legacy TUI). */
export function surfaceLabel(surfaces: string[]): string {
  const labels: Record<string, string> = {
    react: "React 终端",
    textual: "Textual 终端",
  };
  if (surfaces.length === 0) return "无界面";
  return surfaces.map((surface) => labels[surface] ?? surface).join(" / ");
}

/** Filter actions by id, label, description or bound key. */
export function visibleActions(
  view: AppearanceView,
  query: string,
): AppearanceBindingRow[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return view.keybindings.actions;
  return view.keybindings.actions.filter((row) =>
    [
      row.id,
      row.label,
      row.description,
      ...row.keys,
    ].some((field) => field.toLowerCase().includes(needle)),
  );
}

/** Inline swatch preview for a theme card. */
export function themePreviewStyle(theme: AppearanceThemeRow): CSSProperties {
  return {
    background: theme.colors.background || "transparent",
    color: theme.colors.foreground || "inherit",
    borderColor: theme.colors.primary || "var(--border)",
  };
}

/** Voice headline that distinguishes "off" from "on but broken". */
export function voiceHeadline(view: AppearanceView): string {
  if (!view.voice.enabled) {
    return view.voice.available ? "语音关闭（可用）" : "语音关闭（当前构建不可用）";
  }
  return view.voice.available ? "语音开启（可用）" : "语音开启但不可用";
}

/** Keys bound to an action id (empty when unbound). */
export function keysForAction(view: AppearanceView, action: string): string[] {
  return view.keybindings.actions.find((row) => row.id === action)?.keys ?? [];
}

/** True when the active theme/style no longer exists. */
export function activeSelectionMissing(view: AppearanceView): boolean {
  return !view.themes.active_valid || !view.output_styles.active_valid;
}
