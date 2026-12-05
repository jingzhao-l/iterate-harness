// Report-generation labels (design §17.3 P7). Centralized so the Reports page
// and its tests agree on what each artifact is called.

import type { ReportGenerateKind, ReportGenerateResult } from "./types";

export interface ReportGenerateOption {
  kind: ReportGenerateKind;
  label: string;
  description: string;
}

export const REPORT_GENERATE_OPTIONS: readonly ReportGenerateOption[] = [
  {
    kind: "html",
    label: "生成 HTML",
    description: "完整报告（结论、收敛曲线、findings 表）",
  },
  {
    kind: "replay",
    label: "生成回放页",
    description: "按轮次回放决策日志",
  },
  {
    kind: "csv",
    label: "生成 CSV",
    description: "findings 明细，便于表格/Excel 分析",
  },
];

/** Success toast text for one generation result. */
export function reportGenerateMessage(result: ReportGenerateResult): string {
  return result.message || `已生成 ${result.name}`;
}
