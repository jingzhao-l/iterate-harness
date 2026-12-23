// Sandbox workbench presentation rules (design §17.3 P24). Problems lead the
// headline, an unknown state never looks green, Docker ignoring domain rules
// stays visible, and the copied CLI command is properly shell-quoted.

import { describe, expect, it } from "vitest";
import {
  backendAvailabilityBadgeClass,
  backendAvailabilityLabel,
  backendProbeLabel,
  ruleSourceLabel,
  sandboxCheckCommand,
  sandboxHeadline,
  sandboxSeverityBadgeClass,
  sandboxSeverityLabel,
  sandboxStateBadgeClass,
  sandboxStateLabel,
  sortedProblems,
} from "../sandbox";
import type {
  SandboxBackendRow,
  SandboxProblem,
  SandboxView,
} from "../types";

function backend(overrides: Partial<SandboxBackendRow> = {}): SandboxBackendRow {
  return {
    name: "srt",
    label: "sandbox-runtime (srt)",
    selected: true,
    supported: true,
    available: true,
    probed: true,
    reason: "可用",
    command: "/opt/bin/srt",
    remedy: "",
    install_hint: "npm install -g @anthropic-ai/sandbox-runtime",
    ...overrides,
  };
}

function problem(overrides: Partial<SandboxProblem> = {}): SandboxProblem {
  return {
    section: "backend",
    kind: "backend_unavailable",
    target: "srt",
    severity: "warning",
    detail: "已启用 sandbox-runtime (srt) 但不可用",
    remedy: "安装 srt",
    ...overrides,
  };
}

function view(overrides: Partial<SandboxView> = {}): SandboxView {
  return {
    project_root: "/repo",
    generated_at: "2026-12-23T12:00:00+00:00",
    settings_path: "/home/u/.iterate-harness/settings.json",
    settings_exists: false,
    probe: true,
    platform: {
      name: "macos",
      supports_sandbox_runtime: true,
      supports_docker_sandbox: true,
    },
    active: {
      enabled: false,
      backend: "srt",
      backend_valid: true,
      state: "disabled",
      headline: "未启用",
      fail_if_unavailable: false,
      enabled_platforms: [],
      env_overrides: [],
    },
    backends: [backend()],
    network: {
      allowed_domains: [],
      denied_domains: [],
      enforced_by: "srt",
      docker_ignores_domains: false,
    },
    filesystem: {
      project_root: "/repo",
      allow_read: [],
      deny_read: [],
      allow_write: ["."],
      deny_write: [],
    },
    docker: {
      image: "iterate_harness-sandbox:latest",
      auto_build_image: true,
      cpu_limit: 0,
      memory_limit: "",
      extra_mounts: [],
      extra_env_keys: [],
      extra_env_count: 0,
      extra_env_values_redacted: true,
      session_active: false,
      container_name: null,
    },
    problems: [],
    summary: {
      state: "disabled",
      severity: "ok",
      backend: "srt",
      backend_valid: true,
      enabled: false,
      fail_if_unavailable: false,
      probe: true,
      problem_count: 0,
      error_count: 0,
      warning_count: 0,
      available_backends: ["srt"],
      active_available: true,
    },
    ...overrides,
  };
}

describe("sandboxHeadline", () => {
  it("leads with error count when there are errors", () => {
    const base = view();
    const headline = sandboxHeadline({
      ...base,
      problems: [
        problem(),
        problem({ severity: "error", kind: "invalid_backend" }),
      ],
      summary: { ...base.summary, error_count: 1, warning_count: 1 },
    });
    expect(headline).toContain("1 个错误");
    expect(headline).toContain("未启用");
  });

  it("shows warning count without calling it an error", () => {
    const base = view();
    const headline = sandboxHeadline({
      ...base,
      problems: [problem()],
      summary: { ...base.summary, warning_count: 1 },
    });
    expect(headline).toContain("1 条警告");
    expect(headline).not.toContain("错误");
  });

  it("is just the active headline when healthy", () => {
    const base = view();
    expect(
      sandboxHeadline({
        ...base,
        active: { ...base.active, state: "active", headline: "sandbox-runtime (srt) 可用" },
      }),
    ).toBe("sandbox-runtime (srt) 可用");
  });
});

