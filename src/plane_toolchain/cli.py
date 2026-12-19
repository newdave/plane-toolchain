"""Plane command-line interface over the hosted MCP server."""

import argparse
import asyncio
import json
import logging
import os
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from plane_toolchain import (
    cli_commands,
    command_support,
    lean_reads,
    module_verbs,
    owner_gate,
    project_verbs,
    session,
)
from plane_toolchain.errors import UsageError, PartialWriteError
from plane_toolchain.write_outcome import ReadbackError
from plane_toolchain.connection import ACCESS_REFUSED, PendingWriteError, ToolError, connection
from plane_toolchain.lifecycle import ConflictError
from plane_toolchain.config_writes import GROUPS as STATE_GROUPS
from plane_toolchain.ids import COUNT_GROUPS, RELATION_TYPES
from plane_toolchain.intake import STATUS_CODES
from plane_toolchain.session import ROOT
from plane_toolchain.settings import Settings

__all__ = ["ReadbackError", "UsageError", "environment", "execute", "main", "parser"]

FAILED = "Plane MCP request failed; remote outcome must be checked"


# Every verb is listed in WRITES or READS: interrupting a write warns that its outcome is unknown.
WRITES = {
    ("task", "start"),
    ("task", "pause"),
    ("task", "block"),
    ("task", "unblock"),
    ("task", "finish"),
    ("task", "update"),
    ("task", "repair"),
    ("task", "archive"),
    ("task", "unarchive"),
    ("task", "delete"),
    ("task", "create"),
    ("comment", "add"),
    ("comment", "update"),
    ("comment", "delete"),
    ("page", "create"),
    ("page", "patch"),
    ("page", "link"),
    ("page", "unlink"),
    ("page", "archive"),
    ("page", "delete"),
    ("relation", "add"),
    ("relation", "delete"),
    ("relation", "plan"),
    ("project", "archive"),
    ("module", "create"),
    ("module", "update"),
    ("module", "add"),
    ("module", "remove"),
    ("module", "archive"),
    ("module", "delete"),
    ("intake", "add"),
    *owner_gate.GATED,
}
READS = {
    ("task", "list"),
    ("task", "show"),
    ("task", "count"),
    ("task", "search"),
    ("task", "projects"),
    ("task", "states"),
    ("task", "labels"),
    ("task", "state_show"),
    ("task", "label_show"),
    ("task", "label_tasks"),
    ("task", "archived"),
    ("task", "members"),
    ("task", "types"),
    ("task", "history"),
    ("task", "pql"),
    ("task", "me"),
    ("comment", "list"),
    ("comment", "show"),
    ("page", "list"),
    ("page", "show"),
    ("page", "attached"),
    ("relation", "list"),
    ("project", "list"),
    ("project", "show"),
    ("project", "features"),
    ("project", "members"),
    ("project", "worklog_summary"),
    ("module", "list"),
    ("module", "show"),
    ("module", "tasks"),
    ("intake", "list"),
    ("intake", "show"),
    ("measure", "run"),
}
NOISY_LOGGERS = ("mcp", "httpx", "httpx2", "httpcore")
PRIORITIES = ["urgent", "high", "medium", "low", "none"]


def body(sub: argparse.ArgumentParser, *, markdown=False) -> None:
    group = sub.add_mutually_exclusive_group()
    group.add_argument("--html", default=None, help="HTML text")
    group.add_argument("--file", default=None, help="file with HTML text, - for stdin")
    if markdown:
        group.add_argument("--md", default=None, help="Markdown text")
        group.add_argument("--md-file", default=None, help="UTF-8 Markdown file, - for stdin")


