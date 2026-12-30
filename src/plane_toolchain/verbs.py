"""Facade dispatch and hosted contracts around the shared CLI verb implementations."""

import argparse
import inspect
from functools import partial
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator

from plane_toolchain.argument_names import apply_aliases, unsupported
from plane_toolchain import (
    cli_commands,
    command_support,
    comment_verbs,
    lean_reads,
    module_verbs,
    page_verbs,
    project_verbs,
    relation_plan,
    relation_verbs,
    task_writes,
)
from plane_toolchain.cli import PRIORITIES, classify, environment
from plane_toolchain.errors import UsageError
from plane_toolchain.contract_text import action_arguments
from plane_toolchain.connection import PendingWriteError, ToolError, connection, paginated
from plane_toolchain.ids import RELATION_TYPES, canonical
from plane_toolchain.config_writes import ConfigSession
from plane_toolchain.intake import IntakeSession
from plane_toolchain.lean_reads import ReadSession
from plane_toolchain.lifecycle import LifecycleSession
from plane_toolchain.names import NameResolver
from plane_toolchain.markdown import request_html, result_markdown
from plane_toolchain import facade_help, owner_gate, raw_readback
from plane_toolchain.persistent import FAILED, PersistentSession
from plane_toolchain.session import ROOT, connection as file_connection
from plane_toolchain.settings import CLOUD_MCP_URL
from plane_toolchain.write_commands import WriteSession

# This is the small contract the verb core calls, rather than a hosted tool catalogue.
CONTRACT = {
    "workitem": {
        "retrieve_by_identifier": {"workitem_identifier", "fields", "expand"},
        "retrieve": {"project_id", "workitem_id", "fields", "expand"},
        "list": {"project_id", "fields", "per_page", "cursor", "pql", "expand"},
        "count": {"project_id", "pql", "group_by"},
        "create": {
            "project_id",
            "name",
            "priority",
            "description_html",
            "parent",
        },
        "update": {
            "project_id",
            "workitem_id",
            "name",
            "priority",
            "description_html",
            "state",
            "start_date",
            "target_date",
            "parent",
        },
        "manage_label": {"project_id", "workitem_id", "add_label_id", "remove_label_id"},
        "list_archived": {"project_id", "fields", "per_page", "cursor", "pql", "expand"},
        "archive": {"project_id", "workitem_id", "archive"},
        "delete": {"project_id", "workitem_id"},
        "search": {"query"},
        "manage_assignee": {"project_id", "workitem_id", "add_user_id", "remove_user_id"},
    },
    "project": {
        "list": {"cursor", "per_page"},
        "get_features": {"project_id"},
        "retrieve": {"project_id"},
        "create": {"name", "identifier", "description"},
        "update": {"project_id", "name", "description"},
        "archive": {"project_id"},
        "unarchive": {"project_id"},
        "worklog_summary": {"project_id"},
        "update_features": {"project_id", *project_verbs.PROJECT_FEATURES},
    },
    "intake": {
        "list": {"project_id", "cursor", "per_page"},
        "retrieve": {"project_id", "workitem_id"},
        "create": {"project_id", "name", "description_html", "priority"},
        "update": {"project_id", "workitem_id", "status", "snoozed_till", "duplicate_to"},
        "delete": {"project_id", "workitem_id"},
    },
    "page": {
        "list": {"project_id", "cursor", "per_page"},
        "retrieve": {"project_id", "page_id"},
        "create": {"project_id", "name", "description_html", "access", "parent_id"},
        "update": {"project_id", "page_id", "description_html"},
        "archive": {"project_id", "page_id"},
        "delete": {"project_id", "page_id"},
        "attach_to_workitem": {"project_id", "workitem_id", "page_id"},
        "detach_from_workitem": {"project_id", "workitem_id", "workitem_page_id"},
        "list_workitem_pages": {"project_id", "workitem_id"},
    },
    "workitem_comment": {
        "list": {"project_id", "workitem_id", "cursor", "per_page"},
        "retrieve": {"project_id", "workitem_id", "comment_id"},
        "create": {"project_id", "workitem_id", "comment_html", "external_source", "external_id"},
        "update": {"project_id", "workitem_id", "comment_id", "comment_html"},
        "delete": {"project_id", "workitem_id", "comment_id"},
    },
    "workitem_relation": {
        "list": {"project_id", "workitem_id"},
        "create": {"project_id", "workitem_id", "workitem_ids", "relation_type"},
        "delete": {"project_id", "workitem_id", "related_workitem_id", "is_dependency"},
    },
    "state": {
        "list": {"project_id", "cursor", "per_page"},
        "retrieve": {"project_id", "state_id"},
        "create": {"project_id", "name", "color", "group", "description"},
        "update": {"project_id", "state_id", "name", "color", "group", "description"},
        "delete": {"project_id", "state_id"},
    },
    "label": {
        "list": {"project_id", "cursor", "per_page"},
        "retrieve": {"project_id", "label_id"},
        "create": {"project_id", "name", "color", "description", "parent"},
        "update": {"project_id", "label_id", "name", "color", "description", "parent"},
        "delete": {"project_id", "label_id"},
    },
    "member": {"list_project": {"project_id"}, "me": set()},
    "workitem_type": {"list": {"project_id", "cursor"}},
    "workitem_activity": {"list": {"project_id", "workitem_id", "cursor", "per_page"}},
    "module": {
        "list": {"project_id", "cursor", "per_page", "archived"},
        "retrieve": {"project_id", "module_id"},
        "create": {
            "project_id",
            "name",
            "description",
            "status",
            "start_date",
            "target_date",
            "lead",
            "members",
        },
        "update": {
            "project_id",
            "module_id",
            "name",
            "description",
            "status",
            "start_date",
            "target_date",
            "lead",
            "members",
        },
        "manage_workitems": {"project_id", "module_id", "add_ids", "remove_ids"},
        "list_workitems": {"project_id", "module_id", "fields", "cursor", "per_page"},
        "archive": {"project_id", "module_id"},
        "unarchive": {"project_id", "module_id"},
        "delete": {"project_id", "module_id"},
    },
}
# Words in a hosted action name that mark it as destroying or hiding data.
DESTRUCTIVE = frozenset({"archive", "unarchive", "delete", "remove", "destroy", "detach", "unlink"})
# Words in an argument name that remove, hide or detach data when the value is set.
DESTRUCTIVE_ARGUMENT_WORDS = (DESTRUCTIVE - {"archive"}) | {"unassign", "unsubscribe", "clear"}
# Argument names that archive when truthy and unarchive when false; archived and archive_in are
# a list filter and a project setting, so they are not listed.
ARCHIVE_ARGUMENTS = frozenset({"archive", "archive_pages"})
# List fields that replace the whole stored set when sent to an update or set action.
REPLACING_ARGUMENTS = frozenset(
    {"labels", "assignees", "members", "project_ids", "link_ids", "widget_ids", "row_ids"}
)

