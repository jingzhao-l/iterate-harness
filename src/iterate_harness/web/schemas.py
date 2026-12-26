"""Pydantic response models for the WebUI management console (design §17.4).

Keeping explicit models makes the API contract self-documenting and lets
FastAPI emit JSON Schema + OpenAPI for the frontend's ``fetch`` client.
All models are read-side views over the ``iterate`` data layer; mutating
operations return :class:`OperationResult` with a machine-readable status.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

#: Operation outcome values used across mutating endpoints.
OperationStatus = Literal["ok", "conflict", "error"]
"""``conflict`` is reserved for concurrent-edit outcomes (e.g. a stale
config version); routes currently surface conflicts as HTTP 409 with a
``{"detail"}`` body instead, so only ``ok``/``error`` are produced today."""

#: Live iterate loop states (design §18.3 run state machine).
#:
#: ``pausing`` / ``stopping`` are the *pending-transition* states. A pause or a
#: stop only takes effect at the next round boundary or task-cancel, which can
#: be minutes away; without a state for the request, the badge kept reading
#: "运行中" after the operator clicked, and the answer to "did my click
#: register?" was a toast that vanished in three seconds.
RunState = Literal[
    "idle", "starting", "running", "paused", "pausing", "stopping", "stopped"
]

#: What kind of user input the loop is currently waiting for.
WaitingKind = Literal["none", "user_prompt", "user_select", "permission"]


class OperationResult(BaseModel):
    """Result of a mutating web operation."""

    status: OperationStatus
    message: str
    target: str | None = None
    detail: dict[str, Any] | None = None


class StatusResponse(BaseModel):
    """Dashboard aggregate (design §17.3 P1)."""

    project_root: str
    last_run: dict[str, Any] | None = None
    entry_count: int = 0
    latest_round: int = 0
    convergence: list[int] = Field(default_factory=list)
    budget: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    reports: list[dict[str, Any]] = Field(default_factory=list)
    audit_recent: list[dict[str, Any]] = Field(default_factory=list)


class TrendView(BaseModel):
    """Cross-run finding trend (design §17.3 P8)."""

    project_root: str
    generated_at: str
    has_data: bool
    total_runs: int
    tracked: int
    open: int
    fixed: int
    stubborn: int
    runs: list[dict[str, Any]] = Field(default_factory=list)
    latest: dict[str, Any] | None = None
    open_findings: list[dict[str, Any]] = Field(default_factory=list)
    stubborn_findings: list[dict[str, Any]] = Field(default_factory=list)
    open_by_dimension: dict[str, int] = Field(default_factory=dict)


class GateView(BaseModel):
    """Recipe-gate answers published to this project's decision log (design §17.3 P9).

    ``has_gate`` false means no round recorded one — absence, not a pass.
    ``rendered`` is the exact CLI text for the latest answer.
    """

    project_root: str
    generated_at: str
    has_gate: bool
    total: int
    latest: dict[str, Any] | None = None
    history: list[dict[str, Any]] = Field(default_factory=list)
    rendered: str


class SchedulesView(BaseModel):
    """Machine-level scheduled reviews and their execution history (design §17.3 P10).

    The cron registry and daemon are global to this machine, not scoped to a
    project, so this view carries no project root.
    """

    generated_at: str
    scheduler: dict[str, Any] = Field(default_factory=dict)
    jobs: list[dict[str, Any]] = Field(default_factory=list)
    history: list[dict[str, Any]] = Field(default_factory=list)


class DoctorView(BaseModel):
    """Environment self-check report (design §17.3 P11).

    ``checks`` is ordered failures/warnings first so a broken environment is
    visible at the top of the console page. Each check carries an executable
    ``remedy`` the operator can copy — never a stack trace, never a
    credential.
    """

    project_root: str
    generated_at: str
    ok: bool
    has_failures: bool
    has_warnings: bool
    summary: dict[str, int] = Field(default_factory=dict)
    checks: list[dict[str, Any]] = Field(default_factory=list)


class CapabilityProblem(BaseModel):
    """One reason a capability is missing or misconfigured (design §17.3 P12)."""

    kind: str
    name: str
    detail: str
    remedy: str = ""


class CapabilityTool(BaseModel):
    """A tool the engine registers for this project."""

    name: str
    description: str = ""
    required_args: list[str] = Field(default_factory=list)
    optional_args: list[str] = Field(default_factory=list)


class CapabilityCommand(BaseModel):
    """A slash command registered in this process."""

    name: str
    description: str = ""
    behavior: str = "unknown"
    behavior_detail: str = ""
    remote_invocable: bool = True
    remote_admin_opt_in: bool = False


class CapabilitySkill(BaseModel):
    """A bundled, user or plugin skill visible to this project."""

    name: str
    description: str = ""
    source: str = ""
    path: str = ""
    user_invocable: bool = True
    disable_model_invocation: bool = False
    model: str = ""


class CapabilityPlugin(BaseModel):
    """One discovered plugin and the artifacts it contributes."""

    name: str
    version: str = "0.0.0"
    description: str = ""
    enabled: bool = True
    path: str = ""
    skills: int = 0
    commands: int = 0
    agents: int = 0
    mcp_servers: int = 0


class CapabilityMcpServer(BaseModel):
    """One configured MCP server with its static validation result."""

    name: str
    transport: str = "unknown"
    target: str = "configured"
    status: str = "ok"
    issues: list[str] = Field(default_factory=list)
    remedy: str = ""


class CapabilitiesView(BaseModel):
    """Read-only capability inventory (design §17.3 P12).

    It is the console/CLI projection of the exact registries the engine loads.
    ``has_problems`` is true when a loader failed or an MCP server cannot start
    as configured; ``summary`` still counts everything that loaded.
    """

    project_root: str
    generated_at: str
    summary: dict[str, int] = Field(default_factory=dict)
    has_problems: bool = False
    problems: list[CapabilityProblem] = Field(default_factory=list)
    tools: list[CapabilityTool] = Field(default_factory=list)
    commands: list[CapabilityCommand] = Field(default_factory=list)
    skills: list[CapabilitySkill] = Field(default_factory=list)
    plugins: list[CapabilityPlugin] = Field(default_factory=list)
    mcp_servers: list[CapabilityMcpServer] = Field(default_factory=list)
    hooks: list[dict[str, Any]] = Field(default_factory=list)


class PermissionProblem(BaseModel):
    """A permission rule that cannot take effect as written (design §17.3 P16)."""

    kind: str
    name: str
    detail: str
    remedy: str = ""


class PermissionPathRule(BaseModel):
    """One effective path rule, in evaluation order."""

    pattern: str
    allow: bool


class PermissionToolRow(BaseModel):
    """One registered tool and its inferred read-only classification.

    ``read_only`` is ``None`` when the schema cannot be classified without a
    real call; the simulator then treats the call as mutating (fail-closed).
    """

    name: str
    description: str = ""
    read_only: bool | None = None


class PermissionsView(BaseModel):
    """The effective permission policy (design §17.3 P16).

    This is the merged policy the engine enforces — settings lists plus the
    iterate protected-path / risk-area / forbidden-pattern boundaries — so the
    console cannot show a policy that differs from a live decision.
    """

    project_root: str
    generated_at: str
    mode: str
    mode_label: str = ""
    mode_detail: str = ""
    iterate_enabled: bool = True
    summary: dict[str, int] = Field(default_factory=dict)
    has_problems: bool = False
    problems: list[PermissionProblem] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    denied_tools: list[str] = Field(default_factory=list)
    path_rules: list[PermissionPathRule] = Field(default_factory=list)
    allowed_commands: list[str] = Field(default_factory=list)
    denied_commands: list[str] = Field(default_factory=list)
    sensitive_paths: list[str] = Field(default_factory=list)
    risk_areas: list[str] = Field(default_factory=list)
    forbidden_patterns: list[str] = Field(default_factory=list)
    tools: list[PermissionToolRow] = Field(default_factory=list)


class PermissionCheckView(BaseModel):
    """One simulated tool-call decision (design §17.3 P16).

    ``verdict`` is one of ``allowed`` / ``confirm`` / ``denied``; the CLI maps
    it to exit codes 0 / 2 / 1 and the page renders it as a badge.
    """

    tool_name: str
    project_root: str
    generated_at: str
    read_only: bool
    read_only_source: str = "assumed"
    file_path: str = ""
    command: str = ""
    command_paths: list[str] = Field(default_factory=list)
    content_checked: bool = False
    mode: str
    mode_label: str = ""
    simulated_mode: str = ""
    verdict: str
    allowed: bool
    requires_confirmation: bool = False
    reason: str = ""


class RunSummary(BaseModel):
    """One decision-log entry in the runs overview (design §17.3 P2)."""

    index: int
    timestamp: str
    round: int
    type: str
    data: dict[str, Any] = Field(default_factory=dict)


class RunDiffView(BaseModel):
    """Two finished runs compared by finding fingerprint (design §17.3 P2).

    ``runs`` carries every finished run's metadata so the console can build its
    pickers from one response; the finding lists are worst-first.
    """

    project_root: str
    generated_at: str
    runs: list[dict[str, Any]] = Field(default_factory=list)
    from_run: dict[str, Any] | None = None
    to_run: dict[str, Any] | None = None
    counts: dict[str, int] = Field(default_factory=dict)
    new: list[dict[str, Any]] = Field(default_factory=list)
    fixed: list[dict[str, Any]] = Field(default_factory=list)
    regressed: list[dict[str, Any]] = Field(default_factory=list)
    unchanged: list[dict[str, Any]] = Field(default_factory=list)


class TimelineEntry(BaseModel):
    """One trajectory entry inside a run's timeline."""

    index: int
    timestamp: str
    round: int
    type: str
    data: dict[str, Any] = Field(default_factory=dict)


