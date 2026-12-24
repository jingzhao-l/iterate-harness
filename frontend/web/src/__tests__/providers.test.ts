// Provider & auth workbench presentation rules (design §17.3 P25).
// Unconfigured/unreadable auth must never look green, problem severities sort
// errors first, and copyable fix commands are shell-quoted.

import { describe, expect, it } from "vitest";
import {
  authStateBadgeClass,
  authStateLabel,
  credentialSourceLabel,
  orderedProfiles,
  profileOriginLabel,
  providerFixCommand,
  providerHeadline,
  providerSeverityBadgeClass,
  providerSeverityLabel,
  sortedProviderProblems,
} from "../providers";
import type {
  ProviderProblem,
  ProviderProfileRow,
  ProviderView,
} from "../types";

function problem(overrides: Partial<ProviderProblem> = {}): ProviderProblem {
  return {
    section: "profiles",
    kind: "api_format_invalid",
    target: "team-work",
    severity: "warning",
    detail: "api_format 无效",
    remedy: "ih provider edit team-work --api-format openai",
    ...overrides,
  };
}

function profile(
  overrides: Partial<ProviderProfileRow> = {},
): ProviderProfileRow {
  return {
    name: "claude-api",
    label: "Anthropic (Claude API)",
    origin: "builtin",
    active: false,
    valid: true,
    issues: [],
    provider: "anthropic",
    api_format: "anthropic",
    auth_source: "anthropic_api_key",
    base_url: "",
    model: "claude-sonnet-4-6",
    configured_model: "claude-sonnet-4-6",
    default_model: "claude-sonnet-4-6",
    last_model: "",
    credential_slot: "",
    credential_namespace: "anthropic",
    env_var: "ANTHROPIC_API_KEY",
    allowed_models: [],
    context_window_tokens: null,
    auto_compact_threshold_tokens: null,
    signup_url: "",
    configured: false,
    auth_state: "missing",
    credential_source: "missing",
    missing_reason: "环境变量 ANTHROPIC_API_KEY 未设置",
    remedy: "export ANTHROPIC_API_KEY=<your-key>",
    ...overrides,
  };
}

function view(overrides: Partial<ProviderView> = {}): ProviderView {
  return {
    project_root: "/repo",
    generated_at: "2026-12-24T12:00:00+00:00",
    config_dir: "/home/u/.iterate-harness",
    settings_path: "/home/u/.iterate-harness/settings.json",
    settings_exists: false,
    credentials_path: "/home/u/.iterate-harness/credentials.json",
    credentials_exists: false,
    env_overrides: [],
    active: {
      name: "claude-api",
      label: "Anthropic (Claude API)",
      valid: true,
      provider: "anthropic",
      api_format: "anthropic",
      base_url: "",
      model: "claude-sonnet-4-6",
      auth_source: "anthropic_api_key",
      configured: true,
      auth_state: "configured",
      credential_source: "env:ANTHROPIC_API_KEY",
      env_var: "ANTHROPIC_API_KEY",
      missing_reason: "",
      remedy: "",
      env_overrides: [],
    },
    profiles: [profile()],
    auth_sources: [],
    credentials: {
      path: "/home/u/.iterate-harness/credentials.json",
      exists: false,
      file_mode: "",
      permissions_ok: true,
      readable: true,
      corrupted: false,
      error: "",
      legacy_plaintext: false,
      providers: [],
      entries: [],
      undecryptable: [],
      keyring_available: false,
    },
    problems: [],
    summary: {
      profile_count: 13,
      custom_count: 0,
      override_count: 0,
      configured_count: 1,
      missing_count: 12,
      problem_count: 0,
      error_count: 0,
      warning_count: 0,
      severity: "ok",
      active_profile: "claude-api",
      active_configured: true,
      active_state: "configured",
      active_source: "env:ANTHROPIC_API_KEY",
      credentials_corrupted: false,
      env_override_count: 0,
    },
    ...overrides,
  };
}

describe("providerHeadline", () => {
  it("leads with errors and reports the active profile as unconfigured", () => {
    const base = view();
    const headline = providerHeadline({
      ...base,
      active: { ...base.active, name: "team-work", configured: false },
      summary: { ...base.summary, error_count: 2, warning_count: 3 },
    });
    expect(headline).toBe("2 个错误需要处理 · team-work 未配置凭证");
  });

  it("falls back to warnings before a healthy active profile", () => {
    const base = view();
    expect(
      providerHeadline({
        ...base,
        summary: { ...base.summary, warning_count: 3 },
      }),
    ).toBe("3 条警告 · claude-api 已就绪");
  });

  it("stays quiet when there is nothing to fix", () => {
    expect(providerHeadline(view())).toBe("claude-api 已就绪");
  });
});

describe("authStateLabel and authStateBadgeClass", () => {
  it("labels every known state", () => {
    expect(authStateLabel("configured")).toBe("已配置");
    expect(authStateLabel("missing")).toBe("缺少凭证");
    expect(authStateLabel("unreadable")).toBe("无法读取");
    expect(authStateLabel("invalid")).toBe("配置无效");
    expect(authStateLabel("other")).toBe("other");
  });

  it("never renders missing/unreadable as green", () => {
    expect(authStateBadgeClass(true, "configured")).toBe("badge green");
    expect(authStateBadgeClass(false, "configured")).toBe("badge neutral");
    expect(authStateBadgeClass(false, "missing")).toBe("badge amber");
    expect(authStateBadgeClass(false, "unreadable")).toBe("badge severity-critical");
    expect(authStateBadgeClass(false, "invalid")).toBe("badge severity-critical");
    expect(authStateBadgeClass(false, "other")).toBe("badge neutral");
  });
});

