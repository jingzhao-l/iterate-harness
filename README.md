<h1 align="center">
  <code>iterate-harness</code>
</h1>

<p align="center">
  <a href="README.md"><strong>English</strong></a> ·
  <a href="README.zh-CN.md"><strong>简体中文</strong></a>
</p>

<p align="center">
  <a href="https://www.npmjs.com/package/iterate-harness"><img src="https://img.shields.io/npm/dt/iterate-harness?label=Downloads&style=for-the-badge&color=2ea44f&logo=npm&logoColor=white" alt="npm downloads"></a>
</p>

<p align="center">
  <a href="#-quick-start"><img src="https://img.shields.io/badge/Quick_Start-5_min-blue?logo=github&logoColor=white" alt="Quick Start"></a>
  <a href="#-iterate-features"><img src="https://img.shields.io/badge/Iterate-7_tools-ff69b4" alt="Iterate Tools"></a>
  <a href="#-iterate-features"><img src="https://img.shields.io/badge/Modes-dry--run_|_normal-61DAFB" alt="Modes"></a>
  <a href="#-dual-mode-architecture"><img src="https://img.shields.io/badge/Task_Mode-code_%7C_iterate-7c3aed" alt="Task Modes"></a>
  <img src="https://img.shields.io/badge/python-%E2%89%A53.10-blue?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fregistry.npmjs.org%2Fiterate-harness%2Flatest&query=version&label=version&color=brightgreen" alt="Version">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow" alt="License"></a>
  <a href="https://github.com/jingzhao-l/iterate-harness"><img src="https://img.shields.io/github/stars/jingzhao-l/iterate-harness?style=social&label=Star" alt="Stars"></a>
</p>

---

**iterate** is an open-source project that gives AI coding assistants the
ability to **repeatedly review and fix code in multi-round autonomous loops**.
It targets a concrete pain point:

> AI assistants tend to "talk a lot but do little": a single conversation only
> touches a few lines, stops caring about the rest of the repo after glancing
> at one file, and rarely double-checks what they broke. iterate automates
> these closing chores — itemized review, per-dimension triage, fix, validate,
> and iterate again — so AI actually finishes changes and gets them right.

Within that ecosystem, **iterate-harness** is a dedicated agent harness for the
iterate review/fix loop: repeated multi-dimension code review until findings
**converge**, deterministic aggregation, atomic fixes validated every round,
and an append-only decision log that makes every iteration auditable. It is
one of **three interchangeable components** that share the same
`iterate.config.yaml` and dimension system:

