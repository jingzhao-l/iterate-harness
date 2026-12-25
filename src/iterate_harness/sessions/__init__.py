"""Sessions & recovery workbench (design §17.3 P26).

Read-only inventory of saved session snapshots plus the controlled removal of
one snapshot. Shared by ``ih sessions status|validate|export|show|remove``,
``GET /api/v1/sessions`` and the WebUI 会话与恢复 page.
"""

from __future__ import annotations

from .inventory import (
    build_session_detail,
    build_sessions_inventory,
    render_session_detail,
    render_sessions_inventory,
    sessions_to_markdown,
)
from .store import (
    InvalidSessionIdError,
    SessionNotFoundError,
    SessionsStoreError,
    remove_session,
)

__all__ = [
    "InvalidSessionIdError",
    "SessionNotFoundError",
    "SessionsStoreError",
    "build_session_detail",
    "build_sessions_inventory",
    "remove_session",
    "render_session_detail",
    "render_sessions_inventory",
    "sessions_to_markdown",
]