class CheckpointView(BaseModel):
    """Checkpoint state plus context (design §17.3 P3)."""

    exists: bool
    checkpoint: dict[str, Any] | None = None
    last_report: dict[str, Any] | None = None
    interrupted: bool = False


class ConfigView(BaseModel):
    """Configuration read view with credentials redacted (design §17.3 P6)."""

    exists: bool
    source: str
    path: str
    raw: dict[str, Any] = Field(default_factory=dict)
    effective: dict[str, Any] = Field(default_factory=dict)
    providers: dict[str, Any] = Field(default_factory=dict)
    active_profile: str = ""
    version: str = ""
    """Content hash of the on-disk config, used for optimistic concurrency.

    ``PUT /config`` accepts the version the editor loaded; if the file changed
    on disk in the meantime the write is rejected with ``409`` instead of
    silently clobbering a concurrent edit (e.g. the operator hand-edited the
    YAML in their editor while the WebUI form was open). Empty when the file
    does not exist yet.
    """


class ReportView(BaseModel):
    """A report file entry on the Reports page (design §17.3 P7)."""

    name: str
    path: str
    size: int
    modified: str | None = None


class ReportGenerateRequest(BaseModel):
    """Request body for generating a report artifact from the WebUI.

    The Reports page could only list/download artifacts that some CLI command
    had already written. Generating them on demand closes that gap: the same
    renderers the CLI uses (``report.html`` / ``replay.html`` / ``report.csv``)
    are invoked against the project's current decision log, then the new file
    appears in the list without leaving the console.
    """

    kind: Literal["html", "replay", "csv"] = "html"


class ReportGenerateResponse(BaseModel):
    """Result of generating one report artifact."""

    status: OperationStatus = "ok"
    kind: str
    name: str
    path: str
    size: int
    modified: str | None = None
    message: str = ""


# ---------------------------------------------------------------------------
# Start preflight (design §18.3 launch dialog)
# ---------------------------------------------------------------------------


PreflightStatus = Literal["ok", "warn", "block"]
"""One readiness check's outcome. ``block`` prevents launch; ``warn`` is
informational and still allows launch."""


class PreflightCheck(BaseModel):
    """One readiness check shown before launching an iterate loop."""

    id: str
    status: PreflightStatus
    title: str
    detail: str = ""
    remedy: str | None = None


class PreflightResponse(BaseModel):
    """Read-only readiness report for the WebUI launch dialog.

    Before this endpoint the dialog could only fail *after* the operator
    clicked 启动: a stale run lease, an invalid git ref, a clean worktree, a
    missing resume checkpoint or missing credentials all surfaced as one
    opaque 400/409 toast. The preflight answers the same questions up front
    and names the exact remedy for each blocker, so the operator can fix the
    environment before starting a loop.
    """

    project_root: str
    generated_at: str
    mode: Literal["review", "run", "resume"]
    changed: bool
    ref: str
    permission_mode: str
    ok: bool = True
    blockers: int = 0
    warnings: int = 0
    goal: str = ""
    rounds: int = 0
    config_source: str = "defaults"
    changed_file_count: int = 0
    changed_files: list[str] = Field(default_factory=list)
    active_run: dict[str, Any] | None = None
    driver: dict[str, Any] | None = None
    checks: list[PreflightCheck] = Field(default_factory=list)


class WorkspaceView(BaseModel):
    """A workspace entry on the Workspaces page (design §17.3 P4)."""

    name: str
    path: str
    kind: str
    active: bool = False
    detail: dict[str, Any] = Field(default_factory=dict)


class WorkspaceRemoveRequest(BaseModel):
    """Request body for removing a stale isolate worktree (design §17.3 P4)."""

    slug: str = Field(..., min_length=1, max_length=64)


class FindingsTriageRequest(BaseModel):
    """Request body for triaging one finding (design §17.3 P2).

    ``decision`` is ``approve`` (accept the finding / its suggested fix),
    ``reject`` (false positive — skip) or ``ignore`` (permanently intentional:
    persist a ``known_intentional`` entry so the engine filters it from the
    next round). The (file, line, dimension) triple is the dedup key mirroring
    ``runs.get_findings``.
    """

    file: str = Field(..., min_length=1)
    line: int | None = None
    dimension: str = ""
    decision: Literal["approve", "reject", "ignore"]
    note: str | None = Field(default=None, max_length=1000)


class FindingsTriageDismissRequest(BaseModel):
    """Request body for dismissing one persisted triage decision.

    Identifies the finding by its (file, line, dimension) dedup key — the same
    triple used by :class:`FindingsTriageRequest` and ``runs.get_findings``.
    """

    file: str = Field(..., min_length=1)
    line: int | None = None
    dimension: str = ""


