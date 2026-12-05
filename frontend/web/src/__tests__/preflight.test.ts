// Launch-preflight presentation tests (design §18.3). The project's vitest
// setup is node-only, so the decision logic lives in ../preflight and is
// tested directly rather than through a DOM render.

import { describe, expect, it } from "vitest";
import {
  formatChangedFiles,
  preflightCanStart,
  preflightStatusLabel,
  summarizePreflight,
} from "../preflight";
import type { PreflightResponse } from "../types";

function response(overrides: Partial<PreflightResponse> = {}): PreflightResponse {
  return {
    project_root: "/repo",
    generated_at: "2026-12-05T00:00:00+00:00",
    mode: "review",
    changed: false,
    ref: "HEAD",
    permission_mode: "default",
    ok: true,
    blockers: 0,
    warnings: 0,
    goal: "improve",
    rounds: 5,
    config_source: "override",
    changed_file_count: 0,
    changed_files: [],
    active_run: null,
    driver: null,
    checks: [],
    ...overrides,
  };
}

describe("preflightCanStart", () => {
  it("allows launch before a report arrives", () => {
    expect(preflightCanStart(null)).toBe(true);
  });

  it("allows launch when only warnings remain", () => {
    expect(preflightCanStart(response({ warnings: 2 }))).toBe(true);
  });

  it("blocks launch on an explicit blocker", () => {
    expect(
      preflightCanStart(
        response({
          ok: false,
          blockers: 1,
          checks: [
            {
              id: "run",
              status: "block",
              title: "已有运行中的循环",
              detail: "run-1",
            },
          ],
        }),
      ),
    ).toBe(false);
  });
});

describe("summarizePreflight", () => {
  it("reports a clean pass", () => {
    expect(summarizePreflight(response())).toEqual({
      headline: "检查通过，可以启动",
      tone: "ok",
    });
  });

  it("summarizes warnings without blocking", () => {
    const summary = summarizePreflight(response({ warnings: 2 }));
    expect(summary.tone).toBe("warn");
    expect(summary.headline).toContain("2 项提醒");
  });

  it("summarizes blockers and remaining warnings", () => {
    const summary = summarizePreflight(
      response({ ok: false, blockers: 2, warnings: 1 }),
    );
    expect(summary.tone).toBe("block");
    expect(summary.headline).toContain("2 项阻塞");
    expect(summary.headline).toContain("1 项提醒");
  });
});

describe("formatChangedFiles", () => {
  it("is empty with no files", () => {
    expect(formatChangedFiles([])).toBe("");
  });

  it("lists short sets verbatim", () => {
    expect(formatChangedFiles(["a.py", "b.py"])).toBe("a.py、b.py");
  });

  it("truncates long sets with a total", () => {
    expect(formatChangedFiles(["a", "b", "c", "d", "e"])).toBe("a、b、c 等 5 个文件");
  });
});

describe("preflightStatusLabel", () => {
  it("labels every status in Chinese", () => {
    expect(preflightStatusLabel("ok")).toBe("就绪");
    expect(preflightStatusLabel("warn")).toBe("注意");
    expect(preflightStatusLabel("block")).toBe("阻塞");
  });
});
