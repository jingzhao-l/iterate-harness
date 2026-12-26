// Shared type definitions mirroring the backend Pydantic schemas.

export interface StatusResponse {
  project_root: string;
  last_run: {
    timestamp?: string;
    mode?: string;
    verdict?: string;
    rounds?: number;
    totalFindings?: number;
    severity?: Record<string, number>;
    preview?: Array<{
      severity: string;
      file: string;
      dimension: string;
      summary: string;
    }>;
    entryCount?: number;
    interrupted?: boolean;
  } | null;
  entry_count: number;
  latest_round: number;
  // Live fields merged from the SSE stream delta (SseStatusPayload) into the
  // REST snapshot. Optional because the plain GET /status response won't
  // always carry them.
  converged?: boolean | null;
  checkpoint_exists?: boolean;
  checkpoint_round?: number;
  convergence: number[];
  budget: {
    usedTokens: number;
    usedUsd: number;
    tokenBudget: number | null;
    budgetUsd: number | null;
    maxTurnsPerMinute: number | null;
    exhaustedDimensions: string[];
  };
  config: {
    mode: string;
    goal: string;
    maxRounds: number;
    language: string;
    dimensions: string[];
    worktreeIsolation: boolean;
    thresholdsConfigured: boolean;
  };
  reports: Array<{ name: string; path: string; size: number }>;
  audit_recent: Array<{
    timestamp: string;
    action: string;
    target: string;
    summary?: Record<string, unknown>;
  }>;
}

export interface RunSummary {
  index: number;
  timestamp: string;
  round: number;
  type: string;
  data: Record<string, unknown>;
}

// Audit trail (design §17.3 P13) — the read side of the append-only
// web-audit.jsonl journal that every mutating console operation writes.
export interface AuditEntry {
  timestamp: string;
  action: string;
  target: string;
  summary?: Record<string, unknown>;
}

export interface AuditView {
  project_root: string;
  generated_at: string;
  total: number;
  returned: number;
  offset: number;
  limit: number;
  truncated: boolean;
  actions: string[];
  entries: AuditEntry[];
}

export type AuditExportFormat = "md" | "csv" | "json";

export interface TimelineEntry {
  index: number;
  timestamp: string;
  round: number;
  type: string;
  data: Record<string, unknown>;
}

export interface Finding {
  dimension?: string;
  file?: string;
  severity?: string;
  summary?: string;
  failure_scenario?: string;
  suggested_fix?: string;
  is_atomic?: boolean;
  line?: number;
}

export interface FindingsResponse {
  findings: Finding[];
  /** Total findings matching the filters, before offset/limit are applied. */
  total: number;
  /** Number of findings actually returned in this page. */
  returned: number;
  /** Offset this page starts at. */
  offset: number;
  /** True when `total` exceeds the rows returned, so rows are missing. */
  truncated: boolean;
}

export interface CheckpointView {
  exists: boolean;
  checkpoint: Record<string, unknown> | null;
  last_report: {
    timestamp?: string;
    round?: number;
    verdict?: string;
    mode?: string;
    totalFindings?: number;
  } | null;
  interrupted: boolean;
}

export interface OperationResult {
  status: "ok" | "conflict" | "error";
  message: string;
  target?: string | null;
  detail?: Record<string, unknown> | null;
}

export interface ConfigView {
  exists: boolean;
  source: string;
  path: string;
  raw: Record<string, unknown>;
  effective: Record<string, unknown>;
  providers: Record<string, Record<string, unknown>>;
  active_profile: string;
  // Content hash of the on-disk config, echoed by GET /config and sent back on
  // PUT so a concurrent edit is rejected (409) instead of silently clobbered.
  version: string;
}

// Cross-run trend (design §17.3 P8). Mirrors iterate/trend_report.py.
export interface TrendFinding {
  file: string;
  line: number | null;
  dimension: string;
  severity: string;
  summary: string;
  fingerprint?: string;
  runs?: number;
  first_seen?: string;
  last_seen?: string;
}

export interface TrendRun {
  index: number;
  timestamp: string;
  round: number;
  verdict: string;
  mode: string;
  total: number;
  reported_total: number;
  new: number;
  fixed: number;
  regressed: number;
  unchanged: number;
  by_severity: Record<string, number>;
  by_dimension: Record<string, number>;
  new_findings?: TrendFinding[];
  fixed_findings?: TrendFinding[];
  regressed_findings?: TrendFinding[];
}

export interface TrendReport {
  project_root: string;
  generated_at: string;
  has_data: boolean;
  total_runs: number;
  tracked: number;
  open: number;
  fixed: number;
  stubborn: number;
  runs: TrendRun[];
  latest: TrendRun | null;
  open_findings: TrendFinding[];
  stubborn_findings: TrendFinding[];
  open_by_dimension: Record<string, number>;
}

export interface ReportView {
  name: string;
  path: string;
  size: number;
  modified?: string | null;
}

export interface ReportPreview {
  name: string;
  content: string;
  size: number;
}

export type ReportGenerateKind = "html" | "replay" | "csv";

export interface ReportGenerateResult {
  status: "ok";
  kind: string;
  name: string;
  path: string;
  size: number;
  modified?: string | null;
  message: string;
}

// Workspaces (design §17.3 P4)
export interface WorkspaceView {
  name: string;
  path: string;
  kind: "primary" | "worktree";
  active: boolean;
  detail: {
    slug?: string;
    branch?: string;
    head?: string;
    dirty?: boolean;
    gitRoot?: string | null;
    isolationEnabled?: boolean;
    entryCount?: number;
    configExists?: boolean;
    agent_id?: string;
    created_at?: number;
    round?: number;
    stale?: boolean;
  };
}

