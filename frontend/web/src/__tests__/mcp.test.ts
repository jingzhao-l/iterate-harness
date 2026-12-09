// MCP server workbench helpers (design §17.3 P21). These tests pin the
// behaviour that makes the page trustworthy: state labels/counts, the combined
// status + free-text filter, the copyable CLI commands, and the merge that keeps
// an untouched server card when only one server is re-probed.

import { describe, expect, it } from "vitest";
import {
  MCP_STATUS_FILTERS,
  filterMcpServers,
  mcpCallCommand,
  mcpHeadline,
  mcpReadCommand,
  mcpStateCount,
  mcpStatusCommand,
  mcpToolSignature,
  mergeMcpServer,
} from "../mcp";
import type { McpServer, McpView } from "../types";

function server(overrides: Partial<McpServer> = {}): McpServer {
  return {
    name: "fixture",
    transport: "stdio",
    target: "python server.py",
    source: "settings",
    source_label: "settings.json",
    status: "ok",
    state: "connected",
    detail: "",
    issues: [],
    remedy: "",
    auth_configured: false,
    elapsed_ms: 120,
    tools: [
      {
        server: "fixture",
        name: "hello",
        description: "Say hello",
        required: ["name"],
        optional: [],
      },
    ],
    resources: [
      {
        server: "fixture",
        name: "Fixture Readme",
        uri: "fixture://readme",
        description: "Read me",
      },
    ],
    tool_count: 1,
    resource_count: 1,
    ...overrides,
  };
}

function view(overrides: Partial<McpView> = {}): McpView {
  const servers = overrides.servers ?? [server()];
  return {
    project_root: "/repo",
    generated_at: "2026-12-08T00:00:00+00:00",
    probe: true,
    timeout_seconds: 15,
    summary: {
      servers: servers.length,
      connected: servers.filter((row) => row.state === "connected").length,
      failed: servers.filter((row) => row.state === "failed").length,
      invalid: servers.filter((row) => row.state === "invalid").length,
      not_probed: servers.filter((row) => row.state === "not_probed").length,
      tools: servers.reduce((total, row) => total + row.tools.length, 0),
      resources: servers.reduce((total, row) => total + row.resources.length, 0),
      problems: 0,
      probed: servers.length,
      timeout_seconds: 15,
    },
    has_problems: false,
    problems: [],
    servers,
    tools: servers.flatMap((row) => row.tools),
    resources: servers.flatMap((row) => row.resources),
    ...overrides,
  };
}

describe("MCP_STATUS_FILTERS", () => {
  it("offers 全部 plus one chip per lifecycle state", () => {
    expect(MCP_STATUS_FILTERS.map((option) => option.value)).toEqual([
      "all",
      "connected",
      "failed",
      "invalid",
      "not_probed",
    ]);
  });
});

describe("filterMcpServers", () => {
  it("returns nothing before the first read", () => {
    expect(filterMcpServers(null, "all", "")).toEqual([]);
  });

  it("keeps only the selected state", () => {
    const inventory = view({
      servers: [
        server(),
        server({ name: "broken", state: "failed", tools: [], resources: [] }),
      ],
    });
    expect(filterMcpServers(inventory, "connected", "").map((row) => row.name)).toEqual([
      "fixture",
    ]);
    expect(filterMcpServers(inventory, "failed", "").map((row) => row.name)).toEqual([
      "broken",
    ]);
  });

  it("matches names, targets, tool/resource metadata, detail and issues case-insensitively", () => {
    const inventory = view({
      servers: [
        server(),
        server({
          name: "remote",
          state: "failed",
          target: "https://mcp.example.com/sse",
          detail: "HTTP 401 Unauthorized",
          issues: ["token expired"],
          tools: [],
          resources: [],
        }),
      ],
    });
    expect(filterMcpServers(inventory, "all", "HELLO").map((row) => row.name)).toEqual([
      "fixture",
    ]);
    expect(filterMcpServers(inventory, "all", "readme").map((row) => row.name)).toEqual([
      "fixture",
    ]);
    expect(filterMcpServers(inventory, "all", "example.com").map((row) => row.name)).toEqual([
      "remote",
    ]);
    expect(filterMcpServers(inventory, "all", "unauthorized").map((row) => row.name)).toEqual([
      "remote",
    ]);
    expect(filterMcpServers(inventory, "all", "token").map((row) => row.name)).toEqual([
      "remote",
    ]);
  });

  it("treats a blank query as 'show everything in this state'", () => {
    expect(filterMcpServers(view(), "connected", "   ")).toHaveLength(1);
  });
});