class ScheduleUpsertRequest(BaseModel):
    """Request body for registering/updating the scheduled quick review.

    Mirrors ``ih iterate schedule add``: the console may only create the
    canonical ``iterate.review-changed`` job, for a project root the console
    is already allowed to serve. ``replace`` acknowledges that an existing
    job pointed at a *different* directory will be moved — without it the
    route answers 409 instead of silently retargeting someone's schedule.
    """

    project_root: str = ""
    schedule: str = Field(..., min_length=1, max_length=120)
    ref: str = Field(default="HEAD", min_length=1, max_length=200)
    rounds: int = Field(default=3, ge=1, le=20)
    mode: Literal["dry-run", "normal"] = "dry-run"
    timezone: str = Field(default="", max_length=64)
    timeout: int = Field(default=3600, ge=60, le=7200)
    replace: bool = False


# ---------------------------------------------------------------------------
# Chat / human-in-the-loop models (design §18.3)
# ---------------------------------------------------------------------------


class ChatMessage(BaseModel):
    """One chat-panel entry (system status, assistant question, user input)."""

    id: str
    role: Literal["system", "assistant", "user"]
    #: Message kind: ``text`` / ``question`` / ``select`` / ``permission`` /
    #: ``progress`` / ``status`` / ``error`` / ``tool``.
    kind: str = "text"
    content: str
    timestamp: str


class StartRequest(BaseModel):
    """Request body for starting an iterate loop (design §18.3)."""

    mode: Literal["review", "run", "resume"] = "review"
    changed: bool = False
    ref: str = "HEAD"
    #: Human-in-the-loop posture for this run. Defaults to ``default`` (defer
    #: to the configured/credential mode) so launching a loop from the
    #: auxiliary channel cannot silently escalate a console the operator
    #: configured to ask before writing. ``full_auto`` writes without asking;
    #: ``plan`` pauses on every write.
    permission_mode: Literal["full_auto", "plan", "default"] = "default"


class SendMessageRequest(BaseModel):
    """Request body for sending a chat message (answer or nudge)."""

    content: str = Field(..., min_length=1, max_length=8000)


class SelectOption(BaseModel):
    """One selectable option in a pause menu (mirrors the engine's shape).

    Field names match :func:`iterate_harness.iterate.prompts.pause_menu_options`
    (``value`` / ``label`` / ``description``), which the frontend renders as
    quick-action buttons in the chat panel (design §18.4).
    """

    value: str
    label: str
    description: str | None = None


class ControlRequest(BaseModel):
    """Request body for a run control command (pause/resume/stop)."""

    action: Literal["pause", "resume", "stop"]


#: Commands accepted by the cross-process control channel. Unlike
#: :class:`ControlRequest` (which controls a loop owned by this server), these
#: are appended to ``.iterate/run-control.jsonl`` for a headless run started in
#: another terminal. ``clear`` drops queued commands instead of appending one.
ControlChannelAction = Literal["nudge", "pause", "stop", "clear"]


class ControlPendingCommand(BaseModel):
    """One queued command as reported by ``iterate.control.read_pending``."""

    id: str = ""
    kind: str = ""
    content: str = ""
    createdAt: float = 0.0
    line: int = 0


class ControlRunInfo(BaseModel):
    """The state file a headless run publishes (``run-control.json``)."""

    run_id: str = ""
    pid: int = 0
    role: str = "console"
    status: str = ""
    started_at: float = 0.0
    started_at_iso: str = ""
    finished_at: float | None = None
    finished_at_iso: str | None = None


class ControlLeaseInfo(BaseModel):
    """The project run lease, when another front end holds it."""

    holder: str = ""
    role: str = ""
    pid: int = 0
    host: str = ""
    acquiredAt: float = 0.0


class ControlStatusView(BaseModel):
    """Read-only view of the cross-process control channel.

    Mirrors ``iterate.control.run_status`` so the CLI and the console cannot
    disagree about who is running, what is queued and whether the run is
    controllable. ``active`` means "this channel can act on it"; a TUI/WebUI
    run only sets ``leaseActive`` and must be controlled from its own UI.
    """

    project_root: str
    generated_at: str
    active: bool = False
    controllable: bool = False
    leaseActive: bool = False
    stale: bool = False
    run: ControlRunInfo | None = None
    lease: ControlLeaseInfo | None = None
    pending: list[ControlPendingCommand] = Field(default_factory=list)
    pendingCount: int = 0
    checkpoint: dict[str, Any] | None = None
    lastEntry: dict[str, Any] | None = None


class ControlCommandRequest(BaseModel):
    """Append (or clear) one cross-process control command.

    ``confirm`` is required for the two destructive actions (``stop`` and
    ``clear``) so a stray click cannot end a run or discard a queued nudge.
    """

    action: ControlChannelAction
    content: str = ""
    confirm: bool = False


class ControlCommandResult(BaseModel):
    """Result of appending/clearing a cross-process control command."""

    ok: bool = True
    action: str
    message: str
    command: ControlPendingCommand | None = None
    cleared: int = 0
    pendingCount: int = 0


class ChatRunStatus(BaseModel):
    """Live run status snapshot for the chat panel (design §18.3)."""

    state: RunState
    run_id: str = ""
    mode: str = ""
    project_root: str = ""
    round: int = 0
    new_findings: int = 0
    total_findings: int = 0
    cost_usd: float = 0.0
    converged: bool = False
    waiting_for: WaitingKind = "none"
    question: str | None = None
    options: list[SelectOption] | None = None
    permission: dict[str, Any] | None = None
    error: str | None = None
    message: str = ""
    #: The permission posture this run is actually under. It was tracked in the
    #: manager but never surfaced, so an operator could not tell that a run they
    #: launched from the WebUI was in ``full_auto`` — i.e. that the auxiliary
    #: channel had silently granted the loop write access without asking.
    #: Default matches the run manager's real default (``"default"``); claiming
    #: ``full_auto`` for a status built without an explicit value would mislabel
    #: a run that actually asks before every mutation.
    permission_mode: str = "default"
    #: Set when *another* process (typically the console) holds this project's
    #: run lease. The WebUI used to report ``idle`` in that case and offer to
    #: start a competing loop; this tells the operator who actually owns it.
    driver: RunDriver | None = None


class RunDriver(BaseModel):
    """The other front end that currently owns a project's iterate loop."""

    role: str = "unknown"
    """``console`` (CLI/TUI) or ``webui``."""

    pid: int = 0
    host: str = ""
    acquired_at: float = 0.0
    """Unix seconds when that process took the lease."""


#: One row of the agent roster — one worker the harness is currently
#: tracking, from any backend.
class AgentRow(BaseModel):
    """A single tracked worker (subprocess teammate, in-process teammate,
    or shell task) plus a bounded tail of what it last emitted."""

    id: str
    agent_id: str = ""
    """Swarm identity (``name@team``); empty for plain shell tasks."""
    team: str = ""
    kind: str = "other"
    """``subprocess`` / ``in_process`` / ``shell`` / ``other``."""
    backend: str = "subprocess"
    task_type: str = ""
    status: str = "unknown"
    running: bool = False
    description: str = ""
    status_note: str = ""
    progress: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    duration_s: float = 0.0
    return_code: int | None = None
    output_bytes: int = 0
    tail: str = ""
    cwd: str = ""


class AgentsView(BaseModel):
    """Roster of every worker the harness is tracking (design §17.3 P9)."""

    generated_at: str = ""
    total: int = 0
    truncated: bool = False
    running: int = 0
    failed: int = 0
    killed: int = 0
    completed: int = 0
    agents: list[AgentRow] = Field(default_factory=list)