// A persisted findings-triage decision (design §17.3 P2).
export interface TriageDecision {
  key: string;
  file: string;
  line: number | null;
  dimension: string;
  decision: "approve" | "reject" | "ignore";
  note: string | null;
  timestamp: string;
}

// Compact delta pushed over the SSE stream (events.py `_build_status_payload`).
// Kept separate from StatusResponse because the SSE payload uses camelCase.
export interface SseStatusPayload {
  entryCount: number;
  latestRound: number;
  checkpointExists: boolean;
  checkpointRound: number;
  totalTokens: number;
  totalCostUsd: number;
  converged: boolean | null;
  timestamp: number;
}

// ---------------------------------------------------------------------------
// Chat / human-in-the-loop types (design §18)
// ---------------------------------------------------------------------------

export interface ChatMessage {
  id: string;
  role: "system" | "assistant" | "user";
  // Kind: text / question / select / permission / progress / status / error / tool.
  kind: string;
  content: string;
  timestamp: string;
}

// "pausing"/"stopping" are pending transitions: the click registered, the
// effect lands at the next round boundary. Without them the badge kept
// reading "运行中" and the only acknowledgement was a 3-second toast.
export type ChatRunState =
  | "idle"
  | "starting"
  | "running"
  | "paused"
  | "pausing"
  | "stopping"
  | "stopped";
export type WaitingKind = "none" | "user_prompt" | "user_select" | "permission";

// Mirrors the backend ChatRunStatus (GET /chat/status, snake_case).
export interface ChatRunStatus {
  state: ChatRunState;
  run_id: string;
  mode: string;
  project_root: string;
  round: number;
  new_findings: number;
  total_findings: number;
  cost_usd: number;
  converged: boolean;
  waiting_for: WaitingKind;
  question: string | null;
  options: Array<{ value: string; label: string; description?: string }> | null;
  permission: { tool?: string; reason?: string } | null;
  /** The permission posture this run is under. Surfaced so the operator can
   * see whether the loop writes without asking. */
  permission_mode?: PermissionMode;
  /** Set when another process (usually the console) holds this project's run
   * lease. Without it the dashboard read "空闲 · 等待启动" for a project the
   * TUI was actively iterating, and invited a second writer. */
  driver?: RunDriver | null;
  error: string | null;
  message: string;
}

export interface RunDriver {
  role: string;
  pid: number;
  host: string;
  acquired_at: number;
}

// ---- Cross-process control channel (design §11.4.3) ----
// Mirrors iterate.control.run_status / the /api/v1/control routes. Unlike the
// chat endpoints above, this channel reaches a headless run started in another
// terminal: the WebUI used to see the foreign lease but had no way to nudge,
// pause or stop it.
export interface ControlPendingCommand {
  id: string;
  kind: string;
  content: string;
  createdAt: number;
  line: number;
}

export interface ControlRunInfo {
  run_id: string;
  pid: number;
  role: string;
  status: string;
  started_at: number;
  started_at_iso: string;
  finished_at?: number | null;
  finished_at_iso?: string | null;
}

export interface ControlLeaseInfo {
  holder: string;
  role: string;
  pid: number;
  host: string;
  acquiredAt: number;
}

export interface ControlStatus {
  project_root: string;
  generated_at: string;
  active: boolean;
  controllable: boolean;
  leaseActive: boolean;
  stale: boolean;
  run: ControlRunInfo | null;
  lease: ControlLeaseInfo | null;
  pending: ControlPendingCommand[];
  pendingCount: number;
  checkpoint: Record<string, unknown> | null;
  lastEntry: { timestamp?: string; round?: number; type?: string } | null;
}

export type ControlChannelAction = "nudge" | "pause" | "stop" | "clear";

export interface ControlCommandInput {
  action: ControlChannelAction;
  content?: string;
  confirm?: boolean;
}

export interface ControlCommandResult {
  ok: boolean;
  action: string;
  message: string;
  command: ControlPendingCommand | null;
  cleared: number;
  pendingCount: number;
}

export type PermissionMode = "full_auto" | "plan" | "default";

// "default" defers to the CLI/configured posture; "full_auto" does not ask
// before writing. It is explicit here because the WebUI previously hard-coded
// full_auto, so every WebUI run silently wrote without asking.
export interface StartRequest {
  mode: "review" | "run" | "resume";
  changed: boolean;
  ref: string;
  permission_mode?: PermissionMode;
}

// Launch preflight (design §18.3). The dialog asks the server to inspect the
// environment before starting, so blockers (live run, bad ref, clean
// worktree, missing resume checkpoint, missing credential) are visible and
// actionable instead of arriving as a failed POST.
export type PreflightStatus = "ok" | "warn" | "block";

export interface PreflightCheck {
  id: string;
  status: PreflightStatus;
  title: string;
  detail: string;
  remedy?: string | null;
}

export interface PreflightResponse {
  project_root: string;
  generated_at: string;
  mode: StartRequest["mode"];
  changed: boolean;
  ref: string;
  permission_mode: string;
  ok: boolean;
  blockers: number;
  warnings: number;
  goal: string;
  rounds: number;
  config_source: string;
  changed_file_count: number;
  changed_files: string[];
  active_run: Record<string, unknown> | null;
  driver: Record<string, unknown> | null;
  checks: PreflightCheck[];
}

export interface PreflightQuery {
  mode: StartRequest["mode"];
  changed: boolean;
  ref: string;
  permission_mode: NonNullable<StartRequest["permission_mode"]>;
}

// Partial hub events (camelCase) used to patch the store live.
export interface RunStateEvent {
  state?: ChatRunState;
  waitingFor?: WaitingKind;
  question?: string | null;
  options?: Array<{ value: string; label: string; description?: string }> | null;
  tool?: string;
  reason?: string;
  message?: string;
}

