// Presentation helpers for the provider & auth workbench (design §17.3 P25).
// Pure so the headline severity, state tones, origin/source labels and the
// copyable CLI commands are unit-tested without a DOM. An unconfigured or
// unreadable auth state must never look green, and a profile-scoped slot is
// surfaced separately from the provider-level credential.

import type {
  ProviderProblem,
  ProviderProfileRow,
  ProviderView,
} from "./types";

/** One-line headline: errors first, then warnings, then the active profile. */
export function providerHeadline(view: ProviderView): string {
  const errors = view.summary.error_count ?? 0;
  const warnings = view.summary.warning_count ?? 0;
  const active = `${view.active.name}${
    view.active.configured ? " 已就绪" : " 未配置凭证"
  }`;
  if (errors > 0) {
    return `${errors} 个错误需要处理 · ${active}`;
  }
  if (warnings > 0) {
    return `${warnings} 条警告 · ${active}`;
  }
  return active;
}

/** Human label for a profile/auth state. */
export function authStateLabel(state: string): string {
  switch (state) {
    case "configured":
      return "已配置";
    case "missing":
      return "缺少凭证";
    case "unreadable":
      return "无法读取";
    case "invalid":
      return "配置无效";
    default:
      return state;
  }
}

/** Badge class for a profile/auth state (missing/unreadable never green). */
export function authStateBadgeClass(configured: boolean, state: string): string {
  if (configured && state === "configured") return "badge green";
  if (state === "unreadable" || state === "invalid") {
    return "badge severity-critical";
  }
  if (state === "missing") return "badge amber";
  return "badge neutral";
}

/** Human label for where a profile came from. */
export function profileOriginLabel(origin: string): string {
  switch (origin) {
    case "builtin":
      return "内置";
    case "custom":
      return "自定义";
    case "override":
      return "覆盖内置";
    case "legacy":
      return "旧版导入";
    case "invalid":
      return "无效";
    default:
      return origin;
  }
}

/** Human label for a credential source (never a secret value). */
export function credentialSourceLabel(source: string): string {
  if (!source || source === "missing") return "未找到凭证";
  if (source === "local") return "本地端点（免密钥）";
  if (source === "settings") return "settings.json";
  if (source === "unreadable") return "凭证无法解密";
  if (source.startsWith("env:")) {
    return `环境变量 ${source.slice("env:".length)}`;
  }
  if (source.startsWith("file:")) {
    return `凭证文件 ${source.slice("file:".length)}`;
  }
  if (source.startsWith("keyring:")) {
    return `系统 keyring ${source.slice("keyring:".length)}`;
  }
  return source;
}

/** Human label for a problem severity. */
export function providerSeverityLabel(severity: string): string {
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
export function providerSeverityBadgeClass(severity: string): string {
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
export function sortedProviderProblems(
  problems: ProviderProblem[],
): ProviderProblem[] {
  const order: Record<string, number> = { error: 0, warning: 1, info: 2 };
  return [...problems].sort(
    (left, right) => (order[left.severity] ?? 3) - (order[right.severity] ?? 3),
  );
}

/** Shell-quote one argument for the copyable CLI command. */
function shellQuote(value: string): string {
  if (/^[A-Za-z0-9_./:@%+=,-]+$/.test(value)) return value;
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

/** Copyable command to re-enter a profile's API key / activate it. */
export function providerFixCommand(profile: ProviderProfileRow): string {
  if (profile.auth_state === "invalid" || !profile.valid) {
    return `ih provider edit ${shellQuote(profile.name)} --help`;
  }
  return `ih provider edit ${shellQuote(profile.name)} --api-key <your-key>`;
}

/** Sort profiles so the active one is first, then custom before builtins. */
export function orderedProfiles(
  profiles: ProviderProfileRow[],
): ProviderProfileRow[] {
  const rank = (row: ProviderProfileRow): number => {
    if (row.active) return 0;
    if (row.origin === "custom" || row.origin === "override" || row.origin === "legacy") {
      return 1;
    }
    return 2;
  };
  return [...profiles].sort(
    (left, right) =>
      rank(left) - rank(right) || left.name.localeCompare(right.name),
  );
}