def per_page(text: str) -> int:
    """A positive page size, capped at the largest page the toolchain requests."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive integer") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return min(value, command_support.PAGE_SIZE)


def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", default=argparse.SUPPRESS, help="project UUID")
    root = argparse.ArgumentParser(prog="plane", description="Plane tasks over the MCP server")
    root.add_argument("--project", default=None, help="project UUID (default: PLANE_PROJECT)")
    groups = root.add_subparsers(dest="group", required=True)

    # Add a group or action here and its handler to cli_commands.HANDLERS.
    task = groups.add_parser("task", help="tasks").add_subparsers(dest="action", required=True)
    listing = task.add_parser("list", parents=[common], help="list tasks")
    listing.add_argument("--per-page", type=per_page, default=100)
    listing.add_argument("--cursor", default=None)
    listing.add_argument("--pql", default=None, help="server-side PQL filter")
    listing.add_argument(
        "--fields", default="name,state,priority", help="comma-separated fields to return"
    )
    listing.add_argument("--all", dest="complete", action="store_true", help="follow all pages")
    count = task.add_parser("count", parents=[common], help="count tasks")
    count.add_argument("--pql", default=None)
    count.add_argument(
        "--group-by",
        default=None,
        help=f"group the count by one of: {', '.join(COUNT_GROUPS)}; state means state_id",
    )
    search = task.add_parser("search", parents=[common], help="search task names in the project")
    search.add_argument("query", help="text to look for in task names")
    for name, text in (
        ("projects", "list the workspace's projects"),
        ("states", "list the project's states"),
        ("labels", "list the project's labels"),
        ("members", "list the project's members, without emails"),
        ("types", "list the project's work item types"),
    ):
        task.add_parser(name, parents=[common], help=text)
    history = task.add_parser("history", parents=[common], help="list one task's change history")
    history.add_argument("ref", help="task UUID or identifier such as PTC-12")
    history.add_argument("--per-page", type=per_page, default=100)
    history.add_argument("--cursor", default=None)
    history.add_argument("--all", dest="complete", action="store_true", help="follow all pages")
    pql = task.add_parser("pql", parents=[common], help="show the PQL syntax reference")
    pql.add_argument(
        "--detail", choices=("brief", "full"), default="brief", help="brief is the quick reference"
    )
    for verb, text in (
        ("archive", "archive a completed or cancelled task"),
        ("delete", "delete a task"),
    ):
        removal = task.add_parser(verb, parents=[common], help=f"{text} (needs --destructive)")
        removal.add_argument("ref", help="task UUID or identifier such as PTC-12")
        removal.add_argument(
            "--destructive", action="store_true", help="confirm the owner asked for this removal"
        )
    restore = task.add_parser("unarchive", parents=[common], help="restore an archived task")
    restore.add_argument("ref", help="task UUID or identifier such as PTC-12")
    archived = task.add_parser("archived", parents=[common], help="list the archived tasks")
    archived.add_argument("--per-page", type=per_page, default=100)
    archived.add_argument("--cursor", default=None)
    archived.add_argument("--pql", default=None)
    archived.add_argument(
        "--fields", default=lean_reads.ARCHIVED_FIELDS, help="comma-separated fields to return"
    )
    archived.add_argument("--all", dest="complete", action="store_true", help="follow all pages")
    for action in ("state", "label"):
        lookup = task.add_parser(
            f"{action}_show", parents=[common], help=f"show one project {action} by name or UUID"
        )
        lookup.add_argument(action, help=f"{action} name or UUID")
    label_tasks = task.add_parser(
        "label_tasks", parents=[common], help="list the tasks that carry one label"
    )
    label_tasks.add_argument("label", help="label name or UUID")
    label_tasks.add_argument("--per-page", type=per_page, default=100)
    label_tasks.add_argument("--cursor", default=None)
    label_tasks.add_argument(
        "--fields", default="name,state,priority", help="comma-separated fields to return"
    )
    label_tasks.add_argument("--all", dest="complete", action="store_true", help="follow all pages")
    for action, subject in (("state", "state"), ("label", "label")):
        for verb in ("create", "update"):
            command = task.add_parser(
                f"{action}_{verb}",
                parents=[common],
                help=f"{verb} a project {subject} (owner switch required)",
            )
            if verb == "update":
                command.add_argument(subject, help=f"{subject} name or UUID")
            command.add_argument("--name", default=None, required=verb == "create")
            command.add_argument(
                "--color", default=None, required=verb == "create" and action == "state"
            )
            command.add_argument("--description", default=None)
            if action == "state":
                command.add_argument(
                    "--group",
                    dest="state_group",
                    choices=STATE_GROUPS,
                    default=None,
                    required=verb == "create",
                )
            else:
                command.add_argument("--parent", default=None, help="parent label name or UUID")
    for action in ("state", "label"):
        removal = task.add_parser(
            f"{action}_delete",
            parents=[common],
            help=f"delete a project {action} (owner switch and --destructive required)",
        )
        removal.add_argument(action, help=f"{action} name or UUID")
        removal.add_argument(
            "--destructive", action="store_true", help="confirm the owner asked for this removal"
        )
    show = task.add_parser("show", parents=[common], help="show one or more tasks")
    show.add_argument(
        "ref", nargs="+", help="task UUID or identifier such as PTC-12; up to 10 may be given"
    )

    show.add_argument(
        "--fields",
        default=None,
        help="comma-separated fields to return (default id,name,state,priority)",
    )
    show.add_argument("--section", default=None, help="return only this description heading")

    task.add_parser("me", parents=[common], help="show the authenticated member's id and name")

    create = task.add_parser("create", parents=[common], help="create a task from Markdown")
    create.add_argument("--name", required=True)
    create.add_argument("--priority", choices=PRIORITIES[:-1], required=True)
    create.add_argument("--module", default=None, help="module UUID")
    create.add_argument("--blocked-by", nargs="+", default=[], help="prerequisite task identifiers")
    create.add_argument(
        "--parent", default=None, help="parent task in the same project, an identifier or a UUID"
    )
    create.add_argument("--state", default=None, help="initial state name or UUID")
    create.add_argument("--label", dest="labels", nargs="+", default=[], help="label names")
    create.add_argument(
        "--assignee", dest="assignees", nargs="+", default=[], help="member names, emails or me"
    )
    create.add_argument(
        "--start", action="store_true", help="start the task as task start does, once created"
    )
    create.add_argument("--md", default=None)
    create.add_argument("--md-file", default=None)

    update = task.add_parser("update", parents=[common], help="update a task")
    update.add_argument("ref", help="task UUID or identifier such as PTC-12")
    update.add_argument("--name", default=None)
    update.add_argument("--state", default=None, help="state name or UUID")
    update.add_argument(
        "--priority",
        choices=PRIORITIES,
        default=None,
        help="new priority; 'none' only clears an existing priority and must never be set on a new task",
    )
    update.add_argument("--section", default=None)
    update.add_argument("--add-label", default=None, help="add one label by name")
    update.add_argument("--remove-label", default=None, help="remove one label by name")
    update.add_argument(
        "--assign", default=None, help="assign a member by display name, email or me"
    )
    update.add_argument(
        "--unassign",
        default=None,
        help="unassign a member by display name, email or me",
    )
    update.add_argument(
        "--parent",
        default=None,
        help="set the parent to a task in the same project, an identifier or a UUID",
    )
    update.add_argument("--clear-parent", action="store_true", help="remove the task's parent")
    body(update, markdown=True)

    repair = task.add_parser(
        "repair",
        parents=[common],
        help="remove empty list items, empty paragraphs and whitespace between blocks",
    )
    repair.add_argument("ref", nargs="?", help="task UUID or identifier such as PTC-12")
    repair.add_argument(
        "--all", dest="bulk", action="store_true", help="check every task in the project"
    )
    repair.add_argument(
        "--every-project",
        action="store_true",
        help="check every task in every project of the workspace",
    )
    repair.add_argument(
        "--apply", action="store_true", help="repair what --all or --every-project finds"
    )

    for action in ("start", "pause", "block", "unblock", "finish"):
        lifecycle = task.add_parser(action, parents=[common], help=f"{action} a task")
        lifecycle.add_argument("ref", help="task UUID or identifier")
        lifecycle.add_argument("--if-unchanged-since", default=None, metavar="TIMESTAMP")
        if action == "pause":
            lifecycle.add_argument("--done", required=True)
            lifecycle.add_argument("--remaining", required=True)
            lifecycle.add_argument("--next", dest="next_step", required=True)
        if action == "block":
            lifecycle.add_argument("--question", required=True)
            lifecycle.add_argument("--option", dest="options", action="append", required=True)
            lifecycle.add_argument("--keep-active", action="store_true")
        if action == "finish":
            lifecycle.add_argument("--done", action="store_true")
            lifecycle.add_argument(
                "--release",
                default=None,
                metavar="REF",
                help="with --done, the next release's task; it becomes blocked by this task",
            )
        if action in ("start", "unblock", "finish"):
            lifecycle.add_argument(
                "--comment", default=None, help="Markdown evidence comment posted after the change"
            )

    comment = groups.add_parser("comment", help="comments").add_subparsers(
        dest="action", required=True
    )
    comments = comment.add_parser("list", parents=[common], help="list comments")
    comments.add_argument("ref", help="task UUID or identifier such as PTC-12")
    comments.add_argument("--per-page", type=per_page, default=100)
    comments.add_argument("--cursor", default=None)
    comments.add_argument("--all", dest="complete", action="store_true")
    added = comment.add_parser("add", parents=[common], help="add a comment")
    added.add_argument("ref", help="task UUID or identifier such as PTC-12")
    body(added, markdown=True)
    shown = comment.add_parser("show", parents=[common], help="show one comment")
    shown.add_argument("ref", help="task UUID or identifier such as PTC-12")
    shown.add_argument("comment_id", help="comment UUID")
    updated = comment.add_parser("update", parents=[common], help="replace a comment's body")
    updated.add_argument("ref", help="task UUID or identifier such as PTC-12")
    updated.add_argument("comment_id", help="comment UUID")
    markdown_only = updated.add_mutually_exclusive_group()
    markdown_only.add_argument("--md", default=None, help="Markdown text")
    markdown_only.add_argument("--md-file", default=None, help="UTF-8 Markdown file, - for stdin")
    comment_delete = comment.add_parser(
        "delete", parents=[common], help="delete a comment (needs --destructive)"
    )
    comment_delete.add_argument("ref", help="task UUID or identifier such as PTC-12")
    comment_delete.add_argument("comment_id", help="comment UUID")
    comment_delete.add_argument(
        "--destructive", action="store_true", help="confirm the owner asked for this removal"
    )

    page = groups.add_parser("page", help="project Pages").add_subparsers(
        dest="action", required=True
    )
    page.add_parser("list", parents=[common], help="list Pages")
    page_show = page.add_parser("show", parents=[common], help="show one Page")
    page_show.add_argument("page_id", help="Page UUID")
    page_show.add_argument("--section", default=None)
    page_new = page.add_parser("create", parents=[common], help="create a Page")
    page_new.add_argument("--name", required=True)
    page_new.add_argument(
        "--public", action="store_true", help="public in project (default private)"
    )
    body(page_new, markdown=True)
    page_new.add_argument("--parent", default=None, help="parent Page UUID")
    page_new.add_argument(
        "--task", default=None, help="also attach the new Page to this task UUID or identifier"
    )
    page_patch = page.add_parser(
        "patch", parents=[common], help="replace or append one Page section"
    )
    page_patch.add_argument("page_id", help="Page UUID")
    section = page_patch.add_mutually_exclusive_group(required=True)
    section.add_argument("--section", default=None, help="heading whose body to replace")
    section.add_argument("--append-section", default=None, help="new level-2 heading at the end")
    patch_body = page_patch.add_mutually_exclusive_group(required=True)
    patch_body.add_argument("--md", default=None, help="Markdown section body")
    patch_body.add_argument("--md-file", default=None, help="UTF-8 Markdown file, - for stdin")
    page_attached = page.add_parser(
        "attached", parents=[common], help="list the Pages attached to a task"
    )
    page_attached.add_argument("task", help="task UUID or identifier such as PTC-12")
    page_link = page.add_parser(
        "link", parents=[common], help="link a Page to a task by its web URL"
    )
    page_link.add_argument("page_id", help="Page UUID")
    page_link.add_argument("--task", required=True, help="task UUID or identifier such as PTC-12")
    for verb, text in (
        ("archive", "archive a Page"),
        ("delete", "delete an archived Page"),
        ("unlink", "detach a Page from a task"),
    ):
        removal = page.add_parser(verb, parents=[common], help=f"{text} (needs --destructive)")
        removal.add_argument("page_id", help="Page UUID")
        if verb == "unlink":
            removal.add_argument(
                "--task", required=True, help="task UUID or identifier such as PTC-12"
            )
        removal.add_argument(
            "--destructive", action="store_true", help="confirm the owner asked for this removal"
        )

    measuring = groups.add_parser(
        "measure", parents=[common], help="read-only: result bytes of wide versus lean reads"
    )
    measuring.set_defaults(action="run")
    measuring.add_argument(
        "--task", default=None, help="task identifier such as PTC-12 (read-only mode)"
    )
    measuring.add_argument(
        "--baseline-only",
        action="store_true",
        help="measure schemas, skill and payloads without task lists",
    )
    measuring.add_argument(
        "--write",
        action="store_true",
        help="write benchmark: creates and deletes labelled test objects in --project",
    )
    measuring.add_argument(
        "--repetitions", type=int, default=None, help="write mode runs (default 3)"
    )
    measuring.add_argument(
        "--context-tokens",
        type=int,
        default=None,
        help="write mode: conversation tokens re-sent for each extra turn (default 20000)",
    )
    measuring.add_argument(
        "--cache-share",
        type=float,
        default=None,
        help="write mode: share of re-sent context billed as a prompt-cache read (default 0.9)",
    )
    measuring.add_argument(
        "--cache-price",
        type=float,
        default=None,
        help="write mode: price of a cache read as a fraction of the input price (default 0.1)",
    )
    measuring.add_argument(
        "--pause",
        type=float,
        default=None,
        help="write mode: seconds between calls (min 10, default 12)",
    )
    measuring.add_argument(
        "--launcher", default=None, help="write mode: plane.sh to start the facade"
    )
    measuring.add_argument(
        "--ledger", default=None, help="write mode: private file listing created objects"
    )
    measuring.add_argument(
        "--from-runs",
        default=None,
        help="write mode: rebuild the report from a saved .runs.json file, without Plane; "
        "the options stored in it apply unless given",
    )
    measuring.add_argument(
        "--cleanup-ledger",
        default=None,
        help="write mode: only delete what this ledger file lists, after an interrupted run",
    )
    measuring.add_argument(
        "--count-model", default=None, help="write mode: model for token counting"
    )
    measuring.add_argument("--page", default=None, help="parent Page UUID")
    measuring.add_argument("--child-page", default=None, help="child Page UUID")

    relation = groups.add_parser("relation", help="task relations").add_subparsers(
        dest="action", required=True
    )
    relation_list = relation.add_parser("list", parents=[common], help="list relations")
    relation_list.add_argument("ref", help="task UUID or identifier such as PTC-12")
    relation_add = relation.add_parser("add", parents=[common], help="add relations")
    relation_add.add_argument("ref", help="task UUID or identifier such as PTC-12")
    relation_add.add_argument("others", nargs="+", metavar="other_ref", help="related tasks")
    relation_add.add_argument("--type", choices=RELATION_TYPES, default="blocked_by")
    relation_delete = relation.add_parser(
        "delete", parents=[common], help="delete relations (needs --destructive)"
    )
    relation_delete.add_argument("ref", help="task UUID or identifier such as PTC-12")
    relation_delete.add_argument("others", nargs="+", metavar="other_ref", help="related tasks")
    relation_delete.add_argument("--type", choices=RELATION_TYPES, default="blocked_by")
    relation_delete.add_argument(
        "--destructive", action="store_true", help="confirm the owner asked for this removal"
    )
    relation_plan = relation.add_parser(
        "plan", parents=[common], help="add blocked_by relations from a JSON plan (dry run)"
    )
    relation_plan.add_argument("file", help='JSON list of {"blocked": "ABC-1", "blocker": "ABC-2"}')
    relation_plan.add_argument("--apply", action="store_true", help="write (default: dry run)")
    relation_plan.add_argument(
        "--pause", type=float, default=0.5, help="seconds between writes (default 0.5)"
    )

    intake = groups.add_parser("intake", help="the project's Intake queue").add_subparsers(
        dest="action", required=True
    )
    intake_list = intake.add_parser("list", parents=[common], help="list Intake items")
    intake_list.add_argument("--status", choices=list(STATUS_CODES), default=None)
    intake_list.add_argument("--per-page", type=per_page, default=100)
    intake_list.add_argument("--cursor", default=None)
    intake_list.add_argument("--all", dest="complete", action="store_true", help="follow all pages")
    intake_show = intake.add_parser("show", parents=[common], help="show one Intake item")
    intake_show.add_argument("ref", help="task identifier such as PTC-12 or work item UUID")
    intake_add = intake.add_parser(
        "add", parents=[common], help="add an Intake item from Markdown after a duplicate check"
    )
    intake_add.add_argument("--name", required=True)
    intake_add.add_argument("--priority", choices=PRIORITIES[:-1], required=True)
    intake_add.add_argument("--force", action="store_true", help="add despite possible duplicates")
    intake_add.add_argument("--md", default=None)
    intake_add.add_argument("--md-file", default=None)
    for verb in ("accept", "decline"):
        triage = intake.add_parser(
            verb, parents=[common], help=f"{verb} an Intake item (owner switch required)"
        )
        triage.add_argument("ref", help="task identifier or work item UUID")
    snooze = intake.add_parser(
        "snooze", parents=[common], help="snooze an Intake item (owner switch required)"
    )
    snooze.add_argument("ref", help="task identifier or work item UUID")
    snooze.add_argument("--until", required=True, metavar="YYYY-MM-DD")
    duplicate = intake.add_parser(
        "duplicate",
        parents=[common],
        help="mark an Intake item a duplicate (owner switch required)",
    )
    duplicate.add_argument("ref", help="task identifier or work item UUID")
    intake_delete = intake.add_parser(
        "delete",
        parents=[common],
        help="delete an Intake item (owner switch and --destructive required)",
    )
    intake_delete.add_argument("ref", help="task identifier or work item UUID")
    intake_delete.add_argument(
        "--destructive", action="store_true", help="confirm the owner asked for this removal"
    )
    duplicate.add_argument("--of", required=True, help="the task it duplicates, in this project")

    project = groups.add_parser("project", help="project settings and features").add_subparsers(
        dest="action", required=True
    )
    project_new = project.add_parser(
        "create", parents=[common], help="create a project (owner switch required)"
    )
    project_new.add_argument("--name", required=True)
    project_new.add_argument("--identifier", required=True, help="short project key such as ABC")
    project_change = project.add_parser(
        "update", parents=[common], help="update a project (owner switch required)"
    )
    project_change.add_argument("--name", default=None)
    project_change.set_defaults(identifier=None)
    for command in (project_new, project_change):
        command.add_argument("--description", default=None, help="plain-text description")
    project.add_parser(
        "archive", parents=[common], help="archive the project (needs --destructive)"
    ).add_argument(
        "--destructive", action="store_true", help="confirm the owner asked for this removal"
    )
    project.add_parser(
        "unarchive", parents=[common], help="unarchive the project (owner switch required)"
    )
    project.add_parser("worklog_summary", parents=[common], help="show logged time totals")
    project.add_parser("list", parents=[common], help="list the workspace's projects")
    project.add_parser("show", parents=[common], help="show one project")
    project.add_parser(
        "features", parents=[common], help="show which project features are turned on"
    )
    project.add_parser(
        "members", parents=[common], help="list the project's members, without emails"
    )
    features = project.add_parser(
        "update_features", parents=[common], help="turn project features on or off"
    )
    for feature in project_verbs.PROJECT_FEATURES:
        features.add_argument(f"--{feature}", action=argparse.BooleanOptionalAction, default=None)

    module = groups.add_parser("module", help="project modules").add_subparsers(
        dest="action", required=True
    )
    module_list = module.add_parser("list", parents=[common], help="list modules")
    module_list.add_argument(
        "--archived", action="store_true", help="list the archived modules instead"
    )
    module_show = module.add_parser("show", parents=[common], help="show one module")
    module_show.add_argument("module_id", help="module UUID")
    module_new = module.add_parser("create", parents=[common], help="create a module")
    module_new.add_argument("--name", required=True)
    module_change = module.add_parser("update", parents=[common], help="update a module")
    module_change.add_argument("module_id", help="module UUID")
    module_change.add_argument("--name", default=None)
    for command in (module_new, module_change):
        command.add_argument("--description", default=None, help="plain-text description")
        command.add_argument("--status", choices=module_verbs.MODULE_STATUSES, default=None)
        command.add_argument("--start-date", default=None, metavar="YYYY-MM-DD")
        command.add_argument("--target-date", default=None, metavar="YYYY-MM-DD")
        command.add_argument("--lead", default=None, help="member UUID")
        command.add_argument(
            "--member", dest="members", action="append", default=None, help="member UUID"
        )
    module_tasks = module.add_parser("tasks", parents=[common], help="list a module's tasks")
    module_tasks.add_argument("module_id", help="module UUID")
    module_tasks.add_argument("--per-page", type=per_page, default=100)
    module_tasks.add_argument("--cursor", default=None)
    module_tasks.add_argument(
        "--fields", default="name,state,priority", help="comma-separated fields to return"
    )
    module_tasks.add_argument(
        "--all", dest="complete", action="store_true", help="follow all pages"
    )
    for action, verb in (("add", "add tasks to"), ("remove", "remove tasks from")):
        membership = module.add_parser(action, parents=[common], help=f"{verb} a module")
        membership.add_argument("module_id", help="module UUID")
        membership.add_argument(
            "tasks", nargs="+", metavar="task_ref", help="task UUIDs or identifiers"
        )
    module_restore = module.add_parser(
        "unarchive", parents=[common], help="restore an archived module (owner's switch)"
    )
    module_restore.add_argument("module_id", help="module UUID")
    for action, verb in (("archive", "archive"), ("delete", "delete")):
        removal = module.add_parser(
            action, parents=[common], help=f"{verb} a module (needs --destructive)"
        )
        removal.add_argument("module_id", help="module UUID")
        removal.add_argument(
            "--destructive", action="store_true", help="confirm the owner asked for this removal"
        )
    return root


def environment(env: Mapping[str, str], root: Path) -> dict[str, str]:
    """Merge file fallbacks under the environment; the key comes only from env."""
    merged = dict(env)
    merged.update(session.connection(root, env))
    if "PLANE_ENABLED" not in env:
        state = session.switch(root, env)
        merged["PLANE_ENABLED"] = {"enabled": "true", "disabled": "false"}.get(state, "invalid")
    return merged


def leaves(error: BaseException) -> list[BaseException]:
    """Flatten exception groups, which anyio task groups wrap around session errors."""
    if isinstance(error, BaseExceptionGroup):
        return [leaf for inner in error.exceptions for leaf in leaves(inner)]
    return [error]


def classify(error: BaseException) -> tuple[int, str | None]:
    """Map a raised error, possibly a group, to (exit code, message)."""
    found = leaves(error)
    for kind, code, message in (
        (PartialWriteError, 5, None),
        (ReadbackError, 5, "write not confirmed by readback; check the remote state"),
        (ConflictError, 6, None),
        (UsageError, 2, None),
        (PendingWriteError, 4, None),
        (ToolError, 4, None),
    ):
        hits = [leaf for leaf in found if isinstance(leaf, kind)]
        if hits:
            return code, str(hits[0]) or message
    if any(isinstance(leaf, KeyboardInterrupt) for leaf in found):
        return 130, None
    if any(getattr(getattr(leaf, "response", None), "status_code", None) == 403 for leaf in found):
        return 4, ACCESS_REFUSED
    return 4, FAILED


async def execute(namespace: argparse.Namespace, call, project: str) -> Any:
    return await cli_commands.HANDLERS[(namespace.group, namespace.action)](
        call, project, namespace
    )


async def run(namespace: argparse.Namespace, merged: dict[str, str], project: str, connect):
    async with connect(merged) as call:
        return await execute(namespace, call, project)


@contextmanager
def quiet_logging() -> Iterator[None]:
    """Keep library log records (tracebacks, response bodies) off stderr; restore on exit."""
    last_resort = logging.lastResort
    loggers = [logging.getLogger(name) for name in NOISY_LOGGERS]
    levels = [logger.level for logger in loggers]
    logging.lastResort = None
    for logger in loggers:
        logger.setLevel(logging.CRITICAL + 1)
    try:
        yield
    finally:
        logging.lastResort = last_resort
        for logger, level in zip(loggers, levels, strict=True):
            logger.setLevel(level)


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    root: Path = ROOT,
    connect=connection,
    out=sys.stdout,
    err=sys.stderr,
) -> int:
    with quiet_logging():
        return run_cli(argv, env=env, root=root, connect=connect, out=out, err=err)


def run_cli(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    root: Path = ROOT,
    connect=connection,
    out=sys.stdout,
    err=sys.stderr,
) -> int:
    env = os.environ if env is None else env

    def fail(code: int, message: str) -> int:
        err.write(f"plane: {message}\n")
        return code

    try:
        namespace = parser().parse_args(argv)
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else 2
    try:
        cli_commands.validate(namespace)
        owner_gate.guard(namespace.group, namespace.action, root)
        merged = environment(env, root)
        if namespace.project:
            merged["PLANE_PROJECT"] = namespace.project
        if merged["PLANE_ENABLED"] not in {"true", "false"}:
            return fail(3, "Invalid PLANE_ENABLED")
        try:
            settings = Settings.from_env(merged)
        except ValueError as error:
            return fail(3, str(error))
        namespace.environment, namespace.root = merged, root
        data = asyncio.run(run(namespace, merged, settings.project, connect))
    except SystemExit:
        raise
    except BaseException as error:  # noqa: BLE001 - map everything; never print a traceback
        code, message = classify(error)
        if code == 130:
            verb = (namespace.group, namespace.action)
            # The benchmark is a read verb that writes to Plane only with --write.
            if verb in WRITES or getattr(namespace, "write", False):
                fail(130, "interrupted; remote outcome must be checked")
            return 130
        return fail(code, message or FAILED)
    rendered = (
        data
        if isinstance(data, str)
        else json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False)
    )
    out.write(rendered + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