#: Outcomes of a stop request. ``not_found`` / ``already_terminal`` are
#: truthful operator-facing answers, not server failures; ``error`` means the
#: manager raised, with the real exception in ``message``.
StopStatus = Literal["stopped", "not_found", "already_terminal", "error"]


class StopAgentResult(BaseModel):
    """Result of stopping one agent from the console."""

    status: StopStatus
    message: str
    id: str | None = None
    agent_id: str = ""
    status_now: str | None = None
    return_code: int | None = None


class AuditEntry(BaseModel):
    """One persisted audit-journal record (design §17.3 P13).

    The journal is append-only; this is the read-side projection shared by
    ``ih audit`` and ``GET /api/v1/audit``. ``summary`` is a free-form mapping
    of operation parameters (already redacted server-side on write).
    """

    timestamp: str = ""
    action: str = ""
    target: str = ""
    summary: dict[str, Any] = Field(default_factory=dict)


class AuditView(BaseModel):
    """Paged, filterable audit trail (design §17.3 P13).

    ``entries`` is newest-first; ``total`` is the count of *matching* entries
    before pagination, so the page can say "showing m of n" and page correctly.
    ``actions`` lists every distinct action prefix seen, for the filter
    dropdown; ``truncated`` is True when more matching entries exist beyond the
    page (offset + len(entries) < total).
    """

    project_root: str
    generated_at: str
    total: int = 0
    returned: int = 0
    offset: int = 0
    limit: int = 50
    truncated: bool = False
    actions: list[str] = Field(default_factory=list)
    entries: list[AuditEntry] = Field(default_factory=list)


class MemoryEntry(BaseModel):
    """One persistent memory file (design §17.3 P14)."""

    name: str
    title: str
    description: str = ""
    type: str = ""
    modified_at: str = ""
    body_preview: str = ""
    bytes: int = 0
    path: str = ""


class MemoryEntryPoint(BaseModel):
    """The project's MEMORY.md index."""

    name: str
    path: str
    exists: bool = False
    lines: int = 0
    bytes: int = 0
    preview: str = ""
    error: str | None = None


class MemoryInjectionFile(BaseModel):
    """One memory file as it appears in the prompt injection."""

    name: str
    title: str = ""
    chars_total: int = 0
    chars_included: int = 0
    truncated: bool = False


class MemoryInjectionView(BaseModel):
    """What the runtime prompt would inject for a given task (design §17.3 P14).

    Built by the same code path as the prompt itself, so the preview cannot
    drift from the model's actual context. ``truncated_files`` lists the
    memories that were clipped by the per-file character budget.
    """

    enabled: bool
    prompt: str = ""
    rendered: str = ""
    chars: int = 0
    files: int = 0
    max_files: int = 0
    max_entry_chars: int = 0
    entrypoint_lines_total: int = 0
    entrypoint_lines_included: int = 0
    entrypoint_truncated: bool = False
    truncated_files: list[dict[str, Any]] = Field(default_factory=list)
    included_files: list[MemoryInjectionFile] = Field(default_factory=list)
    reason: str = ""


class MemoryProblem(BaseModel):
    """A broken memory file or a dead MEMORY.md link."""

    name: str
    detail: str
    remedy: str = ""


class MemoryView(BaseModel):
    """Read-only project memory inventory (design §17.3 P14).

    The engine injects this bank into every runtime prompt; the console and
    ``ih memory`` share this model. ``matches`` is rank-ordered by the
    engine's relevance scorer when ``query`` is set; ``injection`` is present
    when ``prompt`` is set and carries the exact rendered prompt section.
    """

    project_root: str
    generated_at: str
    memory_dir: str
    exists: bool
    query: str = ""
    prompt: str = ""
    summary: dict[str, Any] = Field(default_factory=dict)
    entrypoint: MemoryEntryPoint
    entries: list[MemoryEntry] = Field(default_factory=list)
    matches: list[MemoryEntry] = Field(default_factory=list)
    injection: MemoryInjectionView | None = None
    problems: list[MemoryProblem] = Field(default_factory=list)


class MemoryCreateRequest(BaseModel):
    """Create/overwrite a memory file from the console (design §17.3 P14)."""

    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1)
    overwrite: bool = False


class SkillRow(BaseModel):
    """One loaded skill definition (design §17.3 skills workbench).

    ``source`` is the loader layer (``bundled`` / ``user`` / ``plugin``), while
    ``layer`` is the concrete directory layer the definition came from. A row
    whose ``primary_available`` is false is still reachable, but only through a
    secondary key (display name or alias) after a partial override.
    """

    name: str
    command_name: str = ""
    display_name: str = ""
    aliases: list[str] = Field(default_factory=list)
    description: str = ""
    source: str = ""
    source_label: str = ""
    layer: str = ""
    layer_label: str = ""
    path: str = ""
    base_dir: str = ""
    user_invocable: bool = False
    disable_model_invocation: bool = False
    model: str = ""
    argument_hint: str = ""
    invocation: str = ""
    model_available: bool = True
    primary_available: bool = True
    content_chars: int = 0
    content: str | None = None
    content_truncated: bool = False
    shadowed_by: dict[str, str] | None = None
    primary_shadowed_by: dict[str, str] | None = None


class SkillProblem(BaseModel):
    """A malformed SKILL.md or an advisory finding about a skill."""

    kind: str
    severity: str = "problem"
    name: str = ""
    path: str = ""
    detail: str = ""
    remedy: str = ""


class SkillConflictSide(BaseModel):
    """One claimant of a skill lookup key."""

    name: str = ""
    command_name: str = ""
    source: str = ""
    source_label: str = ""
    path: str = ""


class SkillConflict(BaseModel):
    """A lookup key claimed by more than one definition."""

    key: str
    winner: SkillConflictSide
    loser: SkillConflictSide


class SkillsView(BaseModel):
    """Read-only skill inventory and resolution report (design §17.3).

    Shared by ``ih skills`` and ``GET /api/v1/skills``. Counts always describe
    the whole project; ``query`` / ``source`` only narrow ``skills`` and
    ``shadowed``, so a filtered table never hides an unrelated problem.
    """

    project_root: str
    generated_at: str
    query: str = ""
    source: str = ""
    summary: dict[str, Any] = Field(default_factory=dict)
    skills: list[SkillRow] = Field(default_factory=list)
    shadowed: list[SkillRow] = Field(default_factory=list)
    problems: list[SkillProblem] = Field(default_factory=list)
    warnings: list[SkillProblem] = Field(default_factory=list)
    conflicts: list[SkillConflict] = Field(default_factory=list)


class SkillDetailView(SkillRow):
    """One resolved skill plus its content and any findings for its path."""

    effective: bool = True
    problems: list[SkillProblem] = Field(default_factory=list)


class HookDefinitionRow(BaseModel):
    """One registered lifecycle hook (design §17.3 P15)."""

    event: str = ""
    type: str = ""
    raw_type: str = ""
    matcher: str = ""
    detail: str = ""
    command: str = ""
    prompt: str = ""
    url: str = ""
    model: str = ""
    timeout_seconds: int = 30
    block_on_failure: bool = False
    source: str = "settings"
    headers: dict[str, str] = Field(default_factory=dict)
    # Static validation (dead command / bad URL / empty prompt). ``status`` is
    # "ok" or "warn"; ``issues`` names the concrete reason so the console can
    # show why a listed hook can never run.
    status: str = "ok"
    issues: list[str] = Field(default_factory=list)


