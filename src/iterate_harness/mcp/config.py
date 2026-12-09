"""Load MCP server config from settings and plugins."""

from __future__ import annotations

from iterate_harness.config.settings import Settings
from iterate_harness.plugins.types import LoadedPlugin

#: Provenance labels used by the MCP workbench. A server coming from
#: ``settings.json`` is labelled ``settings``; one contributed by a plugin is
#: labelled ``plugin:<name>`` so a disabled/renamed plugin is easy to spot.
SOURCE_SETTINGS = "settings"


def load_mcp_server_configs_with_sources(
    settings: Settings, plugins: list[LoadedPlugin]
) -> dict[str, tuple[object, str]]:
    """Merge settings and plugin MCP server configs, keeping provenance.

    The name-collision policy is exactly the runtime's: settings win, and a
    plugin server is namespaced as ``<plugin>:<server>`` (so two plugins (or a
    plugin and settings) can never silently overwrite each other). Keeping the
    source alongside the config lets the workbench answer "where did this
    server come from?" without re-deriving the merge in a second place.
    """
    servers: dict[str, tuple[object, str]] = {}
    for name, config in settings.mcp_servers.items():
        servers[name] = (config, SOURCE_SETTINGS)
    for plugin in plugins:
        if not plugin.enabled:
            continue
        for name, config in plugin.mcp_servers.items():
            servers.setdefault(
                f"{plugin.manifest.name}:{name}",
                (config, f"plugin:{plugin.manifest.name}"),
            )
    return servers


def load_mcp_server_configs(settings: Settings, plugins: list[LoadedPlugin]) -> dict[str, object]:
    """Merge settings and plugin MCP server configs."""
    return {
        name: config
        for name, (config, _source) in load_mcp_server_configs_with_sources(
            settings, plugins
        ).items()
    }


__all__ = [
    "SOURCE_SETTINGS",
    "load_mcp_server_configs",
    "load_mcp_server_configs_with_sources",
]