COVERED = {
    "workitem": {
        "list": "task list",
        "count": "task count",
        "retrieve": "task show",
        "retrieve_by_identifier": "task show",
        "create": "task create",
        "update": "task update",
        "list_archived": "task archived",
        "archive": "task archive",
        "delete": "task delete",
    },
    "page": {
        "list": "page list",
        "retrieve": "page show",
        "create": "page create",
        "update": "page patch",
        "attach_to_workitem": "page link",
        "archive": "page archive",
        "delete": "page delete",
        "detach_from_workitem": "page unlink",
    },
    "workitem_comment": {
        "list": "comment list",
        "retrieve": "comment show",
        "create": "comment add",
        "update": "comment update",
        "delete": "comment delete",
    },
    "workitem_relation": {
        "list": "relation list",
        "create": "relation add",
        "delete": "relation delete",
    },
    "state": {
        "retrieve": "task state_show",
        "create": "task state_create",
        "update": "task state_update",
        "delete": "task state_delete",
    },
    "label": {
        "retrieve": "task label_show",
        "create": "task label_create",
        "update": "task label_update",
        "delete": "task label_delete",
    },
    "intake": {
        "list": "intake list",
        "retrieve": "intake show",
        "create": "intake add",
        "update": "intake accept, decline, snooze or duplicate",
        "delete": "intake delete",
    },
    "project": {
        "create": "project create",
        "update": "project update",
        "archive": "project archive",
        "unarchive": "project unarchive",
        "worklog_summary": "project worklog_summary",
        "update_features": "project update_features",
    },
    "module": {
        "list": "module list",
        "retrieve": "module show",
        "create": "module create",
        "update": "module update",
        "manage_workitems": "module add or module remove",
        "archive": "module archive",
        "unarchive": "module unarchive",
        "delete": "module delete",
    },
}
# Module fields the module verbs send; raw keeps the rest.
MODULE_VERB_FIELDS = frozenset(module_verbs.MODULE_FIELDS)
# Hosted action-level support, checked against the schema before forwarding. A
# tool-wide fields property alone does not make every action accept fields.
FIELDS_ACTIONS = {
    "workitem": {"list", "list_archived", "retrieve", "retrieve_by_identifier", "search"},
    "module": {"list_workitems"},
    "cycle": {"list_workitems"},
}


