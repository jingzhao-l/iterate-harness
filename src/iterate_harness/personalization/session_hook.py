"""Session-end hook to extract and persist local environment rules."""

from __future__ import annotations

import logging

from iterate_harness.engine.messages import ConversationMessage
from iterate_harness.personalization.extractor import (
    _collect_message_text,
    extract_facts_from_text,
    facts_to_rules_markdown,
)
from iterate_harness.personalization.rules import (
    RulesStoreError,
    lock_path,
    load_facts_with_problem,
    merge_facts,
    save_facts,
    save_local_rules,
)
from iterate_harness.utils.file_lock import exclusive_file_lock

log = logging.getLogger(__name__)


def update_rules_from_session(messages: list[ConversationMessage]) -> int:
    """Extract local facts from session messages and update rules.

    Called at session end. Returns the number of new facts extracted.

    The whole read-merge-write sequence runs under the shared lock: two
    sessions ending at the same time must not each load the old file and then
    overwrite the other's additions. A corrupt facts file is tolerated (the
    workbench reports it and offers a clear), so personalization can never
    break session teardown.

    Args:
        messages: The conversation messages from the session.

    Returns:
        Number of new facts found and persisted.
    """
    combined = _collect_message_text(messages)
    if not combined:
        return 0

    new_facts = extract_facts_from_text(combined)
    if not new_facts:
        return 0

    with exclusive_file_lock(lock_path()):
        existing, problem = load_facts_with_problem()
        if problem:
            log.warning("personalization facts problem (continuing): %s", problem)
        merged = merge_facts(existing, new_facts)
        try:
            save_facts(merged)
            merged_facts_value = merged.get("facts")
            merged_facts = merged_facts_value if isinstance(merged_facts_value, list) else []
            existing_facts_value = existing.get("facts")
            existing_facts = existing_facts_value if isinstance(existing_facts_value, list) else []

            # Regenerate rules markdown
            rules_md = facts_to_rules_markdown(merged_facts)
            if rules_md:
                save_local_rules(rules_md)
        except RulesStoreError as exc:
            # A path occupied by a directory (or another non-regular file) is a
            # workbench repair task; it must not break session teardown.
            log.warning("personalization store unusable (skipping update): %s", exc)
            return 0

    new_count = len(merged_facts) - len(existing_facts)
    log.info(
        "Personalization: %d new facts extracted (%d total)",
        max(new_count, 0),
        len(merged_facts),
    )
    return max(new_count, 0)