class HookEventGroup(BaseModel):
    """All hooks registered for one lifecycle event."""

    event: str
    count: int = 0
    hooks: list[HookDefinitionRow] = Field(default_factory=list)


class HookLogEntry(BaseModel):
    """One persisted hook-execution journal record."""

    timestamp: str = ""
    event: str = ""
    hook_type: str = ""
    matcher: str = ""
    detail: str = ""
    model: str = ""
    success: bool = False
    blocked: bool = False
    reason: str = ""
    output: str = ""
    duration_ms: int = 0
    returncode: int | None = None
    status_code: int | None = None
    source: str = "settings"


class HooksView(BaseModel):
    """Read-only lifecycle-hook inventory (design §17.3 P15).

    The engine loads these hooks and runs them inline in front of tool calls
    and turn boundaries; the console and ``ih hooks list`` share this model.
    ``has_problems`` is true when a hook event name is unknown (which the
    loader would silently drop) or a loader failed; ``journal`` aggregates the
    project's hook-execution trail.
    """

    project_root: str
    generated_at: str
    summary: dict[str, Any] = Field(default_factory=dict)
    has_problems: bool = False
    problems: list[CapabilityProblem] = Field(default_factory=list)
    events: list[HookEventGroup] = Field(default_factory=list)
    journal: dict[str, Any] = Field(default_factory=dict)
    journal_events: list[str] = Field(default_factory=list)
    journal_types: list[str] = Field(default_factory=list)


class HookLogView(BaseModel):
    """Paged, filterable hook-execution trail (design §17.3 P15).

    ``entries`` is newest-first; ``total`` is the count of *matching* entries
    before pagination, so the page can say "showing m of n" and page correctly.
    ``events`` / ``types`` list the distinct values seen, for the filter
    dropdowns.
    """

    project_root: str
    generated_at: str
    total: int = 0
    returned: int = 0
    offset: int = 0
    limit: int = 50
    truncated: bool = False
    events: list[str] = Field(default_factory=list)
    types: list[str] = Field(default_factory=list)
    entries: list[HookLogEntry] = Field(default_factory=list)


class DefenseViolation(BaseModel):
    """One invariant violation that caused (or would cause) a rollback."""

    kind: str
    label: str
    detail: str


class DefenseEvent(BaseModel):
    """One defensive-kernel verdict from ``.iterate/defense-journal.jsonl``.

    ``rollback`` covers an edit that was reverted, ``invariant`` a guard
    verdict that allowed the edit to commit, and ``manual-check`` an operator
    trigger from ``ih defense check``. ``unmeasured`` is a first-class outcome:
    a guard that ran zero checks did not pass.
    """

    id: str = ""
    timestamp: str = ""
    kind: str = ""
    outcome: str = ""
    tool: str = ""
    path: str = ""
    trigger: str = ""
    reason: str = ""
    checks_run: int = 0
    duration_ms: int = 0
    rolled_back: bool = False
    violations: list[DefenseViolation] = Field(default_factory=list)


class DefenseAssumption(BaseModel):
    """The latest state of one statement declared by the agent."""

    statement: str
    status: str = "declared"
    detail: str = ""
    timestamp: str = ""
    round: str = ""


class DefensePolicy(BaseModel):
    """The effective invariant guard, resolved with the kernel's own rules.

    ``source`` is ``invariants`` / ``validation-fallback`` / ``disabled`` /
    ``none``; ``configured`` distinguishes an intentional empty section from a
    project that never configured a guard, and ``checks`` counts runnable
    checks after empty module lists are dropped.
    """

    source: str = "none"
    source_label: str = ""
    configured: bool = False
    enabled: bool = False
    ensure: list[str] = Field(default_factory=list)
    commands: dict[str, list[str]] = Field(default_factory=dict)
    modules: int = 0
    checks: int = 0
    dropped_empty_modules: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class DefenseView(BaseModel):
    """Read-only defensive-kernel inventory (design §17.3 P17).

    Shared by ``ih defense show`` and ``GET /api/v1/defense``. ``problems``
    holds entries that can never execute (and therefore roll every edit back),
    while ``recent_events``/``journal`` show what the guard actually did.
    """

    project_root: str
    generated_at: str
    has_problems: bool = False
    problems: list[CapabilityProblem] = Field(default_factory=list)
    policy: DefensePolicy = Field(default_factory=DefensePolicy)
    assumptions: list[DefenseAssumption] = Field(default_factory=list)
    assumption_summary: dict[str, int] = Field(default_factory=dict)
    journal: dict[str, Any] = Field(default_factory=dict)
    recent_events: list[DefenseEvent] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    journal_kinds: list[str] = Field(default_factory=list)
    journal_outcomes: list[str] = Field(default_factory=list)
    journal_tools: list[str] = Field(default_factory=list)


class DefenseJournalView(BaseModel):
    """Paged, filterable defensive-kernel trail, newest first."""

    project_root: str
    generated_at: str
    total: int = 0
    returned: int = 0
    offset: int = 0
    limit: int = 50
    truncated: bool = False
    kinds: list[str] = Field(default_factory=list)
    outcomes: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    entries: list[DefenseEvent] = Field(default_factory=list)


class ValidationCommandView(BaseModel):
    """One trusted command as written in ``validation.commands``."""

    group: str
    command: str


class ValidationView(BaseModel):
    """Trusted validation inventory for one project (design §17.3 P18).

    Shared by ``ih iterate validate --list`` and ``GET /api/v1/validation``.
    ``source`` is ``override`` when ``iterate.config.yaml`` was loaded and
    ``defaults`` when the project has no config; ``reason`` explains an empty
    inventory so the console can show the fix instead of a blank table.
    """

    project_root: str
    generated_at: str
    source: str
    configured: bool
    reason: str = ""
    commands: list[ValidationCommandView] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)


class ValidationRunRequest(BaseModel):
    """Run one trusted command; ``timeout_ms`` bounds wall-clock execution."""

    command: str = Field(..., min_length=1)
    timeout_ms: int = Field(120_000, ge=100, le=600_000)


class ValidationRunView(BaseModel):
    """Structured outcome of a console validation run.

    ``outcome`` is ``passed`` / ``failed`` / ``timeout`` / ``rejected`` — the
    same classifier the CLI prints, so a rejected command is never mistaken
    for a failing test suite. ``truncated`` says the captured output hit the
    server cap and is necessarily incomplete.
    """

    project_root: str
    command: str
    allowed: bool
    outcome: str
    exit_code: int
    timed_out: bool
    duration_ms: int
    stdout: str
    stderr: str
    reject_reason: str | None = None
    truncated: bool = False


class PersonalizationFact(BaseModel):
    """One environment fact auto-learned from past sessions.

    ``key`` is the stable identity the remove action takes; it is also what
    ``ih personalization list`` prints, so a fact can be removed from either
    surface without guessing.
    """

    key: str
    type: str
    label: str = ""
    value: str
    confidence: float = 0.0


class PersonalizationTypeCount(BaseModel):
    """Fact count for one extractor type (for the page's filter chips)."""

    type: str
    label: str
    count: int


class PersonalizationProblem(BaseModel):
    """A corrupt or stale local-rules store, with a copyable remedy."""

    kind: str
    detail: str
    remedy: str = ""