export interface ProgressUpdateEvent {
  round?: number;
  newFindings?: number;
  totalFindings?: number;
  costUsd?: number;
  converged?: boolean;
  mode?: string;
}

// ---- Agent roster (design §17.3 P9) ----
// One row per worker the harness is tracking. Every backend writes the same
// store, so a subprocess teammate, an in-process teammate and a plain shell
// task all show up here — which is what the page exists to make visible.

export type AgentStatus =
  | "pending"
  | "running"
  | "completed"
  | "failed"
  | "killed"
  | "unknown";

export interface AgentRow {
  id: string;
  agent_id: string;
  team: string;
  kind: string;
  backend: string;
  task_type: string;
  status: AgentStatus;
  running: boolean;
  description: string;
  status_note: string;
  progress: string | null;
  started_at: string | null;
  ended_at: string | null;
  duration_s: number;
  return_code: number | null;
  output_bytes: number;
  tail: string;
  cwd: string;
}

export interface AgentsView {
  generated_at: string;
  total: number;
  truncated: boolean;
  running: number;
  failed: number;
  killed: number;
  completed: number;
  agents: AgentRow[];
}

export type StopOutcome =
  | "stopped"
  | "not_found"
  | "already_terminal"
  | "error";

export interface StopAgentResult {
  status: StopOutcome;
  message: string;
  id: string | null;
  agent_id: string;
  status_now: string | null;
  return_code: number | null;
}

// ---- Recipe gate (design §17.3 P9) ----
// The ④ answer a round publishes when it measured an invariant verdict. The
// CLI has printed this since the GlassPane hand-off; the console now reads the
// same records. `has_gate: false` means "nobody asked", never "it passed".

export interface GateFixProof {
  entry_id: string;
  operation_id: string;
  outcome: string;
  ledger: string;
  ledger_source: string;
  created_at: string;
}

export interface GateRefusal {
  code: string;
  message: string;
  remedy: string;
}

export interface GateRecord {
  round: number;
  timestamp: string;
  allowed: boolean;
  invariant_verdict: string;
  recipe_digest: string | null;
  steps: string[];
  fix_proof: GateFixProof | null;
  refusal: GateRefusal | null;
}

export interface GateView {
  project_root: string;
  generated_at: string;
  has_gate: boolean;
  total: number;
  latest: GateRecord | null;
  history: GateRecord[];
  rendered: string;
}

// ---- Scheduled reviews (design §17.3 P10) ----
// The cron registry and daemon are machine-global (not per project), so this
// view carries no project root. Times are ISO-8601 with an offset.

export interface SchedulerStatus {
  running: boolean;
  pid: number | null;
  total_jobs: number;
  enabled_jobs: number;
  log_file: string;
  history_file: string;
}

export interface CronJobView {
  name: string;
  schedule: string;
  timezone: string | null;
  command: string;
  cwd: string;
  enabled: boolean;
  schedule_valid: boolean;
  timezone_valid: boolean;
  schedule_error: string | null;
  next_run: string | null;
  last_run: string | null;
  last_status: string | null;
}

export interface CronHistoryView {
  name: string;
  command: string;
  started_at: string;
  ended_at: string;
  status: string;
  returncode: number | null;
  duration_s: number | null;
  stdout_tail: string;
  stderr_tail: string;
}

export interface SchedulesView {
  generated_at: string;
  scheduler: SchedulerStatus;
  jobs: CronJobView[];
  history: CronHistoryView[];
}

/** Body for registering/updating the canonical scheduled quick review. */
export interface ScheduleUpsertInput {
  project_root?: string;
  schedule: string;
  ref: string;
  rounds: number;
  mode: "dry-run" | "normal";
  timezone?: string;
  timeout: number;
  replace?: boolean;
}

// ---- Two-run comparison (design §17.3 P2) ----
// `runs` lists every finished run (for the pickers); `from_run`/`to_run` are
// null until the project has two. Finding lists are worst-first.

export interface RunSnapshotView {
  index: number;
  timestamp: string;
  round: number;
  verdict: string;
  mode: string;
  total: number;
}

export interface DiffFinding {
  file: string;
  line: number | null;
  dimension: string;
  severity: string;
  summary: string;
  fingerprint?: string;
}

export interface RunDiffCounts {
  new: number;
  fixed: number;
  regressed: number;
  unchanged: number;
}

export interface RunDiffView {
  project_root: string;
  generated_at: string;
  runs: RunSnapshotView[];
  from_run: RunSnapshotView | null;
  to_run: RunSnapshotView | null;
  counts: RunDiffCounts;
  new: DiffFinding[];
  fixed: DiffFinding[];
  regressed: DiffFinding[];
  unchanged: DiffFinding[];
}

// ---- Environment self-check (design §17.3 P11) ----
// The console's projection of `ih doctor`: a deterministic, network-free
// environment report with an actionable remedy per failure. Failures and
// warnings sort first so a broken machine is visible at the top of the page.

export interface DoctorCheck {
  id: string;
  title: string;
  status: "ok" | "warn" | "fail";
  detail: string;
  remedy: string;
}

export interface DoctorView {
  project_root: string;
  generated_at: string;
  ok: boolean;
  has_failures: boolean;
  has_warnings: boolean;
  summary: Record<string, number>;
  checks: DoctorCheck[];
}

// ---- Capability inventory (design §17.3 P12) ----
// The console's projection of `ih capabilities`: the registries the engine
// actually loaded (tools / slash commands / skills / plugins / configured MCP
// servers) plus static configuration problems with copyable remedies.

export interface CapabilityProblem {
  kind: string;
  name: string;
  detail: string;
  remedy: string;
}