describe("mcpStateCount", () => {
  it("counts one state and zero before the first read", () => {
    expect(mcpStateCount(view(), "connected")).toBe(1);
    expect(mcpStateCount(view(), "failed")).toBe(0);
    expect(mcpStateCount(null, "connected")).toBe(0);
  });
});

describe("mcpHeadline", () => {
  it("says loading before the first read", () => {
    expect(mcpHeadline(null)).toMatchObject({ tone: "idle", label: "尚未读取" });
  });

  it("says nothing is configured for an empty inventory", () => {
    const headline = mcpHeadline(view({ servers: [] }));
    expect(headline.tone).toBe("idle");
    expect(headline.label).toBe("未配置 MCP 服务");
  });

  it("leads with the problem count when a server failed or is invalid", () => {
    const inventory = view({
      servers: [server(), server({ name: "broken", state: "invalid" })],
    });
    const headline = mcpHeadline(inventory);
    expect(headline.tone).toBe("warn");
    expect(headline.label).toContain("1 个服务需要处理");
  });

  it("distinguishes a static-only read from a successful probe", () => {
    expect(mcpHeadline(view({ probe: false })).label).toBe("仅静态检查");
    expect(mcpHeadline(view())).toMatchObject({ tone: "ok", label: "全部已连接" });
  });
});

describe("copyable CLI commands", () => {
  it("builds a call command with an empty argument object", () => {
    expect(mcpCallCommand("fixture", "hello")).toBe(
      "ih mcp call fixture hello --args '{}'",
    );
  });

  it("quotes names that need it and reads resources by URI", () => {
    expect(mcpCallCommand("my server", "do it")).toBe(
      "ih mcp call 'my server' 'do it' --args '{}'",
    );
    expect(mcpReadCommand("fixture", "fixture://readme")).toBe(
      "ih mcp read fixture fixture://readme",
    );
  });

  it("scopes the status command to one server only when asked", () => {
    expect(mcpStatusCommand()).toBe("ih mcp status");
    expect(mcpStatusCommand("fixture")).toBe("ih mcp status --server fixture");
  });
});

describe("mcpToolSignature", () => {
  it("renders required then optional arguments", () => {
    expect(
      mcpToolSignature({ name: "write", required: ["path"], optional: ["mode"] }),
    ).toEqual({
      signature: "write(path, [mode])",
      required: "path",
      optional: "mode",
    });
  });

  it("renders a no-argument tool without brackets", () => {
    expect(mcpToolSignature({ name: "ping", required: [], optional: [] }).signature).toBe(
      "ping()",
    );
  });
});

describe("mergeMcpServer", () => {
  it("replaces one server and keeps the rest of the inventory", () => {
    const current = view({
      servers: [
        server(),
        server({
          name: "other",
          state: "not_probed",
          tools: [],
          resources: [],
          elapsed_ms: null,
        }),
      ],
    });
    const probed = view({
      servers: [
        server({
          name: "other",
          state: "failed",
          detail: "boom",
          remedy: "fix it",
          tools: [],
          resources: [],
        }),
      ],
    });
    const merged = mergeMcpServer(current, probed);
    expect(merged.servers.map((row) => row.name)).toEqual(["fixture", "other"]);
    expect(merged.servers[1].state).toBe("failed");
    expect(merged.servers[1].remedy).toBe("fix it");
    expect(merged.summary.connected).toBe(1);
    expect(merged.summary.failed).toBe(1);
    expect(merged.summary.tools).toBe(1);
    expect(merged.summary.not_probed).toBe(0);
    expect(merged.probe).toBe(true);
  });

  it("is a no-op when the probe returned no server", () => {
    const current = view();
    expect(mergeMcpServer(current, view({ servers: [] }))).toBe(current);
  });
});
