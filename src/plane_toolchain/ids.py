"""UUID, task identifier and relation-type helpers shared across the CLI modules."""

import re
from uuid import UUID

IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9]*-\d+")
# The values the hosted count accepts for group_by, in the order its description lists them.
COUNT_GROUPS = (
    "state_id",
    "state__group",
    "priority",
    "project_id",
    "type_id",
    "labels__id",
    "assignees__id",
    "issue_module__module_id",
    "release_work_items__release_id",
    "cycle_id",
    "milestone_id",
    "created_by",
    "target_date",
    "start_date",
)
RELATION_TYPES = (
    "blocking",
    "blocked_by",
    "start_before",
    "start_after",
    "finish_before",
    "finish_after",
)


def is_uuid(value: str) -> bool:
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def canonical(value: str) -> str:
    """Return the canonical lowercase hyphenated form; raises ValueError if not a UUID."""
    return str(UUID(value))