class PersonalizationView(BaseModel):
    """Read-only local environment-rules inventory (personalization workbench).

    The engine injects ``rules`` into every system prompt, but before this
    view the only way to see or correct it was to find an undocumented file
    under ``~/.iterate-harness/local_rules``. The same model feeds
    ``ih personalization list|export`` and the WebUI page.
    """

    project_root: str
    generated_at: str
    rules_path: str
    facts_path: str
    exists: bool
    facts_file_exists: bool
    rules: str = ""
    rules_chars: int = 0
    injected: bool = False
    facts: list[PersonalizationFact] = Field(default_factory=list)
    by_type: list[PersonalizationTypeCount] = Field(default_factory=list)
    last_updated: str | None = None
    problems: list[PersonalizationProblem] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)


class AppearanceProblem(BaseModel):
    """A theme/style/keybinding/voice problem with a copyable remedy."""

    section: str
    kind: str
    target: str = ""
    detail: str
    remedy: str = ""


class AppearanceThemeRow(BaseModel):
    """One available theme (builtin or custom)."""

    name: str
    source: str
    active: bool = False
    colors: dict[str, str] = Field(default_factory=dict)
    border_style: str = ""
    compact: bool = False


class AppearanceStyleRow(BaseModel):
    """One available output style."""

    name: str
    source: str
    chars: int = 0
    active: bool = False


class AppearanceBindingRow(BaseModel):
    """One bindable action and the keys currently mapped to it."""

    id: str
    label: str
    description: str = ""
    keys: list[str] = Field(default_factory=list)
    custom: bool = False
    supported_in: list[str] = Field(default_factory=list)


class AppearanceView(BaseModel):
    """Read-only appearance & input inventory (appearance workbench)."""

    project_root: str
    generated_at: str
    config_dir: str
    settings_path: str
    exists: bool
    active: dict[str, Any] = Field(default_factory=dict)
    themes: dict[str, Any] = Field(default_factory=dict)
    output_styles: dict[str, Any] = Field(default_factory=dict)
    keybindings: dict[str, Any] = Field(default_factory=dict)
    voice: dict[str, Any] = Field(default_factory=dict)
    problems: list[AppearanceProblem] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)


class SandboxProblem(BaseModel):
    """A sandbox configuration/availability problem with a copyable remedy."""

    section: str
    kind: str
    target: str = ""
    severity: str = "warning"
    detail: str
    remedy: str = ""


class SandboxBackendRow(BaseModel):
    """One sandbox backend (srt / docker) and its availability."""

    name: str
    label: str
    selected: bool = False
    supported: bool = False
    available: bool | None = None
    probed: bool = True
    reason: str = ""
    command: str | None = None
    remedy: str = ""
    install_hint: str = ""


class SandboxView(BaseModel):
    """Read-only sandbox workbench inventory (design §17.3 P24)."""

    project_root: str
    generated_at: str
    settings_path: str
    settings_exists: bool = False
    probe: bool = True
    platform: dict[str, Any] = Field(default_factory=dict)
    active: dict[str, Any] = Field(default_factory=dict)
    backends: list[SandboxBackendRow] = Field(default_factory=list)
    network: dict[str, Any] = Field(default_factory=dict)
    filesystem: dict[str, Any] = Field(default_factory=dict)
    docker: dict[str, Any] = Field(default_factory=dict)
    problems: list[SandboxProblem] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)


class SandboxPathCheckResponse(BaseModel):
    """Result of simulating the sandbox boundary for one path."""

    project_root: str
    path: str
    resolved_path: str
    mode: str
    allowed: bool
    reason: str
    rule_type: str | None = None
    rule_source: str | None = None
    rule_pattern: str | None = None
    backend: str = ""
    enforcement_note: str = ""


class ProviderProblem(BaseModel):
    """A provider/credential configuration problem with a copyable remedy."""

    section: str
    kind: str
    target: str = ""
    severity: str = "warning"
    detail: str
    remedy: str = ""


class ProviderProfileRow(BaseModel):
    """One merged provider profile with resolved auth and validation issues."""

    name: str
    label: str
    origin: str = "custom"
    active: bool = False
    valid: bool = True
    issues: list[str] = Field(default_factory=list)
    provider: str = ""
    api_format: str = ""
    auth_source: str = ""
    base_url: str = ""
    model: str = ""
    configured_model: str = ""
    default_model: str = ""
    last_model: str = ""
    credential_slot: str = ""
    credential_namespace: str = ""
    env_var: str = ""
    allowed_models: list[str] = Field(default_factory=list)
    context_window_tokens: int | None = None
    auto_compact_threshold_tokens: int | None = None
    signup_url: str = ""
    configured: bool = False
    auth_state: str = "missing"
    credential_source: str = "missing"
    missing_reason: str = ""
    remedy: str = ""


class ProviderAuthSourceRow(BaseModel):
    """One known API-key auth source and whether it is configured."""

    auth_source: str
    provider: str
    env_var: str
    configured: bool = False
    source: str = "missing"
    state: str = "missing"
    active: bool = False


class ProviderCredentialsView(BaseModel):
    """Sanitized metadata of credentials.json (never contains secret values)."""

    path: str
    exists: bool = False
    file_mode: str = ""
    permissions_ok: bool = True
    readable: bool = True
    corrupted: bool = False
    error: str = ""
    legacy_plaintext: bool = False
    providers: list[str] = Field(default_factory=list)
    entries: list[dict[str, Any]] = Field(default_factory=list)
    undecryptable: list[dict[str, str]] = Field(default_factory=list)
    keyring_available: bool = False


class ProviderActiveView(BaseModel):
    """Effective active profile after saved and environment overrides."""

    name: str
    label: str
    valid: bool = True
    provider: str = ""
    api_format: str = ""
    base_url: str = ""
    model: str = ""
    auth_source: str = ""
    configured: bool = False
    auth_state: str = "missing"
    credential_source: str = "missing"
    env_var: str = ""
    missing_reason: str = ""
    remedy: str = ""
    env_overrides: list[str] = Field(default_factory=list)


class ProviderView(BaseModel):
    """Read-only provider & auth workbench inventory (design §17.3 P25)."""

    project_root: str
    generated_at: str
    config_dir: str
    settings_path: str
    settings_exists: bool = False
    credentials_path: str
    credentials_exists: bool = False
    env_overrides: list[str] = Field(default_factory=list)
    active: ProviderActiveView
    profiles: list[ProviderProfileRow] = Field(default_factory=list)
    auth_sources: list[ProviderAuthSourceRow] = Field(default_factory=list)
    credentials: ProviderCredentialsView
    problems: list[ProviderProblem] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)


class SessionProblem(BaseModel):
    """A session/checkpoint integrity problem with a copyable remedy."""

    section: str
    kind: str
    target: str = ""
    severity: str = "warning"
    detail: str
    remedy: str = ""


class SessionRow(BaseModel):
    """One saved session snapshot plus resumability and issue flags."""

    session_id: str
    declared_session_id: str = ""
    file: str
    file_name: str
    source: str = "session"
    summary: str = ""
    model: str = ""
    created_at: str = ""
    created_at_epoch: float = 0.0
    message_count: int = 0
    size_bytes: int = 0
    is_latest: bool = False
    resumable: bool = False
    has_tool_metadata: bool = False
    has_iterate_state: bool = False
    iterate_state: dict[str, Any] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)
    corrupt: bool = False