# JSON dictionaries need strict boundary types before reaching Python truth tests.
# These are public verb arguments; adapter-only flags stay private to their callers.
ARGUMENTS = {
    ("task", "show"): {"ref", "fields", "section"},
    ("task", "list"): {"fields", "per_page", "cursor", "pql", "complete"},
    ("task", "count"): {"pql", "group_by"},
    ("task", "search"): {"query"},
    ("task", "projects"): set(),
    ("task", "states"): set(),
    ("task", "labels"): set(),
    ("task", "members"): set(),
    ("task", "types"): set(),
    ("task", "history"): {"ref", "per_page", "cursor", "complete"},
    ("task", "pql"): {"detail"},
    ("task", "create"): {
        "name",
        "priority",
        "markdown",
        "module",
        "dependencies",
        "parent",
        "state",
        "labels",
        "assignees",
        "start",
    },
    ("task", "update"): {
        "ref",
        "section",
        "markdown",
        "name",
        "state",
        "priority",
        "add_label",
        "remove_label",
        "assign",
        "unassign",
        "parent",
        "clear_parent",
    },
    ("task", "state_show"): {"state"},
    ("task", "label_show"): {"label"},
    ("task", "label_tasks"): {"label", "fields", "per_page", "cursor", "complete"},
    ("task", "state_create"): {"name", "color", "group", "description"},
    ("task", "state_update"): {"state", "name", "color", "group", "description"},
    ("task", "state_delete"): {"state", "destructive"},
    ("task", "label_delete"): {"label", "destructive"},
    ("task", "label_create"): {"name", "color", "description", "parent"},
    ("task", "label_update"): {"label", "name", "color", "description", "parent"},
    ("task", "me"): set(),
    ("task", "repair"): {"ref", "all", "every_project", "apply"},
    ("task", "archive"): {"ref", "destructive"},
    ("task", "unarchive"): {"ref"},
    ("task", "archived"): {"fields", "per_page", "cursor", "pql", "complete"},
    ("task", "delete"): {"ref", "destructive"},
    ("task", "start"): {"ref", "comment", "if_unchanged_since"},
    ("task", "pause"): {"ref", "done", "remaining", "next_step", "if_unchanged_since"},
    ("task", "block"): {"ref", "question", "options", "keep_active", "if_unchanged_since"},
    ("task", "unblock"): {"ref", "comment", "if_unchanged_since"},
    ("task", "finish"): {"ref", "done", "release", "comment", "if_unchanged_since"},
    ("page", "list"): set(),
    ("page", "show"): {"page_id", "section"},
    ("page", "create"): {"name", "body", "parent_id", "access", "task"},
    ("page", "patch"): {"page_id", "body", "section", "append_section"},
    ("page", "link"): {"page_id", "task"},
    ("page", "attached"): {"task"},
    ("page", "archive"): {"page_id", "destructive"},
    ("page", "delete"): {"page_id", "destructive"},
    ("page", "unlink"): {"page_id", "task", "destructive"},
    ("comment", "list"): {"ref", "per_page", "cursor", "complete"},
    ("comment", "show"): {"ref", "comment_id"},
    ("comment", "add"): {"ref", "body"},
    ("comment", "update"): {"ref", "comment_id", "body"},
    ("comment", "delete"): {"ref", "comment_id", "destructive"},
    ("relation", "list"): {"ref"},
    ("relation", "add"): {"ref", "others", "type"},
    ("relation", "delete"): {"ref", "others", "type", "destructive"},
    ("relation", "plan"): {"pairs", "apply"},
    ("intake", "list"): {"status", "per_page", "cursor", "complete"},
    ("intake", "show"): {"ref"},
    ("intake", "add"): {"name", "priority", "markdown", "force"},
    ("intake", "accept"): {"ref"},
    ("intake", "decline"): {"ref"},
    ("intake", "snooze"): {"ref", "until"},
    ("intake", "duplicate"): {"ref", "of"},
    ("intake", "delete"): {"ref", "destructive"},
    ("project", "create"): {"name", "identifier", "description"},
    ("project", "update"): {"name", "description"},
    ("project", "archive"): {"destructive"},
    ("project", "unarchive"): set(),
    ("project", "worklog_summary"): set(),
    ("project", "list"): set(),
    ("project", "show"): set(),
    ("project", "features"): set(),
    ("project", "members"): set(),
    ("project", "update_features"): set(project_verbs.PROJECT_FEATURES),
    ("module", "list"): {"archived"},
    ("module", "show"): {"module_id"},
    ("module", "tasks"): {"module_id", "fields", "per_page", "cursor", "complete"},
    ("module", "create"): MODULE_VERB_FIELDS,
    ("module", "update"): {"module_id"} | MODULE_VERB_FIELDS,
    ("module", "add"): {"module_id", "tasks"},
    ("module", "remove"): {"module_id", "tasks"},
    ("module", "archive"): {"module_id", "destructive"},
    ("module", "unarchive"): {"module_id"},
    ("module", "delete"): {"module_id", "destructive"},
}


def normalise_fields(value):
    """Return `fields` as the comma-separated string the hosted reads take.

    A list of strings is accepted as well and joined; anything else is returned unchanged so the
    caller's type check refuses it."""
    if type(value) is list and value and all(type(item) is str for item in value):
        return ",".join(value)
    return value


# Verb names that agents guess from the hosted actions; the error names the verb that does it.
VERB_SYNONYMS = {
    "get": "show",
    "retrieve": "show",
    "read": "show",
    "view": "show",
    "fetch": "show",
    "projects": "list",
    "new": "create",
    "edit": "update",
}


def unknown_verb(group, action):
    """The error for an action the tool lacks: the tool's actions, and the verb a guess means."""
    names = facade_help.actions(group)
    near = VERB_SYNONYMS.get(action)
    hint = f" Use {near}." if near in names else ""
    return UsageError(
        f"Unknown {group} action {str(action)[:40]}.{hint} Actions are: {', '.join(names)}"
    )


