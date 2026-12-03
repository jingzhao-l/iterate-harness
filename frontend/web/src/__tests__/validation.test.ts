// Trusted-validation helpers (design §17.3 P18). These tests pin the labels,
// tones, duration formatting and filtering the page relies on, so a UI edit
// cannot silently turn "rejected" into a red "failed" or drop a command from
// the filtered list.

import { describe, expect, it } from "vitest";
import {
  filterValidationCommands,
  formatDurationMs,
  outcomeLabel,
  outcomeTone,
  outputTail,
  validationCommandKey,
  validationHeadline,
  validationRunHeadline,
} from "../validation";
import type { ValidationRunView, ValidationView } from "../types";

function view(overrides: Partial<ValidationView> = {}): ValidationView {
  return {
    project_root: "/repo",
    generated_at: "2026-12-01T00:00:00+00:00",
    source: "override",
    configured: true,
    reason: "",
    commands: [
      { group: "lint", command: "ruff check src tests" },
      { group: "test", command: "pytest tests/ -q" },
    ],
    problems: [],
    ...overrides,
  };
}

function run(overrides: Partial<ValidationRunView> = {}): ValidationRunView {
  return {
    project_root: "/repo",
    command: "pytest tests/ -q",
    allowed: true,
    outcome: "passed",
    exit_code: 0,
    timed_out: false,
    duration_ms: 1234,
    stdout: "ok",
    stderr: "",
    reject_reason: null,
    truncated: false,
    ...overrides,
  };
}

describe("outcome labels and tones", () => {
  it("keeps rejected distinct from failed", () => {
    expect(outcomeLabel("rejected")).toBe("已拒绝");
    expect(outcomeLabel("failed")).toBe("失败");
    expect(outcomeTone("rejected")).toBe("neutral");
    expect(outcomeTone("failed")).toBe("bad");
  });

  it("treats timeout as a warning and pass as ok", () => {
    expect(outcomeTone("timeout")).toBe("warn");
    expect(outcomeTone("passed")).toBe("ok");
  });
});

describe("formatDurationMs", () => {
  it("uses ms, seconds and minutes at the right boundaries", () => {
    expect(formatDurationMs(0)).toBe("0 ms");
    expect(formatDurationMs(850)).toBe("850 ms");
    expect(formatDurationMs(1234)).toBe("1.2 s");
    expect(formatDurationMs(65_000)).toBe("1m 05s");
  });

  it("clamps invalid numbers instead of printing NaN", () => {
    expect(formatDurationMs(Number.NaN)).toBe("0 ms");
    expect(formatDurationMs(-5)).toBe("0 ms");
  });
});

describe("validationHeadline", () => {
  it("has a neutral empty state before loading", () => {
    expect(validationHeadline(null)).toEqual({
      label: "尚未加载",
      tone: "neutral",
      detail: "",
    });
  });

  it("puts configuration problems ahead of a healthy command count", () => {
    const headline = validationHeadline(view({ problems: ["bad entry"] }));
    expect(headline.label).toBe("1 项配置问题");
    expect(headline.tone).toBe("warn");
  });

  it("explains an empty inventory with the server reason", () => {
    const headline = validationHeadline(
      view({ configured: false, commands: [], reason: "No validation.commands configured." }),
    );
    expect(headline.tone).toBe("bad");
    expect(headline.detail).toContain("validation.commands");
  });

  it("reports the trusted command count when clean", () => {
    const headline = validationHeadline(view());
    expect(headline.label).toBe("2 条可信命令");
    expect(headline.tone).toBe("ok");
  });
});

describe("filterValidationCommands", () => {
  const commands = view().commands;

  it("returns everything for an empty query", () => {
    expect(filterValidationCommands(commands, "   ")).toHaveLength(2);
  });

  it("matches group and command text case-insensitively", () => {
    expect(filterValidationCommands(commands, "LINT")).toEqual([commands[0]]);
    expect(filterValidationCommands(commands, "pytest")).toEqual([commands[1]]);
  });

  it("returns an empty list when nothing matches", () => {
    expect(filterValidationCommands(commands, "mypy")).toEqual([]);
  });
});

describe("keys and run summaries", () => {
  it("keeps identical command strings in different groups distinct", () => {
    expect(validationCommandKey({ group: "a", command: "x" })).not.toBe(
      validationCommandKey({ group: "b", command: "x" }),
    );
  });

  it("summarizes outcome, exit code, duration and truncation", () => {
    const headline = validationRunHeadline(
      run({ outcome: "timeout", exit_code: -1, duration_ms: 120_000, truncated: true }),
    );
    expect(headline).toContain("超时");
    expect(headline).toContain("-1");
    expect(headline).toContain("2m 00s");
    expect(headline).toContain("输出已截断");
  });

  it("returns an empty summary before the first run", () => {
    expect(validationRunHeadline(null)).toBe("");
  });
});

describe("outputTail", () => {
  it("keeps the tail where failures are reported", () => {
    const text = ["one", "two", "three", "FAILED here"].join("\n");
    const tail = outputTail(text, 2);
    expect(tail).toContain("前 2 行已省略");
    expect(tail.endsWith("three\nFAILED here")).toBe(true);
  });

  it("leaves short output and non-positive caps untouched", () => {
    expect(outputTail("short", 10)).toBe("short");
    expect(outputTail("a\nb\nc", 0)).toBe("a\nb\nc");
  });
});