export interface CapabilityTool {
  name: string;
  description: string;
  required_args: string[];
  optional_args: string[];
}

export interface CapabilityCommand {
  name: string;
  description: string;
  behavior: "read_only" | "stateful" | "unknown";
  behavior_detail: string;
  remote_invocable: boolean;
  remote_admin_opt_in: boolean;
}

export interface CapabilitySkill {
  name: string;
  description: string;
  source: string;
  path: string;
  user_invocable: boolean;
  disable_model_invocation: boolean;
  model: string;
}

export interface CapabilityPlugin {
  name: string;
  version: string;
  description: string;
  enabled: boolean;
  path: string;
  skills: number;
  commands: number;
  agents: number;
  mcp_servers: number;
}

export interface CapabilityMcpServer {
  name: string;
  transport: string;
  target: string;
  status: "ok" | "error";
  issues: string[];
  remedy: string;
}

export interface CapabilitiesView {
  project_root: string;
  generated_at: string;
  summary: Record<string, number>;
  has_problems: boolean;
  problems: CapabilityProblem[];
  tools: CapabilityTool[];
  commands: CapabilityCommand[];
  skills: CapabilitySkill[];
  plugins: CapabilityPlugin[];
  mcp_servers: CapabilityMcpServer[];
  hooks?: HookDefinitionRow[];
}

export interface HookDefinitionRow {
  event: string;
  type: string;
  raw_type: string;
  matcher: string;
  detail: string;
  command: string;
  prompt: string;
  url: string;
  model: string;
  timeout_seconds: number;
  block_on_failure: boolean;
  source: string;
  headers: Record<string, string>;
  /** Static validation: "ok", or "warn" when the hook can never run as configured. */
  status?: string;
  issues?: string[];
}

export interface HookEventGroup {
  event: string;
  count: number;
  hooks: HookDefinitionRow[];
}

export interface HookLogEntry {
  timestamp: string;
  event: string;
  hook_type: string;
  matcher: string;
  detail: string;
  model: string;
  success: boolean;
  blocked: boolean;
  reason: string;
  output: string;
  duration_ms: number;
  returncode: number | null;
  status_code: number | null;
  source: string;
}

export interface HooksView {
  project_root: string;
  generated_at: string;
  summary: Record<string, number>;
  has_problems: boolean;
  problems: CapabilityProblem[];
  events: HookEventGroup[];
  journal: Record<string, unknown>;
  journal_events: string[];
  journal_types: string[];
}

export interface HookLogView {
  project_root: string;
  generated_at: string;
  total: number;
  returned: number;
  offset: number;
  limit: number;
  truncated: boolean;
  events: string[];
  types: string[];
  entries: HookLogEntry[];
}

// ---- Defensive kernel (design §17.3 P17) ----

export interface DefenseViolation {
  kind: string;
  label: string;
  detail: string;
}

export interface DefenseEvent {
  id: string;
  timestamp: string;
  kind: string;
  outcome: string;
  tool: string;
  path: string;
  trigger: string;
  reason: string;
  checks_run: number;
  duration_ms: number;
  rolled_back: boolean;
  violations: DefenseViolation[];
}

export interface DefenseAssumption {
  statement: string;
  status: string;
  detail: string;
  timestamp: string;
  round: string;
}

export interface DefensePolicy {
  source: string;
  source_label: string;
  configured: boolean;
  enabled: boolean;
  ensure: string[];
  commands: Record<string, string[]>;
  modules: number;
  checks: number;
  dropped_empty_modules: string[];
  notes: string[];
}

export interface DefenseJournalSummary {
  total: number;
  rollbacks: number;
  invariant_runs: number;
  manual_checks: number;
  last_verdict: string;
  last_event_at: string;
  by_kind: Record<string, number>;
  by_outcome: Record<string, number>;
}

export interface DefenseSummary {
  checks: number;
  modules: number;
  rollbacks: number;
  invariant_runs: number;
  last_verdict: string;
  last_event_at: string;
  assumptions: number;
  falsified_assumptions: number;
}

export interface DefenseView {
  project_root: string;
  generated_at: string;
  has_problems: boolean;
  problems: CapabilityProblem[];
  policy: DefensePolicy;
  assumptions: DefenseAssumption[];
  assumption_summary: Record<string, number>;
  journal: DefenseJournalSummary;
  recent_events: DefenseEvent[];
  summary: DefenseSummary;
  journal_kinds: string[];
  journal_outcomes: string[];
  journal_tools: string[];
}

export interface DefenseJournalView {
  project_root: string;
  generated_at: string;
  total: number;
  returned: number;
  offset: number;
  limit: number;
  truncated: boolean;
  kinds: string[];
  outcomes: string[];
  tools: string[];
  entries: DefenseEvent[];
}

export interface MemoryEntry {
  name: string;
  title: string;
  description: string;
  type: string;
  modified_at: string;
  body_preview: string;
  bytes: number;
  path: string;
}

export interface MemoryEntryPoint {
  name: string;
  path: string;
  exists: boolean;
  lines: number;
  bytes: number;
  preview: string;
  error?: string | null;
}

export interface MemoryInjectionFile {
  name: string;
  title: string;
  chars_total: number;
  chars_included: number;
  truncated: boolean;
}

export interface MemoryInjectionView {
  enabled: boolean;
  prompt: string;
  rendered: string;
  chars: number;
  files: number;
  max_files: number;
  max_entry_chars: number;
  entrypoint_lines_total: number;
  entrypoint_lines_included: number;
  entrypoint_truncated: boolean;
  truncated_files: Array<{ name: string; chars_total: number; chars_included: number }>;
  included_files: MemoryInjectionFile[];
  reason: string;
}

