"""Path resolution for IterateHarness configuration and data directories.

Follows XDG-like conventions with ~/.iterate-harness/ as the default base directory.
"""

from __future__ import annotations

import os
from pathlib import Path

_DEFAULT_BASE_DIR = ".iterate-harness"
_CONFIG_FILE_NAME = "settings.json"


def resolve_config_dir() -> Path:
    """Return the configuration directory **without creating it**.

    Read-only inspectors (doctor, the appearance workbench, the WebUI) must be
    able to answer "where would this live?" without touching the filesystem:
    creating ``~/.iterate-harness`` as a side effect of a read made an empty
    config directory appear after merely opening a diagnostics page.

    Resolution order:
    1. ITERATE_CONFIG_DIR environment variable
    2. ~/.iterate-harness/
    """
    env_dir = os.environ.get("ITERATE_CONFIG_DIR")
    if env_dir:
        return Path(env_dir)
    return Path.home() / _DEFAULT_BASE_DIR


def resolve_config_file_path() -> Path:
    """Return the settings file path without creating its parent directory."""
    return resolve_config_dir() / _CONFIG_FILE_NAME


def get_config_dir() -> Path:
    """Return the configuration directory, creating it if needed.

    Resolution order:
    1. ITERATE_CONFIG_DIR environment variable
    2. ~/.iterate-harness/
    """
    config_dir = resolve_config_dir()
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir


def get_config_file_path() -> Path:
    """Return the path to the main settings file (~/.iterate-harness/settings.json)."""
    return get_config_dir() / _CONFIG_FILE_NAME


def resolve_data_dir() -> Path:
    """Return the data directory path **without creating it**.

    Counterpart of :func:`resolve_config_dir` for read-only inspectors (the
    sessions & recovery workbench, doctor): answering "where would sessions
    live?" must not create ``~/.iterate-harness/data`` as a side effect.
    """
    env_dir = os.environ.get("ITERATE_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    return resolve_config_dir() / "data"


def get_data_dir() -> Path:
    """Return the data directory for caches, history, etc.

    Resolution order:
    1. ITERATE_DATA_DIR environment variable
    2. ~/.iterate-harness/data/
    """
    data_dir = resolve_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_logs_dir() -> Path:
    """Return the logs directory.

    Resolution order:
    1. ITERATE_LOGS_DIR environment variable
    2. ~/.iterate-harness/logs/
    """
    env_dir = os.environ.get("ITERATE_LOGS_DIR")
    if env_dir:
        logs_dir = Path(env_dir)
    else:
        logs_dir = get_config_dir() / "logs"

    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir


def resolve_sessions_dir() -> Path:
    """Return the session storage directory path **without creating it**.

    Read-only session inspectors must pass through here (through
    :func:`resolve_data_dir`, which never calls :func:`get_config_dir`); the
    writable :func:`get_sessions_dir` still creates the directory on demand.
    """
    return resolve_data_dir() / "sessions"


def get_sessions_dir() -> Path:
    """Return the session storage directory."""
    sessions_dir = resolve_sessions_dir()
    sessions_dir.mkdir(parents=True, exist_ok=True)
    return sessions_dir


def get_tasks_dir() -> Path:
    """Return the background task output directory."""
    tasks_dir = get_data_dir() / "tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)
    return tasks_dir


def get_feedback_dir() -> Path:
    """Return the feedback storage directory."""
    feedback_dir = get_data_dir() / "feedback"
    feedback_dir.mkdir(parents=True, exist_ok=True)
    return feedback_dir


def get_feedback_log_path() -> Path:
    """Return the feedback log file path."""
    return get_feedback_dir() / "feedback.log"


def get_cron_registry_path() -> Path:
    """Return the cron registry file path."""
    return get_data_dir() / "cron_jobs.json"


def get_project_config_dir(cwd: str | Path) -> Path:
    """Return the per-project .iterate-harness directory."""
    project_dir = Path(cwd).resolve() / ".iterate-harness"
    project_dir.mkdir(parents=True, exist_ok=True)
    return project_dir


def get_project_issue_file(cwd: str | Path) -> Path:
    """Return the per-project issue context file."""
    return get_project_config_dir(cwd) / "issue.md"


def get_project_pr_comments_file(cwd: str | Path) -> Path:
    """Return the per-project PR comments context file."""
    return get_project_config_dir(cwd) / "pr_comments.md"


