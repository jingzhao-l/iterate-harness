// Thin fetch wrapper over the /api/v1 backend (design §17.5).
// No UI framework, no axios — plain fetch with JSON handling + error decode.

import { reportContentType, reportDownloadName } from "./report";
import type {
  AgentsView,
  AppearanceView,
  AuditExportFormat,
  AuditView,
  CapabilitiesView,
  ChatMessage,
  ChatRunStatus,
  CheckpointView,
  ConfigView,
  ControlCommandInput,
  ControlCommandResult,
  ControlStatus,
  DefenseJournalView,
  DefenseView,
  DoctorView,
  FindingsResponse,
  GateView,
  HookLogView,
  HooksView,
  MemoryCreateInput,
  MemoryEntryDetail,
  MemoryView,
  McpView,
  OperationResult,
  PermissionCheckInput,
  PermissionCheckView,
  PermissionsView,
  PersonalizationView,
  PluginsView,
  PluginRow,
  PreflightQuery,
  PreflightResponse,
  ProviderView,
  SessionDetailView,
  SessionsView,
  ReportGenerateKind,
  ReportGenerateResult,
  ReportPreview,
  ReportView,
  RunDiffView,
  RunSummary,
  SandboxPathCheckInput,
  SandboxPathCheckView,
  SandboxView,
  SchedulesView,
  ScheduleUpsertInput,
  SkillDetail,
  SkillsView,
  StartRequest,
  StatusResponse,
  TeamDetailView,
  TeamsView,
  StopAgentResult,
  TimelineEntry,
  TrendReport,
  TriageDecision,
  ValidationRunView,
  ValidationView,
  WorkspaceView,
} from "./types";

const API_BASE = "/api/v1";

// ---- WebUI access token (design §17.4) ----
// The backend serve() opens the browser with `?token=<token>` in the URL and
// protects every /api/v1 route with it. We capture it on first load, cache it
// in sessionStorage (so reloads of the same tab keep working), strip it from
// the address bar so it never lingers in history / share links, and attach it
// to every request: `Authorization: Bearer` for fetch, `?token=` for the
// EventSource stream (which cannot set custom headers).

const TOKEN_STORAGE_KEY = "iterate.webui.token";

function captureToken(): string {
  const urlToken =
    new URLSearchParams(window.location.search).get("token") ?? "";
  if (urlToken) {
    sessionStorage.setItem(TOKEN_STORAGE_KEY, urlToken);
    const url = new URL(window.location.href);
    url.searchParams.delete("token");
    window.history.replaceState({}, "", url.toString());
    return urlToken;
  }
  return sessionStorage.getItem(TOKEN_STORAGE_KEY) ?? "";
}

const WEBUI_TOKEN = captureToken();

/** The WebUI access token, or "" when authentication is disabled. */
export function webuiToken(): string {
  return WEBUI_TOKEN;
}

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function withAuth(init?: RequestInit): RequestInit {
  const headers = new Headers(init?.headers);
  if (!headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  if (WEBUI_TOKEN) headers.set("Authorization", `Bearer ${WEBUI_TOKEN}`);
  return { ...init, headers };
}

/** Decode a non-2xx response into an ApiError carrying the backend's text. */
async function throwApiError(response: Response): Promise<never> {
  let message = `HTTP ${response.status}`;
  let detail: unknown = undefined;
  try {
    const body = (await response.json()) as { message?: string; detail?: unknown };
    // FastAPI reports human-readable failures under ``detail`` (a string for
    // HTTPException, a list of issues for a 422). Every backend error message
    // was being dropped on the floor, so the UI showed "控制失败：HTTP 409"
    // with no indication of what to do — including the 401 that names the
    // exact recovery command. Prefer whichever field actually carries text.
    if (typeof body.detail === "string" && body.detail) {
      message = body.detail;
    } else if (Array.isArray(body.detail) && body.detail.length > 0) {
      message = body.detail
        .map((issue) => {
          const entry = issue as { msg?: unknown; loc?: unknown };
          const loc = Array.isArray(entry.loc) ? entry.loc.join(".") : "";
          const text = typeof entry.msg === "string" ? entry.msg : JSON.stringify(entry);
          return loc ? `${loc}: ${text}` : text;
        })
        .join("; ");
    } else if (body.message) {
      message = body.message;
    }
    detail = body.detail;
  } catch {
    // non-JSON error body; keep default message
  }
  throw new ApiError(response.status, message, detail);
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, withAuth(init));
  if (!response.ok) await throwApiError(response);
  // 204 / empty responses
  const text = await response.text();
  if (!text) return undefined as T;
  return JSON.parse(text) as T;
}