describe("state helpers", () => {
  it("labels every known state and keeps unknown values readable", () => {
    expect(sandboxStateLabel("active")).toBe("已生效");
    expect(sandboxStateLabel("disabled")).toBe("未启用");
    expect(sandboxStateLabel("unavailable")).toBe("不可用");
    expect(sandboxStateLabel("unknown")).toBe("未探测");
    expect(sandboxStateLabel("future")).toBe("future");
  });

  it("never paints unknown green", () => {
    expect(sandboxStateBadgeClass("active")).toContain("green");
    expect(sandboxStateBadgeClass("unknown")).not.toContain("green");
    expect(sandboxStateBadgeClass("unknown")).toContain("amber");
    expect(sandboxStateBadgeClass("unavailable")).toContain("critical");
    expect(sandboxStateBadgeClass("weird")).toContain("neutral");
  });
});

describe("backend helpers", () => {
  it("distinguishes available, unavailable and not-probed", () => {
    expect(backendAvailabilityLabel(backend())).toBe("可用");
    expect(backendAvailabilityLabel(backend({ available: false }))).toBe("不可用");
    expect(backendAvailabilityLabel(backend({ available: null, probed: false }))).toBe(
      "未探测",
    );
    expect(backendAvailabilityBadgeClass(backend({ available: null }))).not.toContain(
      "green",
    );
    expect(backendProbeLabel(backend())).toBe("已探测");
    expect(backendProbeLabel(backend({ probed: false }))).toBe("已跳过探测");
  });
});

describe("problem helpers", () => {
  it("maps severity labels and badges", () => {
    expect(sandboxSeverityLabel("error")).toBe("错误");
    expect(sandboxSeverityLabel("warning")).toBe("警告");
    expect(sandboxSeverityLabel("info")).toBe("提示");
    expect(sandboxSeverityLabel("custom")).toBe("custom");
    expect(sandboxSeverityBadgeClass("error")).toContain("critical");
    expect(sandboxSeverityBadgeClass("warning")).toContain("medium");
    expect(sandboxSeverityBadgeClass("info")).toContain("neutral");
  });

  it("sorts errors before warnings before unknown severities", () => {
    const sorted = sortedProblems([
      problem({ kind: "info", severity: "info" }),
      problem({ kind: "warn", severity: "warning" }),
      problem({ kind: "future", severity: "custom" }),
      problem({ kind: "err", severity: "error" }),
    ]);
    expect(sorted.map((item) => item.kind)).toEqual([
      "err",
      "warn",
      "info",
      "future",
    ]);
  });

  it("labels rule sources with a readable fallback", () => {
    expect(ruleSourceLabel("deny_write")).toBe("deny_write 规则");
    expect(ruleSourceLabel("project_root")).toBe("项目根目录边界");
    expect(ruleSourceLabel(null)).toBe("无");
    expect(ruleSourceLabel("custom_rule")).toBe("custom_rule");
  });
});

describe("sandboxCheckCommand", () => {
  it("builds a plain command for simple paths", () => {
    expect(sandboxCheckCommand("src/main.py", "read")).toBe(
      "ih sandbox check src/main.py --mode read",
    );
  });

  it("quotes spaces and single quotes", () => {
    expect(sandboxCheckCommand("my dir/file.txt", "write")).toBe(
      "ih sandbox check 'my dir/file.txt' --mode write",
    );
    expect(sandboxCheckCommand("it's.txt", "read")).toBe(
      "ih sandbox check 'it'\\''s.txt' --mode read",
    );
  });

  it("falls back to '.' for an empty path", () => {
    expect(sandboxCheckCommand("   ", "write")).toBe(
      "ih sandbox check . --mode write",
    );
  });
});