class SessionCheckpointView(BaseModel):
    """Iterate-loop checkpoint state (``.iterate/checkpoint.json``)."""

    path: str
    exists: bool = False
    valid: bool = False
    error: str = ""
    round: int | None = None
    mode: str = ""
    converged: bool | None = None
    total_findings: int | None = None
    timestamp: float | None = None
    timestamp_iso: str = ""


class SessionResumeView(BaseModel):
    """Which resume path is available and the exact commands to run."""

    available: bool = False
    mode: str = "none"
    session_id: str = ""
    run_command: str = "ih iterate resume --run"
    session_command: str = ""
    latest_session_command: str = "ih iterate resume"
    interrupted: bool = False
    run_available: bool = False


class SessionsView(BaseModel):
    """Read-only sessions & recovery workbench inventory (design §17.3 P26)."""

    project_root: str
    generated_at: str
    sessions_dir: str
    sessions_dir_exists: bool = False
    sessions: list[SessionRow] = Field(default_factory=list)
    checkpoint: SessionCheckpointView
    last_run: dict[str, Any] | None = None
    resume: SessionResumeView
    problems: list[SessionProblem] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)


class SessionMessagePreview(BaseModel):
    """Sanitized preview row of one conversation message."""

    role: str = "unknown"
    preview: str = ""
    text_chars: int = 0
    tool_calls: list[str] = Field(default_factory=list)
    tool_results: int = 0
    images: int = 0


class SessionDetailView(BaseModel):
    """One session snapshot in detail (``ih sessions show`` / WebUI panel)."""

    project_root: str
    session_id: str
    summary: str = ""
    model: str = ""
    cwd: str = ""
    created_at: str = ""
    created_at_epoch: float = 0.0
    message_count: int = 0
    roles: dict[str, int] = Field(default_factory=dict)
    tool_call_count: int = 0
    tool_result_count: int = 0
    image_count: int = 0
    text_chars: int = 0
    system_prompt_chars: int = 0
    usage: dict[str, Any] = Field(default_factory=dict)
    tool_metadata_keys: list[str] = Field(default_factory=list)
    iterate_state: dict[str, Any] = Field(default_factory=dict)
    resumable: bool = False
    resume_command: str = ""
    show_command: str = ""
    preview_truncated: bool = False
    messages: list[SessionMessagePreview] = Field(default_factory=list)


class TeamProblem(BaseModel):
    """A team/member/permission/inbox integrity problem with a remedy."""

    section: str = "teams"
    kind: str
    target: str = ""
    severity: str = "warning"
    detail: str
    remedy: str = ""


class TeamAllowedPathView(BaseModel):
    """One team-level allowed-path rule."""

    path: str
    tool_name: str = ""
    added_by: str = ""
    added_at: float = 0.0


class TeamLeadView(BaseModel):
    """Lead pointer resolved against the team's member list."""

    agent_id: str = ""
    session_id: str = ""
    name: str = ""
    present: bool = False


class TeamMemberView(BaseModel):
    """One persisted team member (backend, status, worktree, prompt metadata)."""

    agent_id: str
    name: str = ""
    backend_type: str = ""
    status: str = ""
    is_active: bool = False
    agent_type: str = ""
    model: str = ""
    mode: str = ""
    color: str = ""
    joined_at: float = 0.0
    joined_at_iso: str = ""
    session_id: str = ""
    cwd: str = ""
    worktree_path: str = ""
    worktree_exists: bool = False
    tmux_pane_id: str = ""
    plan_mode_required: bool = False
    subscriptions: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)
    prompt_chars: int = 0
    issues: list[str] = Field(default_factory=list)


class TeamPermissionRow(BaseModel):
    """One pending or resolved permission request file."""

    id: str
    file_name: str = ""
    tool_name: str = ""
    worker_id: str = ""
    worker_name: str = ""
    description: str = ""
    status: str = ""
    created_at: float = 0.0
    created_at_iso: str = ""
    resolved_at: float | None = None
    resolved_at_iso: str = ""
    resolved_by: str = ""
    feedback: str = ""
    updated_input_present: bool = False
    permission_suggestions_count: int = 0
    issues: list[str] = Field(default_factory=list)


class TeamPermissionsView(BaseModel):
    """Pending/resolved permission requests and corrupt-file count."""

    pending: list[TeamPermissionRow] = Field(default_factory=list)
    resolved: list[TeamPermissionRow] = Field(default_factory=list)
    pending_count: int = 0
    resolved_count: int = 0
    corrupt_count: int = 0


class TeamInboxPreview(BaseModel):
    """Sanitized preview of one unread teammate message."""

    id: str
    message_type: str = ""
    sender: str = ""
    summary: str = ""
    timestamp_iso: str = ""


class TeamInboxView(BaseModel):
    """One discovered agent mailbox directory and its message counts."""

    agent_id: str
    dir: str = ""
    member_known: bool = False
    inbox_exists: bool = False
    unread: int = 0
    read: int = 0
    total: int = 0
    corrupt: int = 0
    orphan: bool = False
    size_bytes: int = 0
    issues: list[str] = Field(default_factory=list)
    unread_previews: list[TeamInboxPreview] = Field(default_factory=list)


class TeamRow(BaseModel):
    """One persisted team directory plus its members, permissions and inboxes."""

    name: str
    dir: str
    team_file: str
    team_file_exists: bool = False
    team_file_valid: bool = False
    valid: bool = False
    corrupt: bool = False
    description: str = ""
    created_at: str = ""
    created_at_epoch: float = 0.0
    lead: TeamLeadView = Field(default_factory=TeamLeadView)
    member_count: int = 0
    active_count: int = 0
    idle_count: int = 0
    stopped_count: int = 0
    pending_permission_count: int = 0
    resolved_permission_count: int = 0
    unread_message_count: int = 0
    read_message_count: int = 0
    corrupt_message_count: int = 0
    members: list[TeamMemberView] = Field(default_factory=list)
    team_allowed_paths: list[TeamAllowedPathView] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    permissions: TeamPermissionsView = Field(default_factory=TeamPermissionsView)
    inboxes: list[TeamInboxView] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    hidden_pane_ids: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    commands: dict[str, str] = Field(default_factory=dict)


class TeamsSummary(BaseModel):
    """Aggregate counts and severity for the teams workbench."""

    team_count: int = 0
    valid_team_count: int = 0
    corrupt_team_count: int = 0
    member_count: int = 0
    active_count: int = 0
    idle_count: int = 0
    stopped_count: int = 0
    unknown_status_count: int = 0
    pending_permission_count: int = 0
    resolved_permission_count: int = 0
    unread_message_count: int = 0
    read_message_count: int = 0
    corrupt_message_count: int = 0
    problem_count: int = 0
    error_count: int = 0
    warning_count: int = 0
    severity: str = "ok"


class TeamsView(BaseModel):
    """Read-only Teams & Swarm workbench inventory (design §17.3 P27)."""

    generated_at: str
    teams_root: str
    teams_root_exists: bool = False
    teams: list[TeamRow] = Field(default_factory=list)
    problems: list[TeamProblem] = Field(default_factory=list)
    summary: TeamsSummary = Field(default_factory=TeamsSummary)
    commands: dict[str, str] = Field(default_factory=dict)


class TeamDetailView(BaseModel):
    """One persisted team plus its filtered problems and copyable commands."""

    generated_at: str
    teams_root: str
    team: TeamRow
    problems: list[TeamProblem] = Field(default_factory=list)
    commands: dict[str, str] = Field(default_factory=dict)


