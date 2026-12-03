"""Validation runner: execute PRECONFIGURED validation commands.

Python port of ``harness/iterate-plugin/src/tools/validate.ts`` (the pure
core; harness tool registration wires this into the kernel separately).

Security model preserved from the TS plugin: only commands predefined in
``iterate.config.yaml`` ``validation.commands`` may run — the user trusts
exactly these, and nothing else. Matching is EXACT (after trim); this
replaces the old prefix-match whitelist, which let e.g.
``python3 -c "..."`` slip through on a ``python3`` prefix.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from .config_loader import flatten_commands, is_command_allowed, load_effective_config
from .types import ValidationResult

DEFAULT_TIMEOUT_MS = 120_000
MAX_OUTPUT_BYTES = 10 * 1024 * 1024  # 10 MB, mirrors the TS maxBuffer cap

REJECT_NO_CONFIG = (
    "No iterate.config.yaml at project root — running on built-in defaults, "
    "which configure NO trusted validation commands. "
    "Nothing can be validated until you define trusted commands in "
    "`validation.commands`."
)
REJECT_NO_COMMANDS = (
    "No validation.commands configured in iterate.config.yaml. "
    "Nothing can be validated until you define trusted commands in "
    "`validation.commands`."
)
REJECT_NOT_ALLOWED_PREFIX = (
    "Command must exactly match a command predefined in iterate.config.yaml "
    "validation.commands."
)

#: Appended to a captured stream when the child printed past the cap. Shared
#: so the CLI, the API and their tests agree on how truncation is reported.
TRUNCATION_MARKER_PREFIX = "\n[truncated at "

#: Pipe read size. Big enough to keep a chatty test suite off the scheduler,
#: small enough that a 10 MB cap never materialises a huge temporary object.
_OUTPUT_CHUNK_BYTES = 65_536

#: How long to wait for the stdout/stderr pumps after the child has exited.
#: A daemonized grandchild can inherit the pipes and keep them open forever;
#: the reader is a daemon thread, so abandoning it after this bound cannot
#: hang the validation loop (and the cap means the abandoned reader cannot
#: grow memory without bound either).
_OUTPUT_JOIN_SECONDS = 5.0

#: Bound on waiting for a killed process group to be reaped.
_KILL_WAIT_SECONDS = 5.0


@dataclass(frozen=True)
class ValidationCommandEntry:
    """One trusted command as written in ``validation.commands``."""

    group: str
    command: str


@dataclass
class ValidationInventory:
    """Read-only projection of the project's trusted validation commands.

    ``source == "defaults"`` means no ``iterate.config.yaml`` was loaded, so
    the empty command list is not a configuration mistake the user can edit —
    the remedy is to create a config in the first place. ``problems`` lists
    malformed entries that the runner would silently skip, so the console and
    ``ih iterate validate --list`` can point at them instead of pretending
    the list is complete.
    """

    source: str
    commands: list[ValidationCommandEntry] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def configured(self) -> bool:
        """True when at least one runnable command is configured."""
        return bool(self.commands)

    @property
    def reason(self) -> str:
        """Why the inventory is empty (empty string when it is not)."""
        if self.commands:
            return ""
        return REJECT_NO_CONFIG if self.source == "defaults" else REJECT_NO_COMMANDS


@dataclass
class ValidationRunResult:
    """Structured result of a ``run_validation`` call.

    ``allowed=False`` means the command was rejected before execution
    (``exit_code=-1``, empty output, ``reject_reason`` explains why).
    ``allowed=True`` mirrors :class:`ValidationResult`.
    """

    allowed: bool
    command: str
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    duration_ms: int
    reject_reason: str | None = None
    truncated: bool = False


def list_validation_commands(project_root: str | Path | None = None) -> ValidationInventory:
    """Return the trusted commands configured for ``project_root``.

    This is the single inventory used by ``ih iterate validate --list`` and
    ``GET /api/v1/validation``, so the terminal and the console cannot
    disagree about what may run. Malformed values are reported as problems
    rather than raising or silently disappearing.
    """
    root = str(project_root) if project_root is not None else str(Path.cwd())
    effective = load_effective_config(root)
    commands = effective.config.validation.commands
    entries: list[ValidationCommandEntry] = []
    problems: list[str] = []
    if isinstance(commands, dict):
        for group, values in commands.items():
            if not isinstance(values, list):
                problems.append(
                    f"validation.commands.{group} must be a list of command strings"
                )
                continue
            for index, raw in enumerate(values):
                if not isinstance(raw, str) or not raw.strip():
                    problems.append(
                        f"validation.commands.{group}[{index}] is empty or not a string"
                    )
                    continue
                entries.append(ValidationCommandEntry(group=str(group), command=raw.strip()))
    return ValidationInventory(
        source=effective.source,
        commands=entries,
        problems=problems,
    )


def validation_outcome(*, allowed: bool, timed_out: bool, exit_code: int) -> str:
    """Classify a validation result for CLI / API / UI displays.

    ``rejected`` is distinct from ``failed``: the command never ran, so the
    operator must fix the configuration rather than the code. ``timeout`` is
    distinct from an ordinary nonzero exit because the process group was
    killed and its output is necessarily incomplete.
    """
    if not allowed:
        return "rejected"
    if timed_out:
        return "timeout"
    return "passed" if exit_code == 0 else "failed"


class _OutputPump(threading.Thread):
    """Drain one child pipe, retaining only the first ``limit`` bytes.

    The child must never block on a full pipe when a trusted command prints
    more than the cap (``yes``, a verbose build). Beyond the cap the pump
    keeps reading and discards, so memory stays bounded while the child still
    observes a normal, flowing stdout.
    """

    def __init__(self, stream: IO[bytes], limit: int, name: str) -> None:
        super().__init__(name=name, daemon=True)
        self._stream = stream
        self._limit = max(0, limit)
        self.data = bytearray()
        self.total = 0

    def run(self) -> None:
        try:
            while True:
                chunk = self._stream.read(_OUTPUT_CHUNK_BYTES)
                if not chunk:
                    break
                self.total += len(chunk)
                room = self._limit - len(self.data)
                if room > 0:
                    self.data.extend(chunk[:room])
        except (OSError, ValueError):
            # The parent may close the pipe after abandoning a pump whose
            # grandchild kept it open; that is a normal shutdown, not a result.
            return

    def close(self) -> None:
        """Close the underlying pipe (best-effort, never raises)."""
        try:
            self._stream.close()
        except (OSError, ValueError):
            return


def _terminate_process(process: subprocess.Popen[bytes]) -> None:
    """Kill a timed-out command's whole process group where supported.

    ``shell=True`` means the direct child is a shell; killing only it leaves
    the actual test/build process (and anything it spawned) running. On POSIX
    the child is started in its own session, so the group kill reaches every
    descendant. Windows has no session-group equivalent here; the best
    available fallback is killing the direct process.
    """
    if os.name == "posix":
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            return
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        process.kill()
    except OSError:
        pass


def _decode_output(pump: _OutputPump) -> tuple[str, str]:
    """Return ``(text, truncation_note)`` for one drained pipe."""
    text = bytes(pump.data).decode("utf-8", errors="replace")
    if pump.total > pump._limit:
        return text, f"{TRUNCATION_MARKER_PREFIX}{pump._limit} bytes]"
    return text, ""


def run_command(
    command: str,
    cwd: str,
    timeout_ms: int,
    *,
    max_output_bytes: int = MAX_OUTPUT_BYTES,
) -> ValidationResult:
    """Run a single shell command with timeout; return structured results.

    Never raises for command failures: a timeout or nonzero exit is reported
    in the result. Output is capped at ``max_output_bytes`` **while the child
    runs** (the pipes are drained continuously and bytes past the cap are
    discarded), so a command that prints gigabytes cannot exhaust memory or
    fill a temp file. Decoding errors fall back to replacement characters.

    A timed-out command is killed as a process group, not just as a shell, so
    a spawned test/build process cannot outlive the validation call.
    """
    start = time.perf_counter()
    env = dict(os.environ)
    env["PAGER"] = "cat"
    try:
        process = subprocess.Popen(
            command,
            shell=True,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
    except OSError as exc:
        # An unlaunchable shell (missing cwd, fork failure) is a result, not
        # a crash: the loop reports it as a failed validation command.
        duration_ms = round((time.perf_counter() - start) * 1000)
        return ValidationResult(
            command=command,
            exit_code=-1,
            stdout="",
            stderr=f"failed to execute command: {exc}",
            timed_out=False,
            duration_ms=duration_ms,
        )

    stdout_stream = process.stdout
    stderr_stream = process.stderr
    if stdout_stream is None or stderr_stream is None:  # pragma: no cover - PIPE invariant
        _terminate_process(process)
        duration_ms = round((time.perf_counter() - start) * 1000)
        return ValidationResult(
            command=command,
            exit_code=-1,
            stdout="",
            stderr="failed to capture command output",
            timed_out=False,
            duration_ms=duration_ms,
        )

    stdout_pump = _OutputPump(stdout_stream, max_output_bytes, "validation-stdout")
    stderr_pump = _OutputPump(stderr_stream, max_output_bytes, "validation-stderr")
    stdout_pump.start()
    stderr_pump.start()

    timed_out = False
    try:
        exit_code = process.wait(timeout=max(0.001, timeout_ms / 1000))
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate_process(process)
        try:
            process.wait(timeout=_KILL_WAIT_SECONDS)
        except (subprocess.TimeoutExpired, OSError):
            # The group did not reap in time. The pumps are daemon threads and
            # bounded, so abandoning the wait cannot leak memory or hang exit.
            pass
        exit_code = -1
    duration_ms = round((time.perf_counter() - start) * 1000)

    for pump in (stdout_pump, stderr_pump):
        pump.join(timeout=_OUTPUT_JOIN_SECONDS)
        if pump.is_alive():
            # A daemonized grandchild may still hold the pipe open. Closing
            # the read end unblocks the daemon reader without changing the
            # already-captured bytes.
            pump.close()

    stdout, out_note = _decode_output(stdout_pump)
    stderr, err_note = _decode_output(stderr_pump)
    return ValidationResult(
        command=command,
        exit_code=exit_code,
        stdout=stdout + out_note,
        stderr=stderr + err_note,
        timed_out=timed_out,
        duration_ms=duration_ms,
    )


def run_validation(
    command: str,
    project_root: str | Path | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    *,
    max_output_bytes: int = MAX_OUTPUT_BYTES,
) -> ValidationRunResult:
    """Run ``command`` if (and only if) it is preconfigured in the project.

    1. Load the effective config (defaults + project overrides; never None).
    2. Reject when no trusted commands are configured at all.
    3. Reject on any non-exact match against the configured commands.
    4. Otherwise execute with timeout and return the structured result.
    """
    root = str(project_root) if project_root is not None else str(Path.cwd())
    effective = load_effective_config(root)
    config = effective.config

    predefined = flatten_commands(config.validation.commands)
    if not predefined:
        reason = REJECT_NO_CONFIG if effective.source == "defaults" else REJECT_NO_COMMANDS
        return ValidationRunResult(
            allowed=False,
            command=command,
            exit_code=-1,
            stdout="",
            stderr="",
            timed_out=False,
            duration_ms=0,
            reject_reason=reason,
        )
    if not is_command_allowed(command, predefined):
        return ValidationRunResult(
            allowed=False,
            command=command,
            exit_code=-1,
            stdout="",
            stderr="",
            timed_out=False,
            duration_ms=0,
            reject_reason=f"{REJECT_NOT_ALLOWED_PREFIX} Allowed commands: "
            f"{' | '.join(predefined)}",
        )

    result = run_command(
        command.strip(), root, timeout_ms, max_output_bytes=max_output_bytes
    )
    return ValidationRunResult(
        allowed=True,
        command=result.command,
        exit_code=result.exit_code,
        stdout=result.stdout,
        stderr=result.stderr,
        timed_out=result.timed_out,
        duration_ms=result.duration_ms,
        truncated=(
            TRUNCATION_MARKER_PREFIX in result.stdout
            or TRUNCATION_MARKER_PREFIX in result.stderr
        ),
    )
