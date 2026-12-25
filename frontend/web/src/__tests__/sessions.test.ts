// Sessions & recovery workbench presentation rules (design §17.3 P26).
// A corrupt snapshot must never look resumable, "no resume path" must never
// look green, problems sort errors first, and copyable commands are shell-quoted.

import { describe, expect, it } from "vitest";
import {
  checkpointBadgeClass,
  checkpointStateLabel,
  checkpointSummary,
  filterSessions,
  formatBytes,
  formatEpoch,
  resumeModeBadgeClass,
  resumeModeLabel,
  sessionResumeCommand,
  sessionSeverityBadgeClass,
  sessionSeverityLabel,
  sessionShowCommand,
  sessionStateBadgeClass,
  sessionStateLabel,
  sessionsHeadline,
  sortedSessionProblems,
  sortedSessions,
} from "../sessions";
import type {
  SessionProblem,
  SessionRow,
  SessionsView,
} from "../types";

function row(overrides: Partial<SessionRow> = {}): SessionRow {
  return {
    session_id: "abc-123",
    declared_session_id: "abc-123",
    file: "/data/sessions/proj/session-abc-123.json",
    file_name: "session-abc-123.json",
    source: "session",
    summary: "修复登录页",
    model: "claude-sonnet-4-6",
    created_at: "2025-12-24T10:00:00+00:00",
    created_at_epoch: 1766570400,
    message_count: 12,
    size_bytes: 2048,
    is_latest: false,
    resumable: true,
    has_tool_metadata: false,
    has_iterate_state: false,
    iterate_state: {
      present: false,
      round: null,
      mode: "",
      phase: "",
      total_findings: null,
      converged: null,
      keys: [],
    },
    issues: [],
    corrupt: false,
    ...overrides,
  };
}

function problem(overrides: Partial<SessionProblem> = {}): SessionProblem {
  return {
    section: "sessions",
    kind: "session_id_mismatch",
    target: "session-abc.json",
    severity: "warning",
    detail: "session_id 与文件名不一致",
    remedy: "ih sessions export",
    ...overrides,
  };
}

function view(overrides: Partial<SessionsView> = {}): SessionsView {
  return {
    project_root: "/repo",
    generated_at: "2026-12-25T12:00:00+00:00",
    sessions_dir: "/data/sessions/proj",
    sessions_dir_exists: true,
    sessions: [row()],
    checkpoint: {
      path: "/repo/.iterate/checkpoint.json",
      exists: false,
      valid: false,
      error: "",
      round: null,
      mode: "",
      converged: null,
      total_findings: null,
      timestamp: null,
      timestamp_iso: "",
    },
    last_run: null,
    resume: {
      available: true,
      mode: "session",
      session_id: "abc-123",
      run_command: "ih iterate resume --run",
      session_command: "ih iterate resume --session abc-123",
      latest_session_command: "ih iterate resume",
      interrupted: false,
      run_available: false,
    },
    problems: [],
    summary: {
      session_count: 1,
      resumable_count: 1,
      corrupt_count: 0,
      total_messages: 12,
      latest_session_id: "abc-123",
      checkpoint_exists: false,
      checkpoint_valid: false,
      interrupted: false,
      problem_count: 0,
      error_count: 0,
      warning_count: 0,
      severity: "ok",
    },
    ...overrides,
  };
}

