"""The argument names that agents guess for facade verbs.

A guess with exactly one possible meaning is taken as the real argument. Any other guess is
refused with a message that names it, lists what the verb accepts and, where the intent is
clear, says what to do instead. Both are keyed by verb, because the same word can be a real
argument of another verb: ``description`` is one for the state verbs.
"""

from plane_toolchain.errors import UsageError

_TASK_BODY = {"body": "markdown", "description": "markdown"}
_TEXT_BODY = {"markdown": "body"}
_TASK_REF = {"id": "ref", "identifier": "ref", "task": "ref", "refs": "ref"}
ALIASES: dict[tuple[str, str], dict[str, str]] = {
    ("task", "create"): _TASK_BODY | {"title": "name"},
    ("task", "update"): _TASK_BODY,
    ("task", "show"): _TASK_REF,
    ("task", "list"): {"limit": "per_page"},
    ("comment", "add"): _TEXT_BODY | {"comment": "body", "task": "ref"},
    ("comment", "update"): _TEXT_BODY,
    ("comment", "list"): {"task": "ref", "identifier": "ref"},
    ("page", "create"): _TEXT_BODY,
    ("page", "patch"): _TEXT_BODY,
    ("page", "show"): {"page": "page_id", "ref": "page_id", "id": "page_id"},
}

_PQL = 'filter with pql, for example stateGroup IN ("started")'
_SEARCH = "use task search with query"
_LABELS = "add_label adds one label and remove_label removes one"
_COMMENTS = "read comments with comment list"
ADVICE: dict[tuple[str, str], dict[str, str]] = {
    ("task", "list"): {
        "state": _PQL,
        "state_group": _PQL,
        "state_groups": _PQL,
        "query": _SEARCH,
        "search": _SEARCH,
    },
    ("task", "update"): {"labels": _LABELS, "add_labels": _LABELS},
    ("task", "show"): {"comments": _COMMENTS, "include": _COMMENTS},
    ("task", "block"): {"comment": "block posts its own comment from question and options"},
}
# The rejected names come from the caller, so how many and how long they are is bounded.
SHOWN = 6


def apply_aliases(group: str, action: str, arguments: dict) -> None:
    """Rename guessed arguments in place; refuse two values for one argument."""
    aliases = ALIASES.get((group, action), {})
    if (group, action) == ("task", "list") and "limit" in arguments and arguments.get("complete"):
        raise UsageError("limit caps one page and complete: true reads every page; give only one")
    for guessed in [name for name in arguments if name in aliases]:
        real = aliases[guessed]
        if real in arguments:
            raise UsageError(f"{guessed} means {real} here; give only {real}, once")
        arguments[real] = arguments.pop(guessed)


def unsupported(group: str, action: str, arguments: dict, allowed: set[str]) -> UsageError:
    """The refusal for arguments a verb does not take."""
    rejected = sorted(str(name) for name in set(arguments) - allowed - {"project"})
    shown = ", ".join(name[:40] for name in rejected[:SHOWN])
    advice = ADVICE.get((group, action), {})
    hints = dict.fromkeys(advice[name] for name in rejected if name in advice)
    parts = [
        f"Unsupported verb arguments for {group} {action}: {shown}",
        *hints,
        f"Allowed: {', '.join(sorted(allowed)) or 'none'}",
    ]
    return UsageError(". ".join(parts))