export interface MemoryProblem {
  name: string;
  detail: string;
  remedy: string;
}

export interface MemoryView {
  project_root: string;
  generated_at: string;
  memory_dir: string;
  exists: boolean;
  query: string;
  prompt: string;
  summary: Record<string, number | boolean>;
  entrypoint: MemoryEntryPoint;
  entries: MemoryEntry[];
  matches: MemoryEntry[];
  injection: MemoryInjectionView | null;
  problems: MemoryProblem[];
}

export interface MemoryCreateInput {
  title: string;
  content: string;
  overwrite: boolean;
}

export interface MemoryEntryDetail {
  name: string;
  path: string;
  bytes: number;
  content: string;
  truncated: boolean;
  modified_at: string;
}

// ---- Skills workbench (design §17.3) ----
// The engine loads bundled/user/plugin/extra skill layers in order and a later
// layer silently wins every lookup key it claims. The console projects the
// same resolution: effective rows, fully shadowed rows, conflicts and
// malformed-SKILL.md findings.

export interface SkillRow {
  name: string;
  command_name: string;
  display_name: string;
  aliases: string[];
  description: string;
  source: string;
  source_label: string;
  layer: string;
  layer_label: string;
  path: string;
  base_dir: string;
  user_invocable: boolean;
  disable_model_invocation: boolean;
  model: string;
  argument_hint: string;
  invocation: string;
  model_available: boolean;
  primary_available: boolean;
  content_chars: number;
  content?: string | null;
  content_truncated: boolean;
  shadowed_by?: Record<string, string> | null;
  primary_shadowed_by?: Record<string, string> | null;
}

export interface SkillProblem {
  kind: string;
  severity: string;
  name: string;
  path: string;
  detail: string;
  remedy: string;
}

export interface SkillConflictSide {
  name: string;
  command_name: string;
  source: string;
  source_label: string;
  path: string;
}

export interface SkillConflict {
  key: string;
  winner: SkillConflictSide;
  loser: SkillConflictSide;
}

export interface SkillsView {
  project_root: string;
  generated_at: string;
  query: string;
  source: string;
  summary: {
    effective: number;
    available: number;
    shadowed: number;
    matched: number;
    problems: number;
    warnings: number;
    conflicts: number;
    by_source: Record<string, number>;
  };
  skills: SkillRow[];
  shadowed: SkillRow[];
  problems: SkillProblem[];
  warnings: SkillProblem[];
  conflicts: SkillConflict[];
}

export interface SkillDetail extends SkillRow {
  content: string;
  effective: boolean;
  problems: SkillProblem[];
}

export type CapabilityCategory =
  | "all"
  | "mcp"
  | "skills"
  | "plugins"
  | "tools"
  | "commands";

// ---- Permission policy (design §17.3 P16) ----
// The console's projection of the merged permission policy plus a simulator
// that runs the engine's own checker over a hypothetical tool call. Read-only:
// no settings are written, no tool is executed, no provider is contacted.

export interface PermissionProblem {
  kind: string;
  name: string;
  detail: string;
  remedy: string;
}

export interface PermissionPathRule {
  pattern: string;
  allow: boolean;
}

export interface PermissionToolRow {
  name: string;
  description: string;
  /** null = cannot infer from the schema; the simulator treats it as mutating. */
  read_only: boolean | null;
}

export interface PermissionsView {
  project_root: string;
  generated_at: string;
  mode: string;
  mode_label: string;
  mode_detail: string;
  iterate_enabled: boolean;
  summary: Record<string, number>;
  has_problems: boolean;
  problems: PermissionProblem[];
  allowed_tools: string[];
  denied_tools: string[];
  path_rules: PermissionPathRule[];
  allowed_commands: string[];
  denied_commands: string[];
  sensitive_paths: string[];
  risk_areas: string[];
  forbidden_patterns: string[];
  tools: PermissionToolRow[];
}

export type PermissionVerdict = "allowed" | "confirm" | "denied";

export interface PermissionCheckView {
  tool_name: string;
  project_root: string;
  generated_at: string;
  read_only: boolean;
  read_only_source: string;
  file_path: string;
  command: string;
  command_paths: string[];
  content_checked: boolean;
  mode: string;
  mode_label: string;
  simulated_mode: string;
  verdict: PermissionVerdict;
  allowed: boolean;
  requires_confirmation: boolean;
  reason: string;
}

export interface PermissionCheckInput {
  tool: string;
  projectRoot?: string;
  path?: string;
  command?: string;
  content?: string;
  readOnly?: boolean;
  mode?: string;
}

// ---- Trusted validation inventory + run (design §17.3 P18) ----
// The console's projection of `ih iterate validate`. Only commands listed in
// the project's `validation.commands` may run; the list and the run endpoint
// share one server-side loader so the browser cannot disagree with the CLI.

export interface ValidationCommand {
  group: string;
  command: string;
}

export interface ValidationView {
  project_root: string;
  generated_at: string;
  source: string;
  configured: boolean;
  reason: string;
  commands: ValidationCommand[];
  problems: string[];
}

export type ValidationOutcome = "passed" | "failed" | "timeout" | "rejected";

export interface ValidationRunView {
  project_root: string;
  command: string;
  allowed: boolean;
  outcome: ValidationOutcome;
  exit_code: number;
  timed_out: boolean;
  duration_ms: number;
  stdout: string;
  stderr: string;
  reject_reason: string | null;
  truncated: boolean;
}

// ---- Personalization workbench (local environment rules) ----

export interface PersonalizationFact {
  key: string;
  type: string;
  label: string;
  value: string;
  confidence: number;
}

export interface PersonalizationTypeCount {
  type: string;
  label: string;
  count: number;
}

export interface PersonalizationProblem {
  kind: string;
  detail: string;
  remedy: string;
}

