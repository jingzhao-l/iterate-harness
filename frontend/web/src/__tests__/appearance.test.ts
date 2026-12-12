// Appearance & input workbench presentation rules (design §17.3 P23). The
// headline must lead with problems, an active-but-missing selection must never
// look healthy, a key that only one UI honours must say so, and a broken voice
// build must keep its reason visible instead of reading as "off".

import { describe, expect, it } from "vitest";
import {
  activeSelectionMissing,
  appearanceHeadline,
  bindingKeys,
  keysForAction,
  problemLabel,
  surfaceLabel,
  themePreviewStyle,
  visibleActions,
  voiceHeadline,
} from "../appearance";
import type {
  AppearanceBindingRow,
  AppearanceProblem,
  AppearanceView,
} from "../types";

function binding(overrides: Partial<AppearanceBindingRow> = {}): AppearanceBindingRow {
  return {
    id: "quit",
    label: "退出",
    description: "退出当前界面",
    keys: ["ctrl+c"],
    custom: false,
    supported_in: ["react"],
    ...overrides,
  };
}

function problem(overrides: Partial<AppearanceProblem> = {}): AppearanceProblem {
  return {
    section: "themes",
    kind: "theme_json",
    target: "broken.json",
    detail: "expecting value",
    remedy: "修正 JSON 或删除该文件",
    ...overrides,
  };
}

function view(overrides: Partial<AppearanceView> = {}): AppearanceView {
  return {
    project_root: "/repo",
    generated_at: "2026-12-11T09:00:00+00:00",
    config_dir: "/home/u/.iterate-harness",
    settings_path: "/home/u/.iterate-harness/settings.json",
    exists: true,
    active: { theme: "ocean", output_style: "concise", voice_mode: false },
    themes: {
      active: "ocean",
      active_valid: true,
      directory: "/home/u/.iterate-harness/themes",
      available: [
        {
          name: "ocean",
          source: "builtin",
          active: true,
          colors: {
            primary: "#4ea1ff",
            success: "#3fb950",
            warning: "#d29922",
            error: "#f85149",
            info: "#58a6ff",
            background: "#0d1117",
            foreground: "#e6edf3",
          },
          border_style: "round",
          compact: false,
        },
      ],
      custom_count: 0,
    },
    output_styles: {
      active: "concise",
      active_valid: true,
      directory: "/home/u/.iterate-harness/output_styles",
      available: [{ name: "concise", source: "builtin", chars: 42, active: true }],
      custom_count: 0,
    },
    keybindings: {
      path: "/home/u/.iterate-harness/keybindings.json",
      exists: true,
      malformed: false,
      overrides: {},
      bindings: { quit: "ctrl+c" },
      actions: [binding()],
      custom_count: 0,
    },
    voice: {
      enabled: false,
      available: true,
      reason: "麦克风与 STT 均可用",
      recorder: "arecord",
      provider: "whisper",
    },
    problems: [],
    summary: { bindings: 24, themes: 5, custom_themes: 0 },
    ...overrides,
  };
}

describe("appearanceHeadline", () => {
  it("leads with the problem count and active theme", () => {
    const headline = appearanceHeadline(view({ problems: [problem()] }));
    expect(headline).toContain("1 个问题");
    expect(headline).toContain("ocean");
  });

  it("summarises theme, style and bindings when healthy", () => {
    expect(appearanceHeadline(view())).toBe("主题 ocean · 样式 concise · 24 个按键");
  });
});

describe("activeSelectionMissing", () => {
  it("flags a missing theme or style", () => {
    const base = view();
    expect(activeSelectionMissing(base)).toBe(false);
    expect(
      activeSelectionMissing({
        ...base,
        themes: { ...base.themes, active_valid: false },
      }),
    ).toBe(true);
    expect(
      activeSelectionMissing({
        ...base,
        output_styles: { ...base.output_styles, active_valid: false },
      }),
    ).toBe(true);
  });
});

describe("problemLabel", () => {
  it("maps known kinds and keeps unknown ones readable", () => {
    expect(problemLabel("theme_json")).toBe("主题 JSON 损坏");
    expect(problemLabel("keybinding_action")).toBe("按键动作未知");
    expect(problemLabel("future_kind")).toBe("future_kind");
  });
});

describe("binding helpers", () => {
  it("shows a placeholder for an unbound action", () => {
    expect(bindingKeys(binding({ keys: [] }))).toBe("未绑定");
    expect(bindingKeys(binding({ keys: ["ctrl+k", "meta+k"] }))).toBe(
      "ctrl+k / meta+k",
    );
  });

  it("resolves keys for an action id", () => {
    expect(keysForAction(view(), "quit")).toEqual(["ctrl+c"]);
    expect(keysForAction(view(), "missing")).toEqual([]);
  });

  it("labels which surfaces honour an action", () => {
    expect(surfaceLabel(["react"])).toBe("React 终端");
    expect(surfaceLabel(["react", "textual"])).toBe("React 终端 / Textual 终端");
    expect(surfaceLabel([])).toBe("无界面");
    expect(surfaceLabel(["web"])).toBe("web");
  });
});

describe("visibleActions", () => {
  it("matches id, label, description and keys", () => {
    const base = view();
    expect(visibleActions(base, "")).toHaveLength(1);
    expect(visibleActions(base, "退出")).toHaveLength(1);
    expect(visibleActions(base, "ctrl+c")).toHaveLength(1);
    expect(visibleActions(base, "nope")).toHaveLength(0);
  });
});

describe("themePreviewStyle", () => {
  it("uses the theme palette with sensible fallbacks", () => {
    const theme = view().themes.available[0];
    expect(themePreviewStyle(theme)).toMatchObject({
      background: "#0d1117",
      color: "#e6edf3",
      borderColor: "#4ea1ff",
    });
    const blank = { ...theme, colors: {} };
    expect(themePreviewStyle(blank)).toMatchObject({
      background: "transparent",
      color: "inherit",
      borderColor: "var(--border)",
    });
  });
});

describe("voiceHeadline", () => {
  it("distinguishes off from on-but-unavailable", () => {
    const base = view();
    expect(voiceHeadline(base)).toBe("语音关闭（可用）");
    expect(
      voiceHeadline({
        ...base,
        voice: { ...base.voice, available: false },
      }),
    ).toBe("语音关闭（当前构建不可用）");
    expect(
      voiceHeadline({
        ...base,
        voice: { ...base.voice, enabled: true },
      }),
    ).toBe("语音开启（可用）");
    expect(
      voiceHeadline({
        ...base,
        voice: { ...base.voice, enabled: true, available: false },
      }),
    ).toBe("语音开启但不可用");
  });
});
