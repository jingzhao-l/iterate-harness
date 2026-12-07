// Presentation helpers for the personalization workbench (local environment
// rules). Kept out of the page so the filter/headline rules can be unit-tested
// without a DOM: the console must lead with a corrupt/stale store, must not
// hide a fact behind a filter silently, and must render an exact value the
// operator can copy back into a command.

import type {
  PersonalizationFact,
  PersonalizationTypeCount,
  PersonalizationView,
} from "./types";

/** Case-insensitive match over type, label, value and key. */
export function factMatches(fact: PersonalizationFact, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return [fact.type, fact.label, fact.value, fact.key].some((field) =>
    field.toLowerCase().includes(needle),
  );
}

/** Facts matching the free-text query and the optional type chip. */
export function visibleFacts(
  view: PersonalizationView,
  query: string,
  type: string,
): PersonalizationFact[] {
  return view.facts.filter(
    (fact) => (type === "" || fact.type === type) && factMatches(fact, query),
  );
}

/** One-line headline: count, injected size, and problem count (problems first). */
export function factsHeadline(view: PersonalizationView): string {
  if (view.problems.length > 0) {
    return `${view.problems.length} 个问题需要处理 · ${view.facts.length} 条事实`;
  }
  if (view.facts.length === 0) {
    return "尚未学习到环境事实";
  }
  const injected = view.injected
    ? `注入 ${view.rules_chars} 字符`
    : "未注入提示词";
  return `${view.facts.length} 条事实 · ${view.by_type.length} 类 · ${injected}`;
}

/** Fixed two-decimal confidence; non-finite values render as 0.00. */
export function formatConfidence(value: number): string {
  return Number.isFinite(value) ? value.toFixed(2) : "0.00";
}

/** Type chips in the server's (count-desc) order. */
export function typeOptions(view: PersonalizationView): PersonalizationTypeCount[] {
  return view.by_type;
}

/** Human label for a store problem kind. */
export function problemLabel(kind: string): string {
  switch (kind) {
    case "facts_json":
      return "事实文件损坏";
    case "rules_md":
      return "规则文件异常";
    case "rules_stale":
      return "规则与事实不一致";
    default:
      return kind;
  }
}

/** True when the current filter hides every fact the store contains. */
export function filterHidesAll(
  view: PersonalizationView,
  query: string,
  type: string,
): boolean {
  return view.facts.length > 0 && visibleFacts(view, query, type).length === 0;
}
