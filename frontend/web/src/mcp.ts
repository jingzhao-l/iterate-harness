// Pure helpers for the MCP server workbench (design §17.3 P21).
//
// The page itself only renders; every judgement about "what does this state
// mean", "which servers match the filter" and "what should the operator copy"
// lives here so it can be unit-tested without a browser or a live server.

import type { McpServer, McpView } from "./types";

export type McpStatusFilter =
  | "all"
  | "connected"
  | "failed"
  | "invalid"
  | "not_probed";

export const MCP_STATUS_FILTERS: Array<{
  value: McpStatusFilter;
  label: string;
}> = [
  { value: "all", label: "全部" },
  { value: "connected", label: "已连接" },
  { value: "failed", label: "连接失败" },
  { value: "invalid", label: "配置无效" },
  { value: "not_probed", label: "未探测" },
];

export const MCP_STATE_LABELS: Record<string, string> = {
  connected: "已连接",
  failed: "连接失败",
  invalid: "配置无效",
  not_probed: "未探测",
};

export function mcpStateLabel(state: string): string {
  return MCP_STATE_LABELS[state] ?? (state || "未知");
}

/** Badge class used for one state (reuses the console's badge palette). */
export function mcpStateBadgeClass(state: string): string {
  if (state === "connected") return "badge green";
  if (state === "failed") return "badge severity-high";
  if (state === "invalid") return "badge severity-medium";
  return "badge gray";
}

export function mcpStateCount(view: McpView | null, state: string): number {
  if (!view) return 0;
  return view.servers.filter((server) => server.state === state).length;
}

function haystack(server: McpServer): string {
  return [
    server.name,
    server.transport,
    server.target,
    server.source_label || server.source,
    server.detail,
    server.remedy,
    ...server.issues,
    ...server.tools.flatMap((tool) => [
      tool.name,
      tool.description,
      ...tool.required,
      ...tool.optional,
    ]),
    ...server.resources.flatMap((resource) => [
      resource.name,
      resource.uri,
      resource.description,
    ]),
  ]
    .join(" ")
    .toLowerCase();
}

export function mcpServerMatches(
  server: McpServer,
  filter: McpStatusFilter,
  query: string,
): boolean {
  if (filter !== "all" && server.state !== filter) return false;
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return haystack(server).includes(needle);
}

export function filterMcpServers(
  view: McpView | null,
  filter: McpStatusFilter,
  query: string,
): McpServer[] {
  if (!view) return [];
  return view.servers.filter((server) => mcpServerMatches(server, filter, query));
}

export interface McpHeadline {
  tone: "ok" | "warn" | "idle";
  label: string;
  detail: string;
}

/** One-line verdict shown above the cards. */
export function mcpHeadline(view: McpView | null): McpHeadline {
  if (!view) {
    return { tone: "idle", label: "尚未读取", detail: "正在读取 MCP 配置…" };
  }
  const summary = view.summary ?? {};
  const servers = Number(summary.servers ?? view.servers.length);
  if (servers === 0) {
    return {
      tone: "idle",
      label: "未配置 MCP 服务",
      detail: "在 settings.json 的 mcp_servers 或插件的 mcp.json 中添加服务器。",
    };
  }
  const failed = Number(summary.failed ?? 0);
  const invalid = Number(summary.invalid ?? 0);
  if (failed > 0 || invalid > 0) {
    return {
      tone: "warn",
      label: `${failed + invalid} 个服务需要处理`,
      detail: `连接失败 ${failed} 个 · 配置无效 ${invalid} 个；展开卡片可复制修复方法。`,
    };
  }
  if (!view.probe) {
    return {
      tone: "idle",
      label: "仅静态检查",
      detail: "点击「探测全部」启动每个服务器一次，查看工具与资源。",
    };
  }
  const connected = Number(summary.connected ?? 0);
  if (connected === servers) {
    return {
      tone: "ok",
      label: "全部已连接",
      detail: `${connected} 个服务器可用，共发现 ${summary.tools ?? 0} 个工具、${summary.resources ?? 0} 个资源。`,
    };
  }
  return {
    tone: "idle",
    label: `${connected}/${servers} 个已连接`,
    detail: "其余服务器尚未探测。",
  };
}

/** Quote a value for a POSIX shell only when it needs it. */
function shellQuote(value: string): string {
  if (/^[A-Za-z0-9_./:@+-]+$/.test(value)) return value;
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

export function mcpCallCommand(server: string, tool: string): string {
  return `ih mcp call ${shellQuote(server)} ${shellQuote(tool)} --args '{}'`;
}

export function mcpReadCommand(server: string, uri: string): string {
  return `ih mcp read ${shellQuote(server)} ${shellQuote(uri)}`;
}

export function mcpStatusCommand(server?: string): string {
  return server ? `ih mcp status --server ${shellQuote(server)}` : "ih mcp status";
}

export interface McpToolSignature {
  signature: string;
  required: string;
  optional: string;
}

/** Render one tool's argument contract for the card. */
export function mcpToolSignature(tool: {
  name: string;
  required: string[];
  optional: string[];
}): McpToolSignature {
  const required = tool.required.join(", ");
  const optional = tool.optional.join(", ");
  const args = [required, optional ? `[${optional}]` : ""].filter(Boolean).join(", ");
  return {
    signature: `${tool.name}(${args})`,
    required,
    optional,
  };
}

/** Human label for the probe budget shown next to the button. */
export function mcpTimeoutLabel(ms: number): string {
  const seconds = Math.max(1, Math.round(ms / 1000));
  return `${seconds} 秒`;
}

/**
 * Fold a single-server probe result back into the full inventory.
 *
 * The route filters the result to the probed server, so replacing the whole
 * view would hide every other card. Only the matching server is swapped and
 * the summary is recomputed from the merged rows.
 */
export function mergeMcpServer(view: McpView, probed: McpView): McpView {
  const incoming = probed.servers[0];
  if (!incoming) return view;
  const servers = view.servers.map((server) =>
    server.name === incoming.name ? incoming : server,
  );
  const tools = servers.flatMap((server) => server.tools);
  const resources = servers.flatMap((server) => server.resources);
  const count = (state: string): number =>
    servers.filter((server) => server.state === state).length;
  const connected = count("connected");
  const failed = count("failed");
  return {
    ...view,
    probe: true,
    generated_at: probed.generated_at,
    servers,
    tools,
    resources,
    summary: {
      ...view.summary,
      servers: servers.length,
      connected,
      failed,
      invalid: count("invalid"),
      not_probed: count("not_probed"),
      tools: tools.length,
      resources: resources.length,
      probed: connected + failed,
    },
  };
}