// Build a query string including the optional project_root plus any extra
// params. Omits undefined/empty values so the resulting URL is always valid
// (no dangling "?" or "&" when nothing is set).
function buildQuery(
  projectRoot: string | undefined,
  extra?: Record<string, string | number | undefined>,
): string {
  const params = new URLSearchParams();
  if (projectRoot) params.set("project_root", projectRoot);
  if (extra) {
    for (const [key, value] of Object.entries(extra)) {
      if (value !== undefined && value !== "") params.set(key, String(value));
    }
  }
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

export type TrendExportFormat = "md" | "csv" | "json";

export interface TrendExportDownload {
  filename: string;
  text: string;
  contentType: string;
}

export interface AuditExportDownload {
  filename: string;
  text: string;
  contentType: string;
}

/**
 * Fetch a trend export as text plus the server's filename. The server owns the
 * filename (it stamps the report's own generated_at), so the download matches
 * the data even when the browser clock is off.
 */
export async function downloadTrendExport(
  projectRoot: string | undefined,
  format: TrendExportFormat,
  top = 20,
  history = 20,
): Promise<TrendExportDownload> {
  const response = await fetch(
    `${API_BASE}/trend/export${buildQuery(projectRoot, { format, top, history })}`,
    withAuth(),
  );
  if (!response.ok) await throwApiError(response);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/.exec(disposition);
  return {
    filename: match?.[1] ?? `iterate-trend.${format}`,
    text: await response.text(),
    contentType: response.headers.get("Content-Type") ?? "",
  };
}

export interface ReportDownload {
  filename: string;
  text: string;
  contentType: string;
}

/**
 * Fetch a generated report artifact as an attachment. Unlike the preview this
 * has no size cap, so a long run's multi-megabyte HTML report is still
 * downloadable. The server owns the filename and content type.
 */
export async function downloadReport(
  name: string,
  projectRoot?: string,
): Promise<ReportDownload> {
  const response = await fetch(
    `${API_BASE}/reports/download${buildQuery(projectRoot, { name })}`,
    withAuth(),
  );
  if (!response.ok) await throwApiError(response);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/.exec(disposition);
  return {
    filename: match?.[1] ?? reportDownloadName(name),
    text: await response.text(),
    contentType:
      response.headers.get("Content-Type") ?? reportContentType(name),
  };
}

export type HookExportFormat = "md" | "csv" | "json";

export interface HookExportDownload {
  filename: string;
  text: string;
  contentType: string;
}

export interface HookLogQuery {
  event?: string;
  hookType?: string;
  success?: string;
}

/**
 * Download the filtered hook-execution trail as Markdown / CSV / JSON.
 * Unlike the page it is not paginated: a diagnostic export carries the whole
 * filtered window. The server owns the filename (it stamps the export time).
 */
export async function downloadHookLogExport(
  projectRoot: string | undefined,
  format: HookExportFormat,
  query: HookLogQuery = {},
): Promise<HookExportDownload> {
  const response = await fetch(
    `${API_BASE}/hooks/log/export${buildQuery(projectRoot, {
      format,
      event: query.event,
      hook_type: query.hookType,
      success: query.success,
    })}`,
    withAuth(),
  );
  if (!response.ok) await throwApiError(response);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/.exec(disposition);
  return {
    filename: match?.[1] ?? `iterate-hooks.${format}`,
    text: await response.text(),
    contentType: response.headers.get("Content-Type") ?? "",
  };
}

export type DefenseExportFormat = "md" | "csv" | "json";

export interface DefenseExportDownload {
  filename: string;
  text: string;
  contentType: string;
}

export interface DefenseJournalQuery {
  kind?: string;
  outcome?: string;
  tool?: string;
}

/**
 * Download the filtered defensive-kernel trail as Markdown / CSV / JSON.
 * Not paginated: a diagnostic export carries the whole filtered window, with
 * the same filters as the page. The server owns the filename.
 */
export async function downloadDefenseJournalExport(
  projectRoot: string | undefined,
  format: DefenseExportFormat,
  query: DefenseJournalQuery = {},
): Promise<DefenseExportDownload> {
  const response = await fetch(
    `${API_BASE}/defense/journal/export${buildQuery(projectRoot, {
      format,
      kind: query.kind,
      outcome: query.outcome,
      tool: query.tool,
    })}`,
    withAuth(),
  );
  if (!response.ok) await throwApiError(response);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/.exec(disposition);
  return {
    filename: match?.[1] ?? `iterate-defense.${format}`,
    text: await response.text(),
    contentType: response.headers.get("Content-Type") ?? "",
  };
}

export type PersonalizationExportFormat = "json" | "markdown";

export interface PersonalizationExportDownload {
  filename: string;
  text: string;
  contentType: string;
}

/**
 * Download the local environment-rules inventory. The server uses the same
 * inventory builder and Markdown renderer as `ih personalization export`, so
 * the browser artifact and the CLI artifact cannot drift.
 */
export async function downloadPersonalizationExport(
  projectRoot: string | undefined,
  format: PersonalizationExportFormat,
): Promise<PersonalizationExportDownload> {
  const response = await fetch(
    `${API_BASE}/personalization/export${buildQuery(projectRoot, { format })}`,
    withAuth(),
  );
  if (!response.ok) await throwApiError(response);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/.exec(disposition);
  return {
    filename: match?.[1] ?? `iterate-personalization.${format}`,
    text: await response.text(),
    contentType: response.headers.get("Content-Type") ?? "",
  };
}

export interface AuditQuery {
  action?: string;
  target?: string;
  since?: string;
  offset?: number;
  limit?: number;
}
/**
 * Fetch the paged audit trail (newest first). Read-only; the journal is
 * append-only and the same reader backs `ih audit`.
 */
export async function fetchAudit(
  projectRoot: string | undefined,
  query: AuditQuery = {},
): Promise<AuditView> {
  return request<AuditView>(
    `/audit${buildQuery(projectRoot, {
      action: query.action,
      target: query.target,
      since: query.since,
      offset: query.offset,
      limit: query.limit,
    })}`,
  );
}

/** Download the filtered audit trail as Markdown / CSV / JSON. */
export async function downloadAuditExport(
  projectRoot: string | undefined,
  format: AuditExportFormat,
  query: AuditQuery = {},
): Promise<AuditExportDownload> {
  const response = await fetch(
    `${API_BASE}/audit/export${buildQuery(projectRoot, {
      format,
      action: query.action,
      target: query.target,
      since: query.since,
    })}`,
    withAuth(),
  );
  if (!response.ok) await throwApiError(response);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/.exec(disposition);
  return {
    filename: match?.[1] ?? `iterate-audit.${format}`,
    text: await response.text(),
    contentType: response.headers.get("Content-Type") ?? "",
  };
}

export const api = {
  status: (projectRoot?: string): Promise<StatusResponse> =>
    request<StatusResponse>(`/status${buildQuery(projectRoot)}`),

  listRuns: (projectRoot?: string, offset = 0, limit = 50): Promise<RunSummary[]> =>
    request<RunSummary[]>(
      `/runs${buildQuery(projectRoot, { offset, limit })}`,
    ),

  timeline: (
    projectRoot?: string,
    round?: number,
    type?: string,
    limit = 200,
    offset = 0,
  ): Promise<TimelineEntry[]> =>
    request<TimelineEntry[]>(
      `/runs/timeline${buildQuery(projectRoot, {
        round: round !== undefined && round >= 0 ? round : undefined,
        type,
        limit,
        offset,
      })}`,
    ),

  findings: (
    projectRoot?: string,
    severity?: string,
    dimension?: string,
    limit = 500,
    offset = 0,
  ): Promise<FindingsResponse> =>
    request<FindingsResponse>(
      `/runs/findings${buildQuery(projectRoot, {
        severity,
        dimension,
        limit,
        offset,
      })}`,
    ),

  checkpoints: (projectRoot?: string): Promise<CheckpointView> =>
    request<CheckpointView>(`/checkpoints${buildQuery(projectRoot)}`),

  restoreCheckpoint: (projectRoot?: string): Promise<OperationResult> =>
    request<OperationResult>(
      `/checkpoints/restore${buildQuery(projectRoot, { confirm: "true" })}`,
      { method: "POST" },
    ),

  clearCheckpoint: (projectRoot?: string): Promise<OperationResult> =>
    request<OperationResult>(
      `/checkpoints/clear${buildQuery(projectRoot, { confirm: "true" })}`,
      { method: "POST" },
    ),

  config: (projectRoot?: string): Promise<ConfigView> =>
    request<ConfigView>(`/config${buildQuery(projectRoot)}`),

  // ``expectedVersion`` is the ``version`` returned by the GET the editor was
  // built from. When the file changed on disk in the meantime the backend
  // answers 409 instead of overwriting the other edit; the editor then reloads
  // and the operator re-applies their change.
  saveConfig: (
    config: Record<string, unknown>,
    projectRoot?: string,
    expectedVersion?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/config${buildQuery(projectRoot, { confirm: "true", expectedVersion })}`,
      {
        method: "PUT",
        body: JSON.stringify(config),
      },
    ),

  reports: (projectRoot?: string): Promise<ReportView[]> =>
    request<ReportView[]>(`/reports${buildQuery(projectRoot)}`),

  // Generate a report artifact from the current decision log (the Reports
  // page used to be download-only). confirm=true is the secondary
  // confirmation the server requires before overwriting the artifact.
  generateReport: (
    kind: ReportGenerateKind,
    projectRoot?: string,
  ): Promise<ReportGenerateResult> =>
    request<ReportGenerateResult>(
      `/reports/generate${buildQuery(projectRoot, { confirm: "true" })}`,
      { method: "POST", body: JSON.stringify({ kind }) },
    ),

  // Read-only launch preflight for the StartDialog: same conflict/ref/resume
  // rules as POST /chat/start, but surfaced before the click.
  preflight: (
    query: PreflightQuery,
    projectRoot?: string,
  ): Promise<PreflightResponse> =>
    request<PreflightResponse>(
      `/preflight${buildQuery(projectRoot, {
        mode: query.mode,
        changed: query.changed ? "true" : "false",
        ref: query.ref,
        permission_mode: query.permission_mode,
      })}`,
    ),

  // Download a report artifact (HTML/CSV) without the inline-preview size cap.
  downloadReport,

  // Cross-run trend: per-run new/fixed/regressed history + stubborn/open
  // findings. Read-only; safe to refetch while a loop is running.
  trend: (
    projectRoot?: string,
    top = 20,
    history = 20,
  ): Promise<TrendReport> =>
    request<TrendReport>(
      `/trend${buildQuery(projectRoot, { top, history })}`,
    ),

  // Download the same report as a Markdown digest, CSV table or JSON payload.
  exportTrend: downloadTrendExport,

  // Recipe gate: the latest ④ answer plus every round that published one,
  // read from this project's decision log. Read-only; absence is its own state.
  gate: (projectRoot?: string, limit = 100): Promise<GateView> =>
    request<GateView>(`/gate${buildQuery(projectRoot, { limit })}`),

  // Environment self-check (the console's `ih doctor`). Deterministic,
  // network-free, read-only; each check carries an actionable remedy.
  doctor: (projectRoot?: string): Promise<DoctorView> =>
    request<DoctorView>(`/doctor${buildQuery(projectRoot)}`),

  // Capability inventory: the exact tools/commands/skills/plugins/MCP configs
  // this project loads, plus static MCP problems with copyable remedies.
  // Read-only and network-free.
  capabilities: (projectRoot?: string): Promise<CapabilitiesView> =>
    request<CapabilitiesView>(`/capabilities${buildQuery(projectRoot)}`),

  // MCP server workbench: configured servers plus their live state, tools and
  // resources. With `probe` false no process is started; with `only` the probe
  // is narrowed to those servers. Each probe is bounded by `timeoutMs`.
  mcp: (
    projectRoot?: string,
    opts: { probe?: boolean; only?: string[]; timeoutMs?: number } = {},
  ): Promise<McpView> =>
    request<McpView>(
      `/mcp${buildQuery(projectRoot, {
        probe: opts.probe ? "true" : undefined,
        only: opts.only && opts.only.length > 0 ? opts.only.join(",") : undefined,
        timeout_ms: opts.timeoutMs,
      })}`,
    ),

  // Permission policy + decision simulator. Returns the merged policy the
  // engine enforces (settings lists + iterate boundaries) and answers "would
  // this call run / ask / be refused, and why?" with the real checker.
  // Read-only; never writes settings or executes a tool.
  permissions: (projectRoot?: string): Promise<PermissionsView> =>
    request<PermissionsView>(`/permissions${buildQuery(projectRoot)}`),

  checkPermission: (
    input: PermissionCheckInput,
  ): Promise<PermissionCheckView> => {
    const extra: Record<string, string | undefined> = {
      tool: input.tool,
      path: input.path,
      command: input.command,
      content: input.content,
      mode: input.mode,
    };
    if (input.readOnly !== undefined) {
      extra.read_only = input.readOnly ? "true" : "false";
    }
    return request<PermissionCheckView>(
      `/permissions/check${buildQuery(input.projectRoot, extra)}`,
    );
  },

  // Defensive kernel: the effective guard (resolved with the kernel's own
  // fallback/disable rules), declared assumptions and the rollback journal.
  // Read-only; no invariant command is executed and no model is invoked.
  defense: (projectRoot?: string): Promise<DefenseView> =>
    request<DefenseView>(`/defense${buildQuery(projectRoot)}`),

  defenseJournal: (
    projectRoot?: string,
    opts: {
      kind?: string;
      outcome?: string;
      tool?: string;
      offset?: number;
      limit?: number;
    } = {},
  ): Promise<DefenseJournalView> =>
    request<DefenseJournalView>(
      `/defense/journal${buildQuery(projectRoot, {
        kind: opts.kind,
        outcome: opts.outcome,
        tool: opts.tool,
        offset: opts.offset,
        limit: opts.limit,
      })}`,
    ),

  // Lifecycle hooks: what the engine registers (settings + enabled plugins)
  // and the execution trail. Read-only; no hook command is spawned and no
  // model is invoked. `success` filters the log by outcome.
  hooks: (projectRoot?: string): Promise<HooksView> =>
    request<HooksView>(`/hooks${buildQuery(projectRoot)}`),

  hookLog: (
    projectRoot?: string,
    opts: {
      event?: string;
      hookType?: string;
      success?: string;
      offset?: number;
      limit?: number;
    } = {},
  ): Promise<HookLogView> =>
    request<HookLogView>(
      `/hooks/log${buildQuery(projectRoot, {
        event: opts.event,
        hook_type: opts.hookType,
        success: opts.success,
        offset: opts.offset,
        limit: opts.limit,
      })}`,
    ),

  // Project memory bank: the persistent context the engine injects into every
  // runtime prompt. Read-only; `query` ranks matches with the engine's scorer
  // and `prompt` returns the exact injection preview for a task.
  memory: (
    projectRoot?: string,
    opts: { query?: string; prompt?: string } = {},
  ): Promise<MemoryView> =>
    request<MemoryView>(
      `/memory${buildQuery(projectRoot, { query: opts.query, prompt: opts.prompt })}`,
    ),

  // One memory file's full content (for the console's detail pane).
  memoryEntry: (name: string, projectRoot?: string): Promise<MemoryEntryDetail> =>
    request<MemoryEntryDetail>(
      `/memory/entry${buildQuery(projectRoot, { name })}`,
    ),

  // Create/overwrite a memory file. Mutating and audited; `input.overwrite`
  // is required to replace an existing file (409 otherwise).
  createMemory: (
    input: MemoryCreateInput,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/memory${buildQuery(projectRoot, { confirm: "true" })}`,
      { method: "POST", body: JSON.stringify(input) },
    ),

  // Delete a memory file and unlink it from MEMORY.md. Mutating and audited.
  deleteMemory: (
    name: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/memory${buildQuery(projectRoot, { name, confirm: "true" })}`,
      { method: "DELETE" },
    ),

  // Skills workbench: the effective skill inventory plus every shadowed
  // definition, lookup-key conflict and malformed SKILL.md. Read-only; nothing
  // is executed and no directory is created.
  skills: (
    projectRoot?: string,
    opts: { query?: string; source?: string } = {},
  ): Promise<SkillsView> =>
    request<SkillsView>(
      `/skills${buildQuery(projectRoot, { query: opts.query, source: opts.source })}`,
    ),

  // One resolved skill with its full SKILL.md content (detail pane).
  skillDetail: (
    name: string,
    projectRoot?: string,
    includeShadowed = true,
  ): Promise<SkillDetail> =>
    request<SkillDetail>(
      `/skills/detail${buildQuery(projectRoot, {
        name,
        include_shadowed: includeShadowed ? "true" : "false",
      })}`,
    ),

  // Plugin workbench: every discovered plugin with its enabled/disabled
  // reason, contributions and problems, including project plugins the runtime
  // is ignoring. Read-only.
  plugins: (
    projectRoot?: string,
    opts: { query?: string; source?: string } = {},
  ): Promise<PluginsView> =>
    request<PluginsView>(
      `/plugins${buildQuery(projectRoot, { query: opts.query, source: opts.source })}`,
    ),

  // One plugin by manifest name or directory name (404 carries suggestions).
  pluginDetail: (name: string, projectRoot?: string): Promise<PluginRow> =>
    request<PluginRow>(`/plugins/detail${buildQuery(projectRoot, { name })}`),

  // Remove a user-installed plugin directory. Mutating and audited; the route
  // refuses project plugins and anything without a manifest.
  removePlugin: (name: string, projectRoot?: string): Promise<OperationResult> =>
    request<OperationResult>(
      `/plugins${buildQuery(projectRoot, { name, confirm: "true" })}`,
      { method: "DELETE" },
    ),

  // Scheduled reviews: the machine-level cron registry, scheduler liveness and
  // recent executions (with bounded output tails). The GET is read-only; the
  // three mutating calls below are the console's branch of
  // `ih iterate schedule add|remove` and require the secondary-confirm flag.
  schedules: (limit = 50): Promise<SchedulesView> =>
    request<SchedulesView>(`/schedules${buildQuery(undefined, { limit })}`),

  // Register/update the canonical scheduled quick review for a project root.
  // Moving an existing job to another directory answers 409 unless
  // `input.replace` is true, so the UI can ask before retargeting it.
  upsertSchedule: (input: ScheduleUpsertInput): Promise<OperationResult> =>
    request<OperationResult>(`/schedules${buildQuery(undefined, { confirm: "true" })}`, {
      method: "POST",
      body: JSON.stringify(input),
    }),

  // Pause/resume one job without touching the others or the daemon.
  setScheduleEnabled: (
    name: string,
    enabled: boolean,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/schedules/enabled${buildQuery(projectRoot, {
        name,
        enabled: enabled ? "true" : "false",
        confirm: "true",
      })}`,
      { method: "POST" },
    ),

  // Remove one job from the machine-level registry.
  removeSchedule: (name: string, projectRoot?: string): Promise<OperationResult> =>
    request<OperationResult>(
      `/schedules${buildQuery(projectRoot, { name, confirm: "true" })}`,
      { method: "DELETE" },
    ),

  // Team roster: one row per worker the harness is tracking. Read-only, so it
  // is safe to poll while a loop is running. `tail=0` returns sizes without
  // payloads — used by the header counters so they stay cheap.
  agents: (
    projectRoot?: string,
    opts: { tail?: number; status?: string; limit?: number } = {},
  ): Promise<AgentsView> =>
    request<AgentsView>(
      `/agents${buildQuery(projectRoot, {
        tail: opts.tail,
        status: opts.status,
        limit: opts.limit,
      })}`,
    ),

  // Stop one worker. Mutating and audited: the `confirm` flag is the UI's
  // secondary-confirmation contract, not a server-side formality.
  shutdownAgent: (
    agentId: string,
    projectRoot?: string,
  ): Promise<StopAgentResult> =>
    request<StopAgentResult>(
      `/agents/shutdown${buildQuery(projectRoot, { agent_id: agentId, confirm: "true" })}`,
      { method: "POST" },
    ),

  // Compare two finished runs by finding fingerprint (new/fixed/regressed/
  // unchanged). 0 means "let the server pick": last run, and the one before it.
  runDiff: (
    projectRoot?: string,
    fromIndex = 0,
    toIndex = 0,
  ): Promise<RunDiffView> =>
    request<RunDiffView>(
      `/runs/diff${buildQuery(projectRoot, {
        from: fromIndex || undefined,
        to: toIndex || undefined,
      })}`,
    ),

  reportPreview: (name: string, projectRoot?: string): Promise<ReportPreview> =>
    request<ReportPreview>(
      `/reports/preview${buildQuery(projectRoot, { name })}`,
    ),

  // ---- Chat / human-in-the-loop (design §18) ----
  chatStart: (
    body: StartRequest,
    projectRoot?: string,
  ): Promise<{ runId: string; status: string }> =>
    request<{ runId: string; status: string }>(
      `/chat/start${buildQuery(projectRoot)}`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  // Chat reads are project-scoped like every other endpoint: the run manager
  // is a process singleton, so without the root the panel could show another
  // project's run while the console is pointed elsewhere, and a restarted
  // server could not read this project's persisted transcript.
  chatStatus: (projectRoot?: string): Promise<ChatRunStatus> =>
    request<ChatRunStatus>(`/chat/status${buildQuery(projectRoot)}`),

  chatHistory: (projectRoot?: string): Promise<ChatMessage[]> =>
    request<ChatMessage[]>(`/chat/history${buildQuery(projectRoot)}`),

  chatSend: (
    content: string,
  ): Promise<{ answered: boolean; waitingFor?: string; nudged?: boolean }> =>
    request<{ answered: boolean; waitingFor?: string; nudged?: boolean }>(
      `/chat/message`,
      { method: "POST", body: JSON.stringify({ content }) },
    ),

  chatControl: (
    action: "pause" | "resume" | "stop",
  ): Promise<{ ok: boolean; message: string }> =>
    request<{ ok: boolean; message: string }>(`/chat/control`, {
      method: "POST",
      body: JSON.stringify({ action }),
    }),

  // Safety hatch: cancel a live run and return to idle. Mutating, so it always
  // carries the secondary-confirm flag (and is audited server-side).
  chatReset: (projectRoot?: string): Promise<{ ok: boolean; status: string }> =>
    request<{ ok: boolean; status: string }>(
      `/chat/reset${buildQuery(projectRoot, { confirm: "true" })}`,
      { method: "POST" },
    ),

  // ---- Cross-process control channel (design §11.4.3) ----
  // Reaches a headless run started in another terminal, not just runs this
  // server owns. Reads are read-only; stop/clear require confirm=true.
  controlStatus: (projectRoot?: string): Promise<ControlStatus> =>
    request<ControlStatus>(`/control/status${buildQuery(projectRoot)}`),

  controlCommand: (
    body: ControlCommandInput,
    projectRoot?: string,
  ): Promise<ControlCommandResult> =>
    request<ControlCommandResult>(
      `/control/command${buildQuery(projectRoot)}`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  // ---- Workspaces (design §17.3 P4) ----
  workspaces: (projectRoot?: string): Promise<WorkspaceView[]> =>
    request<WorkspaceView[]>(`/workspaces${buildQuery(projectRoot)}`),

  removeWorkspace: (
    slug: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/workspaces/remove${buildQuery(projectRoot, { confirm: "true" })}`,
      { method: "POST", body: JSON.stringify({ slug }) },
    ),

  // ---- Findings triage (design §17.3 P2) ----
  triageDecisions: (projectRoot?: string): Promise<TriageDecision[]> =>
    request<TriageDecision[]>(`/runs/findings/triage${buildQuery(projectRoot)}`),

  triageFinding: (
    file: string,
    line: number | null,
    dimension: string,
    decision: "approve" | "reject" | "ignore",
    note?: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/runs/findings/triage${buildQuery(projectRoot, { confirm: "true" })}`,
      {
        method: "POST",
        body: JSON.stringify({ file, line, dimension, decision, note }),
      },
    ),

  // Undo a single triage decision. Without this, a mis-click on one finding
  // was a one-way door: the only removal path wiped every decision, so the
  // operator had to either live with a wrong verdict or destroy the journal.
  dismissTriageFinding: (
    file: string,
    line: number | null,
    dimension: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/runs/findings/triage/dismiss${buildQuery(projectRoot, { confirm: "true" })}`,
      { method: "DELETE", body: JSON.stringify({ file, line, dimension }) },
    ),

  clearTriage: (projectRoot?: string): Promise<OperationResult> =>
    request<OperationResult>(
      `/runs/findings/triage${buildQuery(projectRoot, { confirm: "true" })}`,
      { method: "DELETE" },
    ),

  // Trusted validation: the same exact-match inventory the CLI lists. The
  // read is safe to poll; the run is mutating (spawns a project process), so
  // it always carries the secondary-confirm flag and is audited server-side.
  validation: (projectRoot?: string): Promise<ValidationView> =>
    request<ValidationView>(`/validation${buildQuery(projectRoot)}`),

  runValidation: (
    command: string,
    timeoutMs: number,
    projectRoot?: string,
  ): Promise<ValidationRunView> =>
    request<ValidationRunView>(
      `/validation/run${buildQuery(projectRoot, { confirm: "true" })}`,
      {
        method: "POST",
        body: JSON.stringify({ command, timeout_ms: timeoutMs }),
      },
    ),

  // Local environment rules auto-learned from past sessions. The read is
  // safe to poll; both writes are destructive and audited server-side.
  personalization: (projectRoot?: string): Promise<PersonalizationView> =>
    request<PersonalizationView>(`/personalization${buildQuery(projectRoot)}`),

  removePersonalizationFact: (
    key: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/personalization/fact${buildQuery(projectRoot, { key, confirm: "true" })}`,
      { method: "DELETE" },
    ),

  clearPersonalizationFacts: (projectRoot?: string): Promise<OperationResult> =>
    request<OperationResult>(
      `/personalization/facts${buildQuery(projectRoot, { confirm: "true" })}`,
      { method: "DELETE" },
    ),

  // Appearance & input workbench. Reads are safe; every write is audited and
  // the server requires confirm=true (added by these helpers).
  appearance: (projectRoot?: string): Promise<AppearanceView> =>
    request<AppearanceView>(`/appearance${buildQuery(projectRoot)}`),

  setAppearanceTheme: (
    value: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/appearance/theme${buildQuery(projectRoot, { value, confirm: "true" })}`,
      { method: "POST" },
    ),

  setAppearanceOutputStyle: (
    value: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/appearance/output-style${buildQuery(projectRoot, {
        value,
        confirm: "true",
      })}`,
      { method: "POST" },
    ),

  setAppearanceVoice: (
    enabled: boolean,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/appearance/voice${buildQuery(projectRoot, {
        enabled: enabled ? "true" : "false",
        confirm: "true",
      })}`,
      { method: "POST" },
    ),

  bindAppearanceKey: (
    key: string,
    action: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/appearance/keybinding${buildQuery(projectRoot, {
        key,
        action,
        confirm: "true",
      })}`,
      { method: "PUT" },
    ),

  unbindAppearanceKey: (
    key: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/appearance/keybinding${buildQuery(projectRoot, {
        key,
        confirm: "true",
      })}`,
      { method: "DELETE" },
    ),

  // Sandbox workbench. Both calls are read-only simulations: the inventory
  // never creates config files, and the path check executes nothing. Pass
  // probe=false to skip `docker info` (Docker then reports `unknown`).
  sandbox: (projectRoot?: string, probe = true): Promise<SandboxView> =>
    request<SandboxView>(
      `/sandbox${buildQuery(projectRoot, { probe: probe ? "true" : "false" })}`,
    ),

  checkSandboxPath: (input: SandboxPathCheckInput): Promise<SandboxPathCheckView> =>
    request<SandboxPathCheckView>(
      `/sandbox/check${buildQuery(input.projectRoot, {
        path: input.path,
        mode: input.mode,
      })}`,
    ),

  // Provider & auth workbench (read-only; secrets are never returned).
  providers: (projectRoot?: string): Promise<ProviderView> =>
    request<ProviderView>(`/providers${buildQuery(projectRoot)}`),

  // Sessions & recovery workbench. Reads never create directories; removal
  // is audited server-side and requires confirm=true (added here).
  sessions: (projectRoot?: string): Promise<SessionsView> =>
    request<SessionsView>(`/sessions${buildQuery(projectRoot)}`),

  sessionDetail: (
    sessionId: string,
    projectRoot?: string,
  ): Promise<SessionDetailView> =>
    request<SessionDetailView>(
      `/sessions/detail${buildQuery(projectRoot, { session_id: sessionId })}`,
    ),

  removeSession: (
    sessionId: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/sessions${buildQuery(projectRoot, {
        session_id: sessionId,
        confirm: "true",
      })}`,
      { method: "DELETE" },
    ),

  // Teams & Swarm collaboration workbench (design §17.3 P27). Reads are
  // read-only and never create team directories; removal is audited
  // server-side and requires confirm=true (added by this helper).
  teams: (projectRoot?: string): Promise<TeamsView> =>
    request<TeamsView>(`/teams${buildQuery(projectRoot)}`),

  teamDetail: (
    name: string,
    projectRoot?: string,
  ): Promise<TeamDetailView> =>
    request<TeamDetailView>(
      `/teams/detail${buildQuery(projectRoot, { name })}`,
    ),

  removeTeam: (
    name: string,
    projectRoot?: string,
  ): Promise<OperationResult> =>
    request<OperationResult>(
      `/teams${buildQuery(projectRoot, { name, confirm: "true" })}`,
      { method: "DELETE" },
    ),
};