def validate_arguments(group, action, arguments):
    """Check a verb's arguments and normalise `fields` and `done` in place.

    `fields` may be a list of strings and `done` on `task finish` may be the string true or false."""
    allowed = ARGUMENTS.get((group, action))
    if allowed is None:
        raise unknown_verb(group, action)
    apply_aliases(group, action, arguments)
    if set(arguments) - (allowed | {"project"}):
        raise unsupported(group, action, arguments, allowed)
    if "fields" in arguments:
        arguments["fields"] = normalise_fields(arguments["fields"])
    if action == "finish" and type(arguments.get("done")) is str:
        text = arguments["done"].lower()
        if text not in {"true", "false"}:
            raise UsageError("done must be true or false")
        arguments["done"] = text == "true"
    for name, value in arguments.items():
        expected = str
        if name in {
            "complete",
            "archived",
            "apply",
            "keep_active",
            "all",
            "every_project",
            "clear_parent",
            "force",
            "start",
            "destructive",
            *project_verbs.PROJECT_FEATURES,
        } or (name == "done" and action == "finish"):
            if name == "done" and type(value) is not bool:
                raise UsageError("done must be true or false")
            expected = bool
        elif name in {"per_page", "access"}:
            expected = int
        elif name in {
            "dependencies",
            "labels",
            "assignees",
            "options",
            "others",
            "pairs",
            "tasks",
            "members",
        }:
            expected = list
        if name == "ref" and (group, action) == ("task", "show") and type(value) is list:
            expected = list
        if type(value) is not expected:
            raise UsageError(f"Invalid JSON type for {name}")
        if expected is list and name != "pairs" and any(type(item) is not str for item in value):
            raise UsageError(f"{name} must contain strings")
    if "others" in arguments and not arguments["others"]:
        raise UsageError("others must contain at least one task")
    if "tasks" in arguments and not arguments["tasks"]:
        raise UsageError("tasks must contain at least one task")


def tool_index(listing):
    return {tool["name"]: tool for tool in listing.get("tools", [])}


def check_contract(listing):
    """Compare each contracted action's arguments with what the hosted tool documents for it.

    The hosted description lists every action's own arguments. An action the description does not
    list is checked against the tool-wide schema properties instead, which is weaker because
    another action of the same tool may still accept an argument this one dropped. Those actions
    are returned under `fallback` so the weaker check is visible."""
    tools = tool_index(listing)
    missing = []
    fallback = []
    for name, actions in CONTRACT.items():
        tool = tools.get(name)
        if tool is None:
            missing.append(name)
            continue
        properties = tool.get("inputSchema", {}).get("properties", {})
        choices = properties.get("action", {}).get("enum")
        documented = action_arguments(tool.get("description"))
        for action, arguments in actions.items():
            if choices is not None and action not in choices:
                missing.append(f"{name}.{action}")
            known = documented.get(action)
            if known is None:
                fallback.append(f"{name}.{action}")
                known = properties.keys()
            missing.extend(f"{name}.{action}.{arg}" for arg in sorted(arguments - known))
        if "action" not in properties:
            missing.append(f"{name}.action")
    if missing:
        raise UsageError("Hosted contract missing " + ", ".join(missing))
    result = {"status": "ok", "tools": len(CONTRACT), "actions": sum(map(len, CONTRACT.values()))}
    if fallback:
        result["fallback"] = fallback
    return result


def null_field(value):
    """Return the name of the first field set to null inside an update body, or None."""
    if isinstance(value, dict):
        for key, item in value.items():
            if item is None:
                return str(key)
            found = null_field(item)
            if found:
                return found
    return None


def destructive_reason(words, arguments):
    """Name why a raw call removes, hides, detaches or replaces stored data, or return None.

    The decision follows the action and argument names and values, not a list of tools, so a
    hosted tool added later is covered when it uses the same vocabulary."""
    if DESTRUCTIVE & words:
        return "action"
    if {"transfer", "value"} & words and ("transfer" in words or "set" in words):
        return "action"
    if {"change", "role"} <= words:
        return "action"
    if not isinstance(arguments, dict):
        return None
    updating = bool({"update", "set"} & words)
    cleared = null_field(arguments) if updating else None
    if cleared:
        return f"null for {cleared}"
    for key, value in arguments.items():
        name = str(key)
        if name in ARCHIVE_ARGUMENTS and value is not None:
            return f"argument {name}"
        if DESTRUCTIVE_ARGUMENT_WORDS & set(name.split("_")) and value not in (
            None,
            False,
            "",
            [],
            {},
        ):
            return f"argument {name}"
        if updating and (name in REPLACING_ARGUMENTS or isinstance(value, list | tuple)):
            return f"replacement of {name}"
    return None


