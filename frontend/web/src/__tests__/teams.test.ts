// Teams & Swarm workbench presentation rules (design §17.3 P27).
// A corrupt team must never look healthy, an empty team is never "正常",
// errors sort before warnings, and copyable commands are shell-quoted.

import { describe, expect, it } from "vitest";
import {
  TEAMS_VALIDATE_COMMAND,
  filterTeams,
  formatTeamBytes,
  formatTeamEpoch,
  memberStatusBadgeClass,
  memberStatusLabel,
  shellQuote,
  sortedTeamProblems,
  sortedTeams,
  teamRemoveCommand,
  teamSeverityBadgeClass,
  teamSeverityLabel,
  teamShowCommand,
  teamStateBadgeClass,
  teamStateLabel,
  teamsHeadline,
} from "../teams";
import type {
  TeamMemberView,
  TeamProblem,
  TeamRow,
  TeamsView,
} from "../types";

function member(overrides: Partial<TeamMemberView> = {}): TeamMemberView {
  return {
    agent_id: "lead@alpha",
    name: "lead",
    backend_type: "subprocess",
    status: "active",
    is_active: true,
    agent_type: "lead",
    model: "claude-sonnet-4-6",
    mode: "default",
    color: "blue",
    joined_at: 1766570400,
    joined_at_iso: "2025-12-24T10:00:00+00:00",
    session_id: "sess-1",
    cwd: "/repo",
    worktree_path: "",
    worktree_exists: false,
    tmux_pane_id: "",
    plan_mode_required: false,
    subscriptions: [],
    permissions: [],
    prompt_chars: 120,
    issues: [],
    ...overrides,
  };
}

function row(overrides: Partial<TeamRow> = {}): TeamRow {
  return {
    name: "alpha",
    dir: "/data/teams/alpha",
    team_file: "/data/teams/alpha/team.json",
    team_file_exists: true,
    team_file_valid: true,
    valid: true,
    corrupt: false,
    description: "发布小组",
    created_at: "2025-12-24T10:00:00+00:00",
    created_at_epoch: 1766570400,
    lead: {
      agent_id: "lead@alpha",
      session_id: "sess-1",
      name: "lead",
      present: true,
    },
    member_count: 1,
    active_count: 1,
    idle_count: 0,
    stopped_count: 0,
    pending_permission_count: 0,
    resolved_permission_count: 0,
    unread_message_count: 0,
    read_message_count: 0,
    corrupt_message_count: 0,
    members: [member()],
    team_allowed_paths: [],
    allowed_paths: [],
    permissions: {
      pending: [],
      resolved: [],
      pending_count: 0,
      resolved_count: 0,
      corrupt_count: 0,
    },
    inboxes: [],
    metadata: {},
    hidden_pane_ids: [],
    issues: [],
    commands: {
      show: "ih teams show alpha",
      remove: "ih teams remove alpha --yes",
    },
    ...overrides,
  };
}

function problem(overrides: Partial<TeamProblem> = {}): TeamProblem {
  return {
    section: "teams",
    kind: "team_json",
    target: "alpha/team.json",
    severity: "error",
    detail: "team.json 无法解析",
    remedy: "修复 team.json 后重跑 `ih teams validate`。",
    ...overrides,
  };
}

function view(overrides: Partial<TeamsView> = {}): TeamsView {
  return {
    generated_at: "2026-12-26T12:00:00+00:00",
    teams_root: "/data/teams",
    teams_root_exists: true,
    teams: [row()],
    problems: [],
    summary: {
      team_count: 1,
      valid_team_count: 1,
      corrupt_team_count: 0,
      member_count: 1,
      active_count: 1,
      idle_count: 0,
      stopped_count: 0,
      unknown_status_count: 0,
      pending_permission_count: 0,
      resolved_permission_count: 0,
      unread_message_count: 0,
      read_message_count: 0,
      corrupt_message_count: 0,
      problem_count: 0,
      error_count: 0,
      warning_count: 0,
      severity: "ok",
    },
    commands: {
      list: "ih teams list",
      validate: "ih teams validate",
      export: "ih teams export --format markdown",
    },
    ...overrides,
  };
}

