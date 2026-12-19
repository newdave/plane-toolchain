"""Command handlers: each maps parsed arguments to existing Plane MCP tool calls."""

import argparse
from collections.abc import Awaitable, Callable
from typing import Any

from plane_toolchain.ids import IDENTIFIER, canonical, is_uuid
from plane_toolchain.write_outcome import Call
from plane_toolchain.command_support import (
    html_body,
    markdown_body,
    require_destructive,
    task_reference,
)
from plane_toolchain.errors import UsageError
from plane_toolchain.comment_verbs import (
    comment_add,
    comment_delete,
    comment_list,
    comment_show,
    comment_update,
)
from plane_toolchain.config_verbs import task_config_write
from plane_toolchain.intake_verbs import (
    intake_add,
    intake_delete,
    intake_list,
    intake_show,
    intake_triage,
    validate_intake,
)
from plane_toolchain.measure_verbs import measure_run, validate_measure_write
from plane_toolchain.module_verbs import (
    module_archive,
    module_create,
    module_delete,
    module_list,
    module_show,
    module_tasks,
    module_unarchive,
    module_update,
    validate_module,
)
from plane_toolchain.page_verbs import (
    page_archive,
    page_attached,
    page_create,
    page_delete,
    page_link,
    page_list,
    page_patch,
    page_show,
    page_unlink,
)
from plane_toolchain.project_verbs import (
    project_archiving,
    project_update_features,
    project_worklog_summary,
    project_write,
    validate_project,
)
from plane_toolchain.relation_verbs import (
    relation_add,
    relation_delete,
    relation_list,
    relation_plan_run,
)
from plane_toolchain.task_reads import (
    module_task_list,
    project_features,
    project_list,
    project_members,
    project_show,
    task_archived_list,
    task_config_show,
    task_count,
    task_history,
    task_label_tasks,
    task_labels,
    task_list,
    task_me,
    task_members,
    task_pql,
    task_projects,
    task_search,
    task_show,
    task_states,
    task_types,
)
from plane_toolchain.task_removal import task_archive, task_delete, task_unarchive
from plane_toolchain.task_writes import (
    TASK_FIELDS,
    parent_change,
    task_create,
    task_lifecycle,
    task_repair,
    task_update,
    validate_create_setup,
    validate_repair,
    validate_update,
)


