// Personalization workbench presentation rules (design §17.3). The console
// must lead with a broken/stale store before cosmetic counts, must keep the
// exact fact value/key copyable, and must never silently hide facts behind a
// filter without saying so.

import { describe, expect, it } from "vitest";
import {
  factMatches,
  factsHeadline,
  filterHidesAll,
  formatConfidence,
  problemLabel,
  typeOptions,
  visibleFacts,
} from "../personalization";
import type { PersonalizationFact, PersonalizationView } from "../types";

function fact(overrides: Partial<PersonalizationFact> = {}): PersonalizationFact {
  return {
    key: "ip_address:10.0.0.1",
    type: "ip_address",
    label: "服务器地址",
    value: "10.0.0.1",
    confidence: 0.7,
    ...overrides,
  };
}

function view(overrides: Partial<PersonalizationView> = {}): PersonalizationView {
  return {
    project_root: "/repo",
    generated_at: "2026-12-07T09:00:00+00:00",
    rules_path: "/home/u/.iterate-harness/local_rules/rules.md",
    facts_path: "/home/u/.iterate-harness/local_rules/facts.json",
    exists: true,
    facts_file_exists: true,
    rules: "# Local Environment Rules",
    rules_chars: 25,
    injected: true,
    facts: [fact()],
    by_type: [{ type: "ip_address", label: "服务器地址", count: 1 }],
    last_updated: "2026-12-07T08:00:00+00:00",
    problems: [],
    summary: { count: 1, types: 1, injected: true },
    ...overrides,
  };
}

describe("factMatches", () => {
  it("matches type, label, value and key case-insensitively", () => {
    expect(factMatches(fact(), "IP_ADDRESS")).toBe(true);
    expect(factMatches(fact(), "服务器")).toBe(true);
    expect(factMatches(fact(), "10.0.0")).toBe(true);
    expect(factMatches(fact(), "IP_ADDRESS:10")).toBe(true);
  });

  it("treats a blank query as match-all", () => {
    expect(factMatches(fact(), "   ")).toBe(true);
  });

  it("does not match an unrelated word", () => {
    expect(factMatches(fact(), "database")).toBe(false);
  });
});

describe("visibleFacts", () => {
  it("applies both the type chip and the query", () => {
    const target = view({
      facts: [
        fact(),
        fact({ key: "data_path:/data/x", type: "data_path", value: "/data/x" }),
      ],
    });
    expect(visibleFacts(target, "", "").map((f) => f.type)).toEqual([
      "ip_address",
      "data_path",
    ]);
    expect(visibleFacts(target, "", "data_path").map((f) => f.value)).toEqual([
      "/data/x",
    ]);
    expect(visibleFacts(target, "10.0", "data_path")).toEqual([]);
  });
});

describe("factsHeadline", () => {
  it("leads with problems before counts", () => {
    const target = view({
      problems: [{ kind: "rules_stale", detail: "mismatch", remedy: "fix" }],
    });
    expect(factsHeadline(target)).toContain("1 个问题");
  });

  it("reports the empty state", () => {
    expect(factsHeadline(view({ facts: [], by_type: [], injected: false }))).toBe(
      "尚未学习到环境事实",
    );
  });

  it("reports count, types and injection size", () => {
    expect(factsHeadline(view())).toContain("1 条事实");
    expect(factsHeadline(view())).toContain("25 字符");
  });

  it("says when nothing is injected", () => {
    expect(factsHeadline(view({ injected: false }))).toContain("未注入提示词");
  });
});

describe("formatConfidence", () => {
  it("renders two decimals", () => {
    expect(formatConfidence(0.7)).toBe("0.70");
    expect(formatConfidence(1)).toBe("1.00");
  });

  it("degrades non-finite values to 0.00", () => {
    expect(formatConfidence(Number.NaN)).toBe("0.00");
    expect(formatConfidence(Number.POSITIVE_INFINITY)).toBe("0.00");
  });
});

describe("problemLabel", () => {
  it("maps known problem kinds to Chinese labels", () => {
    expect(problemLabel("facts_json")).toBe("事实文件损坏");
    expect(problemLabel("rules_stale")).toBe("规则与事实不一致");
  });

  it("passes unknown kinds through", () => {
    expect(problemLabel("future-kind")).toBe("future-kind");
  });
});

describe("filterHidesAll", () => {
  it("is true only when facts exist but the filter hides them", () => {
    expect(filterHidesAll(view(), "database", "")).toBe(true);
    expect(filterHidesAll(view(), "10.0", "")).toBe(false);
    expect(filterHidesAll(view({ facts: [] }), "anything", "")).toBe(false);
  });
});

describe("typeOptions", () => {
  it("returns the server's ordered chips", () => {
    const chips = typeOptions(
      view({
        by_type: [
          { type: "ip_address", label: "服务器地址", count: 2 },
          { type: "data_path", label: "数据路径", count: 1 },
        ],
      }),
    );
    expect(chips.map((c) => c.type)).toEqual(["ip_address", "data_path"]);
  });
});