class McpToolRow(BaseModel):
    """One tool exposed by a probed MCP server (design §17.3 P21)."""

    server: str
    name: str
    description: str = ""
    required: list[str] = Field(default_factory=list)
    optional: list[str] = Field(default_factory=list)


class McpResourceRow(BaseModel):
    """One resource exposed by a probed MCP server."""

    server: str
    name: str = ""
    uri: str
    description: str = ""


class McpServerRow(BaseModel):
    """One configured MCP server plus its static and live state.

    ``state`` is ``connected`` / ``failed`` after a probe, ``not_probed`` when
    only the static configuration was read, and ``invalid`` when the command or
    URL cannot work at all.
    """

    name: str
    transport: str = "unknown"
    target: str = "configured"
    source: str = ""
    source_label: str = ""
    status: str = "ok"
    state: str = "not_probed"
    detail: str = ""
    issues: list[str] = Field(default_factory=list)
    remedy: str = ""
    auth_configured: bool = False
    elapsed_ms: int | None = None
    tools: list[McpToolRow] = Field(default_factory=list)
    resources: list[McpResourceRow] = Field(default_factory=list)
    tool_count: int = 0
    resource_count: int = 0


class McpProblem(BaseModel):
    """A settings/plugin/config failure or an invalid server."""

    kind: str
    name: str
    detail: str
    remedy: str = ""


class McpView(BaseModel):
    """Live MCP server workbench (design §17.3 P21).

    Shared by ``ih mcp status`` and ``GET /api/v1/mcp``. With ``probe=false``
    no process is started; ``servers[].remedy`` always explains the next step.
    """

    project_root: str
    generated_at: str
    probe: bool = False
    timeout_seconds: float = 15.0
    summary: dict[str, Any] = Field(default_factory=dict)
    has_problems: bool = False
    problems: list[McpProblem] = Field(default_factory=list)
    servers: list[McpServerRow] = Field(default_factory=list)
    tools: list[McpToolRow] = Field(default_factory=list)
    resources: list[McpResourceRow] = Field(default_factory=list)


class PluginContributionRow(BaseModel):
    """One artifact a plugin contributes (skill / command / agent / tool / hook / MCP)."""

    kind: str = ""
    name: str = ""
    description: str = ""
    detail: str = ""
    path: str = ""


class PluginShadow(BaseModel):
    """A plugin skill that takes over a bundled, user or earlier plugin command."""

    key: str
    kind: str = ""
    detail: str = ""


class PluginProblem(BaseModel):
    """A reason a plugin is invisible, inactive or partly broken."""

    kind: str
    target: str = ""
    detail: str = ""
    remedy: str = ""
    severity: str = "error"
    path: str = ""


class PluginSearchPath(BaseModel):
    """One plugin root the runtime (or the workbench) scans."""

    path: str
    source: str = ""
    source_label: str = ""
    exists: bool = False
    active: bool = True
    note: str = ""


class PluginRow(BaseModel):
    """One discovered plugin with its contributions and problems."""

    name: str
    directory: str = ""
    version: str = ""
    description: str = ""
    path: str = ""
    source: str = "user"
    source_label: str = ""
    enabled: bool = True
    enabled_reason: str = ""
    installed: bool = False
    manifest_path: str = ""
    load_error: str = ""
    contributions: dict[str, list[PluginContributionRow]] = Field(default_factory=dict)
    counts: dict[str, int] = Field(default_factory=dict)
    problems: list[PluginProblem] = Field(default_factory=list)
    shadowed_skills: list[PluginShadow] = Field(default_factory=list)


class PluginsView(BaseModel):
    """Read-only plugin inventory (design §17.3 P22).

    Shared by ``ih plugins`` and ``GET /api/v1/plugins`` so the terminal and the
    console cannot disagree about which plugin is loaded, why it is disabled,
    or what it contributes.
    """

    project_root: str
    generated_at: str
    query: str = ""
    source: str = ""
    allow_project_plugins: bool = False
    search_paths: list[PluginSearchPath] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    plugins: list[PluginRow] = Field(default_factory=list)
    problems: list[PluginProblem] = Field(default_factory=list)
    warnings: list[PluginProblem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


__all__ = [
    "AgentRow",
    "AgentsView",
    "AuditEntry",
    "AuditView",
    "CapabilityProblem",
    "CapabilitiesView",
    "ChatMessage",
    "ChatRunStatus",
    "CheckpointView",
    "ConfigView",
    "ControlChannelAction",
    "ControlCommandRequest",
    "ControlCommandResult",
    "ControlLeaseInfo",
    "ControlPendingCommand",
    "ControlRequest",
    "ControlRunInfo",
    "ControlStatusView",
    "DefenseAssumption",
    "DefenseEvent",
    "DefenseJournalView",
    "DefensePolicy",
    "DefenseView",
    "DefenseViolation",
    "DoctorView",
    "FindingsTriageDismissRequest",
    "FindingsTriageRequest",
    "HookDefinitionRow",
    "HookEventGroup",
    "HookLogEntry",
    "HookLogView",
    "HooksView",
    "MemoryCreateRequest",
    "MemoryEntry",
    "MemoryEntryPoint",
    "MemoryInjectionFile",
    "MemoryInjectionView",
    "MemoryProblem",
    "MemoryView",
    "McpProblem",
    "McpResourceRow",
    "McpServerRow",
    "McpToolRow",
    "McpView",
    "AppearanceBindingRow",
    "AppearanceProblem",
    "AppearanceStyleRow",
    "AppearanceThemeRow",
    "AppearanceView",
    "SandboxBackendRow",
    "SandboxPathCheckResponse",
    "SandboxProblem",
    "SandboxView",
    "ProviderActiveView",
    "ProviderAuthSourceRow",
    "ProviderCredentialsView",
    "ProviderProblem",
    "ProviderProfileRow",
    "ProviderView",
    "SessionCheckpointView",
    "SessionDetailView",
    "SessionMessagePreview",
    "SessionProblem",
    "SessionResumeView",
    "SessionRow",
    "SessionsView",
    "TeamAllowedPathView",
    "TeamDetailView",
    "TeamInboxPreview",
    "TeamInboxView",
    "TeamLeadView",
    "TeamMemberView",
    "TeamPermissionRow",
    "TeamPermissionsView",
    "TeamProblem",
    "TeamRow",
    "TeamsSummary",
    "TeamsView",
    "OperationResult",
    "PersonalizationFact",
    "PersonalizationProblem",
    "PersonalizationTypeCount",
    "PersonalizationView",
    "PluginContributionRow",
    "PluginProblem",
    "PluginRow",
    "PluginSearchPath",
    "PluginsView",
    "PluginShadow",
    "PreflightCheck",
    "PreflightResponse",
    "PreflightStatus",
    "ReportGenerateRequest",
    "ReportGenerateResponse",
    "ReportView",
    "RunDriver",
    "RunState",
    "RunSummary",
    "SendMessageRequest",
    "SelectOption",
    "SkillConflict",
    "SkillConflictSide",
    "SkillDetailView",
    "SkillProblem",
    "SkillsView",
    "SkillRow",
    "StartRequest",
    "StopAgentResult",
    "StopStatus",
    "StatusResponse",
    "TimelineEntry",
    "ValidationCommandView",
    "ValidationRunRequest",
    "ValidationRunView",
    "ValidationView",
    "WaitingKind",
    "WorkspaceRemoveRequest",
    "WorkspaceView",
]