def validate(namespace: argparse.Namespace) -> None:
    """Check arguments that need no connection; raise UsageError."""
    if getattr(namespace, "project", None) and not is_uuid(namespace.project):
        raise UsageError("--project must be a UUID")
    if getattr(namespace, "project", None):
        namespace.project = canonical(namespace.project)
    key = (namespace.group, namespace.action)
    if key[0] == "module":
        validate_module(namespace)
    if key[0] == "intake":
        validate_intake(namespace)
    if key[0] == "project":
        validate_project(namespace)
    if key == ("task", "show") and isinstance(namespace.ref, list):
        # A list is checked per reference when it is read; one reference keeps the strict check.
        if len(namespace.ref) == 1:
            namespace.ref = namespace.ref[0]
            task_reference(namespace.ref)
    elif key in {
        ("task", "show"),
        ("task", "update"),
        ("task", "archive"),
        ("task", "unarchive"),
        ("task", "delete"),
        ("comment", "list"),
        ("comment", "add"),
        ("comment", "show"),
        ("comment", "update"),
    }:
        task_reference(namespace.ref)
    if key in {("comment", "show"), ("comment", "update")} and not is_uuid(namespace.comment_id):
        raise UsageError("Comment must be a UUID")
    if key == ("comment", "update"):
        namespace.body = markdown_body(namespace)
        if namespace.body is None:
            raise UsageError("--md or --md-file is required")
    if key in {("task", "archive"), ("task", "delete")}:
        require_destructive(getattr(namespace, "destructive", None))
    if key == ("task", "repair"):
        validate_repair(namespace)
    if key[0] == "task" and key[1] in {"start", "pause", "block", "unblock", "finish"}:
        task_reference(namespace.ref)
        if key[1] == "pause" and not all(
            value.strip() for value in (namespace.done, namespace.remaining, namespace.next_step)
        ):
            raise UsageError("--done, --remaining and --next must not be empty")
        if key[1] == "block" and (
            not namespace.question.strip()
            or len(namespace.options) < 2
            or any(not option.strip() for option in namespace.options)
        ):
            raise UsageError("block needs a question and at least two non-empty options")
    if key == ("task", "create"):
        from plane_toolchain.write_commands import task_body

        namespace.markdown = markdown_body(namespace)
        if namespace.markdown is None:
            raise UsageError("--md or --md-file is required")
        task_body(namespace.markdown)
        if not namespace.name.strip():
            raise UsageError("--name must not be empty")
        if namespace.module and not is_uuid(namespace.module):
            raise UsageError("--module must be a UUID")
        if any(not IDENTIFIER.fullmatch(ref) for ref in namespace.blocked_by):
            raise UsageError("Dependencies must be identifiers such as PTC-12")
        if getattr(namespace, "parent", None) is not None:
            task_reference(namespace.parent)
        validate_create_setup(
            getattr(namespace, "state", None),
            getattr(namespace, "labels", None) or (),
            getattr(namespace, "assignees", None) or (),
            bool(getattr(namespace, "start", False)),
        )
    if key == ("task", "update"):
        namespace.markdown = markdown_body(namespace)
        validate_update(namespace)
        if bool(namespace.section) != (namespace.markdown is not None):
            raise UsageError(
                "--section requires --md or --md-file, and Markdown updates require --section"
            )
        if namespace.section:
            from plane_toolchain.write_commands import markdown_html

            markdown_html(namespace.markdown)
        state = getattr(namespace, "state", None)
        if state is not None and not state.strip():
            raise UsageError("--state must not be empty")
        if state and is_uuid(state):
            namespace.state = canonical(state)
        has_body = (
            namespace.html is not None
            or namespace.file is not None
            or namespace.markdown is not None
        )
        own = ("add_label", "remove_label", "assign", "unassign")
        no_label = all(getattr(namespace, o, None) is None for o in own)
        no_label = no_label and not parent_change(namespace)
        if no_label and not has_body and all(getattr(namespace, f) is None for f in TASK_FIELDS):
            raise UsageError("Nothing to update")
        namespace.body = html_body(namespace) if has_body and namespace.markdown is None else None
    if key == ("comment", "add"):
        namespace.markdown = markdown_body(namespace)
        namespace.body = html_body(namespace) if namespace.markdown is None else namespace.markdown
        if namespace.markdown is not None:
            from plane_toolchain.write_commands import markdown_html

            markdown_html(namespace.markdown)
    if key in {("page", "link"), ("page", "attached")} or (
        key == ("page", "create") and namespace.task is not None
    ):
        task_reference(namespace.task)
    if key in {("page", "show"), ("page", "link"), ("page", "patch")} and not is_uuid(
        namespace.page_id
    ):
        raise UsageError("Page must be a UUID")
    if key in {("page", "show"), ("page", "link"), ("page", "patch")}:
        namespace.page_id = canonical(namespace.page_id)
    if key == ("page", "create"):
        if not namespace.name.strip():
            raise UsageError("--name must not be empty")
        namespace.markdown = markdown_body(namespace)
        namespace.body = (
            namespace.markdown if namespace.markdown is not None else html_body(namespace)
        )
        if namespace.markdown is not None:
            from plane_toolchain.write_commands import markdown_html

            markdown_html(namespace.markdown)
        if namespace.parent is not None and not is_uuid(namespace.parent):
            raise UsageError("--parent must be a Page UUID")
        if namespace.parent is not None:
            namespace.parent = canonical(namespace.parent)
    if key == ("page", "patch"):
        from plane_toolchain.write_commands import markdown_html

        namespace.markdown = markdown_body(namespace)
        if namespace.markdown is None:
            raise UsageError("--md or --md-file is required")
        markdown_html(namespace.markdown)
        if not (namespace.section or namespace.append_section or "").strip():
            raise UsageError("Section heading must not be empty")
    if key == ("measure", "run"):
        if not getattr(namespace, "project", None):
            raise UsageError("measure needs an explicit --project")
        if namespace.write:
            validate_measure_write(namespace)
            return
        if namespace.task is None or not IDENTIFIER.fullmatch(namespace.task):
            raise UsageError("--task must be an identifier such as PTC-12")
        if namespace.baseline_only and namespace.child_page is not None:
            raise UsageError("--baseline-only cannot be combined with --child-page")
        if namespace.child_page is not None and namespace.page is None:
            raise UsageError("--child-page requires --page")
        for option in ("page", "child_page"):
            value = getattr(namespace, option)
            if value is not None and not is_uuid(value):
                raise UsageError("Page must be a UUID")
            if value is not None:
                setattr(namespace, option, canonical(value))
    if key == ("relation", "list"):
        task_reference(namespace.ref)
    if key == ("relation", "add"):
        refs = [namespace.ref, *namespace.others]
        for ref in refs:
            task_reference(ref)
        if len({ref.upper() for ref in refs}) != len(refs):
            raise UsageError("Relation tasks must be distinct")
    if key in {("page", "archive"), ("page", "delete"), ("page", "unlink")}:
        require_destructive(namespace.destructive)
        if not is_uuid(namespace.page_id):
            raise UsageError("Page must be a UUID")
        if key[1] == "unlink":
            task_reference(namespace.task)
    if key == ("comment", "delete"):
        require_destructive(namespace.destructive)
        task_reference(namespace.ref)
        if not is_uuid(namespace.comment_id):
            raise UsageError("Comment must be a UUID")
    if key == ("relation", "delete"):
        require_destructive(namespace.destructive)
        refs = [namespace.ref, *namespace.others]
        for ref in refs:
            task_reference(ref)
        if len({ref.upper() for ref in refs}) != len(refs):
            raise UsageError("Relation tasks must be distinct")
    if key == ("relation", "plan"):
        from plane_toolchain import relation_plan

        if namespace.pause < 0:
            raise UsageError("--pause must not be negative")
        namespace.plan = relation_plan.validate(relation_plan.load(namespace.file))


