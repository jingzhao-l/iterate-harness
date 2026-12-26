"""API route modules for the WebUI management console (design §17.4).

Each route module defines one or more route functions registered in
:mod:`..api`.
"""

from __future__ import annotations

from . import agents, appearance, audit, capabilities, chat, checkpoints, config, control, defense, doctor, gate, hooks, mcp, memory, permissions, personalization, plugins, preflight, providers, reports, runs, sandbox, schedules, sessions, skills, status, teams, trend, validation, workspaces

__all__ = [
    "agents",
    "appearance",
    "audit",
    "capabilities",
    "chat",
    "checkpoints",
    "config",
    "control",
    "defense",
    "doctor",
    "gate",
    "hooks",
    "mcp",
    "memory",
    "permissions",
    "personalization",
    "plugins",
    "preflight",
    "providers",
    "reports",
    "runs",
    "sandbox",
    "schedules",
    "sessions",
    "skills",
    "status",
    "teams",
    "trend",
    "validation",
    "workspaces",
]