describe("profileOriginLabel", () => {
  it("explains where a merged profile came from", () => {
    expect(profileOriginLabel("builtin")).toBe("内置");
    expect(profileOriginLabel("custom")).toBe("自定义");
    expect(profileOriginLabel("override")).toBe("覆盖内置");
    expect(profileOriginLabel("legacy")).toBe("旧版导入");
    expect(profileOriginLabel("invalid")).toBe("无效");
    expect(profileOriginLabel("weird")).toBe("weird");
  });
});

describe("credentialSourceLabel", () => {
  it("describes sources without ever returning a secret", () => {
    expect(credentialSourceLabel("")).toBe("未找到凭证");
    expect(credentialSourceLabel("missing")).toBe("未找到凭证");
    expect(credentialSourceLabel("local")).toBe("本地端点（免密钥）");
    expect(credentialSourceLabel("settings")).toBe("settings.json");
    expect(credentialSourceLabel("unreadable")).toBe("凭证无法解密");
    expect(credentialSourceLabel("env:OPENAI_API_KEY")).toBe(
      "环境变量 OPENAI_API_KEY",
    );
    expect(credentialSourceLabel("file:profile:work")).toBe(
      "凭证文件 profile:work",
    );
    expect(credentialSourceLabel("keyring:anthropic")).toBe(
      "系统 keyring anthropic",
    );
    expect(credentialSourceLabel("custom-source")).toBe("custom-source");
  });
});

describe("providerSeverityLabel and providerSeverityBadgeClass", () => {
  it("maps severities to labels and badge tones", () => {
    expect(providerSeverityLabel("error")).toBe("错误");
    expect(providerSeverityLabel("warning")).toBe("警告");
    expect(providerSeverityLabel("info")).toBe("提示");
    expect(providerSeverityLabel("other")).toBe("other");
    expect(providerSeverityBadgeClass("error")).toBe("badge severity-critical");
    expect(providerSeverityBadgeClass("warning")).toBe("badge severity-medium");
    expect(providerSeverityBadgeClass("info")).toBe("badge neutral");
    expect(providerSeverityBadgeClass("other")).toBe("badge neutral");
  });
});

describe("sortedProviderProblems", () => {
  it("puts errors first, warnings next, info last and is stable", () => {
    const input = [
      problem({ kind: "info-a", severity: "info" }),
      problem({ kind: "warn-a", severity: "warning" }),
      problem({ kind: "error-a", severity: "error" }),
      problem({ kind: "unknown", severity: "other" }),
      problem({ kind: "warn-b", severity: "warning" }),
      problem({ kind: "error-b", severity: "error" }),
    ];
    const sorted = sortedProviderProblems(input);
    expect(sorted.map((item) => item.kind)).toEqual([
      "error-a",
      "error-b",
      "warn-a",
      "warn-b",
      "info-a",
      "unknown",
    ]);
    // Pure: input order is untouched.
    expect(input[0].kind).toBe("info-a");
  });
});

describe("providerFixCommand", () => {
  it("offers the api-key editor for a healthy-but-unconfigured profile", () => {
    expect(providerFixCommand(profile({ name: "team-work" }))).toBe(
      "ih provider edit team-work --api-key <your-key>",
    );
  });

  it("points at help for invalid profiles", () => {
    expect(
      providerFixCommand(profile({ name: "bad", valid: false })),
    ).toBe("ih provider edit bad --help");
    expect(
      providerFixCommand(profile({ name: "bad", auth_state: "invalid" })),
    ).toBe("ih provider edit bad --help");
  });

  it("shell-quotes names with spaces or quotes", () => {
    expect(providerFixCommand(profile({ name: "team work" }))).toBe(
      "ih provider edit 'team work' --api-key <your-key>",
    );
    expect(
      providerFixCommand(profile({ name: "team's", valid: false })),
    ).toBe("ih provider edit 'team'\\''s' --help");
  });
});

describe("orderedProfiles", () => {
  it("puts the active profile first, then custom/override/legacy, then builtins", () => {
    const input = [
      profile({ name: "zeta-builtin", origin: "builtin" }),
      profile({ name: "alpha-builtin", origin: "builtin" }),
      profile({ name: "old-custom", origin: "custom" }),
      profile({ name: "legacy-import", origin: "legacy" }),
      profile({ name: "override-one", origin: "override" }),
      profile({ name: "claude-api", origin: "builtin", active: true }),
    ];
    const ordered = orderedProfiles(input);
    expect(ordered.map((row) => row.name)).toEqual([
      "claude-api",
      "legacy-import",
      "old-custom",
      "override-one",
      "alpha-builtin",
      "zeta-builtin",
    ]);
    // Pure: input order is untouched.
    expect(input[0].name).toBe("zeta-builtin");
  });
});