describe("sessions helpers", () => {
  it("labels a corrupt row as critical, never resumable", () => {
    const corrupt = row({ corrupt: true, resumable: false });
    expect(sessionStateLabel(corrupt)).toBe("损坏");
    expect(sessionStateBadgeClass(corrupt)).toBe("badge severity-critical");
  });

  it("labels resumable/warning/plain rows with distinct tones", () => {
    expect(sessionStateLabel(row())).toBe("可恢复");
    expect(sessionStateBadgeClass(row())).toBe("badge green");
    const mismatched = row({ resumable: false, issues: ["session_id_mismatch"] });
    expect(sessionStateLabel(mismatched)).toBe("有警告");
    expect(sessionStateBadgeClass(mismatched)).toBe("badge amber");
    const plain = row({ resumable: false, issues: [] });
    expect(sessionStateLabel(plain)).toBe("不可恢复");
    expect(sessionStateBadgeClass(plain)).toBe("badge neutral");
  });

  it("never shows an unavailable resume path as green", () => {
    expect(resumeModeLabel("checkpoint")).toBe("从检查点继续");
    expect(resumeModeLabel("session")).toBe("恢复最近会话");
    expect(resumeModeLabel("none")).toBe("暂无可恢复内容");
    expect(resumeModeBadgeClass("none")).toBe("badge neutral");
    expect(resumeModeBadgeClass("checkpoint")).toBe("badge green");
  });

  it("surfaces errors before warnings in headline and problem sort", () => {
    const warning = problem();
    const error = problem({ severity: "error", kind: "session_json" });
    const info = problem({ severity: "info", kind: "session_large" });
    expect(sortedSessionProblems([warning, info, error])).toEqual([
      error,
      warning,
      info,
    ]);
    expect(sessionSeverityLabel("error")).toBe("错误");
    expect(sessionSeverityBadgeClass("error")).toBe("badge severity-critical");
    expect(sessionSeverityBadgeClass("warning")).toBe("badge severity-medium");
    const withError = view({
      summary: { ...view().summary, error_count: 1, warning_count: 2 },
    });
    expect(sessionsHeadline(withError)).toContain("1 个错误需要处理");
    const clean = view();
    expect(sessionsHeadline(clean)).toContain("1 个可恢复会话");
    const none = view({
      resume: { ...view().resume, available: false, mode: "none", session_id: "", session_command: "" },
      summary: { ...view().summary, resumable_count: 0 },
    });
    expect(sessionsHeadline(none)).toContain("暂无可恢复内容");
  });

  it("describes checkpoint states without calling missing valid", () => {
    expect(checkpointStateLabel(view())).toBe("未生成");
    expect(checkpointBadgeClass(view())).toBe("badge neutral");
    expect(checkpointSummary(view())).toContain("尚未写入");
    const invalid = view({
      checkpoint: {
        ...view().checkpoint,
        exists: true,
        valid: false,
        error: "JSON 解析失败",
      },
    });
    expect(checkpointStateLabel(invalid)).toBe("存在但无效");
    expect(checkpointBadgeClass(invalid)).toBe("badge severity-critical");
    expect(checkpointSummary(invalid)).toBe("JSON 解析失败");
    const valid = view({
      checkpoint: {
        ...view().checkpoint,
        exists: true,
        valid: true,
        round: 3,
        mode: "full",
        converged: true,
        total_findings: 0,
        timestamp_iso: "2026-12-25T10:00:00+00:00",
      },
    });
    expect(checkpointStateLabel(valid)).toBe("有效");
    expect(checkpointBadgeClass(valid)).toBe("badge green");
    expect(checkpointSummary(valid)).toContain("round 3");
    expect(checkpointSummary(valid)).toContain("已收敛");
  });

  it("formats epochs in UTC and byte sizes deterministically", () => {
    expect(formatEpoch(0)).toBe("unknown");
    expect(formatEpoch(null)).toBe("unknown");
    expect(formatEpoch(1766570400)).toBe("2025-12-24 10:00:00 UTC");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KiB");
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.0 MiB");
  });

  it("sorts latest first then newest, and filters by state and query", () => {
    const older = row({
      session_id: "older",
      file_name: "session-older.json",
      created_at_epoch: 100,
    });
    const newer = row({
      session_id: "newer",
      file_name: "session-newer.json",
      created_at_epoch: 200,
      is_latest: true,
    });
    const broken = row({
      session_id: "broken",
      file_name: "session-broken.json",
      created_at_epoch: 300,
      resumable: false,
      corrupt: true,
      issues: ["session_json"],
      summary: "bad json",
    });
    const all = [older, broken, newer];
    expect(sortedSessions(all).map((item) => item.session_id)).toEqual([
      "newer",
      "broken",
      "older",
    ]);
    expect(filterSessions(all, "", "resumable").map((r) => r.session_id)).toEqual([
      "newer",
      "older",
    ]);
    expect(filterSessions(all, "", "issues").map((r) => r.session_id)).toEqual([
      "broken",
    ]);
    expect(filterSessions(all, "", "latest").map((r) => r.session_id)).toEqual([
      "newer",
    ]);
    expect(filterSessions(all, "BAD", "all").map((r) => r.session_id)).toEqual([
      "broken",
    ]);
    expect(filterSessions(all, "claude", "all")).toHaveLength(3);
    expect(filterSessions(all, "no-match", "all")).toHaveLength(0);
  });

  it("builds shell-quoted copyable commands", () => {
    expect(sessionResumeCommand(row())).toBe(
      "ih iterate resume --session abc-123",
    );
    const notResumable = row({ resumable: false, corrupt: true, issues: ["session_json"] });
    expect(sessionResumeCommand(notResumable)).toBe("ih sessions show abc-123");
    expect(sessionResumeCommand(row({ session_id: "weird id" }))).toBe(
      "ih iterate resume --session 'weird id'",
    );
    expect(sessionShowCommand("abc-123")).toBe("ih sessions show abc-123");
    expect(sessionShowCommand("a'b")).toBe("ih sessions show 'a'\\''b'");
  });
});
