// Skills-workbench display helpers (design §17.3). The console must not
// advertise a skill the engine cannot reach, must flag a partially shadowed
// row instead of hiding it, and must lead with a malformed SKILL.md before any
// cosmetic count. These tests pin those presentation rules.

import { describe, expect, it } from "vitest";
import {
  problemKey,
  skillFlags,
  skillKey,
  skillMatches,
  skillsHeadline,
  sourceBadgeClass,
  visibleSkills,
} from "../skills";
import type { SkillProblem, SkillRow, SkillsView } from "../types";

function row(overrides: Partial<SkillRow> = {}): SkillRow {
  return {
    name: "review",
    command_name: "review",
    display_name: "",
    aliases: [],
    description: "Review code for bugs",
    source: "bundled",
    source_label: "内置",
    layer: "bundled",
    layer_label: "内置技能包",
    path: "/skills/review/SKILL.md",
    base_dir: "/skills/review",
    user_invocable: true,
    disable_model_invocation: false,
    model: "",
    argument_hint: "",
    invocation: "/review",
    model_available: true,
    primary_available: true,
    content_chars: 20,
    content_truncated: false,
    ...overrides,
  };
}

function baseView(overrides: Partial<SkillsView> = {}): SkillsView {
  return {
    project_root: "/repo",
    generated_at: "2026-11-07T09:30:00+00:00",
    query: "",
    source: "",
    summary: {
      effective: 1,
      available: 1,
      shadowed: 0,
      matched: 1,
      problems: 0,
      warnings: 0,
      conflicts: 0,
      by_source: { bundled: 1 },
    },
    skills: [row()],
    shadowed: [],
    problems: [],
    warnings: [],
    conflicts: [],
    ...overrides,
  };
}

function problem(overrides: Partial<SkillProblem> = {}): SkillProblem {
  return {
    kind: "frontmatter",
    severity: "problem",
    name: "broken",
    path: "/skills/broken/SKILL.md",
    detail: "YAML 无法解析",
    remedy: "修正 YAML",
    ...overrides,
  };
}

describe("skillMatches", () => {
  it("matches command, name, alias and description case-insensitively", () => {
    const target = row({ aliases: ["code-check"] });
    expect(skillMatches(target, "REVIEW")).toBe(true);
    expect(skillMatches(target, "code-check")).toBe(true);
    expect(skillMatches(target, "bugs")).toBe(true);
  });

  it("treats a blank query as match-all", () => {
    expect(skillMatches(row(), "   ")).toBe(true);
  });

  it("does not match an unrelated word", () => {
    expect(skillMatches(row(), "deploy")).toBe(false);
  });
});

describe("visibleSkills", () => {
  it("hides shadowed rows by default", () => {
    const view = baseView({ shadowed: [row({ name: "old", path: "/old" })] });
    expect(visibleSkills(view, false).map((r) => r.name)).toEqual(["review"]);
  });

  it("appends shadowed rows when asked", () => {
    const view = baseView({ shadowed: [row({ name: "old", path: "/old" })] });
    expect(visibleSkills(view, true).map((r) => r.name)).toEqual(["review", "old"]);
  });
});

describe("skillFlags", () => {
  it("marks a fully shadowed row", () => {
    expect(skillFlags(row({ shadowed_by: { name: "Review" } }))).toContain("已覆盖");
  });

  it("marks a partially shadowed row as alias-only", () => {
    expect(skillFlags(row({ primary_available: false }))).toEqual(["仅别名可达"]);
  });

  it("marks model-only and manual-only rows", () => {
    expect(skillFlags(row({ model_available: false }))).toContain("仅手动");
    expect(skillFlags(row({ user_invocable: false }))).toContain("仅模型");
  });

  it("has no flags for a plain effective row", () => {
    expect(skillFlags(row())).toEqual([]);
  });
});

describe("stable keys", () => {
  it("distinguishes same-named definitions by source and path", () => {
    const bundled = row();
    const user = row({ source: "user", path: "/home/u/skills/review/SKILL.md" });
    expect(skillKey(bundled)).not.toBe(skillKey(user));
  });

  it("keys problems by kind, path and name", () => {
    expect(problemKey(problem())).toBe(
      "frontmatter:/skills/broken/SKILL.md:broken",
    );
  });
});

describe("sourceBadgeClass", () => {
  it("distinguishes plugin and user layers from bundled", () => {
    expect(sourceBadgeClass("plugin")).toBe("badge warn");
    expect(sourceBadgeClass("user")).toBe("badge ok");
    expect(sourceBadgeClass("bundled")).toBe("badge neutral");
  });
});

describe("skillsHeadline", () => {
  it("leads with malformed files before conflicts", () => {
    const view = baseView({
      summary: { ...baseView().summary, problems: 2, conflicts: 1 },
      problems: [problem()],
    });
    expect(skillsHeadline(view)).toMatchObject({ label: "需处理 2 项", tone: "warn" });
  });

  it("leads with conflicts when there are no hard problems", () => {
    const view = baseView({
      summary: { ...baseView().summary, conflicts: 1 },
    });
    expect(skillsHeadline(view)).toMatchObject({ label: "冲突 1 处", tone: "warn" });
  });

  it("sums shadowed and warning counts", () => {
    const view = baseView({
      summary: { ...baseView().summary, shadowed: 1, warnings: 2 },
    });
    expect(skillsHeadline(view)).toMatchObject({ label: "注意 3 项", tone: "warn" });
  });

  it("is ready when clean", () => {
    expect(skillsHeadline(baseView())).toMatchObject({ label: "就绪", tone: "ok" });
  });
});