class VerbSession:
    """Reuse the same read and lifecycle caches for one hosted connection."""

    def __init__(self, call, root=None):
        self.call = call
        self.names = NameResolver(call)
        self.reader = ReadSession(call, self.names)
        self.intake = IntakeSession(call, root=root, reader=self.reader)
        self.config = ConfigSession(call, self.names, root=root)
        self.writer = WriteSession(call)
        self.lifecycle = LifecycleSession(call, self.names)
        self.listing = None

    async def schemas(self):
        if self.listing is None:
            self.listing = await self.call("tools/list", {})
        return self.listing

    async def raw(
        self, tool, action, arguments, configured=None, project=None, destructive=False, full=False
    ):
        # Destructive hosted actions need an explicit flag, so a misled client cannot archive or
        # delete through raw by accident; Pages and relations are removed only on request.
        words = set(action.split("_")) | set(tool.split("_"))
        if destructive is not True:
            reason = destructive_reason(words, arguments)
            if reason:
                raise UsageError(
                    f"Destructive hosted {reason}; pass destructive true only when asked"
                )
        # Like the verbs, raw works in the configured project unless the caller names another.
        expected = project or configured
        given = arguments.get("project_id") if isinstance(arguments, dict) else None
        if given is not None and expected:
            try:
                same = canonical(str(given)) == canonical(expected)
            except ValueError:
                same = False
            if not same:
                raise UsageError(
                    "raw project_id differs from the configured project; pass project to name it"
                )
        replacement = COVERED.get(tool, {}).get(action)
        if action == "update" and tool in {"workitem", "page"}:
            identity = {"project_id", "workitem_id", "page_id"}
            changed = set(arguments) - identity
            covered = (
                {
                    "name",
                    "state",
                    "priority",
                    "parent",
                    "description_html",
                    "description_stripped",
                }
                if tool == "workitem"
                else {"description_html"}
            )
            if changed & covered and changed - covered:
                raise UsageError("Separate verb-covered updates from raw-only updates")
            if not changed & covered:
                replacement = None
        if tool == "module" and action in {"create", "update"}:
            changed = set(arguments) - {"project_id", "module_id"}
            if action == "update" and changed & MODULE_VERB_FIELDS and changed - MODULE_VERB_FIELDS:
                raise UsageError("Separate verb-covered updates from raw-only updates")
            if changed - MODULE_VERB_FIELDS:
                replacement = None
        if tool == "project" and action in {"update", "update_features"}:
            # The verbs cover only some project fields and feature switches; raw keeps the rest.
            # The description goes through the verb's Markdown boundary, and the identifier
            # stays fixed. The rest is shared configuration, so the owner's switch applies.
            verb_fields = ARGUMENTS[("project", action)]
            if action == "update":
                verb_fields = verb_fields | {"description_html", "identifier"}
            changed = set(arguments) - {"project_id"}
            if changed & verb_fields and changed - verb_fields:
                raise UsageError("Separate verb-covered updates from raw-only updates")
            if changed - verb_fields:
                owner_gate.require(self.intake.root, f"raw project {action}")
                replacement = None
        if tool == "module" and action == "list" and arguments.get("archived"):
            replacement = "module list with archived true"
        if tool == "workitem" and action == "archive" and arguments.get("archive") is False:
            replacement = "task unarchive"
        if replacement:
            raise UsageError(f"Use {replacement}")
        schema = tool_index(await self.schemas()).get(tool)
        if schema is None:
            raise UsageError("Unknown hosted tool")
        properties = schema.get("inputSchema", {}).get("properties", {})
        arguments = dict(arguments)
        if "action" in arguments:
            raise UsageError("Pass action separately")
        # An optional project_id would otherwise make the hosted action search the workspace, so
        # fill it in from the project raw works in when the action documents the argument.
        documented = action_arguments(schema.get("description")).get(action, set())
        if (
            expected
            and "project_id" in documented
            and "project_id" in properties
            and arguments.get("project_id") is None
        ):
            arguments["project_id"] = expected
        if "action" in properties:
            choices = properties["action"].get("enum")
            if choices is not None and action not in choices:
                raise UsageError("Unknown hosted action")
            arguments["action"] = action
        elif action != "read":
            raise UsageError("This hosted tool uses action read")
        if set(arguments) - properties.keys():
            raise UsageError("Unsupported hosted arguments")
        if "fields" in arguments:
            arguments["fields"] = normalise_fields(arguments["fields"])
        supports_fields = action in FIELDS_ACTIONS.get(tool, set()) and "fields" in properties
        if "fields" in arguments and not supports_fields:
            raise UsageError("This hosted action does not accept fields")
        if supports_fields and not str(arguments.get("fields") or "").strip():
            raise UsageError("fields is required for this hosted read")
        if not Draft202012Validator(schema["inputSchema"]).is_valid(arguments):
            raise UsageError("Invalid hosted argument types")
        try:
            arguments = request_html(arguments)
        except ValueError as error:
            raise UsageError(str(error)) from None
        result = await self.call(tool, arguments)
        verified = await raw_readback.confirm(
            self.call, tool, action, arguments, result, action_arguments(schema.get("description"))
        )
        if full is True:
            return result_markdown(result, drop_copies=False)
        if tool == "page" and action in {"create", "update"}:
            # A Page write keeps its identity and short body check, once the write is verified.
            result = page_verbs.lean_page_write(verified)
        else:
            result = verified
        return result_markdown(lean_reads.trim_pql_error(result))

    async def task_update(
        self,
        project,
        ref,
        *,
        name=None,
        state=None,
        priority=None,
        section=None,
        markdown=None,
        add_label=None,
        remove_label=None,
        assign=None,
        unassign=None,
        parent=None,
        clear_parent=False,
        explicit=None,
    ):
        if priority is not None and priority not in PRIORITIES:
            raise UsageError("Invalid task priority")
        if (section is not None or markdown is not None) and any(
            value is not None for value in (name, state, priority)
        ):
            raise UsageError("A section update cannot also change task fields")
        namespace = argparse.Namespace(
            group="task",
            action="update",
            ref=ref,
            project=explicit,
            name=name,
            state=state,
            priority=priority,
            section=section,
            add_label=add_label,
            remove_label=remove_label,
            assign=assign,
            unassign=unassign,
            parent=parent,
            clear_parent=clear_parent,
            md=markdown,
            md_file=None,
            html=None,
            file=None,
        )
        cli_commands.validate(namespace)
        namespace.names = self.names
        result = await task_writes.task_update(self.call, project, namespace)
        keys = ("id", "name", "state", "priority", "labels", "assignees", "parent")
        return {key: result[key] for key in keys if key in result}

    async def task_me(self, project):
        return await command_support.current_member(self.call)

    async def page_list(self, project):
        rows = await paginated(self.call, "page", {"action": "list", "project_id": project})
        return page_verbs.page_rows(rows)

    async def page_create(self, project, name, body, *, explicit=None, **options):
        return await page_verbs.create_page(
            self.call, project, name, body, explicit=explicit, **options
        )

    async def page_link(self, project, page_id, task, *, explicit=None):
        return await page_verbs.page_link(
            self.call,
            project,
            argparse.Namespace(page_id=canonical(page_id), task=task, project=explicit),
        )

    async def page_attached(self, project, task, *, explicit=None):
        return await page_verbs.page_attached(
            self.call, project, argparse.Namespace(task=task, project=explicit)
        )

    async def page_archive(self, project, page_id, *, destructive=False, explicit=None):
        return await self.page_removal("archive", project, page_id, destructive, explicit)

    async def page_delete(self, project, page_id, *, destructive=False, explicit=None):
        return await self.page_removal("delete", project, page_id, destructive, explicit)

    async def page_unlink(self, project, page_id, task, *, destructive=False, explicit=None):
        return await self.page_removal("unlink", project, page_id, destructive, explicit, task)

    async def page_removal(self, verb, project, page_id, destructive, explicit, task=None):
        command_support.require_destructive(destructive)
        return await cli_commands.HANDLERS[("page", verb)](
            self.call,
            project,
            argparse.Namespace(
                page_id=page_id, task=task, destructive=destructive, project=explicit
            ),
        )

    async def task_repair(
        self, project, ref=None, *, all=False, every_project=False, apply=False, explicit=None
    ):
        """repair(ref) repairs one task; repair(all or every_project, apply?) finds many."""
        namespace = argparse.Namespace(
            group="task",
            action="repair",
            ref=ref,
            bulk=all,
            every_project=every_project,
            apply=apply,
            project=explicit,
        )
        task_writes.validate_repair(namespace)
        return await task_writes.task_repair(self.call, project, namespace)

    async def comment_list(self, project, ref, *, explicit=None, **options):
        project, item = await command_support.resolve_task(self.call, project, ref, explicit)
        return await self.reader.comment_list(project, item, **options)

    async def task_history(self, project, ref, *, explicit=None, **options):
        project, item = await command_support.resolve_task(self.call, project, ref, explicit)
        return await self.reader.history(project, item, **options)

    async def comment_show(self, project, ref, comment_id, *, explicit=None):
        return await comment_verbs.comment_show(
            self.call, project, argparse.Namespace(ref=ref, comment_id=comment_id, project=explicit)
        )

    async def comment_delete(self, project, ref, comment_id, *, destructive=False, explicit=None):
        command_support.require_destructive(destructive)
        return await comment_verbs.comment_delete(
            self.call,
            project,
            argparse.Namespace(
                ref=ref, comment_id=comment_id, destructive=destructive, project=explicit
            ),
        )

    async def relation_list(self, project, ref, *, explicit=None):
        return await relation_verbs.relation_list(
            self.call, project, argparse.Namespace(ref=ref, project=explicit)
        )

    async def relation_add(self, project, ref, others, *, type="blocked_by", explicit=None):
        if type not in RELATION_TYPES:
            raise UsageError("Invalid relation type")
        return await relation_verbs.relation_add(
            self.call,
            project,
            argparse.Namespace(ref=ref, others=others, type=type, project=explicit),
        )

    async def relation_delete(
        self, project, ref, others, *, type="blocked_by", destructive=False, explicit=None
    ):
        command_support.require_destructive(destructive)
        if type not in RELATION_TYPES:
            raise UsageError("Invalid relation type")
        return await relation_verbs.relation_delete(
            self.call,
            project,
            argparse.Namespace(
                ref=ref, others=others, type=type, destructive=destructive, project=explicit
            ),
        )

    async def relation_plan(self, project, pairs, *, apply=False):
        plan = relation_plan.validate(pairs)
        return await relation_verbs.relation_plan_run(
            self.call,
            project,
            argparse.Namespace(
                plan=plan, project=project, apply=apply, pause=relation_plan.DEFAULT_PAUSE
            ),
        )

    async def task_unarchive(self, project, ref, *, explicit=None):
        namespace = argparse.Namespace(group="task", action="unarchive", ref=ref, project=explicit)
        cli_commands.validate(namespace)
        return await cli_commands.HANDLERS[("task", "unarchive")](self.call, project, namespace)

    async def task_removal(self, project, ref, *, action, destructive=False, explicit=None):
        command_support.require_destructive(destructive)
        namespace = argparse.Namespace(
            group="task", action=action, ref=ref, destructive=destructive, project=explicit
        )
        cli_commands.validate(namespace)
        return await cli_commands.HANDLERS[("task", action)](self.call, project, namespace)

    async def module(self, project, *, action, explicit=None, **arguments):
        # The facade builds the same namespace the CLI parser does, so one
        # validation and one handler serve both surfaces.
        required = {
            "show": {"module_id"},
            "tasks": {"module_id"},
            "create": {"name"},
            "update": {"module_id"},
            "add": {"module_id", "tasks"},
            "remove": {"module_id", "tasks"},
            "archive": {"module_id"},
            "unarchive": {"module_id"},
            "delete": {"module_id"},
        }.get(action, set())
        if missing := required - arguments.keys():
            raise UsageError(f"Missing verb arguments: {', '.join(sorted(missing))}; see help")
        defaults = dict.fromkeys(module_verbs.MODULE_FIELDS)
        if action == "tasks":
            defaults |= {
                "fields": "name,state,priority",
                "per_page": 100,
                "cursor": None,
                "complete": False,
            }
        namespace = argparse.Namespace(
            group="module", action=action, project=explicit, **(defaults | arguments)
        )
        cli_commands.validate(namespace)
        return await cli_commands.HANDLERS[("module", action)](self.call, project, namespace)

    async def project(self, project, *, action, explicit=None, **arguments):
        defaults = dict.fromkeys((*project_verbs.PROJECT_FIELDS, *project_verbs.PROJECT_FEATURES))
        namespace = argparse.Namespace(
            group="project", action=action, project=explicit, **(defaults | arguments)
        )
        cli_commands.validate(namespace)
        return await cli_commands.HANDLERS[("project", action)](self.call, project, namespace)

    def routes(self):
        routes = {
            ("task", "show"): self.reader.task_show,
            ("task", "list"): self.reader.task_list,
            ("task", "count"): self.reader.task_count,
            ("task", "search"): self.reader.task_search,
            ("task", "projects"): self.reader.projects,
            ("task", "states"): self.reader.states,
            ("task", "labels"): self.reader.labels,
            ("task", "state_show"): self.reader.state_show,
            ("task", "label_show"): self.reader.label_show,
            ("task", "label_tasks"): self.reader.label_tasks,
            ("task", "members"): self.reader.members,
            ("task", "types"): self.reader.task_types,
            ("task", "history"): self.task_history,
            ("task", "pql"): self.reader.pql_reference,
            ("task", "create"): self.writer.task_create,
            ("task", "update"): self.task_update,
            ("task", "repair"): self.task_repair,
            ("task", "me"): self.task_me,
            ("task", "archive"): partial(self.task_removal, action="archive"),
            ("task", "unarchive"): self.task_unarchive,
            ("task", "archived"): self.reader.archived_tasks,
            ("task", "delete"): partial(self.task_removal, action="delete"),
            ("page", "list"): self.page_list,
            ("page", "show"): self.reader.page_show,
            ("page", "create"): self.page_create,
            ("page", "patch"): self.writer.page_patch,
            ("page", "link"): self.page_link,
            ("page", "attached"): self.page_attached,
            ("page", "archive"): self.page_archive,
            ("page", "delete"): self.page_delete,
            ("page", "unlink"): self.page_unlink,
            ("comment", "list"): self.comment_list,
            ("comment", "show"): self.comment_show,
            ("comment", "add"): self.writer.comment_add,
            ("comment", "update"): self.writer.comment_update,
            ("comment", "delete"): self.comment_delete,
            ("relation", "list"): self.relation_list,
            ("relation", "add"): self.relation_add,
            ("relation", "delete"): self.relation_delete,
            ("relation", "plan"): self.relation_plan,
        }
        routes.update(
            {
                ("task", action): getattr(self.config, action)
                for action in (
                    "state_create",
                    "state_update",
                    "state_delete",
                    "label_create",
                    "label_update",
                    "label_delete",
                )
            }
        )
        routes.update(
            {
                ("intake", action): getattr(self.intake, action)
                for action in (
                    "list",
                    "show",
                    "add",
                    "accept",
                    "decline",
                    "snooze",
                    "duplicate",
                    "delete",
                )
            }
        )
        routes[("project", "list")] = self.reader.projects
        routes[("project", "show")] = self.reader.project_show
        routes[("project", "features")] = self.reader.features
        routes[("project", "members")] = self.reader.members
        routes.update(
            {
                ("project", action): partial(self.project, action=action)
                for action in (
                    "create",
                    "update",
                    "archive",
                    "unarchive",
                    "worklog_summary",
                    "update_features",
                )
            }
        )
        routes.update(
            {
                ("module", action): partial(self.module, action=action)
                for action in (
                    "list",
                    "show",
                    "tasks",
                    "create",
                    "update",
                    "add",
                    "remove",
                    "archive",
                    "unarchive",
                    "delete",
                )
            }
        )
        routes.update(
            {
                ("task", action): getattr(self.lifecycle, action)
                for action in ("start", "pause", "block", "unblock", "finish")
            }
        )
        return routes

    async def execute(self, group, action, arguments, project):
        if group == "raw":
            return await self.raw(action=action, configured=project, **arguments)
        if group == "contract":
            return check_contract(await self.schemas())
        # The switch can change after preflight. Validate again at the owned
        # execution boundary before any verb can read or write hosted state.
        validate_arguments(group, action, arguments)
        handler = self.routes().get((group, action))
        if handler is None:
            raise unknown_verb(group, action)
        owner_gate.guard(group, action, self.intake.root)
        parameters = dict(arguments)
        explicit = parameters.pop("project", None)
        project = canonical(explicit or project)
        if "explicit" in inspect.signature(handler).parameters:
            parameters["explicit"] = explicit
        signature = inspect.signature(handler)
        try:
            signature.bind(project, **parameters)
        except TypeError:
            missing = [
                name
                for name, parameter in signature.parameters.items()
                if name in ARGUMENTS[(group, action)]
                and name not in parameters
                and parameter.default is parameter.empty
            ]
            what = f"Missing verb arguments: {', '.join(missing)}" if missing else ""
            raise UsageError(f"{what or 'Invalid verb arguments'}; see help") from None
        return await handler(project, **parameters)