export interface PersonalizationView {
  project_root: string;
  generated_at: string;
  rules_path: string;
  facts_path: string;
  exists: boolean;
  facts_file_exists: boolean;
  rules: string;
  rules_chars: number;
  injected: boolean;
  facts: PersonalizationFact[];
  by_type: PersonalizationTypeCount[];
  last_updated: string | null;
  problems: PersonalizationProblem[];
  summary: Record<string, number | boolean>;
}

// ---- Appearance & input workbench (themes / styles / keys / voice) ----

export interface AppearanceProblem {
  section: string;
  kind: string;
  target: string;
  detail: string;
  remedy: string;
}

export interface AppearanceThemeRow {
  name: string;
  source: "builtin" | "user";
  active: boolean;
  colors: Record<string, string>;
  border_style: string;
  compact: boolean;
}

export interface AppearanceStyleRow {
  name: string;
  source: "builtin" | "user";
  chars: number;
  active: boolean;
}

export interface AppearanceBindingRow {
  id: string;
  label: string;
  description: string;
  keys: string[];
  custom: boolean;
  supported_in: string[];
}

export interface AppearanceThemeSection {
  active: string;
  active_valid: boolean;
  directory: string;
  available: AppearanceThemeRow[];
  custom_count: number;
}

export interface AppearanceStyleSection {
  active: string;
  active_valid: boolean;
  directory: string;
  available: AppearanceStyleRow[];
  custom_count: number;
}

export interface AppearanceKeybindingSection {
  path: string;
  exists: boolean;
  malformed: boolean;
  overrides: Record<string, string>;
  bindings: Record<string, string>;
  actions: AppearanceBindingRow[];
  custom_count: number;
}

export interface AppearanceVoiceSection {
  enabled: boolean;
  available: boolean;
  reason: string;
  recorder: string | null;
  provider: string;
}

export interface AppearanceView {
  project_root: string;
  generated_at: string;
  config_dir: string;
  settings_path: string;
  exists: boolean;
  active: {
    theme: string;
    output_style: string;
    voice_mode: boolean;
  };
  themes: AppearanceThemeSection;
  output_styles: AppearanceStyleSection;
  keybindings: AppearanceKeybindingSection;
  voice: AppearanceVoiceSection;
  problems: AppearanceProblem[];
  summary: Record<string, number | boolean>;
}

// ---- Sandbox workbench (backends / policy / path boundary) ----

export interface SandboxProblem {
  section: string;
  kind: string;
  target: string;
  severity: "error" | "warning" | "info" | string;
  detail: string;
  remedy: string;
}

export interface SandboxBackendRow {
  name: string;
  label: string;
  selected: boolean;
  supported: boolean;
  available: boolean | null;
  probed: boolean;
  reason: string;
  command: string | null;
  remedy: string;
  install_hint: string;
}

export interface SandboxPlatformSection {
  name: string;
  supports_sandbox_runtime: boolean;
  supports_docker_sandbox: boolean;
}

export interface SandboxActiveSection {
  enabled: boolean;
  backend: string;
  backend_valid: boolean;
  state: "disabled" | "active" | "unavailable" | "unknown" | string;
  headline: string;
  fail_if_unavailable: boolean;
  enabled_platforms: string[];
  env_overrides: string[];
}

export interface SandboxNetworkSection {
  allowed_domains: string[];
  denied_domains: string[];
  enforced_by: string;
  docker_ignores_domains: boolean;
}

export interface SandboxFilesystemSection {
  project_root: string;
  allow_read: string[];
  deny_read: string[];
  allow_write: string[];
  deny_write: string[];
}

export interface SandboxDockerSection {
  image: string;
  auto_build_image: boolean;
  cpu_limit: number;
  memory_limit: string;
  extra_mounts: string[];
  extra_env_keys: string[];
  extra_env_count: number;
  extra_env_values_redacted: boolean;
  session_active: boolean;
  container_name: string | null;
}

export interface SandboxSummary {
  state: string;
  severity: "ok" | "warning" | "error" | string;
  backend: string;
  backend_valid: boolean;
  enabled: boolean;
  fail_if_unavailable: boolean;
  probe: boolean;
  problem_count: number;
  error_count: number;
  warning_count: number;
  available_backends: string[];
  active_available: boolean | null;
}

export interface SandboxView {
  project_root: string;
  generated_at: string;
  settings_path: string;
  settings_exists: boolean;
  probe: boolean;
  platform: SandboxPlatformSection;
  active: SandboxActiveSection;
  backends: SandboxBackendRow[];
  network: SandboxNetworkSection;
  filesystem: SandboxFilesystemSection;
  docker: SandboxDockerSection;
  problems: SandboxProblem[];
  summary: SandboxSummary;
}

export interface SandboxPathCheckInput {
  path: string;
  mode: "read" | "write";
  projectRoot?: string;
}

export interface SandboxPathCheckView {
  project_root: string;
  path: string;
  resolved_path: string;
  mode: "read" | "write" | string;
  allowed: boolean;
  reason: string;
  rule_type: string | null;
  rule_source: string | null;
  rule_pattern: string | null;
  backend: string;
  enforcement_note: string;
}

// ---- Provider & auth workbench (profiles / credentials / validation) ----

export interface ProviderProblem {
  section: string;
  kind: string;
  target: string;
  severity: "error" | "warning" | "info" | string;
  detail: string;
  remedy: string;
}

