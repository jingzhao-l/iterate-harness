// Report-generation option/message tests (design §17.3 P7).

import { describe, expect, it } from "vitest";
import {
  REPORT_GENERATE_OPTIONS,
  reportGenerateMessage,
} from "../reportGenerate";
import type { ReportGenerateResult } from "../types";

describe("REPORT_GENERATE_OPTIONS", () => {
  it("offers exactly the three canonical artifacts", () => {
    expect(REPORT_GENERATE_OPTIONS.map((option) => option.kind)).toEqual([
      "html",
      "replay",
      "csv",
    ]);
  });

  it("gives every option a label and description", () => {
    for (const option of REPORT_GENERATE_OPTIONS) {
      expect(option.label.length).toBeGreaterThan(0);
      expect(option.description.length).toBeGreaterThan(0);
    }
  });
});

describe("reportGenerateMessage", () => {
  it("prefers the server message", () => {
    const result: ReportGenerateResult = {
      status: "ok",
      kind: "html",
      name: "report.html",
      path: ".iterate/report.html",
      size: 42,
      message: "已生成HTML 报告：report.html",
    };
    expect(reportGenerateMessage(result)).toBe("已生成HTML 报告：report.html");
  });

  it("falls back to the artifact name", () => {
    const result: ReportGenerateResult = {
      status: "ok",
      kind: "csv",
      name: "report.csv",
      path: ".iterate/report.csv",
      size: 42,
      message: "",
    };
    expect(reportGenerateMessage(result)).toBe("已生成 report.csv");
  });
});
