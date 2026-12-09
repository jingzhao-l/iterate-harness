"""Session personalization — auto-extract local rules from conversation history.

The package has two layers:

- :mod:`extractor` turns session text into environment facts;
- :mod:`rules` is the durable store (atomic writes, shared lock, corrupt-file
  tolerance) and :mod:`inventory` is the read-only workbench model shared by
  the CLI and the WebUI.
"""

from iterate_harness.personalization.extractor import extract_local_rules
from iterate_harness.personalization.inventory import (
    build_personalization_inventory,
    personalization_to_markdown,
    render_personalization_summary,
)
from iterate_harness.personalization.rules import (
    RulesStoreError,
    clear_facts,
    load_facts,
    load_local_rules,
    remove_fact,
    save_local_rules,
)

__all__ = [
    "RulesStoreError",
    "build_personalization_inventory",
    "clear_facts",
    "extract_local_rules",
    "load_facts",
    "load_local_rules",
    "personalization_to_markdown",
    "remove_fact",
    "render_personalization_summary",
    "save_local_rules",
]