export interface ProviderProfileRow {
  name: string;
  label: string;
  origin: "builtin" | "custom" | "override" | "legacy" | "invalid" | string;
  active: boolean;
  valid: boolean;
  issues: string[];
  provider: string;
  api_format: string;
  auth_source: string;
  base_url: string;
  model: string;
  configured_model: string;
  default_model: string;
  last_model: string;
  credential_slot: string;
  credential_namespace: string;
  env_var: string;
  allowed_models: string[];
  context_window_tokens: number | null;
  auto_compact_threshold_tokens: number | null;
  signup_url: string;
  configured: boolean;
  auth_state: string;
  credential_source: string;
  missing_reason: string;
  remedy: string;
}

export interface ProviderAuthSourceRow {
  auth_source: string;
  provider: string;
  env_var: string;
  configured: boolean;
  source: string;
  state: string;
  active: boolean;
}

export interface ProviderCredentialsView {
  path: string;
  exists: boolean;
  file_mode: string;
  permissions_ok: boolean;
  readable: boolean;
  corrupted: boolean;
  error: string;
  legacy_plaintext: boolean;
  providers: string[];
  entries: { namespace: string; keys: string[] }[];
  undecryptable: { namespace: string; key: string }[];
  keyring_available: boolean;
}

export interface ProviderActiveView {
  name: string;
  label: string;
  valid: boolean;
  provider: string;
  api_format: string;
  base_url: string;
  model: string;
  auth_source: string;
  configured: boolean;
  auth_state: string;
  credential_source: string;
  env_var: string;
  missing_reason: string;
  remedy: string;
  env_overrides: string[];
}

export interface ProviderSummary {
  profile_count: number;
  custom_count: number;
  override_count: number;
  configured_count: number;
  missing_count: number;
  problem_count: number;
  error_count: number;
  warning_count: number;
  severity: "ok" | "warning" | "error" | string;
  active_profile: string;
  active_configured: boolean;
  active_state: string;
  active_source: string;
  credentials_corrupted: boolean;
  env_override_count: number;
}

export interface ProviderView {
  project_root: string;
  generated_at: string;
  config_dir: string;
  settings_path: string;
  settings_exists: boolean;
  credentials_path: string;
  credentials_exists: boolean;
  env_overrides: string[];
  active: ProviderActiveView;
  profiles: ProviderProfileRow[];
  auth_sources: ProviderAuthSourceRow[];
  credentials: ProviderCredentialsView;
  problems: ProviderProblem[];
  summary: ProviderSummary;
}

// ---- Sessions & recovery workbench (snapshots / checkpoint / resume) ----

export interface SessionProblem {
  section: string;
  kind: string;
  target: string;
  severity: "error" | "warning" | "info" | string;
  detail: string;
  remedy: string;
}

export interface SessionIterateState {
  present: boolean;
  round: number | null;
  mode: string;
  phase: string;
  total_findings: number | null;
  converged: boolean | null;
  keys: string[];
}

export interface SessionRow {
  session_id: string;
  declared_session_id: string;
  file: string;
  file_name: string;
  source: "session" | "latest" | string;
  summary: string;
  model: string;
  created_at: string;
  created_at_epoch: number;
  message_count: number;
  size_bytes: number;
  is_latest: boolean;
  resumable: boolean;
  has_tool_metadata: boolean;
  has_iterate_state: boolean;
  iterate_state: SessionIterateState;
  issues: string[];
  corrupt: boolean;
}

export interface SessionCheckpointView {
  path: string;
  exists: boolean;
  valid: boolean;
  error: string;
  round: number | null;
  mode: string;
  converged: boolean | null;
  total_findings: number | null;
  timestamp: number | null;
  timestamp_iso: string;
}

export interface SessionResumeView {
  available: boolean;
  mode: "checkpoint" | "session" | "none" | string;
  session_id: string;
  run_command: string;
  session_command: string;
  latest_session_command: string;
  interrupted: boolean;
  run_available: boolean;
}

export interface SessionsSummary {
  session_count: number;
  resumable_count: number;
  corrupt_count: number;
  total_messages: number;
  latest_session_id: string;
  checkpoint_exists: boolean;
  checkpoint_valid: boolean;
  interrupted: boolean;
  problem_count: number;
  error_count: number;
  warning_count: number;
  severity: "ok" | "warning" | "error" | string;
}

export interface SessionsView {
  project_root: string;
  generated_at: string;
  sessions_dir: string;
  sessions_dir_exists: boolean;
  sessions: SessionRow[];
  checkpoint: SessionCheckpointView;
  last_run: Record<string, unknown> | null;
  resume: SessionResumeView;
  problems: SessionProblem[];
  summary: SessionsSummary;
}

export interface SessionMessagePreview {
  role: string;
  preview: string;
  text_chars: number;
  tool_calls: string[];
  tool_results: number;
  images: number;
}

export interface SessionDetailView {
  project_root: string;
  session_id: string;
  summary: string;
  model: string;
  cwd: string;
  created_at: string;
  created_at_epoch: number;
  message_count: number;
  roles: Record<string, number>;
  tool_call_count: number;
  tool_result_count: number;
  image_count: number;
  text_chars: number;
  system_prompt_chars: number;
  usage: Record<string, unknown>;
  tool_metadata_keys: string[];
  iterate_state: SessionIterateState;
  resumable: boolean;
  resume_command: string;
  show_command: string;
  preview_truncated: boolean;
  messages: SessionMessagePreview[];
}

// ---- MCP server workbench (live probe of configured servers) ----

export interface McpTool {
  server: string;
  name: string;
  description: string;
  required: string[];
  optional: string[];
}

export interface McpResource {
  server: string;
  name: string;
  uri: string;
  description: string;
}

export type McpServerState =
  | "connected"
  | "failed"
  | "invalid"
  | "not_probed"
  | string;

