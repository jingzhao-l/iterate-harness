// Tests for the cross-process control panel's pure helpers (src/control.ts,
// design §11.4.3). The console must never offer a control that cannot reach
// the run, so "controllable" and the fallback labels are pinned explicitly.

import { describe, expect, it } from "vitest";

import {
  controlHeadline,
  controlRound,
  formatCheckpointSummary,
  formatElapsed,
  pendingCommandLabel,
  pendingSummary,
} from "../control";
import type { ControlStatus } from "../types";

function status(overrides: Partial<ControlStatus> = {}): ControlStatus {
  return {
    project_root: "/tmp/project",
    generated_at: "2026-11-29T00:00:00+00:00",
    active: false,
    controllable: false,
    leaseActive: false,
    stale: false,
    run: null,
    lease: null,
    pending: [],
    pendingCount: 0,
    checkpoint: null,
    lastEntry: null,
    ...overrides,
  };
}

describe("controlHeadline", () => {
  it("marks a live controllable run as running and controllable", () => {
    const headline = controlHeadline(
      status({
        active: true,
        controllable: true,
        run: {
          run_id: "abc",
          pid: 42,
          role: "console",
          status: "running",
          started_at: 1,
          started_at_iso: "",
        },
      }),
    );
    expect(headline).toEqual({
      label: "运行中 · 可控制",
      kind: "running",
      controllable: true,
    });
  });

  it("does not offer controls when only the lease is held", () => {
    const headline = controlHeadline(status({ leaseActive: true }));
    expect(headline.controllable).toBe(false);
    expect(headline.label).toContain("不可控制");
  });

  it("reports a stale state without claiming a run", () => {
    const headline = controlHeadline(status({ stale: true }));
    expect(headline.controllable).toBe(false);
    expect(headline.kind).toBe("stopped");
  });

  it("treats a null status as idle", () => {
    expect(controlHeadline(null)).toEqual({
      label: "无外部运行",
      kind: "idle",
      controllable: false,
    });
  });
});

describe("formatElapsed", () => {
  const now = 1_700_000_000_000; // ms

  it("formats seconds, minutes, hours and days", () => {
    expect(formatElapsed(now / 1000 - 12, now)).toBe("12 秒");
    expect(formatElapsed(now / 1000 - 125, now)).toBe("2 分");
    expect(formatElapsed(now / 1000 - 3_900, now)).toBe("1 小时 5 分");
    expect(formatElapsed(now / 1000 - 90_000, now)).toBe("1 天 1 小时");
  });

  it("never renders a negative or invalid duration", () => {
    expect(formatElapsed(now / 1000 + 100, now)).toBe("0 秒");
    expect(formatElapsed(null, now)).toBe("—");
    expect(formatElapsed(Number.NaN, now)).toBe("—");
  });
});

describe("formatCheckpointSummary", () => {
  it("renders round, findings, tokens and cost", () => {
    expect(
      formatCheckpointSummary({
        round: 3,
        total_findings: 7,
        input_tokens: 1000,
        output_tokens: 250,
        cost_usd: 0.1234,
      }),
    ).toBe("第 3 轮 · 7 finding · 1,250 tokens · $0.1234");
  });

  it("degrades on missing or malformed fields instead of throwing", () => {
    expect(formatCheckpointSummary(null)).toBe("暂无 checkpoint");
    expect(formatCheckpointSummary({ round: "2", input_tokens: "bad" })).toBe(
      "第 2 轮 · 0 tokens",
    );
  });
});

describe("pending command labels", () => {
  it("names the kind and includes the instruction", () => {
    expect(
      pendingCommandLabel({
        id: "1",
        kind: "nudge",
        content: "focus on auth",
        createdAt: 0,
        line: 1,
      }),
    ).toBe("督促 — focus on auth");
  });

  it("summarises an empty queue", () => {
    expect(pendingSummary(status())).toBe("无待应用命令");
    expect(
      pendingSummary(
        status({
          pendingCount: 2,
          pending: [
            { id: "1", kind: "pause", content: "", createdAt: 0, line: 1 },
            { id: "2", kind: "stop", content: "done", createdAt: 0, line: 2 },
          ],
        }),
      ),
    ).toBe("2 条待应用：暂停；停止 — done");
  });
});

describe("controlRound", () => {
  it("reads the checkpoint round and tolerates absence", () => {
    expect(controlRound(status({ checkpoint: { round: 4 } }))).toBe("4");
    expect(controlRound(status())).toBe("—");
  });
});