- **[Core Skill + CLI](https://github.com/jingzhao-l/iterate-skill)** — a portable AI skill `/iterate` + `iterate` CLI. Conversation-driven multi-round iteration inside Trae / Claude Code / Cursor / Copilot / Codex and 25+ assistants.
- **iterate-harness** — a standalone headless engine (`ih`, npm: `iterate-harness`). **This repo** — runs the same loop in terminal / CI / git hooks, no conversational assistant needed.
- **[iterate-plugin](https://github.com/jingzhao-l/iterate-plugin)** — a dsh desktop-client plugin. Surfaces the iterate dashboard / review progress inside the dsh UI.

**Related project: [GlassPane](https://github.com/jingzhao-l/GlassPane).** This harness proves what
the *code* does; GlassPane proves what the *running app* does — a macOS runtime-verification engine
whose `gp_*` tools measure an accessibility tree, a pixel change and crash signals, and return an
evidence pack. The two exchange verifiable records through one published contract layer, so a round
here can treat a measured interface outcome as verified — see
[Two-way integration with GlassPane](#-two-way-integration-with-glasspane).

It is a **standalone agent harness** built around the iterate review/fix
loop: the kernel agent loop, React TUI, tool/skill/plugin systems and
permission layer are iterate-native, with the iterate semantic layer (ported
from the iterate skill's TypeScript implementation) plus the engine-level
convergence policy at its core.

The harness has been through two major version lines:

- **2.0 dual-mode architecture** — `task_mode` flips between `iterate` (the 1.x review/fix loop) and `code` (a general-purpose agent mode hardened by the defensive kernel) — see [#dual-mode-architecture](#-dual-mode-architecture).
- **2.1 headless expansion** — new CLI-first commands for unattended use: `validate` (one-off whitelisted validation in CI), `sessions` / `resume --session` (pick up any past run), `--template` review presets (`standard` / `strict` / `quick`), `batch` (multi-repo ranking), `schedule` + `cron` (scheduled reviews), `hook install` (pre-commit gate), and `report --pr` / `--html` (CI-friendly reporting).

> ⭐ If this project helps you, please consider giving it a GitHub star — it means a lot to open-source maintenance!

---

## 📑 Table of Contents

- [🚀 Quick Start](#-quick-start)
- [🔌 Model providers](#-model-providers)
- [🧭 Dual-mode architecture](#-dual-mode-architecture)
- [📖 Daily usage](#-daily-usage)
- [✨ Iterate features](#-iterate-features)
- [🔧 The seven iterate tools](#-the-seven-iterate-tools)
- [🔬 Two-way integration with GlassPane](#-two-way-integration-with-glasspane)
- [🧭 Architecture](#-architecture)
- [📦 Install & tests](#-install--tests)
- [🚑 Troubleshooting](#-troubleshooting)
- [📄 License & disclaimer](#-license--disclaimer)

---

## 🚀 Quick Start

```bash
# install (npm wrapper; needs Node + Python >= 3.10)
npm install -g iterate-harness
# ...or no-Node one-liner (macOS / Linux / WSL, Python only)
# curl -fsSL https://raw.githubusercontent.com/jingzhao-l/iterate-harness/main/scripts/install.sh | bash
```

Set your API key first:

```bash
export ANTHROPIC_API_KEY=your_key   # or use an OpenAI-compatible provider, see below
```

Launch the TUI to iterate interactively:

```bash
ih
```

Inside the REPL:

```
/iterate review        # dry-run: read-only multi-round review until convergence
/iterate personalize   # directional-key 9-category wizard (interactive select + question modals)
/iterate run           # normal mode: review → fix → validate → loop
/iterate status        # config + onboarding state + drift check
/iterate log           # tail the decision log
```

CLI-first instead — a minimal headless loop:

```bash
ih iterate onboard     # model-driven project scan → ITERATE.md + config + fingerprints
ih iterate review      # dry-run review until convergence
ih iterate run         # autonomous fix loop
```

> The first command to run in any project is `ih iterate onboard` (or the
> detection-only `ih iterate onboard --no-ai` when you don't want a model
> call). It generates the project knowledge base — the same `ITERATE.md` +
> `iterate.config.yaml` the skill ecosystem uses. Everything below assumes
> that's done.

---

## 🔌 Model providers

### 🐳 OrcaRouter — built-in gateway with free models

[OrcaRouter](https://www.orcarouter.ai/ref/ref_5eca75a9c809c95ab152) is a
built-in OpenAI-compatible gateway provider with **free models** — e.g.
`deepseek/deepseek-v4-flash-free` or the `orcarouter/free` router — billed at
**$0**, no token cost. All you need is an API key.

**No key yet?** Just press Enter at the key prompt and the signup page opens in
your browser (register through the link above, supporting the project):

```bash
ih setup orcarouter     # paste an existing key, or press Enter to open the signup page
```

Already have a key? Activate the built-in profile — **only one environment
variable is required** (`ORCA_KEY`); the base URL
(`https://api.orcarouter.ai/v1`) and default model (`orcarouter/auto`) are
baked in:

```bash
ih provider use orcarouter
export ORCA_KEY=sk-orca-...
```

> Free-tier note: free models still require an API key; long-context prompts
> can exceed the free-tier prompt cap (HTTP 429 without `Retry-After`), so they
> suit CI / lightweight reviews best.

### Other providers

Any OpenAI-compatible provider works. Manage them with:

```bash
ih provider list        # see available providers and their default models
ih provider use <name>  # activate a profile (interactively re-enter the key)
ih provider edit <name> # fix base_url / api_format / default_model / auth_source
ih provider status      # active profile, effective config, credential source/state, problems
ih provider validate --strict  # CI gate: exit 1 on errors (and, with --strict, warnings)
ih provider export --format markdown --output providers.md
```

---

## 🧭 Dual-Mode Architecture

Since v2.0, `task_mode` decides **what the agent does** (orthogonal to
`permission_mode`, which decides **what it may touch**):

- **`iterate`** (default) — the classic 1.x loop: deterministic multi-dimension review, per-dimension triage, atomic fixes validated every round, append-only decision log.
- **`code`** — general-purpose agent mode: the full toolset stays available, with the **defensive kernel** layered on so every edit is safe by construction.

Switch modes with `--task-mode` on the CLI or press **Tab** on an empty input
in the TUI (the vertical mode bar on the input's left edge and the mode label
beneath it recolor — primary for `code`, amber for `iterate`). Code-mode
workers spawned by the leader inherit the same defensive kernel, so subagents
write with the same guarantees (CLI → AppState → `agent_tool` → subprocess
backend, design §20.5).

### Defensive kernel (`code` mode)

Three mechanical guarantees (design §20.3.2) — enforced by code, never by
prompt:

1. **Atomic mutations** — every mutating file tool is snapshotted before it
   runs; a failed edit is rolled back automatically (fail-fast + atomic
   transaction).
2. **Invariant guarding** — after each successful mutation the project
   invariants are re-checked; a violation rolls the edit back and surfaces as a
   tool error the model must respond to. Invariants come from the
   `invariants` section of `iterate.config.yaml` (`ensure` file assertions +
   `commands` per-module command lists), falling back to `validation.commands`
   when no `invariants` section is configured. Commands run only on an EXACT
   match and refuse shell-chaining metacharacters.
3. **Assumption audit** — assumptions the agent declares via
   `record_assumption` are written to the decision log; a falsified assumption
   is a fail-fast signal.

```yaml
# iterate.config.yaml — declare project invariants for code mode
invariants:
  ensure:
    - pyproject.toml
    - src/main.py
  commands:
    syntax:
      - python -m py_compile src/main.py
    tests:
      - pytest -x
```

---

## 📖 Daily Usage

### Onboarding & project knowledge

```bash
ih iterate onboard            # model-driven scan → ITERATE.md + config + fingerprints
ih iterate onboard --no-ai    # detection-only fallback (no model call, channel=cli)
ih iterate status             # config + onboarding state + drift check
ih iterate refresh            # re-fingerprint manifests, report drift, refresh metadata
ih iterate reonboard          # backup, full model re-scan, preserve your user-owned region
ih iterate personalize        # 9-category wizard: constraints → config + ITERATE.md user region
ih iterate init               # detect the project, generate iterate.config.yaml (config only)
```

Onboarding note: `ih iterate onboard` first gates on a configured model
credential, then lets the model explore the project with its read tools
(manifests, 2-3 level directory tree, specs/tests/CI, README — never
`.env`/keys) and write `ITERATE.md` with byte-exact AI-maintained /
user-owned region markers. The harness validates the markers, captures SHA-256
manifest fingerprints and writes `iterate.config.yaml` — untrusted model
output never touches trusted config structure. Both files are byte-compatible
with the skill's onboarding (same markers, same `onboarding.fingerprints`
schema), so projects onboarded by either ecosystem interoperate. Every later
loop kickoff injects the `ITERATE.md` knowledge base into the system prompt,
and a drifted manifest (dependency bump, stack change) triggers a
non-blocking warning before reviews.

### Review & fix

```bash
ih iterate review                    # headless dry-run (stream-json output available)
ih iterate review --changed          # quick review: only files changed vs --ref (default HEAD)
ih iterate review --template strict  # review template: standard (default) / strict / quick
ih iterate run                       # headless autonomous fix loop
ih iterate run --template quick      # fix loop with a different review template
ih iterate validate --list           # list the trusted validation.commands (--json for scripts)
ih iterate validate "pytest -x"      # run a preconfigured validation command; prints allowed / reject_reason / exit_code
ih iterate validate "pytest -x" --timeout-ms 300000   # bounded run; a timed-out command's group is killed
ih iterate resume                    # resume the last session in the REPL
ih iterate resume --run              # headless: continue the last run from its checkpoint
ih iterate sessions                  # list saved sessions (--limit N, --json), then `ih iterate resume --session <id>`
# from a second terminal, while a headless run is going:
ih iterate control status            # who is running, where it is, what is queued
ih iterate control nudge "focus the next round on auth"   # inject an instruction at the next boundary
ih iterate control pause --reason "reviewing the plan"    # graceful stop, checkpoint kept
ih iterate control stop              # graceful stop for a run you no longer need
ih iterate control clear             # drop queued commands before they are applied
```

### Reports, logs & audit

```bash
ih iterate log            # tail the decision log
ih iterate log --trend    # thin cross-run library summary
ih iterate trend          # per-run new/fixed/regressed history + stubborn/open findings
ih iterate trend --json   # machine-readable trend report (for dashboards/CI)
ih iterate trend --fail-on-regression        # CI gate: fail if a fixed finding came back
ih iterate trend --fail-on-new high          # CI gate: fail on new high/critical findings
ih iterate diff           # compare two runs: new / fixed / regressed / unchanged findings
ih iterate diff --json    # machine-readable comparison (for scripts/CI)
ih iterate diff --from 2 --to 5   # pick any pair of finished runs
ih iterate triage list    # current findings + triage state (open/approved/rejected/ignored), numbered
ih iterate triage ignore 1,4-6 --reason "generated code"   # permanently intentional: engine filters it next round
ih iterate triage restore 1         # undo a permanent ignore (machine-added entries only)
ih iterate log --replay   # replay the whole run chronologically (relative timestamps)
ih iterate report         # render the final report (CI mode, see below)
ih iterate report --pr    # post/update the report as a PR comment (gh CLI, idempotent)
ih iterate report --github-summary   # append the Markdown report to $GITHUB_STEP_SUMMARY
ih iterate report --html  # single-file HTML report (convergence curve, diffs, shareable)
ih iterate doctor         # skill↔harness dimension-system consistency check
```

### Capabilities & readiness

```bash
ih capabilities                    # tools / commands / skills / plugins / MCP configs + problems
ih capabilities --json             # machine-readable inventory (scripts / dashboards)
ih capabilities --strict           # CI gate: exit 1 when any loader or MCP config is broken
ih capabilities --project-root /path/to/repo
ih doctor                          # machine readiness (credentials, data dir, sandbox, hooks)
ih provider status --json          # active profile, effective env overrides, credential source/state (never secrets)
ih provider validate --json        # CI gate: exit 1 on config/credential errors; --strict fails on warnings too
ih provider validate --strict --json
ih provider export --format markdown --output providers.md
ih audit                           # full WebUI audit trail (who changed what, when)
ih audit --action schedule         # filter by action prefix; --target/--since too
ih audit --format csv --out audit.csv  # export for a spreadsheet / compliance
ih memory list                     # the project memory bank the engine injects into prompts
ih memory search "fix pytest"      # rank memories by relevance (engine's own scorer)
ih memory preview "why is CI flaky"  # exactly what memory the prompt would inject
ih memory add "pytest quirks" --content "fixtures are slow; use -x"
ih memory remove pytest_quirks --yes
ih skills                         # effective skills + shadowed definitions, conflicts, problems
ih skills list --query review     # filter by name/command/alias/description/body
ih skills show review --raw       # the exact SKILL.md the model will read
ih skills validate --strict       # CI gate: exit 1 on broken files or shadowed skills
ih plugins                        # discovered plugins, enabled reason, contributions, shadowed skills
ih plugins list --source user     # filter: user / project / extra / invalid
ih plugins show demo              # one plugin: contributions, load errors, remedies
ih plugins validate --strict      # CI gate: exit 1 on a broken manifest or warning
ih plugins install ./my-plugin    # validate, then copy atomically into the user plugin dir
ih plugins remove demo --yes      # remove only a user-installed plugin directory
ih hooks list                     # lifecycle hooks registered (event/type/matcher/block)
ih hooks list --strict            # CI gate: exit 1 on an unknown hook event name
ih hooks log                      # the hook-execution trail: did my hook fire, and why not?
ih hooks log --event pre_tool_use --success false
ih hooks test session_start       # run that event's hooks now — no full run needed
ih hooks test pre_tool_use --tool-name bash --dry-run
ih hooks test stop --require-match --json   # CI gate: fail if nothing is registered
ih permissions                     # the merged policy the engine enforces
ih permissions show --json --strict  # CI gate: exit 1 on a rule that can never win
ih permissions check read_file --path .env  # would this call run / ask / be refused?
ih permissions check bash --command 'rm -rf build' --mode full_auto
ih defense show                    # the guard code mode will actually run (source, checks, problems)
ih defense show --json --strict    # CI gate: exit 1 on a check that can never run
ih defense journal                 # what the guard checked / rolled back, newest first
ih defense journal --kind rollback --limit 20
ih defense journal --format csv --out defense.csv  # export the trail
ih defense check                   # run the invariants now (records a manual-check verdict)
ih defense check --dry-run --json  # resolve + count without executing or recording
ih personalization                 # local env facts auto-learned and injected into every prompt
ih personalization list --rules     # + the exact text injected into the system prompt
ih personalization list --json      # machine-readable inventory (scripts / dashboards)
ih personalization show ip_address:10.0.0.1
ih personalization remove ip_address:10.0.0.1 --yes   # rebuilds rules.md from the rest
ih personalization clear --yes      # forget every learned fact (recovery from a corrupt store)
ih personalization export --format markdown --output rules.md
ih appearance                     # themes / output styles / keybindings / voice + problems
ih appearance list --json          # the same read-only model the WebUI page renders
ih appearance set theme solarized # persist a theme (unknown names are rejected)
ih appearance set output-style concise
ih appearance set voice on        # records the toggle; the UI still says if STT is missing
ih appearance bind ctrl+shift+p quit   # validated key + known action, written atomically
ih appearance unbind ctrl+shift+p
ih appearance validate --json     # CI gate: exit 1 on a broken theme/style/keybinding
ih appearance export --format markdown --output appearance.md
ih sandbox                         # backends / network / filesystem policy / Docker config + problems
ih sandbox status --json           # same read-only model the WebUI page renders (add --no-probe to skip docker info)
ih sandbox check src/main.py --mode write   # path-boundary simulation: exit 0 allowed, 1 denied
ih sandbox check .env --mode read  # deny rules win over allows
ih sandbox validate --json         # CI gate: exit 1 on errors; --strict also fails on warnings
ih sandbox export --format markdown --output sandbox.md
ih sessions                        # session snapshots + checkpoint + exact resume commands + problems
ih sessions list --json            # same read-only model the WebUI page renders
ih sessions show <session-id>      # roles, tools, iterate_state, message previews, resume command
ih sessions validate --json        # CI gate: exit 1 on corrupt snapshots/checkpoint; --strict fails on warnings too
ih sessions export --format markdown --output sessions.md
ih sessions remove <session-id> --yes  # remove one snapshot (and matching latest.json only)
ih teams                           # persisted teams, permissions, inboxes, members and problems
ih teams list --json               # same read-only model the WebUI page renders (--limit 1..100)
ih teams show <team-name>          # lead, members, allowed paths, permission requests, inbox previews
ih teams validate --json           # CI gate: exit 1 on team problems; --strict also fails on warnings
ih teams export --format markdown --output teams.md
ih teams remove <team-name> --yes  # delete one team directory (refuses active workers and symlinks)
ih mcp status                      # start each configured MCP server once: state, tools, resources
ih mcp status --offline            # static validation only (never starts a process)
ih mcp status --server filesystem --timeout-ms 60000 --json
ih mcp tools                       # probe and list only the discovered tool contracts
ih mcp call filesystem read_file --args '{"path": "README.md"}'
ih mcp read filesystem file:///repo/README.md
```

### Team & live workers

```bash
ih iterate agents           # every worker the harness is tracking, running first
ih iterate agents --json    # machine-readable roster (id/team/kind/status/duration/output)
ih iterate agents --tail 0  # sizes only, no output payloads (cheap for polling)
ih iterate agents --status running --limit 50
ih iterate agents --stop reviewer@team1 --confirm   # stop one worker by task id or name@team
```

### Batch & scheduling

```bash
ih iterate batch a/ b/                  # review multiple repos sequentially, rank worst-first
ih iterate schedule add "0 9 * * 1-5"   # daily changed-only quick review (cron, UTC)
ih iterate cron start|stop|status|history  # manage the background cron scheduler daemon
```

### Git-hook integration

```bash
ih iterate hook install   # managed pre-commit hook: 1-round changed-only gate
```

> TUI equivalents: `/iterate` slash commands expose the same loops through
> different entries; `/iterate` with no argument prints the project's status, and a
> subcommand that does not exist prints the current list.

---

## ✨ Iterate Features

### Review engine & loop

- **Deterministic review engine** — `iterate_review` plan / aggregate / meta-review: cross-round dedupe, `known_intentional` filtering, severity sort, convergence math, 6-check report audit — all pure computation, zero LLM judgment.
- **Two modes** — `dry-run` (read-only review, never touches files) and `normal` (review → atomic fix → validate → loop, validation failure rolls the round back via git isolation).
- **Engine-enforced convergence** — `IterateLoopPolicy` lives in the kernel query loop: round caps, convergence auto-stop and next-round steering cannot be prompt-injected away.
- **Cross-terminal intervention channel** — a headless `ih iterate run` / `review` used to be a black box: once started, the only way to influence it was `Ctrl-C`, which killed the process mid-round. The run now publishes `.iterate/run-control.json`, and `ih iterate control status|nudge|pause|stop|clear` from a second terminal acts on it at the next round boundary. `nudge` prepends an instruction to the next-round message (the same path as the WebUI nudge box); `pause`/`stop` end the loop gracefully, keep the checkpoint resumable and record the intervention in the decision log; `status` is read-only and distinguishes a controllable headless run from a TUI/WebUI run that holds the lease but has its own controls. Sending a command with no live run is refused with a remedy instead of writing into a journal nobody reads. The WebUI **Dashboard** reaches the same channel (see the console section below), so the run can be nudged or stopped from the browser without a second terminal.
- **Findings triage** — `iterate_triage`: walk findings with `y` fix / `n` skip / `a` always-ignore; `a` persists to `known_intentional` so future rounds filter it automatically. The same decision is reachable without a model session: `ih iterate triage list|ignore|restore` (numbered selectors, severity/dimension/file filters, `--dry-run`, `--json`) writes the stores the engine actually reads, and the Runs page's **永久忽略 / permanently ignore** button performs the same write. A rollback keeps the two halves consistent: if the journal record cannot be written, the filter entries are removed again, so a finding is never hidden without a record.
- **Per-fix diff approval** — `require_fix_approval` routes every file write during a normal-mode loop through an interactive prompt with an inline diff preview — even in full-auto mode; hard denials are never downgraded.
- **Esc intervention** — press Esc mid-loop: the loop pauses at the next round boundary and opens a directional-key menu (skip top finding / narrow dimensions / stop / resume); a second Esc force-interrupts the turn.
- **Breakpoint resume** — the TUI startup panel summarizes the last finished run (verdict, rounds, severity buckets, last intervention) and `/iterate resume` continues from the decision log with re-verification of still-reproducing findings. The same checkpoint is resumable without a REPL: `ih iterate resume --run` continues an interrupted/paused headless run (the counterpart of `ih iterate control pause|stop`) and, when a newer checkpoint exists, reports that unfinished run instead of an older completed one.
- **Finding trend library** — every finished run fingerprints findings (`file\|line\|dimension`) into `.iterate/trend-library.json`; `ih iterate log --trend` / `/iterate trend` report new / fixed / regressed / stubborn (3+ runs) findings across runs.
- **Per-run trend history** — `ih iterate trend` reconstructs every finished run from the decision log and shows what that run **added, fixed, or regressed**, plus open/stubborn findings; `--fail-on-regression` / `--fail-on-new <severity>` turn it into a CI gate. The same view is a page in the WebUI (see below).
- **Run comparison** — `ih iterate diff [--from N] [--to M] [--json]` answers "what changed between these two runs?" by classifying every finding against the earlier run: new / fixed / regressed / unchanged. It joins the decision log to the engine's fingerprint diff, and regressions are resolved against the trend library's fixed records, so a finding fixed earlier and present again is never reported as merely "new". The same comparison is a WebUI page (below).
- **Team roster & stop channel** — `ih iterate agents` is the one place that could answer "which worker is stuck and why": subprocess teammates, in-process teammates and plain shell tasks all register the same task-manager store, and the roster is that store's projection — running first, with kind/backend, elapsed time, output size and a bounded output tail. `--stop <id> --confirm` is the matching intervention channel (task id or `name@team`, audited server-side). The WebUI has the same view as a live page.

### Reports & integration

- **Convergence dashboard** — live React TUI panel: per-round findings trend, per-dimension counts with per-dimension USD estimates, running metered cost, converged badge.
- **CI / PR mode** — `ih iterate report --github --fail-on high` turns the final report into GitHub Actions annotations with a severity-based exit-code gate for PRs; `--pr` posts (and on later runs UPDATES) a Markdown report comment via the gh CLI (marker lookup paginates, so giant PRs stay idempotent); `--github-summary` appends the same Markdown report to `$GITHUB_STEP_SUMMARY` (auto-enabled when GitHub sets it, `--no-github-summary` opts out) so the run summary is visible without a PR — every failure mode degrades gracefully, never breaking the exit-code policy. The WebUI **Reports** page can download any artifact (including multi-megabyte HTML reports that are too large for inline preview) and generate `report.html` / `replay.html` / `report.csv` from the current decision log on demand.
- **HTML single-file report** — `ih iterate report --html` renders the run as ONE offline `.html` file: SVG convergence curve, severity/dimension bars, findings table with failure scenarios, and colorized per-fix diffs — share it as a CI artifact.
- **Decision replay** — `ih iterate log --replay` re-plays the run chronologically with relative timestamps (`[+90s] r1 review_result newFindings=3`) — watch how the loop unfolded like a recording.
- **Changed-only quick review** — `--changed [--ref <ref>]` (CLI + `/iterate review --changed`) pins the whole loop to the git delta: the kickoff, review plan and every reviewer prompt carry the explicit changed-file listing.
- **Batch ranking** — `ih iterate batch repoA repoB …` reviews multiple repos sequentially and ranks them worst-first by a severity-weighted score; one failing repo never kills the batch.
- **Scheduled review** — `ih iterate schedule add "0 9 * * 1-5"` registers a cron job that runs the changed-only quick review daily (UTC) with `--clean-ok`; new-vs-stubborn findings surface via the trend library. The WebUI **Schedules** page (`g s`) shows the registry, the next run and the last executions — and is also where you register, pause or delete a plan now, so "did last night's run pass?" no longer needs a terminal (see the console page below).
- **Cron scheduler daemon** — `ih iterate cron start|stop|status|history` manages the background daemon that executes scheduled jobs — start it once, scheduled reviews keep running unattended, historizable (`--limit`, `--json`).
- **Environment self-check** — `ih doctor` diagnoses the local machine in one network-free pass: interpreter floor, package import, config parse, active-profile credential presence (never the secret itself), data-dir writability, project/git state, iterate config + trusted validation commands, run-lease state, Docker sandbox availability and the pre-commit hook — each with an executable `remedy`. Exit code is CI-friendly (1 on a hard failure, or on any warning with `--strict`); `--json` is for scripts. The WebUI **自检** page (`g k`) renders the same report, so "is this machine ready to iterate?" no longer needs a terminal.
- **Capability inventory** — `ih capabilities` answers "what can this project's agent actually use, and why is a capability missing?" in one network-free read: every registered tool (with required/optional schema arguments), slash command (read-only / stateful), bundled/user/plugin skill, enabled plugin and MCP server config, plus static MCP checks for a missing executable, malformed URL or missing `cwd` — each problem carries a copyable remedy. `--json` is stable for scripts and `--strict` exits 1 on any problem, so a broken MCP server fails CI before a run does. The WebUI **Capabilities** page (`g n`) is the same inventory with category chips, search and a problem-first table; it never starts a server, model or tool.
- **MCP server workbench** — the static capability list can say "the command exists and the URL parses", but not "is the server actually connected, what tools does it expose, and why did it fail?". `ih mcp status|list|tools|call|read` and the WebUI **MCP 服务** page (`g q`) answer that with an explicit, bounded probe: each configured server is started once, its tools and resources are listed, then it is shut down again. Nothing starts until asked, `--offline`/`probe=false` only validates the configuration, and every probe is clamped by `--timeout-ms` (default 15 s, max 300 s) so a hung server cannot pin a terminal or the console. Failures carry a copyable remedy instead of a stack trace; a statically invalid server is reported as `invalid config` and is not started; names come from the same merge as a real run (settings + enabled plugins, plugin servers namespaced) with provenance shown; URLs and error details are redacted (userinfo password, sensitive query parameters, header/env secrets) so a hosted endpoint's token never reaches a log or the page. `ih mcp call` / `ih mcp read` run one tool or resource without spending a model turn, and the page offers the same one-shot command per tool/resource. Read-only with respect to the project and settings; the WebUI never probes unless the operator clicks 探测.
- **Audit trail** — `ih audit` reads the console's full audit journal (`.iterate/web-audit.jsonl`): every mutating operation with timestamp, action, target and parameter summary, filtered by action prefix / target substring / start time, paged newest-first, and exported as Markdown / CSV / JSON for a spreadsheet or an incident report. The WebUI **审计** page (`g u`) is the same reader with the filters in the browser, so "who changed what, when?" no longer needs a terminal.
- **Project memory bank** — the engine injects persistent project memory (a `MEMORY.md` index plus topic files, under the harness data dir) into every runtime prompt, but until now the operator could only see it from the REPL's `/memory` command. `ih memory list|search|show|preview|add|remove` and the WebUI **记忆** page (`g m`) expose the same bank read-only, run the engine's own relevance search, and preview — through the *same code path as the prompt* — exactly what the model would be told for a task, including which memories were clipped by the per-file budget. `ih memory add`/the console's create form refuse to overwrite an existing file unless asked, so a stray save never silently replaces remembered context.
- **Skills workbench** — skills are the main extensibility surface, but until now the only views were the flat capability list and the REPL's `/skills` command. Neither could answer "which definition is effective?", "why did my custom `review` skill not replace the bundled one?", "what is actually in the file the model reads?", or "is this SKILL.md malformed?". `ih skills` / `ih skills list|show|validate` and the WebUI **技能** page (`g y`) replay the loader's exact layer order (bundled → user → extra → plugin) and show the **effective** definition, every fully **shadowed** one, every lookup-key **conflict**, and frontmatter/encoding **problems** with copyable remedies. `show` prints the resolved metadata and full (bounded) content; unknown names get close-match suggestions; `validate --strict` is a CI gate (0 healthy, 1 problems or warnings). Read-only: no skill is executed and no directory is created. The same check runs inside `ih doctor` (`skills`).
- **Plugins workbench** — a plugin can add skills, commands, agents, tools, hooks and MCP servers at once, but until now the only trace of one was a count in `ih capabilities` (`plugins: 0 (0 enabled)`) or a log line during a run. A plugin that failed to parse, sat in a project directory while `allow_project_plugins` was false, or silently shadowed a bundled skill was effectively invisible. `ih plugins` / `ih plugins list|show|validate|install|remove` and the WebUI **插件** page (`g e`) read the same manifests, discovery roots and loader the runtime uses and show, per plugin: source, install directory, enabled/disabled **reason**, every contributed skill/command/agent/tool/hook/MCP server, skills that override a bundled or user definition, and every problem (invalid manifest, blocked project plugin, missing `plugin.json`, unreadable `SKILL.md`, malformed hooks/MCP JSON, duplicate names) with a copyable remedy. `validate --strict` is a CI gate (0 healthy, 1 problems, or warnings with `--strict`); unknown names get close-match suggestions. `install` validates the manifest first and stages + atomically swaps the copy, so an interrupted install can never leave a half-written plugin; `remove` only touches a direct child of the user plugin directory that actually contains a manifest, and refuses ambiguous names. Discovery is read-only: merely listing plugins never creates `~/.iterate-harness/plugins`. The same inventory feeds a new `plugins` check in `ih doctor`.
- **Appearance & input workbench** — themes, output styles, keybindings and voice mode were all read from settings, but the only UI was a slash command: a malformed custom theme silently vanished, a custom output style colliding with a builtin was ignored without explanation, `keybindings.json` was parsed and then never applied, a custom palette never reached the default React terminal, and voice mode could be enabled in a build with no STT while the reason stayed hidden in the REPL. `ih appearance` / `list|show|set|bind|unbind|validate|export` and the WebUI **外观与输入** page (`g i`) share one read-only inventory: every theme (builtin vs user, with a real palette swatch), every output style, the resolved keybinding map with which terminal honours each action, whether voice is available and why, and every problem with a copyable remedy. `set`/`bind` validate first and write atomically; `validate --json` is a CI gate. The same state now actually takes effect: custom themes are shipped to the React terminal through `theme_config`, and the resolved bindings are applied by both the Textual keymap and the React key matcher (`ctrl+l` clear, `ctrl+k` Vim, `ctrl+v` voice, `ctrl+t` tasks by default). Reads never create the themes/styles directories, and a broken file is reported instead of being skipped in silence.
- **Provider & auth workbench** — profiles and credentials are the most security-sensitive configuration, yet until now they were visible only piecemeal: `ih provider list` showed defaults, `ih doctor` showed one active credential, and a profile-scoped `credential_slot` masked by a provider-level key looked configured until a run failed. `ih provider` / `status|validate|export` and the WebUI **Provider 与认证** page (`g ;`) share one read-only inventory: the active profile after environment overrides (showing only the winning variable names, never values), every merged builtin/custom/override/legacy profile in precedence order, effective model/provider/API format/base URL, each profile's credential source and state (`env` / `file` / `keyring` / `local` / `settings` / `missing` / `unreadable`), credential-file corruption, loose permissions, legacy plaintext and undecryptable entries, and every validation problem with a copyable remedy (invalid `auth_source` / `api_format` / `base_url` / `allowed_models` / context or auto-compact limits, duplicate credential slots, active profile missing or invalid). `ih provider validate --strict --json` is a CI gate (exit 1 on errors; with `--strict`, warnings too). No secret value is ever emitted, and merely reading the inventory never creates the config directory, writes files or migrates plaintext. The same revision makes all `AUTH_SOURCE_ENV_VARS` visible in `ih provider`/auth status, fixes `ih doctor`'s env hint for `orcarouter_api_key` (`ORCA_KEY`), and makes slot-scoped profiles resolve their own slot instead of inheriting a provider-level key or settings entry.
- **Sessions & recovery workbench** — resuming interrupted work has two paths, saved REPL session snapshots under `~/.iterate-harness/data/sessions/<project>-<hash>/` and the iterate checkpoint at `.iterate/checkpoint.json`, but until now no single place answered which snapshots exist, which one is `latest`, how many messages/tools they hold, which are actually resumable, which file is corrupt or mismatched, or whether the last iterate run was interrupted and whether to resume with `ih iterate resume --run` or `--session <id>`. `ih sessions` / `list|show|validate|export|remove` and the WebUI **会话与恢复** page (`g ,`) share one read-only inventory (`sessions/inventory.py`): every snapshot with source, model, message/tool counts, `iterate_state` summary, size, creation time and issues; a problem-first list (bad JSON, wrong shape, non-list `messages`, malformed message entries, `message_count` mismatch, oversized snapshot, `latest.json`-only copy, invalid filename, id mismatch, non-regular/symlinked file, bad checkpoint, unreadable sessions directory) each with a copyable remedy; the effective resume entry (`checkpoint` / `session` / `none`) with the exact command; and a per-session detail view with role counts, tools, message previews and iterate state. `validate --strict --json` is a CI gate (exit 1 on errors; `--strict` also fails on warnings). `remove <id> --yes` / `DELETE /api/v1/sessions` (`confirm=true`, audited as `sessions.remove`) validates the id, refuses symlinks or non-regular files, and deletes `latest.json` only when it is a regular file whose `session_id` matches the removed snapshot. Reads never create the sessions directory, data directory or `.iterate/`, and the same inventory feeds a new `sessions` check in `ih doctor`.
- **Teams & Swarm collaboration workbench** — persisted teams live under `~/.iterate-harness/teams/<name>/` (`team.json`, `permissions/pending|resolved`, `agents/<id>/inbox`, member worktrees) but until now only the engine read them: there was no way to see which teams are valid, who leads them, which members and allowed paths they declare, which permission requests are pending or resolved, who has unread messages, or which files are corrupt. `ih teams` / `list|show|validate|export|remove` and the WebUI **团队协作** page (`g .`) share one read-only inventory (`swarm/teams_inventory.py`): team identity/lead/members/metadata/allowed paths/worktrees, permission request filenames/status/field types/size, agents and inbox messages (orphan or invalid agents, bad JSON, wrong shape/type, oversized files; unread previews newest-first, up to 5, files over 1 MiB skipped), plus error/warning/info problems each with a copyable remedy and worst-severity summary counts. `validate --strict --json` is a CI gate (exit 1 on errors; `--strict` also fails on warnings). Safe removal (`swarm/teams_store.py`, `remove <name> --yes` / `DELETE /api/v1/teams?confirm=true`, audited as `teams.remove`) validates the team name, refuses symlinked roots/teams, non-directories and out-of-bounds paths, and blocks while any background task still belongs to the team (`metadata.team` or `agent_id` ending in `@<team>`); a successful delete only touches `~/.iterate-harness/teams/<name>` and reports bounded `removed_files` plus the full count. Reads never create the teams or data directory, empty states never fabricate directories, and the same inventory feeds a new `teams` check in `ih doctor` (18th check).
- **Sandbox workbench** — sandboxing lives under `settings.sandbox`, but until now the only surface was `ih doctor` probing Docker: an enabled `srt` backend was reported as "not enabled", Docker silently ignored domain rules, allow/deny path overlaps and malformed Docker limits failed quietly, and asking "would this path stay inside the boundary?" meant waiting for a tool call to fail. `ih sandbox` / `status|check|validate|export` and the WebUI **沙箱** page (`g z`) share one read-only inventory (`sandbox/inventory.py`): separate `srt` and Docker probes (with `--no-probe` / `probe=false` skipping `docker info` and reporting `unknown` honestly), availability reasons with copyable remedies, effective network/filesystem policy, sanitized Docker config (`extra_env` values are never emitted, only keys), and configuration problems — invalid backend, unavailable backend (error or warning by `fail_if_unavailable`), Docker ignoring domain rules, allow/deny overlaps, unknown `enabled_platforms`, invalid cpu/memory/mount/env key — each with a remedy. `ih sandbox check <path> --mode read|write` / the page's path-boundary simulator answer allow/deny using runtime semantics: relative paths and rules resolve against the project root, deny wins, an empty `allow_write` fails closed, and Docker adds an enforcement note; exit codes are 0 allowed / 1 denied / 2 bad input. `validate --json` is a CI gate (errors fail; `--strict` makes warnings fail too). The workbench never creates the config directory or rewrites `settings.json`, reads the sandbox section directly so a broken unrelated section cannot get the file quarantined, and applies the four `ITERATE_SANDBOX_*` overrides while exposing only their names, never values. The same inventory drives the updated `sandbox` check in `ih doctor`.
- **Local environment-rules workbench** — the engine extracts environment facts from past sessions (SSH hosts, IPs, data paths, conda/Python envs, API endpoints, ...) and injects the rendered rules into **every** system prompt, but the store was an undocumented `~/.iterate-harness/local_rules` directory: a wrong fact (an IP that matched a version string, a path from another project) silently steered every future session, and there was no CLI or console surface to see, export, remove or clear it. `ih personalization list|show|remove|clear|export` and the WebUI **本地规则** page (`g o`) share one read-only inventory (`personalization/inventory.py`) and answer "what is the model told, where did it come from, and how do I get rid of it?". `list` shows facts, type counts, the injected size and any store problems with copyable remedies; `--rules` prints the exact injected text; `export` writes the same JSON/Markdown the page downloads. Removal and clear require `--yes` / `confirm=true`, rebuild `rules.md` from the remaining facts, and are audited; a corrupt `facts.json` is reported as a problem (with a recovery path) instead of breaking session teardown. Reads never create the store.
- **Lifecycle-hook observability & test** — the engine loads lifecycle hooks from `settings.hooks` and enabled plugins and runs them inline in front of tool calls and turn boundaries, but until now the result of every execution was discarded: a hook that rejected a tool call surfaced only as a mystery refusal inside a run, and a hook registered under a misspelled event name was silently dropped. `ih hooks list|log|test` and the WebUI **生命周期钩子** page (`g h`) close that gap: the inventory lists every registered hook (event, type, source, matcher, command/prompt/url, timeout, block-on-failure) and statically flags the ones that can never run (missing executable, malformed URL, empty prompt) with copyable remedies; the log pages `.iterate/hook-journal.jsonl` — the exact trail the engine writes — filtered by event/type/outcome and exported as Markdown / CSV / JSON; and `ih hooks test <event>` runs that event's hooks **now** through the engine's own executor with a synthetic payload (`--tool-name` / `--prompt` / `--notification-type` / `--payload`), so a broken `block_on_failure` gate is caught before a run instead of during one. Prompt/agent hooks are reported as skipped unless `--with-model` is passed, `--dry-run` only reports what would run, and `--require-match` turns "nothing is registered for this event" into a CI failure. The same section feeds `ih capabilities`, so a broken hook config fails CI (`--strict`) before a run does.
- **Permission policy & decision simulator** — the layered policy (mode, explicit tool allow/deny lists, path and command rules, the built-in sensitive-path boundary, iterate `protected_paths` / `risk_areas` and `forbidden_fix_patterns`) was previously observable only as the *outcome* of a live tool call: "would this be allowed?" meant running the agent and watching a call stop. `ih permissions show` and the WebUI **权限** page (`g x`) project the **merged** policy the engine actually enforces (boundaries included), and `ih permissions check` / the page's 预演 form run the engine's **own** checker over a hypothetical call — same path/command/content normalization, so the verdict matches a live one. `--json` is stable for scripts; exit codes are CI-friendly (0 allowed / 2 needs confirmation / 1 denied or invalid input); `--strict`/`--mode` let a CI job assert "this command is blocked in this mode" before a run. A rule that can never take effect (empty pattern, allow/deny collision, invalid regex, iterate boundaries disabled) is reported with a copyable remedy instead of a silent log line — the same check now also runs inside `ih doctor` (`permission_policy`). The page is read-only: it never writes settings, executes a tool or contacts a provider.
- **Defensive-kernel observability & manual gate** — code mode snapshots every mutating edit, re-runs the project invariants and silently rolls the edit back on a violation, but until now the verdict existed only as a tool error inside a run that had already scrolled away. `ih defense show|journal|check` and the WebUI **防御守卫** page (`g f`) close that gap. `show` resolves the guard with the kernel's **own** rules — `invariants`, the pre-v3.0 `validation.commands` fallback, an explicit `invariants: {}` disable, empty module lists dropped — reports entries that can never execute (shell metacharacters in a configured command, empty `ensure`) with copyable remedies, and reconstructs declared/held/falsified assumptions from the decision log; `--json` is the same payload as `GET /api/v1/defense`, and `--strict` fails CI on a guard that cannot protect anything. `journal` reads `.iterate/defense-journal.jsonl` — the exact trail the kernel writes on every invariant run, rollback (including a tool's own failure) and zero-check `unmeasured` verdict — filtered by kind/outcome/tool, paged newest-first and exported as table / Markdown / CSV / JSON. `check` runs the same checks without an agent run, records a `manual-check` verdict (including `unmeasured`, because a guard that measured nothing is the problem), and returns 0 passed / 1 failed or refused / 2 nothing runnable; `--dry-run` never executes and never records. The page mirrors all of it read-only: it never runs an invariant command, calls a model or writes config. The same inventory feeds a new `defense_guard` check in `ih doctor`.

### WebUI management console

`ih web serve` starts a loopback-only console (`--project <root>` to pin a
project, `--no-browser` for servers). Pages: Dashboard, Runs timeline, Trend,
**Run diff**, **Gate**, **Schedules**, **Capabilities**, **技能 (skills)**, **插件 (plugins)**, **外观与输入 (appearance)**, **Provider 与认证 (providers)**, **会话与恢复 (sessions)**, **团队协作 (teams)**, **沙箱 (sandbox)**, **MCP 服务 (mcp)**, **本地规则 (personalization)**, **验证 (validation)**, **自检 (doctor)**,
**审计 (audit)**, **记忆 (memory)**, **生命周期钩子 (hooks)**, **权限 (permissions)**, **防御守卫 (defense)**, Workspaces, **Team**, Checkpoints,
Budget & Rate, Config, Reports. The **Trend**
page (`g t` shortcut) renders the same per-run new/fixed/regressed history and
stubborn/open findings as `ih iterate trend`, live-updating as new decision-log
entries arrive — no terminal needed to tell whether a loop is actually
converging. It also exports the window it is showing: a Markdown digest to paste
into a PR or weekly report, a one-row-per-run CSV for a spreadsheet, and the
exact page payload as JSON. The **Run diff** page (`g v`) picks any two finished
runs from dropdowns and shows the exact findings that appeared, disappeared,
came back or stayed, worst-first — the same classification as `ih iterate diff`,
without copying run indices into a terminal. The **Team** page (`g a`) shows every worker the serving process is
running right now — subprocess teammates, in-process teammates and shell tasks
side by side, with elapsed time, output size and the last thing each one said —
and is the only way to stop a single stuck worker from the browser (二次确认 +
audited); it polls while any worker is live and stops polling once the roster is
quiet. The **Gate** page (`g j`) is the console's half of the GlassPane gate:
the latest recipe-gate answer, the refusal code with its executable remedy, and
every round that published one — click a round to inspect its verdict, steps and
fix evidence, or copy the exact `ih iterate gate` text. With no record the page
says 尚未记录 (absence, not a pass), so a project that never asked cannot look
like one that passed. The **Dashboard** is also the console's window onto a
headless run started in another terminal: when `.iterate/run-control.json`
names a live run, an **外部运行控制** panel shows its pid, elapsed time, current
round, queued commands and last checkpoint, and offers nudge / pause / stop /
clear through the same on-disk channel as `ih iterate control` (stop and clear
sit behind a confirmation; pause/stop take effect at the next round boundary
and keep the checkpoint). When another TUI/WebUI holds the run lease the panel
says so instead of offering buttons that cannot reach the run.

The **Schedules** page (`g s`) is the console's view of the machine-level cron
registry: every registered job with its cron expression, timezone, freshly
computed next run and last result, the scheduler's liveness (a stopped daemon
is stated as stopped — the page says nothing will fire), and the recent
execution history with exit code, duration and bounded stdout/stderr tails. It
is also the place to manage a plan without a terminal: a form registers (or
updates) the canonical quick review for a project directory — cron expression,
timezone, mode, round cap, git ref and timeout — and each job row carries
**启用/停用** (pause just that job, leaving the daemon and the other plans
alone) and **删除**, both behind the same secondary confirmation the rest of
the console uses. Moving an existing plan to another directory asks before it
happens, so a stray save can never silently retarget someone's schedule. The
page stays machine-scoped (it does not follow the project-root selector), but
the form records explicitly which project directory the plan is for.

The **Capabilities** page (`g n`) is the console's half of `ih capabilities`:
every tool, slash command, skill, plugin and MCP server configuration this
project actually loads, with category chips and a free-text search that spans
names, descriptions, paths and schema arguments. A problem-first table lists
each broken loader or MCP config with a copyable remedy — a missing executable
or malformed URL is visible here before a live run turns it into a failed call.
It is read-only and network-free: no MCP server is started and no model or tool
is invoked.

The **MCP 服务** page (`g q`) is the live counterpart of that static inventory
and the console's half of `ih mcp status`: the configured servers from the same
settings + plugin merge as a real run, with provenance, transport, redacted
target, auth presence and a status chip. Nothing is started on load — the page
first shows the static read and offers 探测全部 / 探测此服务; a probe starts
that server once, lists its tools (required/optional arguments) and resources,
then closes it, all within the chosen budget (5 / 15 / 60 s). Failures and
invalid configs lead the page with the exact issue and a copyable remedy;
every tool and resource also carries its one-shot `ih mcp call` / `ih mcp read`
command. Search spans names, targets, tools, resources and errors; status chips
filter connected / failed / invalid / not probed. Probing one card merges only
that server's result, so the rest of the list stays visible. The page never
writes settings and never calls a model.

The **验证** page (`g l`) is the console's half of `ih iterate validate`: the
exact-match trusted command inventory, grouped as configured, with a filter and
a per-run timeout. Running a command asks for confirmation, executes it against
the selected project root, shows stdout/stderr with a bounded tail, and marks a
truncated stream instead of pretending the output is complete. A rejected
command is reported as rejected (with the remedy) rather than as a failing test
suite, and every attempt is written to the audit journal. The server holds one
run at a time and answers a second request with the running command, so two
tabs cannot race a build against the same worktree. The page never becomes a
remote shell: only commands already listed in `validation.commands` can run.

The **技能** page (`g y`) is the console's half of `ih skills`: the loader's
layer order (bundled → user → extra → plugin) resolved into one table of
effective skills with command, source, invocation flags (model-only /
manual-only / alias-only), description and size, plus a toggle for fully
shadowed definitions. Headline cards lead with the worst state — malformed
files, key conflicts, overridden or unreachable skills — before any cosmetic
count. Conflicts name both sides and their paths, and every finding carries a
copyable remedy; the 内容 button inspects the resolved metadata and the whole
(bounded) SKILL.md in place. The page is read-only: it never executes a skill,
calls a model or creates a directory.

The **插件** page (`g e`) is the console's half of `ih plugins`: every discovered
plugin with its source (user / project / extra), install directory, version and
the **reason** it is enabled or disabled — including project plugins the runtime
is ignoring because `allow_project_plugins` is false, which no other surface
could explain. Each row expands to the skills, commands, agents, tools, hooks
and MCP servers it contributes, and calls out a plugin skill that overrides a
bundled or user definition (a legitimate but silent change in review
behaviour). Invalid `plugin.json`, directories that look like plugins but have
no manifest, unreadable `SKILL.md` files, malformed hooks/MCP JSON and duplicate
manifest names are reported with a copyable remedy; the headline leads with the
worst state. The page can copy the exact `ih plugins install <path>` command for
a checkout, and a remove button deletes only a user-installed plugin (behind the
console's secondary confirmation and audit trail) — project plugins are shown as
not removable there. Read-only surfaces never create `~/.iterate-harness/plugins`.

The **外观与输入** page (`g i`) is the console's half of `ih appearance` and the
one place where a theme, output style, keybinding and voice toggle can be
inspected and changed together. Theme cards render the actual palette (a custom
theme is recognisable before selection), output styles show their source and
size, and the keybinding table names every action, its keys and which terminal
honours it — a Textual-only action is labelled instead of silently doing
nothing in React. Problems lead the page: a malformed theme JSON, a file/name
mismatch, an empty style, an unknown keybinding action, a reserved chord, an
active theme that no longer exists and voice mode enabled without STT each get
a copyable remedy. Every switch is written through the same validated store as
the CLI (unknown theme/style/action and impossible keys are rejected), and the
page never creates a themes/styles directory just by being opened.

The **Provider 与认证** page (`g ;`) is the console's half of `ih provider
status|validate`: read-only awareness of which profile is active, what model,
provider, API format and base URL it resolves to after environment overrides
(only the winning variable names are shown), and where its credential comes
from — `env`, credentials file, system keyring, local endpoint, or
`settings.json` — with an explicit `missing` / `unreadable` / `invalid` state
that never looks green. Every merged profile is listed once with its origin
(builtin / custom / override / legacy), effective model and URL, credential
slot and namespace; a slot-scoped profile no longer appears configured just
because a provider-level key exists. Problems lead the page and each carries a
copyable remedy: invalid `auth_source` / API format / base URL / allowed models
/ context window / auto-compact threshold, duplicate slots, a missing or
invalid active profile, a corrupt or over-permissive credentials file, legacy
plaintext storage and undecryptable entries. The page never echoes a secret,
never writes settings or credentials, never migrates plaintext, and never
creates the config directory by being opened.

The **会话与恢复** page (`g ,`) is the console's half of `ih sessions`: cards
summarise saved snapshots, the latest session, the checkpoint, the effective
resume entry, the last run and problem counts, and lead with the worst
severity. The resume panel shows the exact command to continue an interrupted
iterate run (`ih iterate resume --run`) or a session (`ih iterate resume
--session <id>`) with one-click copy; the problem list ranks errors before
warnings and each row carries its own copyable remedy. The sessions table
supports free-text search plus `all` / `resumable` / `issues` / `latest`
filters, and each row opens a detail panel (roles, tool calls/results, images,
iterate-state summary, bounded message previews, resume/show commands). Removal
goes through the console's secondary confirmation, is audited as
`sessions.remove`, and the server refuses unknown ids (404 with suggestions),
invalid ids (422), missing confirmation (422) and symlinked or non-regular
files (409). Merely opening the page never creates the sessions directory, data
directory or `.iterate/` in the project.

The **团队协作** page (`g .`) is the console's half of `ih teams`: summary
cards lead with the worst severity and count total/valid/corrupt teams,
members, active/idle/stopped workers, pending/resolved permission requests,
unread/read messages and problems. The problem-first list ranks errors before
warnings before info and each row carries its own copyable remedy. The team
table supports free-text search plus `all` / `issues` / `live` / `pending`
filters, and each row opens a detail panel with the lead, members, team and
member allowed paths, pending and resolved permission requests, inbox previews
(up to five unread items, newest first), the team's own problems and copyable
show/validate/remove commands. Removal goes through the console's secondary
confirmation, is audited as `teams.remove`, and the server refuses unknown teams
(404 with suggestions), invalid names (422), missing confirmation (422), and
symlinked/non-directory teams or teams that still own running background tasks
(409). Reads never create `~/.iterate-harness/teams` or any data directory.

The **沙箱** page (`g z`) is the console's half of `ih sandbox`: the sandbox
state at a glance (state chip, active backend, available backends, problem
counts, env override names, live Docker session), then problems first — invalid
backend, Docker ignoring domain rules, allow/deny overlaps, malformed Docker
limits — each with a copyable remedy. A per-backend table shows `srt` and
Docker separately with availability, probe status (`已探测` vs `未探测`),
reason, install hint and remedy; the Docker probe checkbox can be turned off
to avoid running `docker info` (state then says `unknown` rather than healthy).
The path-boundary simulator takes a path and read/write mode (with one-click
examples for reading source, reading `.env`, writing outside the project) and
answers allow/deny with the matching rule, resolved path, deny-precedence
reason, Docker enforcement note and a copyable `ih sandbox check` command — all
computed without touching the target path, writing settings or spawning a
shell. Docker `extra_env` values are never shown, only key names, and merely
opening the page never creates the config directory.

The **自检** page (`g k`) is the console's half of `ih doctor`: a deterministic,
network-free report of the local machine's readiness — interpreter floor,
package import, config parse, active-profile credential presence (never the
secret itself), data-dir writability, project/git state, iterate config + trusted
validation commands, run-lease state, Docker sandbox availability and the
pre-commit hook — each with an executable remedy the operator can copy. It is
read-only and shows a failure-first headline, so a broken machine is visible
before a wall of green checks.

The **审计** page (`g u`) is the read side of the console's audit journal: every
mutating operation — config saves, checkpoint restore/clear, schedule
upsert/toggle/delete, findings-triage decisions, agent shutdowns, workspace
removals and run controls — with its timestamp, action, target and parameter
summary. It filters by action prefix (a dropdown), target substring and start
time, pages newest-first ("showing m of n" instead of guessing), and exports
the filtered window as Markdown / CSV / JSON. It is read-only, so the answer
to "who changed what, when?" no longer needs a terminal — and the same reader
backs `ih audit`, so the CLI and the page can never disagree.

The **记忆** page (`g m`) is the console's half of `ih memory`: the project
memory bank the engine injects into every runtime prompt, with per-file size,
modification time and description, the engine's own relevance search
(rank-ordered, so "which memory would surface for this topic" is answered the
way the prompt actually answers it), and an **injection preview** that renders
the exact memory section the runtime prompt would inject for a task you type —
built by the same code path, so it cannot drift, and it calls out any memory
clipped by the per-file character budget. It also reports dead `MEMORY.md`
links (an index entry whose file no longer exists) as fixable problems rather
than letting the model chase a missing file. The two writes an operator
reasonably wants — add/overwrite and delete — are on the page behind the same
secondary confirmation and audit trail as every other mutating operation;
overwriting an existing file requires an explicit flag, so a stray save can
never silently replace remembered context. Read-only surfaces never create the
memory directory: an empty project shows 尚未创建 rather than writing to disk
just because someone looked.

The **生命周期钩子** page (`g h`) is the console's half of `ih hooks`: every
lifecycle hook the engine loads from `settings.hooks` and enabled plugins,
grouped by event with its type, source, matcher, command/prompt/url, timeout,
block-on-failure and a static **检查** badge that names a missing executable,
malformed URL or empty prompt instead of letting it fail later, plus the
execution trail the engine writes for every hook it runs — filtered by event /
type / outcome, paged newest-first, and exportable as Markdown / CSV / JSON.
Each event group carries a one-click **复制试运行命令** button that hands you
the exact `ih hooks test <event> …` invocation for that event's payload (tool
name / prompt / notification type), so "will this hook pass?" is answerable
before committing to a run. A hook registered under a misspelled event name
(which the loader silently drops) is reported as a problem with a copyable
remedy rather than hidden. The page stays read-only and network-free: no hook
command is spawned and no model is invoked (the copied command is run
deliberately from a terminal).

The **权限** page (`g x`) is the console's half of `ih permissions`: the merged
policy the engine enforces (mode, allow/deny tool lists, path and command
rules, the built-in sensitive-path set, iterate `protected_paths` /
`risk_areas` / `forbidden_fix_patterns`) with counts, plus a **策略预演** form
that answers "would this call run, ask me first, or be refused — and why?"
through the engine's own checker. One-click scenarios (read `.env`, rewrite a
source file, write into a risk area, run a shell command, read a doc) exercise
each boundary, the verdict is a badge (允许 / 需确认 / 拒绝) with the exact
reason and the copyable `ih permissions check …` equivalent, and a rule that
can never take effect is listed with a copyable remedy instead of a silent log
line. The page is read-only: it never writes settings, executes a tool or
contacts a provider, and it shows 项目/读取时间 so the operator knows which
config the policy came from.

The **防御守卫** page (`g f`) is the console's half of `ih defense`: the guard
code mode will actually enforce — resolved source (`invariants` /
`validation.commands` fallback / explicitly disabled / not configured), check
count, `ensure` entries and per-module command lists — the configuration
problems that would make every edit roll back (a refused command, an empty
guard) with copyable remedies, the assumptions the agent declared/held/falsified,
and the append-only rollback trail from `.iterate/defense-journal.jsonl`
filtered by kind/outcome/tool, paged newest-first and exported as Markdown /
CSV / JSON. It also gives you the exact `ih defense check` command to run the
same gate from a terminal. The page is read-only: it never executes an
invariant command, invokes a model or writes config.

The **本地规则** page (`g o`) is the console's half of `ih personalization`: the
environment facts the engine auto-learned from past sessions and injects into
every system prompt, with type/label/value/confidence, type counts, the injected
character size and a search/type filter. It leads with the worst state — a
corrupt `facts.json`, a non-regular `rules.md`, or a `rules.md` that no longer
matches the facts (stale injection) — and every problem carries a copyable
remedy. The exact injected text is shown in place and can be copied, and the
whole inventory downloads as JSON or Markdown. Removing one fact or clearing
the store sits behind the console's usual secondary confirmation, rebuilds
`rules.md` from what remains, and is written to the audit journal. The page is
read-only until you explicitly remove something: merely opening it never
creates the store, and a corrupt store is explained rather than crashing the
page.

The launch dialog now runs a **read-only preflight** before it lets you start a
loop. Instead of discovering a problem only after clicking 启动 (a live run, a
foreign run lease, an invalid git ref, a clean worktree with "changed files
only" ticked, a missing resume checkpoint, or a missing model credential all
used to arrive as one opaque 400/409), the dialog asks `GET /api/v1/preflight`
whenever the mode / scope / ref / permission posture changes. Each concern is
one structured check with an explicit status (就绪 / 注意 / 阻塞), a detail line
and, for anything not ready, a copyable remedy; blockers disable 启动 and the
button says 存在阻塞项, while warnings stay informational. The probe reuses the
exact engine helpers the real start path uses (`git_scope`, `last_state`,
`settings`), so the preview cannot drift from what 启动 will do, and it never
writes to the project.

The **Reports** page can also **generate** artifacts, not just list them. The
page used to be download-only: a `report.html` / `replay.html` / `report.csv`
appeared only if some CLI command had already written it, so opening the page
in a project whose last run predated that command showed an empty list. The new
**生成报告** panel calls `POST /api/v1/reports/generate` with one of `html` /
`replay` / `csv`; the route runs the same renderers the CLI uses against the
current decision log, writes the canonical filename under `.iterate/`, and
returns the new entry so the list refreshes and previews it in place. The write
overwrites the previous artifact, so it requires the console's usual
`confirm=true` secondary confirmation and is recorded in the audit journal; an
empty log is reported as "finish a review/run first" rather than producing an
empty file.

### Cost, resources & gates

- **Cost transparency** — token usage → per-round and cumulative USD from a built-in price table (overridable per model).
- **Token budget enforcement** — `token_budget` caps the whole run at the engine level (hard-stop + closing report); `iterate_review(operation="aggregate", dimension_usage=…, dimension_usage_io=…)` audits per-dimension usage, relays reviewer-reported totals into the engine cost meter — dimensions reporting an input/output split bill at exact prices, bare totals at the blended price — and steers the next round away from exhausted dimensions.
- **Per-dimension resources** — `dimension_resources` in `iterate.config.yaml` sets per-dimension `model` / `concurrency` (1–8) / `token_budget` — a strong model for security, a fast one for style-tests; the plan carries them into every reviewer spawn.
- **Threshold gates** — `thresholds.max_critical` / `max_high` / `max_medium` / `max_low` (global or per dimension) cap finding counts in the final report — a violation flips the verdict to `needs_revision` and fails the `ih iterate report` exit code (`threshold gate: FAIL`).
- **CLI validation runner** — `ih iterate validate --list` shows the trusted `validation.commands` inventory (with group, `--json`, and malformed-entry problems), and `ih iterate validate "<command>" [--timeout-ms N] [--json]` runs an exact match as a one-off from the shell — ideal for scripting defensive pre/post-checks in CI, the same runner the tools layer invokes. The runner caps captured output while the command is still running (a chatty build cannot exhaust memory) and kills the whole process group on timeout, so a spawned test process cannot outlive the call. The WebUI **验证** page (`g l`) is the console side of the same inventory and runner.
- **Session listing** — `ih iterate sessions` lists saved sessions (summary / model / timestamp / message count, `--limit` / `--json`) then `ih iterate resume --session <id>` picks one up — no need to remember which run was which.
- **Review templates** — `--template` on `review` / `run` (and editable prompt presets) switches between `standard` (default), `strict` (conservative, safety-first) and `quick` (impact-only) review prompts per invocation.

### Onboarding, security & config

- **Detection-driven init** — `ih iterate init` probes marker files (package.json / pyproject / go.mod / Cargo.toml / …), infers the test command from real evidence, suggests dimensions (frontend deps unlock `frontend-backend` / `ui-ux`), previews the yaml and writes it only after confirmation — `/iterate init` does the same in the TUI.
- **Model-driven onboarding** — `ih iterate onboard` chains auth gate → detection evidence → model scan → `ITERATE.md` knowledge base (AI/user region markers) + manifest fingerprints; `refresh` re-fingerprints, `reonboard` re-scans while preserving your notes; every kickoff injects the knowledge base and warns on drift — skill-compatible artifacts. TUI onboarding gets its fingerprints auto-captured on the next review/run — no manual `refresh` needed.
- **Personalization wizard** — `ih iterate personalize` walks the skill's 9 categories (protected paths, risk areas, known-intentional, dimension focus, fix priority, forbidden fixes, notes, conventions, extra validation commands): structured rules land in `iterate.config.yaml` (protected paths ALSO enforced by the kernel permission layer), free text lands in the `ITERATE.md` user region, and every kickoff carries the constraints; extra commands pass a strict whitelist before merging into `validation.commands`.
- **Security boundaries as code** — `protected_paths` and `forbidden_fix_patterns` from settings are auto-assembled into the permission layer (deny path rules + write-payload regex); validation commands run through an EXACT-match allowlist.
- **Pre-commit hook** — `ih iterate hook install` writes a MARKED managed `.git/hooks/pre-commit` that runs a 1-round changed-only review and gates the commit on `--fail-on` severity; refuses to touch foreign hooks, skippable via `ITERATE_SKIP_HOOK=1` / `--no-verify`.
- **Dimension doctor** — `ih iterate doctor` checks the whole dimension system in one shot: bundled canonical definitions vs harness internals vs your `iterate.config.yaml` (unknown dimension keys, inert resource/threshold entries, personalization references outside the enabled set); exits 1 on drift so CI can gate on it.
- **Schedule timezones** — `ih iterate schedule add "0 9 * * 1-5" --timezone Asia/Shanghai` evaluates the cron in local time (stored UTC-normalized) so "daily at 9" means 9 where you live.

### Recording & dual-mode

- **Decision log** — append-only `.iterate/decision-log.jsonl`: every round, fix, validation and triage decision is recorded.
- **Project knowledge** — `ITERATE.md` project knowledge + per-project structured personalization (9 categories).
- **Dual-mode architecture** — `task_mode` (`code` / `iterate`) orthogonal to `permission_mode`: `iterate` keeps the 1.x review/fix loop, `code` is a general-purpose agent mode hardened by the defensive kernel — `--task-mode` on the CLI, Tab in the TUI.
- **Defensive kernel (code mode)** — atomic mutations (snapshot → auto-rollback on failure), invariant guarding (`invariants.ensure` + `invariants.commands`, falling back to `validation.commands`; EXACT-match, metachar-refusing commands) and assumption audit (`record_assumption` → decision log) — all enforced mechanically.
- **Worker defensive inheritance** — `--task-mode` threads through CLI → AppState → `agent_tool` → subprocess backend (design §20.5): code-mode subagents run the same defensive kernel.

## 🔧 The seven iterate tools

- `iterate_config` — effective config (defaults + `iterate.config.yaml` overrides)
- `iterate_validate` — run a preconfigured validation command (EXACT match only)
- `iterate_review` — deterministic engine: plan / aggregate / meta-review
- `iterate_decision_log` — append-only decision log
- `record_assumption` — declare / verify an assumption, persisted to the decision log (code-mode audit trail)
- `iterate_context` — SKILL.md / ITERATE.md / personalization context
- `iterate_triage` — interactive y/n/a findings triage with `known_intentional` persistence

Slash command `/iterate` and the bundled `iterate` skill provide the same loops through different
entries — `/iterate` with no argument prints the project's status, and a subcommand that does not
exist prints the current list (status, config, onboard,
personalize, review, run, resume, log, trend, diff, gate, glasspane-ledger, report, init, doctor,
dimensions, validate).

## 🔬 Two-way integration with GlassPane

When the code under review is a GUI app, "the tests pass" says nothing about whether the interface
changed. [GlassPane](https://github.com/jingzhao-l/GlassPane) answers that on macOS, and this harness
is its counterpart on the review side. The exchange runs in **both directions** — measured evidence
comes in, a gated verdict goes back — and in both directions what crosses is a **verifiable record**
rather than prose, through the same published contract layer (`iterate-kernel`).

**From GlassPane into the loop:**

- **Evidence lands in an audit chain.** `gp_last_evidence` is the call that answers with an evidence
  pack — the other `gp_*` tools return no pack, which is why a dimension declared on them stays
  reported as unverified — and the harness appends a hash-chained ledger entry for every decision
  recorded from a pack. `fix_proof` reads such a chain through the kernel's verifier — this project's
  `.iterate/decision-log.jsonl`, or GlassPane's own ledger, named once with
  `ih iterate glasspane-ledger <absolute path>`
  (`/iterate glasspane-ledger <path>` in a session). The link is written only after the whole chain
  verifies, and it pins the chain's first entry: a ledger that was replaced rather than extended
  stops qualifying. A broken chain is refused with the line number where it breaks — there is no
  lenient fallback for the question "is this claim verifiable".
- **A review dimension travels with the call.** The run's plan is published to
  `.iterate/run-plan.json` — that file is what this project writes, and `GLASSPANE_RUN_PLAN` is the
  operator's explicit hand-off for a run whose plan lives elsewhere — `dimension` is declared on the
  verification calls that accept it, and what *the surface you called* echoed back is witnessed. The
  word `dimension` is stripped before a request leaves for the engine, so the echo is the shell's or
  the fork's own line, never a claim the engine made.
  A decision naming a different dimension for an operation id that was already witnessed under one is
  refused (`KERNEL_E_DIMENSION_CONTEST`) instead of becoming a second, contradictory record — and the
  loop's own coverage accounting reports an unverified dimension as unverified.
- **A failing check re-verifies rather than re-guesses.** A round whose invariant re-check fails
  publishes a kernel-built re-verification request over the host's MCP transport. The requests it
  builds are `gp_last_evidence` + `gp_diagnose` per recorded operation; the allow-list that decides
  what may be asked at all is the five read-only tools (`gp_probe_status` / `gp_observe` /
  `gp_diagnose` / `gp_last_evidence` / `gp_recent_reports`), and every answer is classified per
  content item. A request is built from a *failing* report only — so a passing round sends nothing,
  and says why.
- **A fix is gated, not taken on trust.** Before a repair recipe may advance, the loop reads three
  measured things: this round's invariant verdict, the project's recipe
  (`recipeConfigPath` from the tool surface's project registry, or `GLASSPANE_RECIPE`), and a
  chain-verified ledger line recording a passing outcome against an operation id. Anything absent or
  unmeasured is refused by name (`RECIPE_GATE_E_*`). The answer is recorded in the project's ledger —
  on the round that sends, and on a round that passed and therefore sent nothing — and both doors read
  it back: `/iterate gate` in a session, `ih iterate gate` in a terminal, and the WebUI's **Gate**
  page (`g j`) in the console. A contract refusal writes no
  ledger bytes, because a decision that was never made must not become an audit entry.

**From the loop back to GlassPane:**

- **A gate answer both sides can read.** The verdict is a ledger line, not a message. `ih iterate gate`
  in a terminal and `/iterate gate` in a session read the same record — on the round that sent the
  re-verification request and on the round that passed and therefore sent nothing — and "refused by
  contract" stays distinguishable from "no decision was made", because only the latter leaves no bytes.
- **GlassPane's own repositories run through this loop.** `ITERATE.md` and `iterate.config.yaml` in the
  GlassPane repository are onboarding artifacts of this ecosystem, so an `/iterate` run there reviews
  the engine and the MCP shell against the same validation commands its CI enforces — measured
  2026-09-22: `iterate doctor` 18 checks ok, `iterate fingerprint` no drift.

The division of labour is the point: GlassPane decides what the application did, this harness decides
whether a round may treat that as verified, and neither judges the other's evidence. The gate reports
and withholds — it does not execute a recipe, because neither side ships a recipe executor; the
progress pointer is written by whoever performs the fix.

The exchange from the other side — the ledger format, what a `gp_*` transcript records, and how
compaction keeps the anchors — is documented in the GlassPane Harness README
([Two-way integration with iterate-harness](https://github.com/jingzhao-l/glasspane-harness#two-way-integration-with-iterate-harness)),
and from the engine's own side in
[GlassPane's two-way integration section](https://github.com/jingzhao-l/GlassPane#two-way-integration-with-the-review-loop).

## 🧭 Architecture

```
src/iterate_harness/
├── iterate/            # semantic layer (Python port of the TS skill)
│   ├── review.py       # dedupe / known_intentional filter / severity sort / convergence
│   ├── meta_review.py  # 6-check report consistency audit
│   ├── config_loader.py# Master + Overrides merge
│   ├── validate.py     # EXACT-match validation runner
│   ├── decision_log.py # append-only JSONL
│   ├── loop_policy.py  # engine-level convergence enforcement + cost meter
│   ├── personalization.py # 9-category per-project store
│   ├── worktree_flow.py# git isolation: enter/commit/exit + rollback
│   └── prompts.py      # canonical dry-run/normal loop templates
├── defensive/          # code-mode defensive kernel (design §20.3.2)
│   ├── kernel.py       # per-query coordinator: snapshot → post-check → commit/rollback
│   ├── transaction.py  # atomic file transaction buffer
│   ├── invariants.py   # ensure assertions + exact-match command guard
│   └── assumptions.py  # assumption audit trail → decision log
├── engine/             # kernel agent loop (upstream + iterate control block)
├── permissions/        # checker + iterate auto-assembly (protected_paths …)
├── appearance/         # read-only theme/style/key/voice inventory + writes
├── auth/
│   └── inventory.py    # read-only provider/auth workbench + validation
├── sessions/
│   ├── inventory.py    # read-only snapshots/checkpoint workbench + resume commands
│   └── store.py        # safe session removal (validated id, regular files only)
├── swarm/
│   ├── teams_inventory.py  # read-only teams/permissions/inboxes workbench + validation
│   └── teams_store.py      # safe team removal (active-task guard, no symlinks)
├── sandbox/
│   ├── inventory.py    # read-only backend/policy workbench + path simulator
│   └── path_validator.py  # runtime path-boundary rules (shared with runtime)
├── mcp/                # MCP clients + settings/plugin config merge
│   └── inventory.py    # live probe, tools/resources, ih mcp + GET /api/v1/mcp
├── tools/iterate_tools.py  # the seven iterate_* tools
└── ui/                 # React TUI backend host + review_progress protocol
```

## 📦 Install & Tests

Choose one install path:

- **npm (easiest)**: `npm install -g iterate-harness` — a thin wrapper that
  pip-installs the release tarball into a managed venv (`~/.iterate-harness-npm`)
  on first run and keeps the version in lockstep with the npm package
- **macOS / Linux / WSL**: `bash scripts/install.sh` (clone + venv + editable
  install, links `ih` and `iterate-harness` into `~/.local/bin`)
- **Windows (PowerShell)**: `scripts/install.ps1`
- **From a checkout**: `bash scripts/install_dev.sh`
- Requires Python ≥ 3.10; Node.js ≥ 18 enables the React TUI (skipped
  otherwise — the plain fallback UI still works)

Run the tests:

```bash
python -m pytest tests/test_iterate -q   # semantic layer + kernel integration
python -m pytest -q                      # full suite

# the same process watchdog CI arms, for hanging a run on purpose:
ITERATE_TEST_WATCHDOG=420 python -m pytest -q
```

CI does not run the suite as one process. `scripts/split_suite.py` turns
`pytest --collect-only -q` into buckets of whole test modules (first-fit-decreasing) and the
`Python tests` job fans out as `python-version × bucket`, so each leg is small enough to *end* —
which is the precondition for its log existing at all. The split cannot quietly shrink coverage:
the script refuses unless pytest's own printed total equals the node ids it parsed, each bucket
re-collects and checks its count against its plan row (`--expect-total`), and more buckets than
modules is a refusal rather than a green job that tests nothing.

Four bounds nest, innermost first: a **test** (`timeout` in `pyproject.toml`) < the **process
watchdog** (`ITERATE_TEST_WATCHDOG`, unset locally, 420 s in CI) < the **step budget**
(`PYTEST_HARD_STOP`) < the **job ceiling**. `tests/test_ci_workflow_shape.py`,
`tests/test_split_suite.py`, `tests/test_ci_suite_step_program.py` and `tests/test_test_watchdog.py`
pin that shape — the last one runs the CI step's own bash against stubbed `setsid`/`uv`/`ps`, and the
one before it hangs a test on purpose to prove the watchdog names it.

One closed defect worth naming, because it was invisible from every instrument pointed at it. The
`bucket 06` legs used to leave the runner unable to complete the step — no log, no artifact, nothing any
in-step bound could end. A dispatch-only diagnostic line (`suite-bisect.yml`: one module per leg, with the
module list taken from CI's own plan rather than typed in) put it on a single file,
`tests/test_services/test_cron_scheduler.py` — 31 of 32 legs ended, that one did not, and it was the only
leg that left no log. The cause was a signal aimed at a number instead of at a process.
`_kill_process_group` ran `os.killpg(os.getpgid(pid), SIGKILL)`, and the mock process in `test_timeout_job`
answers `pid.__index__()` with `1`, which on Linux is `kill(-1, SIGKILL)` — "every process the caller may
signal", the step's own host among them. And `read_pid()` trusted whatever number the pid file held, so
`stop_scheduler()` would SIGTERM a recycled stranger; measured, it killed a live process that had never
seen this daemon and then logged that the pid had "survived SIGKILL", because a zombie answers signal 0.
Now the pid file records the claiming process's command line, `read_pid()` requires liveness (a zombie is
not alive) and continuity — compared by argv tail, since interpreters rewrite `argv[0]` after exec — and
`killpg` may only signal a group this job created with `start_new_session`. `Python tests` is 12/12 green
on that fix: `bucket 06` now prints `pytest_exit=0 stopped=finished elapsed=38s` and deletes its own
diagnostic ref. If a bucket ever stops ending again, `suite-bisect.yml` is the first move, because a named
module is a fixable one.

## 🚑 Troubleshooting

### TLS / SSL Certificate Errors
**Symptom**: `SSL: CERTIFICATE_VERIFY_FAILED` or `certificate verify failed` during API calls.

**Causes & fixes**:
1. **System CA bundle outdated** — Run `pip install --upgrade certifi` or update your OS certificates.
2. **Corporate proxy / MITM** — Set the `REQUESTS_CA_BUNDLE` or `SSL_CERT_FILE` env var to your enterprise CA cert.
3. **Self-signed local endpoint** — If using a local model server (ollama, lmstudio), set `auth_source: local` in the provider profile (which disables cert verification for localhost).

### Authentication / API Key Errors
**Symptom**: `401 Unauthorized` or `403 Forbidden` during model API calls.

**Causes & fixes**:
1. **Missing or expired key** — Run `ih provider use <profile>` and follow the interactive prompt to re-enter the key.
2. **Wrong auth source** — Verify the provider profile's `auth_source` matches your credential slot. Use `ih provider list` to check, then `ih provider edit <name>` to correct.
3. **Rate limited** — See "Rate Limiting / Quota" below.

### Rate Limiting / Quota Exceeded
**Symptom**: `429 Too Many Requests` or quota exhaustion errors.

**Causes & fixes**:
1. **Too many requests per minute** — Set `max_turns_per_minute` in the harness settings or `iterate.config.yaml` to throttle the loop.
2. **Token budget exceeded** — Set `token_budget` or `budget_usd` in `iterate.config.yaml` to cap per-run spend.
3. **Provider account quota** — Check your provider's usage dashboard and upgrade the plan if needed.

### Checkpoint / Resume Failures
**Symptom**: `Resume` cannot find the last checkpoint, or the checkpoint is stale.

**Causes & fixes**:
1. **Checkpoint cleared** — A checkpoint is cleared after a successful run. Only incomplete/interrupted runs have valid checkpoints.
2. **Stale worktree** — If `worktree_isolation: true`, a previous abnormal exit may leave stale worktrees. Run `git worktree prune` to clean them up.
3. **Manual intervention** — If you modified files inside the worktree, the checkpoint may be invalid. Start a fresh run instead.

### Provider / Model Not Found
**Symptom**: `model not found` or `unknown provider` errors.

**Causes & fixes**:
1. **Typo in model name** — Run `ih provider list` to see available providers and their default models.
2. **Custom provider misconfigured** — Run `ih provider edit <name>` to verify the `base_url`, `api_format`, and `default_model` fields.
3. **Local endpoint not running** — For local/ollama providers, verify the server is running: `curl http://localhost:11434/api/tags`.

## 📄 License & Disclaimer

### License & Attribution

MIT. iterate-harness is maintained at
[jingzhao-l/iterate-harness](https://github.com/jingzhao-l/iterate-harness).
The iterate semantic layer originates from the
[iterate-skill](https://github.com/jingzhao-l/iterate-skill) project.

### ⚠️ Disclaimer

This project is provided "AS IS", without warranty of any kind, express or implied, including but not limited to the warranties of merchantability, fitness for a particular purpose and noninfringement.

**Automated code review and fixing carries inherent risk.** All changes produced in normal mode are generated by AI models and may introduce bugs, regressions, or unintended behavior. Before merging, you should:

- Review every diff before applying it to your main branch or pushing.
- Make sure your project is under git control and can be rolled back (`git restore`, revert, or restore from backup).
- Run your project's own test suite and build checks after each round of fixes.
- Never run this on secrets, credentials, `.env`, or files that must not be modified — configure `protected_paths` accordingly.

Users are solely responsible for the code that is generated, modified, or committed as a result of using this project. By using it, you acknowledge that neither the maintainers nor contributors are liable for any loss, damage, or legal consequences arising from its use.