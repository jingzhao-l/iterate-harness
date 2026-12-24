"""Provider & auth workbench route (design §17.3 P25).

Read-only console projection of the CLI inventory. Never creates the config
directory, never writes settings/credentials, never migrates plaintext
credentials and never echoes secret values (only namespace/key names and the
source of each credential).
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from ...auth.inventory import build_provider_inventory
from ..roots import resolve_project_root
from ..schemas import ProviderView

router = APIRouter(tags=["providers"])


@router.get("/providers", response_model=ProviderView)
def get_providers(
    request: Request,
    project_root: str = "",
) -> ProviderView:
    """Read the provider & auth inventory (read-only)."""
    root = resolve_project_root(request, project_root)
    inventory = build_provider_inventory()
    return ProviderView(project_root=str(root), **inventory)