HANDLERS: dict[tuple[str, str], Callable[[Call, str, argparse.Namespace], Awaitable[Any]]] = {
    **{
        ("task", action): task_config_write
        for action in (
            "state_create",
            "state_update",
            "state_delete",
            "label_create",
            "label_update",
            "label_delete",
        )
    },
    ("intake", "list"): intake_list,
    ("intake", "show"): intake_show,
    ("intake", "add"): intake_add,
    ("intake", "accept"): intake_triage,
    ("intake", "decline"): intake_triage,
    ("intake", "snooze"): intake_triage,
    ("intake", "duplicate"): intake_triage,
    ("intake", "delete"): intake_delete,
    ("task", "archive"): task_archive,
    ("task", "delete"): task_delete,
    ("project", "create"): project_write,
    ("project", "update"): project_write,
    ("project", "archive"): project_archiving,
    ("project", "unarchive"): project_archiving,
    ("project", "worklog_summary"): project_worklog_summary,
    ("project", "update_features"): project_update_features,
    ("project", "list"): project_list,
    ("project", "show"): project_show,
    ("project", "features"): project_features,
    ("project", "members"): project_members,
    ("module", "archive"): module_archive,
    ("module", "unarchive"): module_unarchive,
    ("module", "delete"): module_delete,
    ("module", "list"): module_list,
    ("module", "show"): module_show,
    ("module", "create"): module_create,
    ("module", "update"): module_update,
    ("module", "tasks"): module_task_list,
    ("module", "add"): module_tasks,
    ("module", "remove"): module_tasks,
    ("measure", "run"): measure_run,
    ("task", "start"): task_lifecycle,
    ("task", "pause"): task_lifecycle,
    ("task", "block"): task_lifecycle,
    ("task", "unblock"): task_lifecycle,
    ("task", "finish"): task_lifecycle,
    ("task", "list"): task_list,
    ("task", "create"): task_create,
    ("task", "count"): task_count,
    ("task", "search"): task_search,
    ("task", "projects"): task_projects,
    ("task", "states"): task_states,
    ("task", "labels"): task_labels,
    ("task", "state_show"): task_config_show,
    ("task", "label_show"): task_config_show,
    ("task", "label_tasks"): task_label_tasks,
    ("task", "archived"): task_archived_list,
    ("task", "unarchive"): task_unarchive,
    ("task", "members"): task_members,
    ("task", "types"): task_types,
    ("task", "history"): task_history,
    ("task", "pql"): task_pql,
    ("task", "show"): task_show,
    ("task", "update"): task_update,
    ("task", "me"): task_me,
    ("task", "repair"): task_repair,
    ("comment", "list"): comment_list,
    ("comment", "show"): comment_show,
    ("comment", "add"): comment_add,
    ("comment", "update"): comment_update,
    ("comment", "delete"): comment_delete,
    ("page", "list"): page_list,
    ("page", "show"): page_show,
    ("page", "create"): page_create,
    ("page", "patch"): page_patch,
    ("page", "link"): page_link,
    ("page", "attached"): page_attached,
    ("page", "archive"): page_archive,
    ("page", "delete"): page_delete,
    ("page", "unlink"): page_unlink,
    ("relation", "list"): relation_list,
    ("relation", "add"): relation_add,
    ("relation", "delete"): relation_delete,
    ("relation", "plan"): relation_plan_run,
}