describe("teams helpers", () => {
  it("labels corrupt/empty/warning/healthy teams with distinct tones", () => {
    const corrupt = row({ corrupt: true, valid: false, issues: ["team_json"] });
    expect(teamStateLabel(corrupt)).toBe("异常");
    expect(teamStateBadgeClass(corrupt)).toBe("badge severity-critical");

    const empty = row({ member_count: 0, members: [], active_count: 0 });
    expect(teamStateLabel(empty)).toBe("空团队");
    expect(teamStateBadgeClass(empty)).toBe("badge neutral");

    const warned = row({ issues: ["team_member_worktree_missing"] });
    expect(teamStateLabel(warned)).toBe("有警告");
    expect(teamStateBadgeClass(warned)).toBe("badge amber");

    expect(teamStateLabel(row())).toBe("正常");
    expect(teamStateBadgeClass(row())).toBe("badge green");
  });

  it("surfaces errors before warnings in headline and problem sort", () => {
    const warning = problem({ severity: "warning", kind: "team_member_backend" });
    const error = problem();
    const info = problem({ severity: "info", kind: "team_metadata_invalid" });
    expect(sortedTeamProblems([warning, info, error])).toEqual([
      error,
      warning,
      info,
    ]);
    expect(teamSeverityLabel("error")).toBe("错误");
    expect(teamSeverityLabel("warning")).toBe("警告");
    expect(teamSeverityBadgeClass("error")).toBe("badge severity-critical");
    expect(teamSeverityBadgeClass("warning")).toBe("badge severity-medium");

    const withError = view({
      summary: { ...view().summary, error_count: 1, warning_count: 2 },
    });
    expect(teamsHeadline(withError)).toContain("1 个错误需要处理");
    const withWarning = view({
      summary: { ...view().summary, warning_count: 2, valid_team_count: 0 },
    });
    expect(teamsHeadline(withWarning)).toContain("2 条警告");
    expect(teamsHeadline(withWarning)).toContain("0/1 个团队有效");
    expect(teamsHeadline(view())).toContain("1 个团队");
    const none = view({
      teams: [],
      summary: { ...view().summary, team_count: 0, valid_team_count: 0 },
    });
    expect(teamsHeadline(none)).toBe("暂无持久化团队");
  });

  it("maps member lifecycle statuses without hiding unknown values", () => {
    expect(memberStatusLabel("active")).toBe("活跃");
    expect(memberStatusLabel("idle")).toBe("空闲");
    expect(memberStatusLabel("stopped")).toBe("已停止");
    expect(memberStatusLabel("")).toBe("未知");
    expect(memberStatusLabel("weird")).toBe("weird");
    expect(memberStatusBadgeClass("active")).toBe("badge green");
    expect(memberStatusBadgeClass("idle")).toBe("badge neutral");
    expect(memberStatusBadgeClass("weird")).toBe("badge severity-medium");
  });

  it("formats epochs, bytes and shell quotes deterministically", () => {
    expect(formatTeamEpoch(0)).toBe("unknown");
    expect(formatTeamEpoch(null)).toBe("unknown");
    expect(formatTeamEpoch(1766570400)).toBe("2025-12-24 10:00:00 UTC");
    expect(formatTeamBytes(512)).toBe("512 B");
    expect(formatTeamBytes(2048)).toBe("2.0 KiB");
    expect(formatTeamBytes(5 * 1024 * 1024)).toBe("5.0 MiB");
    expect(shellQuote("alpha")).toBe("alpha");
    expect(shellQuote("my team")).toBe("'my team'");
    expect(shellQuote("a'b")).toBe("'a'\\''b'");
  });

  it("sorts teams by name and filters by state and query", () => {
    const zeta = row({ name: "zeta", description: "文档组" });
    const alpha = row({
      name: "Alpha",
      active_count: 0,
      pending_permission_count: 2,
    });
    const broken = row({
      name: "broken",
      description: "坏团队",
      corrupt: true,
      valid: false,
      issues: ["team_json"],
      active_count: 0,
    });
    const all = [zeta, broken, alpha];
    expect(sortedTeams(all).map((item) => item.name)).toEqual([
      "Alpha",
      "broken",
      "zeta",
    ]);
    expect(filterTeams(all, "", "issues").map((r) => r.name)).toEqual([
      "broken",
    ]);
    expect(filterTeams(all, "", "live").map((r) => r.name)).toEqual(["zeta"]);
    expect(filterTeams(all, "", "pending").map((r) => r.name)).toEqual([
      "Alpha",
    ]);
    expect(filterTeams(all, "发布", "all").map((r) => r.name)).toEqual([
      "Alpha",
    ]);
    expect(filterTeams(all, "lead@alpha", "all").map((r) => r.name)).toEqual([
      "Alpha",
      "broken",
      "zeta",
    ]);
    expect(filterTeams(all, "no-match", "all")).toHaveLength(0);
  });

  it("builds shell-quoted copyable commands with explicit flags", () => {
    expect(teamShowCommand("alpha")).toBe("ih teams show alpha");
    expect(teamShowCommand("my team")).toBe("ih teams show 'my team'");
    expect(teamRemoveCommand("alpha")).toBe("ih teams remove alpha --yes");
    expect(teamRemoveCommand("a'b")).toBe("ih teams remove 'a'\\''b' --yes");
    expect(TEAMS_VALIDATE_COMMAND).toBe("ih teams validate --strict");
  });
});