export interface McpServer {
  name: string;
  transport: string;
  target: string;
  source: string;
  source_label: string;
  status: string;
  state: McpServerState;
  detail: string;
  issues: string[];
  remedy: string;
  auth_configured: boolean;
  elapsed_ms: number | null;
  tools: McpTool[];
  resources: McpResource[];
  tool_count: number;
  resource_count: number;
}

export interface McpProblem {
  kind: string;
  name: string;
  detail: string;
  remedy: string;
}

export interface McpView {
  project_root: string;
  generated_at: string;
  probe: boolean;
  timeout_seconds: number;
  summary: Record<string, number>;
  has_problems: boolean;
  problems: McpProblem[];
  servers: McpServer[];
  tools: McpTool[];
  resources: McpResource[];
}

// ---- Plugins workbench (design §17.3 P22) ----

export interface PluginContribution {
  kind: string;
  name: string;
  description: string;
  detail: string;
  path: string;
}

export interface PluginProblem {
  kind: string;
  target: string;
  detail: string;
  remedy: string;
  severity: "error" | "warning" | string;
  path: string;
}

export interface PluginShadow {
  key: string;
  kind: string;
  detail: string;
}

export interface PluginRow {
  name: string;
  directory: string;
  version: string;
  description: string;
  path: string;
  source: string;
  source_label: string;
  enabled: boolean;
  enabled_reason: string;
  installed: boolean;
  manifest_path: string;
  load_error: string;
  contributions: Record<string, PluginContribution[]>;
  counts: Record<string, number>;
  problems: PluginProblem[];
  shadowed_skills: PluginShadow[];
}

export interface PluginSearchPath {
  path: string;
  source: string;
  source_label: string;
  exists: boolean;
  active: boolean;
  note: string;
}

export interface PluginsView {
  project_root: string;
  generated_at: string;
  query: string;
  source: string;
  allow_project_plugins: boolean;
  search_paths: PluginSearchPath[];
  summary: Record<string, number>;
  plugins: PluginRow[];
  problems: PluginProblem[];
  warnings: PluginProblem[];
  notes: string[];
}

// ---- Teams & Swarm collaboration workbench (design §17.3 P27) ----

export interface TeamProblem {
  section: string;
  kind: string;
  target: string;
  severity: string;
  detail: string;
  remedy: string;
}

export interface TeamAllowedPathView {
  path: string;
  tool_name: string;
  added_by: string;
  added_at: number;
}

export interface TeamLeadView {
  agent_id: string;
  session_id: string;
  name: string;
  present: boolean;
}

export interface TeamMemberView {
  agent_id: string;
  name: string;
  backend_type: string;
  status: string;
  is_active: boolean;
  agent_type: string;
  model: string;
  mode: string;
  color: string;
  joined_at: number;
  joined_at_iso: string;
  session_id: string;
  cwd: string;
  worktree_path: string;
  worktree_exists: boolean;
  tmux_pane_id: string;
  plan_mode_required: boolean;
  subscriptions: string[];
  permissions: string[];
  prompt_chars: number;
  issues: string[];
}

export interface TeamPermissionRow {
  id: string;
  file_name: string;
  tool_name: string;
  worker_id: string;
  worker_name: string;
  description: string;
  status: string;
  created_at: number;
  created_at_iso: string;
  resolved_at: number | null;
  resolved_at_iso: string;
  resolved_by: string;
  feedback: string;
  updated_input_present: boolean;
  permission_suggestions_count: number;
  issues: string[];
}

export interface TeamPermissionsView {
  pending: TeamPermissionRow[];
  resolved: TeamPermissionRow[];
  pending_count: number;
  resolved_count: number;
  corrupt_count: number;
}

export interface TeamInboxPreview {
  id: string;
  message_type: string;
  sender: string;
  summary: string;
  timestamp_iso: string;
}

export interface TeamInboxView {
  agent_id: string;
  dir: string;
  member_known: boolean;
  inbox_exists: boolean;
  unread: number;
  read: number;
  total: number;
  corrupt: number;
  orphan: boolean;
  size_bytes: number;
  issues: string[];
  unread_previews: TeamInboxPreview[];
}

export interface TeamRow {
  name: string;
  dir: string;
  team_file: string;
  team_file_exists: boolean;
  team_file_valid: boolean;
  valid: boolean;
  corrupt: boolean;
  description: string;
  created_at: string;
  created_at_epoch: number;
  lead: TeamLeadView;
  member_count: number;
  active_count: number;
  idle_count: number;
  stopped_count: number;
  pending_permission_count: number;
  resolved_permission_count: number;
  unread_message_count: number;
  read_message_count: number;
  corrupt_message_count: number;
  members: TeamMemberView[];
  team_allowed_paths: TeamAllowedPathView[];
  allowed_paths: string[];
  permissions: TeamPermissionsView;
  inboxes: TeamInboxView[];
  metadata: Record<string, unknown>;
  hidden_pane_ids: string[];
  issues: string[];
  commands: Record<string, string>;
}

export interface TeamsSummary {
  team_count: number;
  valid_team_count: number;
  corrupt_team_count: number;
  member_count: number;
  active_count: number;
  idle_count: number;
  stopped_count: number;
  unknown_status_count: number;
  pending_permission_count: number;
  resolved_permission_count: number;
  unread_message_count: number;
  read_message_count: number;
  corrupt_message_count: number;
  problem_count: number;
  error_count: number;
  warning_count: number;
  severity: string;
}

export interface TeamsView {
  generated_at: string;
  teams_root: string;
  teams_root_exists: boolean;
  teams: TeamRow[];
  problems: TeamProblem[];
  summary: TeamsSummary;
  commands: Record<string, string>;
}

export interface TeamDetailView {
  generated_at: string;
  teams_root: string;
  team: TeamRow;
  problems: TeamProblem[];
  commands: Record<string, string>;
}