class FacadeCore:
    def __init__(self, *, env, root=ROOT, connect=connection):
        self.env = env
        self.root = root
        self.sessions = PersistentSession(self.environment, connect=connect)
        self.session = None

    def environment(self):
        values = environment(self.env, self.root)
        # The facade works in one project, named by its own environment. A value found only in
        # a checkout file does not count, so a start without the launcher cannot fall back to
        # whichever checkout ROOT happens to name. The launcher exports it from local.env; an
        # earlier release's launcher names only its checkout, which launcher_project reads.
        if values.get("PLANE_ENABLED") == "true" and not self.env.get("PLANE_PROJECT"):
            project = self.launcher_project()
            if not project:
                raise UsageError("PLANE_PROJECT must be set in the facade's environment")
            values["PLANE_PROJECT"] = project
        url = values.get("PLANE_MCP_URL") or CLOUD_MCP_URL
        if (
            values.get("PLANE_ENABLED") == "true"
            and url.rstrip("/") != CLOUD_MCP_URL
            and urlsplit(url).hostname not in {"localhost", "127.0.0.1", "::1"}
        ):
            raise UsageError("Facade requires the hosted Plane API-key endpoint")
        return values

    def launcher_project(self):
        """The project in the launcher's checkout when the launcher did not export it.

        A shim from an earlier release (v0.15.0 and before) exports PLANE_CONFIG_ROOT but not
        PLANE_PROJECT, and an applied project keeps that shim until update runs there. A start
        that names no checkout, such as a bare `python -m plane_toolchain.facade`, still gets
        nothing. The lookup matches the current shim's: the same reader, and an exported empty
        value does not hide the file value.
        """
        if not self.env.get("PLANE_CONFIG_ROOT"):
            return ""
        env = {key: value for key, value in self.env.items() if key != "PLANE_PROJECT"}
        return file_connection(self.root, env).get("PLANE_PROJECT", "")

    async def __aenter__(self):
        await self.sessions.__aenter__()
        return self

    async def __aexit__(self, *exc):
        await self.sessions.__aexit__(*exc)

    async def _execute(self, group, action, arguments, call, project):
        if self.session is None or self.session.call is not call:
            self.session = VerbSession(call, self.root)
        return await self.session.execute(group, action, arguments, project)

    async def execute(self, group, action, arguments):
        try:
            # Disabled calls reach the transport owner so it can close an existing
            # session. Enabled calls reject malformed JSON before any connection.
            values = self.environment()
            if values.get("PLANE_ENABLED") == "true" and group not in {"raw", "contract"}:
                validate_arguments(group, action, arguments)
                owner_gate.guard(group, action, self.root)
            return await self.sessions.run(partial(self._execute, group, action, arguments), values)
        except PendingWriteError:
            # The facade hands the caller's own unsent Markdown back; it is not a ToolError.
            raise
        except Exception as error:
            _, message = classify(error)
            raise ToolError(message or FAILED) from None
