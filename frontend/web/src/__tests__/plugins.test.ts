// Plugin-workbench helper tests (design §17.3 P22).
//
// These cover the presentation rules the page derives locally: headline state,
// status badges (invalid / blocked project plugin / disabled), contribution
// summaries and filtering. The backend inventory owns discovery; these tests
// keep the page from re-deriving it differently.

import { describe, expect, it } from "vitest";
import {
  contributionGroups,
  installCommand,
  pluginCanRemove,
  pluginContributionSummary,
  pluginKey,
  pluginMatches,
  pluginSourceBadgeClass,
  pluginStatus,
  pluginsHeadline,
  visiblePlugins,
} from "../plugins";
import type { PluginRow, PluginsView } from "../types";

function row(overrides: Partial<PluginRow> = {}): PluginRow {
  return {
    name: "demo",
    directory: "demo-main",
    version: "1.0.0",
    description: "Demo plugin",
    path: "~/.iterate-harness/plugins/demo-main",
    source: "user",
    source_label: "用户",
    enabled: true,
    enabled_reason: "按 manifest.enabled_by_default 启用",
    installed: true,
    manifest_path: "~/.iterate-harness/plugins/demo-main/plugin.json",
    load_error: "",
    contributions: {
      skills: [
        {
          kind: "skill",
          name: "review-extra",
          description: "Extra review checks",
          detail: "review",
          path: "s.md",
        },
      ],
      commands: [],
      agents: [],
      tools: [],
      hooks: [],
      mcp_servers: [],
    },
    counts: { skills: 1, commands: 0, agents: 0, tools: 0, hooks: 0, mcp_servers: 0 },
    problems: [],
    shadowed_skills: [],
    ...overrides,
  };
}

function view(overrides: Partial<PluginsView> = {}): PluginsView {
  return {
    project_root: "/repo",
    generated_at: "2026-12-10T00:00:00Z",
    query: "",
    source: "",
    allow_project_plugins: false,
    search_paths: [],
    summary: {
      discovered: 1,
      enabled: 1,
      disabled: 0,
      invalid: 0,
      problems: 0,
      warnings: 0,
      skills: 1,
      commands: 0,
      agents: 0,
      tools: 0,
      hooks: 0,
      mcp_servers: 0,
    },
    plugins: [row()],
    problems: [],
    warnings: [],
    notes: [],
    ...overrides,
  };
}

describe("pluginKey", () => {
  it("uses source and path so two sources cannot collide", () => {
    expect(pluginKey(row())).toBe("user:~/.iterate-harness/plugins/demo-main");
    expect(pluginKey(row({ source: "project" }))).not.toBe(pluginKey(row()));
  });

  it("falls back to directory then name when the path is empty", () => {
    expect(pluginKey(row({ path: "" }))).toBe("user:demo-main");
    expect(pluginKey(row({ path: "", directory: "" }))).toBe("user:demo");
  });
});

describe("pluginStatus", () => {
  it("marks a loaded plugin as enabled", () => {
    expect(pluginStatus(row()).label).toBe("已启用");
    expect(pluginStatus(row()).tone).toBe("ok");
  });

  it("prefers the load error over the enabled flag", () => {
    const status = pluginStatus(row({ enabled: false, load_error: "bad json" }));
    expect(status.label).toBe("无效");
    expect(status.detail).toBe("bad json");
  });

  it("labels a blocked project plugin distinctly from a disabled user plugin", () => {
    expect(pluginStatus(row({ source: "project", enabled: false })).label).toBe("项目插件");
    expect(pluginStatus(row({ enabled: false })).label).toBe("已停用");
  });
});

describe("pluginContributionSummary", () => {
  it("lists only non-empty kinds", () => {
    expect(
      pluginContributionSummary(
        row({ counts: { skills: 2, commands: 1, agents: 0, tools: 0, hooks: 0, mcp_servers: 3 } }),
      ),
    ).toBe("技能 2 · 命令 1 · MCP 服务 3");
  });

  it("says so explicitly when nothing is contributed", () => {
    expect(
      pluginContributionSummary(
        row({ counts: { skills: 0, commands: 0, agents: 0, tools: 0, hooks: 0, mcp_servers: 0 } }),
      ),
    ).toBe("无贡献");
  });
});

describe("contributionGroups", () => {
  it("returns non-empty groups in the display order", () => {
    const groups = contributionGroups(
      row({
        contributions: {
          skills: [],
          commands: [{ kind: "command", name: "demo:run", description: "", detail: "", path: "" }],
          agents: [],
          tools: [],
          hooks: [{ kind: "hook", name: "PreToolUse", description: "command", detail: "echo", path: "" }],
          mcp_servers: [],
        },
      }),
    );
    expect(groups.map((group) => group.label)).toEqual(["命令", "钩子"]);
  });
});

describe("pluginCanRemove", () => {
  it("only allows user-installed plugins", () => {
    expect(pluginCanRemove(row())).toBe(true);
    for (const source of ["project", "extra"]) {
      const projectRow = row({ source, installed: false });
      expect(pluginCanRemove(projectRow)).toBe(false);
      expect(pluginSourceBadgeClass(source)).not.toBe("badge ok");
    }
  });
});

describe("pluginMatches", () => {
  it("matches name, directory and contribution names", () => {
    expect(pluginMatches(row(), "demo")).toBe(true);
    expect(pluginMatches(row(), "demo-main")).toBe(true);
    expect(pluginMatches(row(), "review-extra")).toBe(true);
    expect(pluginMatches(row(), "absent")).toBe(false);
  });

  it("treats an empty query as everything", () => {
    expect(pluginMatches(row(), "   ")).toBe(true);
  });
});

describe("visiblePlugins", () => {
  it("can narrow to rows with problems or shadows", () => {
    const clean = row();
    const broken = row({
      name: "broken",
      problems: [
        { kind: "invalid_manifest", target: "broken", detail: "d", remedy: "r", severity: "error", path: "" },
      ],
    });
    const shadowed = row({ name: "shadow", shadowed_skills: [{ key: "review", kind: "bundled", detail: "d" }] });
    const v = view({ plugins: [clean, broken, shadowed] });
    expect(visiblePlugins(v, false)).toHaveLength(3);
    expect(visiblePlugins(v, true).map((entry) => entry.name)).toEqual(["broken", "shadow"]);
  });
});

describe("pluginsHeadline", () => {
  it("puts invalid manifests first", () => {
    const headline = pluginsHeadline(view({ summary: { ...view().summary, problems: 2 } }));
    expect(headline.label).toBe("需处理 2 项");
    expect(headline.tone).toBe("warn");
  });

  it("mentions disabled plugins as a warning state", () => {
    const headline = pluginsHeadline(
      view({ summary: { ...view().summary, enabled: 0, disabled: 1, warnings: 1 } }),
    );
    expect(headline.label).toBe("注意 2 项");
  });

  it("distinguishes an empty install from a healthy one", () => {
    const empty = pluginsHeadline(
      view({
        summary: { ...view().summary, discovered: 0, enabled: 0, skills: 0 },
        plugins: [],
      }),
    );
    expect(empty.label).toBe("未安装插件");
    expect(pluginsHeadline(view()).label).toBe("就绪");
  });
});

describe("installCommand", () => {
  it("prints a copyable install command", () => {
    expect(installCommand("/tmp/p")).toBe("ih plugins install /tmp/p");
    expect(installCommand()).toBe("ih plugins install /path/to/plugin");
  });
});
