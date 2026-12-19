"""Command handlers: each maps parsed arguments to existing Plane MCP tool calls."""

import argparse
import hashlib
import os
import re
import sys
from datetime import date
from html.parser import HTMLParser
from collections.abc import Awaitable, Callable
from typing import Any

from plane_toolchain.connection import AccessError, ClientRefused, paginated
from plane_toolchain.ids import IDENTIFIER, canonical, is_uuid

Call = Callable[[str, dict], Awaitable[Any]]
PAGE_SIZE = 100


class UsageError(Exception):
    """Invalid arguments; exit code 2."""


class ReadbackError(Exception):
    """A write was not confirmed by rereading; exit code 5."""


class PartialWriteError(ReadbackError):
    """A valid task identity is available after an incomplete create workflow."""

    def __init__(self, task_id: str, failed=None, pending=()):
        self.task_id = canonical(task_id)
        detail = ""
        if failed:
            detail = f" Outcome unknown for {', '.join(failed)}."
        if pending:
            detail += f" Not attempted: {', '.join(pending)}."
        super().__init__(
            f"Task created with id {self.task_id}; verification or follow-up failed.{detail}"
            " Inspect it before retrying"
        )


class PartialUpdateError(ReadbackError):
    """A combined task update stopped part way; the message names each change by option only."""

    def __init__(self, applied, failed=None, outcome=None, pending=(), unconfirmed=()):
        parts = ["applied " + (", ".join(applied) or "nothing")]
        if failed:
            how = "refused, not applied" if outcome == "refused" else "outcome unknown"
            parts.append(f"{', '.join(failed)} {how}")
        if pending:
            parts.append("not attempted " + ", ".join(pending))
        if outcome == "unreadable":
            parts.append("the readback failed, so nothing is confirmed")
        if unconfirmed:
            parts.append("not confirmed by readback " + ", ".join(unconfirmed))
        super().__init__(
            "Task update incomplete: " + "; ".join(parts) + ". Inspect the task before retrying"
        )


def task_reference(ref: str) -> None:
    """Raise UsageError unless ref is a UUID or an identifier such as PTC-12."""
    if not (is_uuid(ref) or IDENTIFIER.fullmatch(ref)):
        raise UsageError("Task must be a UUID or an identifier such as PTC-12")


async def resolve_task(
    call: Call, project: str, ref: str, explicit: str | None = None
) -> tuple[str, str]:
    """Return (project_id, workitem_id) for a UUID or identifier reference.

    An identifier carries its own project. If --project was given (explicit) and
    names a different project, refuse instead of silently picking one.
    """
    task_reference(ref)
    if is_uuid(ref):
        return canonical(project), canonical(ref)
    found = await call(
        "workitem",
        {"action": "retrieve_by_identifier", "workitem_identifier": ref.upper()},
    )
    found_project = canonical(found["project"])
    if explicit and canonical(explicit) != found_project:
        raise UsageError("Task is not in the --project given")
    return found_project, canonical(found["id"])


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def body_text(html: Any) -> str:
    """Return the text nodes of an HTML fragment with whitespace collapsed.

    A stray "<" that does not start a tag (as in "a < b") is escaped first so it
    stays text, matching how Plane stores it (&lt;).
    """
    source = re.sub(r"<(?![A-Za-z/!?])", "&lt;", str(html or ""))
    parser = _Text()
    parser.feed(source)
    parser.close()
    # Tags separate words: join nodes with a space, then collapse.
    return " ".join(" ".join(parser.parts).split())


def html_body(namespace: argparse.Namespace) -> str:
    """Return --html or --file text compacted, so Plane's editor adds no empty blocks."""
    from plane_toolchain.markdown import compact

    return compact(read_body(namespace, "--html or --file"))


def read_body(namespace: argparse.Namespace, option: str) -> str:
    """Return text from --html or --file (- is stdin); exactly one is required."""
    html, path = namespace.html, namespace.file
    if html is None and path is None:
        raise UsageError(f"{option} is required")
    if html is not None and path is not None:
        raise UsageError(f"Cannot read {option}")
    if html is not None:
        text = html
    else:
        try:
            if path == "-":
                text = sys.stdin.buffer.read().decode("utf-8")
            else:
                with open(path, "rb") as handle:
                    text = handle.read().decode("utf-8")
        except (OSError, UnicodeDecodeError, AttributeError):
            raise UsageError(f"Cannot read {option}") from None
    if not text.strip():
        raise UsageError("--html or --file must not be empty")
    return text


def markdown_body(namespace: argparse.Namespace) -> str | None:
    md, path = getattr(namespace, "md", None), getattr(namespace, "md_file", None)
    if md is None and path is None:
        return None
    return read_body(argparse.Namespace(html=md, file=path), "--md or --md-file")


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


MEASURE_DEFAULTS = {
    "repetitions": 3,
    "pause": 12.0,
    "context_tokens": 20000,
    "cache_share": 0.9,
    "cache_price": 0.1,
}


def validate_measure_write(namespace: argparse.Namespace) -> None:
    if namespace.task or namespace.page or namespace.child_page or namespace.baseline_only:
        raise UsageError(
            "--write cannot be combined with --task, --page, --child-page or --baseline-only"
        )
    # Remember which options were given, so a rebuild can tell them from the stored ones.
    names = (*MEASURE_DEFAULTS, "count_model")
    namespace.given = {n: getattr(namespace, n) for n in names if getattr(namespace, n) is not None}
    for name, default in MEASURE_DEFAULTS.items():
        if getattr(namespace, name) is None:
            setattr(namespace, name, default)
    if namespace.repetitions < 1:
        raise UsageError("--repetitions must be at least 1")
    if namespace.context_tokens < 0:
        raise UsageError("--context-tokens must not be negative")
    if not 0 <= namespace.cache_share <= 1:
        raise UsageError("--cache-share must be between 0 and 1")
    if namespace.cache_price < 0:
        raise UsageError("--cache-price must not be negative")
    if namespace.pause < 10:
        raise UsageError("--pause must be at least 10 seconds")


async def measure_run(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain import measure

    if namespace.write:
        from plane_toolchain import measure_live, measure_write

        if namespace.from_runs:
            runs, extra = measure_write.load_runs(namespace.from_runs)
            facts = extra.get("facts")
            options, notes = measure_live.rebuild_options(
                getattr(namespace, "given", {}), facts, runs, namespace.environment, namespace.root
            )
            return await measure_live.build_report(
                runs,
                extra,
                env=namespace.environment,
                root=namespace.root,
                facts=facts,
                notes=notes,
                **options,
            )
        if namespace.cleanup_ledger:
            done = await measure_live.cleanup_ledger(
                namespace.environment, project, namespace.cleanup_ledger
            )
            return "\n".join(f"- {key}: {value}" for key, value in done.items())
        options = {name: getattr(namespace, name) for name in MEASURE_DEFAULTS}
        options["count_model"] = (
            namespace.count_model
            or namespace.environment.get("ANTHROPIC_COUNT_MODEL")
            or os.environ.get("ANTHROPIC_COUNT_MODEL")
            or measure_live.DEFAULT_COUNT_MODEL
        )
        return await measure_live.run_benchmark(
            env=namespace.environment,
            facts=measure_live.run_facts(namespace.root, options, namespace.environment),
            project=project,
            call=call,
            root=namespace.root,
            repetitions=namespace.repetitions,
            pause=namespace.pause,
            context_tokens=namespace.context_tokens,
            cache_share=namespace.cache_share,
            cache_price=namespace.cache_price,
            launcher=namespace.launcher,
            ledger_path=namespace.ledger,
            count_model=options["count_model"],
            progress=lambda message: print(message, file=sys.stderr, flush=True),
        )

    return await measure.measure(
        call,
        project,
        namespace.task,
        namespace.page,
        namespace.child_page,
        baseline_only=namespace.baseline_only,
    )


def reader(call: Call, namespace: argparse.Namespace):
    from plane_toolchain.lean_reads import ReadSession

    if not hasattr(namespace, "reader"):
        namespace.reader = ReadSession(call, getattr(namespace, "names", None))
    return namespace.reader


async def task_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).task_list(
        project,
        fields=namespace.fields,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        pql=namespace.pql,
        complete=namespace.complete,
    )


async def task_search(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).task_search(project, namespace.query)


async def task_projects(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).projects()


async def task_states(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).states(project)


async def task_labels(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).labels(project)


async def task_config_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    session = reader(call, namespace)
    if namespace.action == "state_show":
        return await session.state_show(project, namespace.state)
    return await session.label_show(project, namespace.label)


async def task_archived_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).archived_tasks(
        project,
        fields=namespace.fields,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        pql=namespace.pql,
        complete=namespace.complete,
    )


async def task_label_tasks(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).label_tasks(
        project,
        namespace.label,
        fields=namespace.fields,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        complete=namespace.complete,
    )


async def task_members(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).members(project)


async def task_types(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).task_types(project)


async def task_history(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    return await reader(call, namespace).history(
        project_id,
        workitem_id,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        complete=namespace.complete,
    )


async def task_pql(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).pql_reference(project, detail=namespace.detail)


async def module_task_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).module_tasks(
        project,
        namespace.module_id,
        fields=namespace.fields,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        complete=namespace.complete,
    )


async def task_count(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).task_count(
        project, pql=namespace.pql, group_by=namespace.group_by
    )


async def task_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).task_show(
        project,
        namespace.ref,
        fields=namespace.fields,
        section=namespace.section,
        explicit=getattr(namespace, "project", None),
    )


async def task_create(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain.write_commands import WriteSession

    return await WriteSession(call).task_create(
        project,
        namespace.name,
        namespace.priority,
        namespace.markdown,
        module=namespace.module,
        dependencies=namespace.blocked_by,
        parent=getattr(namespace, "parent", None),
        state=getattr(namespace, "state", None),
        labels=getattr(namespace, "labels", None) or (),
        assignees=getattr(namespace, "assignees", None) or (),
        start=bool(getattr(namespace, "start", False)),
    )


async def project_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).projects()


async def project_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).project_show(project)


async def project_features(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).features(project)


async def project_members(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).members(project)


async def task_repair(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain.write_commands import WriteSession

    explicit = getattr(namespace, "project", None)
    if namespace.ref is None:
        return await WriteSession(call).task_repair_bulk(
            project,
            every_project=namespace.every_project,
            apply=namespace.apply,
            explicit=explicit,
        )
    return await WriteSession(call).task_repair(project, namespace.ref, explicit=explicit)


def validate_repair(namespace: argparse.Namespace) -> None:
    """One task, or a bulk scope; --apply belongs to the bulk scope only."""
    bulk = namespace.bulk or namespace.every_project
    if namespace.ref is not None and (bulk or namespace.apply):
        raise UsageError("Name one task, or use --all or --every-project without a task")
    if namespace.ref is None and not bulk:
        raise UsageError("Name a task, or use --all or --every-project")
    if namespace.ref is not None:
        task_reference(namespace.ref)


TASK_FIELDS = ("name", "state", "priority")
LIFECYCLE_LABEL = "awaiting-decision"


def parent_change(namespace: argparse.Namespace) -> bool:
    """Report whether the namespace asks to set or clear the parent task."""
    return getattr(namespace, "parent", None) is not None or bool(
        getattr(namespace, "clear_parent", False)
    )


def validate_create_setup(state, labels, assignees, start) -> None:
    """Check the state, labels, assignees and start flag a task create may set."""
    if state is not None and not state.strip():
        raise UsageError("--state must not be empty")
    if state is not None and start:
        raise UsageError("--state cannot be combined with --start, which sets In Progress")
    for name in labels:
        if not name.strip():
            raise UsageError("A label name must not be empty")
        if name.strip().casefold() == LIFECYCLE_LABEL:
            raise UsageError(f"{LIFECYCLE_LABEL} belongs to task block and task unblock")
    for name in assignees:
        if not name.strip():
            raise UsageError("A member name must not be empty")


CHANGE_OPTIONS = ("name", "state", "priority", "add_label", "remove_label", "assign", "unassign")


def requested_changes(namespace: argparse.Namespace) -> list[str]:
    """Name each field, label, assignee and parent change the namespace asks for."""
    found = [option for option in CHANGE_OPTIONS if getattr(namespace, option, None) is not None]
    if parent_change(namespace):
        found.append("clear_parent" if getattr(namespace, "clear_parent", False) else "parent")
    return found


def combined_update(namespace: argparse.Namespace) -> bool:
    """Report whether the changes need the combined path rather than a single-change path.

    The single-change paths keep the calls they handled before changes could be combined:
    plain fields alone, a label add and/or remove alone, or one assignee or parent change.
    """
    changes = set(requested_changes(namespace))
    return not (
        changes <= set(TASK_FIELDS) or changes <= {"add_label", "remove_label"} or len(changes) == 1
    )


def validate_update(namespace: argparse.Namespace) -> None:
    """Check label, assignee and parent changes, which combine with fields but not with a body."""
    add, remove = getattr(namespace, "add_label", None), getattr(namespace, "remove_label", None)
    assign, unassign = getattr(namespace, "assign", None), getattr(namespace, "unassign", None)
    parent = getattr(namespace, "parent", None)
    clear = bool(getattr(namespace, "clear_parent", False))
    others = [value for value in (add, remove, assign, unassign, parent) if value is not None]
    if (others or clear) and (
        namespace.section
        or namespace.markdown is not None
        or getattr(namespace, "html", None) is not None
        or getattr(namespace, "file", None) is not None
    ):
        raise UsageError(
            "A label, assignee or parent change cannot be combined with a body or section change"
        )
    for value in (add, remove):
        if value is not None and not value.strip():
            raise UsageError("A label name must not be empty")
        if value is not None and value.strip().casefold() == LIFECYCLE_LABEL:
            raise UsageError(f"{LIFECYCLE_LABEL} belongs to task block and task unblock")
    if add is not None and add == remove:
        raise UsageError("Add and remove name the same label")
    for value in (assign, unassign):
        if value is not None and not value.strip():
            raise UsageError("A member name must not be empty")
    if assign is not None and unassign is not None:
        if assign.strip().casefold() == unassign.strip().casefold():
            raise UsageError("Assign and unassign name the same member")
    if parent is not None and clear:
        raise UsageError("Set the parent or clear it, not both")
    if parent is not None:
        task_reference(parent)


PARENT_DEPTH = 100


async def resolve_parent(call: Call, project: str, ref: str, task: str | None = None) -> str:
    """Return the parent's UUID, refusing another project, the task itself and a cycle.

    Every read happens before the caller writes. The walk follows the proposed parent's
    ancestors and refuses when it reaches the task being updated.
    """
    from plane_toolchain.lifecycle import identifier

    task_reference(ref)
    if is_uuid(ref):
        parent = canonical(ref)
    else:
        found = await call(
            "workitem", {"action": "retrieve_by_identifier", "workitem_identifier": ref.upper()}
        )
        if not isinstance(found, dict) or not found.get("id"):
            raise UsageError("Parent task not found")
        if canonical(identifier(found.get("project")) or "") != canonical(project):
            raise UsageError("The parent task is not in the project of the task")
        parent = canonical(found["id"])
    if parent == task:
        raise UsageError("A task cannot be its own parent")
    node = parent
    seen = {parent}
    for _ in range(PARENT_DEPTH):
        item = await call(
            "workitem",
            {
                "action": "retrieve",
                "project_id": project,
                "workitem_id": node,
                "fields": "id,project,parent",
            },
        )
        if not isinstance(item, dict) or canonical(str(item.get("id") or "")) != node:
            raise UsageError("Parent task not found in the project")
        stored = identifier(item.get("project"))
        if stored and canonical(stored) != canonical(project):
            raise UsageError("The parent task is not in the project of the task")
        up = identifier(item.get("parent"))
        if not up:
            return parent
        up = canonical(up)
        if up == task:
            raise UsageError("That parent would make the task its own ancestor")
        if up in seen:
            raise UsageError("The parent task's ancestors already form a cycle")
        seen.add(up)
        node = up
    raise UsageError("The parent task's ancestor chain is too deep to check")


async def task_update_parent(
    call: Call, project: str, namespace: argparse.Namespace, ids: dict
) -> Any:
    """Set, change or clear the parent through update and prove the stored parent."""
    from plane_toolchain.lifecycle import identifier

    clear = bool(getattr(namespace, "clear_parent", False))
    target = (
        None
        if clear
        else await resolve_parent(call, ids["project_id"], namespace.parent, ids["workitem_id"])
    )

    def stored(item: Any) -> str | None:
        if not isinstance(item, dict) or "parent" not in item:
            raise ReadbackError
        value = identifier(item["parent"])
        return canonical(value) if value else None

    before = await call("workitem", {"action": "retrieve", **ids, "fields": "id,parent"})
    item = before
    if stored(before) != target:
        written = await settled_write(
            call,
            {"action": "update", **ids, "parent": target},
            ids,
            {"parent": stored(before)},
            {"parent": target},
        )
        if response_holds(written, {"parent": target}):
            return {"id": written.get("id") or ids["workitem_id"], "parent": target}
        item = await call("workitem", {"action": "retrieve", **ids, "fields": "id,parent"})
    if stored(item) != target:
        raise ReadbackError
    return {"id": item.get("id"), "parent": target}


def member_view(value: Any) -> Any:
    """Reduce a stored assignee to its id and display name, dropping the email address."""
    if not isinstance(value, dict):
        return value
    return {"id": value.get("id"), "display_name": value.get("display_name")}


async def current_member(call: Call) -> dict:
    """Return the authenticated member's id and display name, never the email address."""
    me = await call("member", {"action": "me"})
    if not isinstance(me, dict) or not me.get("id"):
        raise ReadbackError
    return {"id": me["id"], "display_name": me.get("display_name") or me.get("first_name")}


async def task_update_assignees(
    call: Call, project: str, namespace: argparse.Namespace, ids: dict
) -> Any:
    """Assign or unassign one member through manage_assignee and prove the stored set."""
    from plane_toolchain.lifecycle import identifier
    from plane_toolchain.names import NameResolver

    names = getattr(namespace, "names", None) or NameResolver(call)
    assign, unassign = getattr(namespace, "assign", None), getattr(namespace, "unassign", None)
    member = await names.member_id(ids["project_id"], assign if assign is not None else unassign)
    before = await call("workitem", {"action": "retrieve", **ids, "fields": "assignees"})
    if not isinstance(before, dict) or "assignees" not in before:
        raise ReadbackError
    current = {identifier(value) for value in before["assignees"] or []}
    wanted = current | {member} if assign is not None else current - {member}
    if wanted != current:
        key = "add_user_id" if assign is not None else "remove_user_id"
        await settled_write(
            call,
            {"action": "manage_assignee", **ids, key: member},
            ids,
            {"assignees": current},
            {"assignees": wanted},
        )
    item = await call("workitem", {"action": "retrieve", **ids, "fields": "id,assignees"})
    if not isinstance(item, dict) or "assignees" not in item:
        raise ReadbackError
    if {identifier(value) for value in item["assignees"] or []} != wanted:
        raise ReadbackError
    return {"id": item.get("id"), "assignees": [member_view(v) for v in item["assignees"] or []]}


async def task_me(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await current_member(call)


async def task_update_labels(
    call: Call, project: str, namespace: argparse.Namespace, ids: dict
) -> Any:
    """Add or remove one label through manage_label and prove the stored label set."""
    from plane_toolchain.lifecycle import labels
    from plane_toolchain.names import NameResolver

    names = getattr(namespace, "names", None) or NameResolver(call)
    add, remove = getattr(namespace, "add_label", None), getattr(namespace, "remove_label", None)
    add_id = await names.label_id(ids["project_id"], add) if add is not None else None
    remove_id = await names.label_id(ids["project_id"], remove) if remove is not None else None
    before = await call("workitem", {"action": "retrieve", **ids, "fields": "labels"})
    if not isinstance(before, dict) or "labels" not in before:
        raise ReadbackError
    wanted = (labels(before) - {remove_id}) | ({add_id} - {None})
    if wanted != labels(before):
        sent = {"add_label_id": add_id, "remove_label_id": remove_id}
        await settled_write(
            call,
            {"action": "manage_label", **ids, **{k: v for k, v in sent.items() if v}},
            ids,
            {"labels": labels(before)},
            {"labels": wanted},
        )
    item = await call("workitem", {"action": "retrieve", **ids, "fields": "id,labels"})
    if not isinstance(item, dict) or "labels" not in item or labels(item) != wanted:
        raise ReadbackError
    return item


def stored_matches(field: str, item: dict, wanted: Any) -> bool:
    """Compare one stored task field with the value a combined update asked for."""
    from plane_toolchain.lifecycle import identifier

    if field in ("labels", "assignees"):
        return {identifier(value) for value in item[field] or []} == wanted
    value = item[field]
    if field == "name":
        return str(value or "").strip() == wanted.strip()
    if field == "priority" and wanted == "none":
        return value in (None, "none")
    if field in ("state", "parent"):
        value = identifier(value)
        if value is None or wanted is None:
            return value == wanted
        return canonical(str(value)) == canonical(str(wanted))
    return value == wanted


def response_holds(item: Any, wanted: dict) -> bool:
    """Say whether a write response proves every wanted task field by itself.

    Decision 0007 makes a response that returns the stored object the verification of the
    write. A hosted response that omits a written field proves nothing, so one read limited to
    the written fields decides. A null counts as proof only for a wanted value that is itself
    null, such as a cleared parent or priority none, because stored_matches compares the two.
    """
    return (
        isinstance(item, dict)
        and all(field in item for field in wanted)
        and all(stored_matches(field, item, value) for field, value in wanted.items())
    )


SETTLE_WAIT_LIMIT = 60


def uncertain_write(error: Exception) -> bool:
    """Report whether a failed write may still have been stored.

    A tool failure counts unless Plane definitely refused the request (a 4xx answer other than
    the ambiguous ones, or an access refusal). A rate limit that asks for more than a minute is
    not worth waiting for, so it is returned to the caller as it is.
    """
    from plane_toolchain.connection import AccessError, ClientRefused, RateLimited, ToolError

    if not isinstance(error, ToolError) or isinstance(error, (AccessError, ClientRefused)):
        return False
    return not (isinstance(error, RateLimited) and (error.retry_after or 0) > SETTLE_WAIT_LIMIT)


def old_value(field: str, before: dict) -> Any:
    """The stored value of a state or parent field in the form ``stored_matches`` compares."""
    from plane_toolchain.lifecycle import identifier

    return identifier(before[field])


def verdict(item: Any, old: dict, new: dict) -> str | None:
    """Say whether a stored task shows the new values, the old values, or neither."""
    if not isinstance(item, dict) or any(field not in item for field in new):
        return None
    if all(stored_matches(field, item, value) for field, value in new.items()):
        return "applied"
    if all(stored_matches(field, item, old[field]) for field in new):
        return "unchanged"
    return None


async def settled_write(
    call: Call, write: dict, ids: dict, old: dict[str, Any], new: dict[str, Any]
) -> Any:
    """Send one state, label, assignee or parent write and settle an uncertain outcome itself.

    After an uncertain failure the field is read again through the shared rate budget. A stored
    new value counts as success, and only a stored old value allows the write to be sent once
    more. Any other result, or a failed read, raises the original uncertain error.
    """
    try:
        return await call("workitem", write)
    except Exception as error:
        if not uncertain_write(error):
            raise
        try:
            stored = await call(
                "workitem", {"action": "retrieve", **ids, "fields": ",".join(["id", *new])}
            )
            outcome = verdict(stored, old, new)
        except Exception:
            raise error from None
        if outcome == "applied":
            return None
        if outcome != "unchanged":
            raise error from None
    return await call("workitem", write)


async def task_update_combined(call: Call, namespace: argparse.Namespace, ids: dict) -> Any:
    """Apply field, label, assignee and parent changes together, then prove them in one read.

    Every name resolves before the first write, so an unknown name changes nothing. The
    writes go in a fixed order: one update for the fields and parent, one manage_label,
    then manage_assignee to assign and to unassign. A write is never retried; when one
    fails, PartialUpdateError names what was applied, what failed and what was not tried. A
    rate limit counts as an unknown outcome, because a hosted tool may make several requests.
    """
    from plane_toolchain.connection import AccessError, ClientRefused
    from plane_toolchain.lifecycle import identifier, labels
    from plane_toolchain.names import NameResolver

    names = getattr(namespace, "names", None) or NameResolver(call)
    project = ids["project_id"]
    fields = {f: getattr(namespace, f) for f in TASK_FIELDS if getattr(namespace, f) is not None}
    if "state" in fields:
        fields["state"] = await names.state_id(project, fields["state"])
    label = {
        option: await names.label_id(project, getattr(namespace, option))
        for option in ("add_label", "remove_label")
        if getattr(namespace, option, None) is not None
    }
    member = {
        option: await names.member_id(project, getattr(namespace, option))
        for option in ("assign", "unassign")
        if getattr(namespace, option, None) is not None
    }
    if len(member) == 2 and canonical(member["assign"]) == canonical(member["unassign"]):
        raise UsageError("Assign and unassign name the same member")
    option = {field: field for field in fields}
    if parent_change(namespace):
        clear = bool(getattr(namespace, "clear_parent", False))
        option["parent"] = "clear_parent" if clear else "parent"
        fields["parent"] = (
            None
            if clear
            else await resolve_parent(call, project, namespace.parent, ids["workitem_id"])
        )

    read = [*fields, *(["labels"] if label else []), *(["assignees"] if member else [])]
    before = await call("workitem", {"action": "retrieve", **ids, "fields": ",".join(read)})
    if not isinstance(before, dict) or any(field not in before for field in read):
        raise ReadbackError
    wanted: dict[str, Any] = dict(fields)
    steps: list[tuple[list[str], dict | None, tuple[dict, dict] | None]] = []
    sent = {f: v for f, v in fields.items() if not stored_matches(f, before, v)}
    if fields:
        # Only state and parent changes can be settled by reading them back.
        settle = (
            ({f: old_value(f, before) for f in sent}, dict(sent))
            if sent and set(sent) <= {"state", "parent"}
            else None
        )
        steps.append(
            (
                [option[f] for f in fields],
                {"action": "update", **ids, **sent} if sent else None,
                settle,
            )
        )
    if label:
        current = labels(before)
        wanted["labels"] = (current - {label.get("remove_label")}) | (
            {label["add_label"]} if "add_label" in label else set()
        )
        keys = {"add_label": "add_label_id", "remove_label": "remove_label_id"}
        steps.append(
            (
                list(label),
                {"action": "manage_label", **ids, **{keys[o]: v for o, v in label.items()}}
                if wanted["labels"] != current
                else None,
                ({"labels": current}, {"labels": wanted["labels"]}),
            )
        )
    if member:
        current = {identifier(value) for value in before["assignees"] or []}
        wanted["assignees"] = (current | ({member["assign"]} if "assign" in member else set())) - (
            {member["unassign"]} if "unassign" in member else set()
        )
        if "assign" in member:
            needed = member["assign"] not in current
            payload = {"action": "manage_assignee", **ids, "add_user_id": member["assign"]}
            after = current | {member["assign"]}
            steps.append(
                (
                    ["assign"],
                    payload if needed else None,
                    ({"assignees": current}, {"assignees": after}),
                )
            )
            current = after
        if "unassign" in member:
            needed = member["unassign"] in current
            payload = {"action": "manage_assignee", **ids, "remove_user_id": member["unassign"]}
            after = current - {member["unassign"]}
            steps.append(
                (
                    ["unassign"],
                    payload if needed else None,
                    ({"assignees": current}, {"assignees": after}),
                )
            )

    applied: list[str] = []
    written: Any = None
    for index, (changes, payload, settle) in enumerate(steps):
        if payload is not None:
            pending = [name for later, _, _ in steps[index + 1 :] for name in later]
            try:
                if settle:
                    written = await settled_write(call, payload, ids, *settle)
                else:
                    written = await call("workitem", payload)
            except (ClientRefused, AccessError):
                raise PartialUpdateError(applied, changes, "refused", pending) from None
            except Exception:
                raise PartialUpdateError(applied, changes, "unknown", pending) from None
        applied.extend(changes)

    # Decision 0007: when the only write was the field update and its response holds every
    # written field, that response is the verification and no read follows it. The label and
    # assignee writes return nothing, so any task that used them is read once.
    item = written if not label and not member and fields else None
    if not (item and response_holds(item, wanted)):
        try:
            item = await call(
                "workitem", {"action": "retrieve", **ids, "fields": ",".join(["id", *read])}
            )
        except Exception:
            raise PartialUpdateError(applied, outcome="unreadable") from None
    if not isinstance(item, dict) or any(field not in item for field in read):
        raise PartialUpdateError(applied, outcome="unreadable")
    unconfirmed = [f for f in read if not stored_matches(f, item, wanted[f])]
    if unconfirmed:
        raise PartialUpdateError(applied, unconfirmed=unconfirmed)
    result = {"id": item.get("id") or ids["workitem_id"], **{field: item[field] for field in read}}
    if "parent" in result:
        result["parent"] = fields["parent"]
    if "assignees" in result:
        result["assignees"] = [member_view(value) for value in item["assignees"] or []]
    return result


async def task_update(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    if namespace.section:
        from plane_toolchain.write_commands import WriteSession

        if any(getattr(namespace, field) is not None for field in TASK_FIELDS):
            raise UsageError("A section update cannot also change task fields")
        return await WriteSession(call).task_update_section(
            project,
            namespace.ref,
            namespace.section,
            namespace.markdown,
            explicit=getattr(namespace, "project", None),
        )
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    from plane_toolchain.names import NameResolver

    if combined_update(namespace):
        ids = {"project_id": project_id, "workitem_id": workitem_id}
        return await task_update_combined(call, namespace, ids)
    if getattr(namespace, "add_label", None) is not None or (
        getattr(namespace, "remove_label", None) is not None
    ):
        ids = {"project_id": project_id, "workitem_id": workitem_id}
        return await task_update_labels(call, project, namespace, ids)
    if getattr(namespace, "assign", None) is not None or (
        getattr(namespace, "unassign", None) is not None
    ):
        ids = {"project_id": project_id, "workitem_id": workitem_id}
        return await task_update_assignees(call, project, namespace, ids)
    if parent_change(namespace):
        ids = {"project_id": project_id, "workitem_id": workitem_id}
        return await task_update_parent(call, project, namespace, ids)
    sent: dict = {}
    for field in TASK_FIELDS:
        if getattr(namespace, field) is not None:
            sent[field] = getattr(namespace, field)
    if "state" in sent:
        # Resolve against the task's real project, before any write.
        names = getattr(namespace, "names", None) or NameResolver(call)
        sent["state"] = await names.state_id(project_id, sent["state"])
    if namespace.body is not None:
        sent["description_html"] = namespace.body
    if not sent:
        raise UsageError("Nothing to update")
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    if set(sent) == {"state"}:
        before = await call("workitem", {"action": "retrieve", **ids, "fields": "id,state"})
        if not isinstance(before, dict) or "state" not in before:
            raise ReadbackError
        written = await settled_write(
            call,
            {"action": "update", **ids, **sent},
            ids,
            {"state": old_value("state", before)},
            {"state": sent["state"]},
        )
    else:
        written = await call("workitem", {"action": "update", **ids, **sent})

    def confirmed(item: Any) -> bool:
        if not isinstance(item, dict):
            return False
        for field, value in sent.items():
            found = item.get(field)
            if field == "description_html":
                # Plane may normalise HTML (e.g. wrap in <p>), so compare the text.
                if found is None or body_text(found) != body_text(value):
                    return False
            elif field == "priority" and value == "none":
                # Plane stores "no priority" as null, but an absent key proves nothing.
                if field not in item or found not in (None, "none"):
                    return False
            elif found is None or not stored_matches(field, item, value):
                return False
        return True

    # Decision 0007: a response that holds every written field is the verification, so no read
    # follows it. Otherwise one read limited to the written fields decides.
    item = written
    if not confirmed(item):
        item = await call(
            "workitem", {"action": "retrieve", **ids, "fields": ",".join(["id", *sent])}
        )
        if not confirmed(item):
            raise ReadbackError
    from plane_toolchain.markdown import result_markdown

    result = {"id": item.get("id") or workitem_id, **{f: item.get(f) for f in sent}}
    return result_markdown(result)


async def comment_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    return await reader(call, namespace).comment_list(
        project_id,
        workitem_id,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        complete=namespace.complete,
    )


async def comment_add(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain.write_commands import WriteSession

    return await WriteSession(call).comment_add(
        project,
        namespace.ref,
        namespace.body,
        markdown=namespace.markdown is not None,
        explicit=getattr(namespace, "project", None),
    )


async def comment_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """One comment of this task as the lean comment row, never HTML."""
    if not is_uuid(namespace.comment_id):
        raise UsageError("Comment must be a UUID")
    comment_id = canonical(namespace.comment_id)
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    try:
        stored = await call(
            "workitem_comment",
            {
                "action": "retrieve",
                "project_id": project_id,
                "workitem_id": workitem_id,
                "comment_id": comment_id,
            },
        )
    except ClientRefused as refused:
        if refused.status == 404:
            # Plane also answers 404 when the comment belongs to another task, so this proves
            # only that the comment is not on this task.
            raise UsageError("Comment not found on this task") from None
        raise
    if not isinstance(stored, dict) or canonical(str(stored.get("id") or "")) != comment_id:
        raise ReadbackError
    return await reader(call, namespace).comment_row(project_id, stored)


async def comment_update(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain.write_commands import WriteSession

    return await WriteSession(call).comment_update(
        project,
        namespace.ref,
        namespace.comment_id,
        namespace.body,
        explicit=getattr(namespace, "project", None),
    )


async def comment_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    require_destructive(getattr(namespace, "destructive", None))
    if not is_uuid(namespace.comment_id):
        raise UsageError("Comment must be a UUID")
    comment_id = canonical(namespace.comment_id)
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    ids = {"project_id": project_id, "workitem_id": workitem_id}

    async def listed() -> set[str]:
        rows = await reader(call, namespace).comment_list(
            project_id, workitem_id, per_page=100, cursor=None, complete=True
        )
        rows = rows.get("results", []) if isinstance(rows, dict) else rows
        return {canonical(row["id"]) for row in rows if is_uuid(str(row.get("id")))}

    present_before = comment_id in await listed()
    if present_before:
        await call("workitem_comment", {"action": "delete", **ids, "comment_id": comment_id})
    status = deletion_status(
        present_before, comment_id in await listed() if present_before else False
    )
    return {
        "task": workitem_id,
        "comment": comment_id,
        "status": status,
        "verified": "The follow-up comment read no longer shows this comment on this task",
    }


PAGE_ROW_FIELDS = ("id", "name", "access", "parent_id", "archived_at", "updated_at")


def page_rows(rows: list[Any]) -> list[dict]:
    """Keep the identifying fields of each listed Page and drop null ones."""
    return [
        {key: row[key] for key in PAGE_ROW_FIELDS if row.get(key) is not None}
        for row in rows
        if isinstance(row, dict)
    ]


async def page_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return page_rows(await paginated(call, "page", {"action": "list", "project_id": project}))


async def page_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await reader(call, namespace).page_show(
        project, namespace.page_id, section=namespace.section
    )


async def create_page(
    call: Call,
    project: str,
    name: str,
    body: str,
    *,
    parent_id=None,
    access=1,
    markdown=True,
    task=None,
    explicit=None,
) -> dict:
    """Create a Page, and attach it to a task in the same call when one is given.

    The task is resolved before anything is created, so an unknown task changes nothing. A
    failed attachment leaves the Page in place and is reported in the result.
    """
    from plane_toolchain.write_commands import WriteSession

    ids = None
    if task is not None:
        project_id, workitem_id = await resolve_task(call, project, task, explicit)
        if project_id != canonical(project):
            raise UsageError("Task is not in the Page's project")
        ids = {"project_id": project_id, "workitem_id": workitem_id}
    page = await WriteSession(call).page_create(
        project, name, body, parent_id=parent_id, access=access, markdown=markdown
    )
    if ids is None:
        return page
    try:
        await attach_page(call, ids, page["id"])
    except Exception as error:
        return {
            **page,
            "attached": False,
            "attachment_error": str(error) or type(error).__name__,
            "note": (
                f"Page {page['id']} was created but was not attached to the task. "
                "Run page link to retry the attachment."
            ),
        }
    return {**page, "attached": True, "task_id": ids["workitem_id"]}


async def page_create(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await create_page(
        call,
        project,
        namespace.name,
        namespace.body,
        parent_id=namespace.parent,
        access=0 if namespace.public else 1,
        markdown=namespace.markdown is not None,
        task=namespace.task,
        explicit=getattr(namespace, "project", None),
    )


async def page_patch(call: Call, project: str, namespace: argparse.Namespace) -> str:
    from plane_toolchain.write_commands import WriteSession

    return await WriteSession(call).page_patch(
        project,
        namespace.page_id,
        namespace.markdown,
        section=namespace.section,
        append_section=namespace.append_section,
    )


async def page_links(call: Call, ids: dict) -> list[dict]:
    """Return the links between a work item and its Pages that name a Page.

    A reply that is not a list proves nothing about what is attached, so it is an error rather
    than an empty list.
    """
    rows = await call("page", {"action": "list_workitem_pages", **ids})
    if not isinstance(rows, list):
        raise ReadbackError(
            "Plane did not return the list of Pages attached to the task, so nothing is "
            "confirmed; check the task's Pages before repeating a write"
        )
    return [
        row
        for row in rows
        if isinstance(row, dict) and isinstance(row.get("page"), dict) and row["page"].get("id")
    ]


async def attached_pages(call: Call, ids: dict) -> list[dict]:
    """Return the Pages attached to a work item as lean rows with the Page id and name."""
    return [
        {"id": row["page"]["id"], "name": str(row["page"].get("name") or "").strip()}
        for row in await page_links(call, ids)
    ]


async def attached(call: Call, ids: dict, page_id: str) -> bool:
    return any(str(row["id"]).lower() == page_id for row in await attached_pages(call, ids))


async def attach_page(call: Call, ids: dict, page_id: str) -> bool:
    """Attach a Page once and reread the attachment; return whether it was newly attached."""
    created = not await attached(call, ids, page_id)
    if created:
        await call("page", {"action": "attach_to_workitem", **ids, "page_id": page_id})
    if not await attached(call, ids, page_id):
        raise ReadbackError
    return created


async def page_attached(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.task, getattr(namespace, "project", None)
    )
    return await attached_pages(call, {"project_id": project_id, "workitem_id": workitem_id})


async def page_link(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.task, getattr(namespace, "project", None)
    )
    page_id = canonical(namespace.page_id)
    page = await call("page", {"action": "retrieve", "project_id": project_id, "page_id": page_id})
    if not isinstance(page, dict):
        raise UsageError("Page not found")
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    created = await attach_page(call, ids, page_id)
    return {"created": created, "page_id": page_id, "title": str(page.get("name") or "").strip()}


async def look_page(call: Call, project_id: str, page_id: str, *, after: bool = False) -> Any:
    """The stored Page, or None when it is not there.

    Plane answers 404 for a Page it does not have in the project, and a live check on Plane
    Cloud on 12 December 2026 found 404 for a deleted Page too. An archived Page stays
    retrievable with archived_at set. Plane may also answer 403 for a deleted Page, and for one
    this key may not read, so a 403 counts as absence only for the read that follows a delete."""
    from plane_toolchain.connection import AccessError, ClientRefused

    try:
        page = await call(
            "page", {"action": "retrieve", "project_id": project_id, "page_id": page_id}
        )
    except AccessError:
        if after:
            return None
        raise
    except ClientRefused as refused:
        if refused.status == 404 or (after and refused.status == 403):
            return None
        raise
    if not isinstance(page, dict) or not page.get("id"):
        return None
    owner = page.get("project") or page.get("project_id")
    if owner and canonical(str(owner)) != canonical(project_id):
        raise UsageError("Page is not in this project")
    return page


def page_shown(page: Any, page_id: str) -> dict:
    return {"page_id": page_id, "title": str((page or {}).get("name") or "").strip()}


async def page_archive(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    require_destructive(getattr(namespace, "destructive", None))
    if not is_uuid(namespace.page_id):
        raise UsageError("Page must be a UUID")
    page_id = canonical(namespace.page_id)
    page = await look_page(call, project, page_id)
    if page is None:
        raise UsageError("Page not found in this project")
    status = "already archived"
    if not page.get("archived_at"):
        await call("page", {"action": "archive", "project_id": project, "page_id": page_id})
        page = await look_page(call, project, page_id)
        if page is None or not page.get("archived_at"):
            raise ReadbackError
        status = "archived"
    return {
        **page_shown(page, page_id),
        "status": status,
        "archived_at": page["archived_at"],
        "verified": "The follow-up Page read shows archived_at set",
    }


async def page_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain.connection import ToolError

    require_destructive(getattr(namespace, "destructive", None))
    if not is_uuid(namespace.page_id):
        raise UsageError("Page must be a UUID")
    page_id = canonical(namespace.page_id)
    before = await look_page(call, project, page_id)
    if before is not None and not before.get("archived_at"):
        raise UsageError(
            "Archive the Page first with page archive; Plane deletes only archived Pages"
        )
    if before is None:
        after = None
    else:
        try:
            await call("page", {"action": "delete", "project_id": project, "page_id": page_id})
        except ToolError:
            if await look_page(call, project, page_id, after=True) is not None:
                raise ToolError(
                    "Plane refused to delete the Page, which is still stored; nothing changed"
                ) from None
        after = await look_page(call, project, page_id, after=True)
    status = deletion_status(before is not None, after is not None)
    return {
        **page_shown(before, page_id),
        "status": status,
        "verified": "The follow-up Page read no longer finds the Page"
        if before is not None
        else "Nothing was sent: the read before the delete did not find the Page",
    }


async def page_unlink(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    require_destructive(getattr(namespace, "destructive", None))
    if not is_uuid(namespace.page_id):
        raise UsageError("Page must be a UUID")
    page_id = canonical(namespace.page_id)
    project_id, workitem_id = await resolve_task(
        call, project, namespace.task, getattr(namespace, "project", None)
    )
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    rows = await page_links(call, ids)
    link = next((row for row in rows if str(row["page"]["id"]).lower() == page_id), None)
    if link is None:
        return {
            "task": workitem_id,
            "page_id": page_id,
            "status": "already unlinked",
            "verified": "Nothing was sent: the task's attached Pages did not list the Page",
        }
    if not link.get("id"):
        raise ReadbackError
    await call("page", {"action": "detach_from_workitem", **ids, "workitem_page_id": link["id"]})
    if await attached(call, ids, page_id):
        raise ReadbackError
    return {
        "task": workitem_id,
        **page_shown(link["page"], page_id),
        "status": "unlinked",
        "verified": "The follow-up read of the task's attached Pages no longer lists the Page",
    }


def lean_relations(listing: Any) -> Any:
    """Group related tasks by relation type, keeping id, identifier and name, without empty groups."""
    if not isinstance(listing, dict):
        return listing
    grouped: dict[str, list[dict]] = {}
    for section in listing.values():
        if not isinstance(section, dict):
            continue
        for kind, rows in section.items():
            for row in rows if isinstance(rows, list) else []:
                if not isinstance(row, dict) or not row.get("id"):
                    continue
                identifier = row.get("identifier")
                if not identifier and row.get("project_identifier") and row.get("sequence_id"):
                    identifier = f"{row['project_identifier']}-{row['sequence_id']}"
                lean = {"id": row["id"], "identifier": identifier, "name": row.get("name")}
                grouped.setdefault(kind, []).append(
                    {key: value for key, value in lean.items() if value is not None}
                )
    return grouped


PQL_HINT = "The PQL query was rejected; call task pql for the syntax."


def trim_pql_error(result: Any) -> Any:
    """Replace the PQL reference a failed query carries with the error and a short hint."""
    if not isinstance(result, dict) or "pql_reference" not in result:
        return result
    trimmed = {key: value for key, value in result.items() if key != "pql_reference"}
    trimmed["hint"] = PQL_HINT
    if not trimmed.get("results"):
        trimmed.pop("results", None)
    return trimmed


def lean_page_write(page: Any) -> Any:
    """Keep a written Page's identity and a short body check instead of every body encoding."""
    if not isinstance(page, dict) or not isinstance(page.get("description_html"), str):
        return page
    body = page["description_html"]
    lean = {
        key: page[key]
        for key in ("id", "name", "access", "updated_at")
        if page.get(key) is not None
    }
    lean["body_length"] = len(body)
    lean["body_sha256"] = hashlib.sha256(body.encode()).hexdigest()[:16]
    return lean


async def relation_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    return lean_relations(
        await call(
            "workitem_relation",
            {"action": "list", "project_id": project_id, "workitem_id": workitem_id},
        )
    )


async def relation_add(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    resolved = [
        await resolve_task(call, project, ref, getattr(namespace, "project", None))
        for ref in namespace.others
    ]
    targets = [target for _, target in resolved]
    if workitem_id in targets:
        raise UsageError("A task cannot be related to itself")
    if len(set(targets)) != len(targets):
        raise UsageError("Relation tasks must be distinct")
    if any(other != project_id for other, _ in resolved):
        raise UsageError("Relation tasks must be in one project")
    await write_relations(call, project_id, workitem_id, targets, namespace.type)
    return {"id": workitem_id, "relation_type": namespace.type, "related": targets}


def require_destructive(destructive: Any) -> None:
    """Refuse a delete verb that was not given destructive true, before any hosted request.

    The wording matches the refusal raw gives, so every delete verb refuses the same way."""
    if destructive is not True:
        raise UsageError("Destructive hosted action; pass destructive true only when asked")


def deletion_status(present_before: bool, present_after: bool) -> str:
    """Name a verified delete as deleted or already absent; a stored object is a failed delete."""
    if present_after:
        raise ReadbackError
    return "deleted" if present_before else "already absent"


async def relation_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    require_destructive(getattr(namespace, "destructive", None))
    project_id, workitem_id = await resolve_task(
        call, project, namespace.ref, getattr(namespace, "project", None)
    )
    resolved = [
        await resolve_task(call, project, ref, getattr(namespace, "project", None))
        for ref in namespace.others
    ]
    targets = [target for _, target in resolved]
    if workitem_id in targets:
        raise UsageError("A task cannot be related to itself")
    if len(set(targets)) != len(targets):
        raise UsageError("Relation tasks must be distinct")
    if any(other != project_id for other, _ in resolved):
        raise UsageError("Relation tasks must be in one project")
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    kind = namespace.type

    def related(listing: Any) -> set[str]:
        rows = lean_relations(listing).get(kind, []) if isinstance(listing, dict) else []
        return {canonical(row["id"]) for row in rows}

    before = related(await call("workitem_relation", {"action": "list", **ids}))
    for target in targets:
        if target in before:
            await call(
                "workitem_relation",
                {
                    "action": "delete",
                    **ids,
                    "related_workitem_id": target,
                    "is_dependency": kind in DEPENDENCY_TYPES,
                },
            )
    after = (
        related(await call("workitem_relation", {"action": "list", **ids}))
        if before & set(targets)
        else before
    )
    outcome = [
        {
            "task": workitem_id,
            "related": target,
            "type": kind,
            "status": deletion_status(target in before, target in after),
        }
        for target in targets
    ]
    return {
        "relations": outcome,
        "verified": "The follow-up relation read no longer shows any of these relations",
    }


DEPENDENCY_TYPES = ("blocked_by", "blocking")


async def write_relations(
    call: Call, project_id: str, workitem_id: str, targets: list[str], kind: str
) -> Any:
    if kind == "blocked_by":
        from plane_toolchain import relation_plan

        verified = []
        await relation_plan.apply(call, project_id, {workitem_id: targets}, verified=verified)
        return verified[0]
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    await call(
        "workitem_relation",
        {
            "action": "create",
            **ids,
            "workitem_ids": targets,
            "relation_type": kind,
        },
    )
    listing = await call("workitem_relation", {"action": "list", **ids})
    rows = []
    if isinstance(listing, dict):
        rows = (listing.get("dependencies") or {}).get(kind) or []
    found = {canonical(row["id"]) for row in rows if isinstance(row, dict) and row.get("id")}
    if not set(targets) <= found:
        raise ReadbackError
    return lean_relations(listing)


async def relation_plan_run(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain import relation_plan

    target = getattr(namespace, "project", None) or project
    missing, names = await relation_plan.inspect_remote(call, target, namespace.plan)
    report: dict[str, Any] = {
        "applied": bool(namespace.apply),
        "pairs": len(namespace.plan),
        "missing": sum(len(blockers) for blockers in missing.values()),
        "links": [
            {"blocked": names[blocked], "blocker": names[blocker]}
            for blocked, blockers in missing.items()
            for blocker in blockers
        ],
    }
    if namespace.apply:
        written: list[tuple[str, str]] = []
        try:
            report["added"] = await relation_plan.apply(
                call, target, missing, namespace.pause, written=written
            )
        except Exception:
            done = "; ".join(f"{names[b]} blocked_by {names[k]}" for b, k in written)
            print(f"plane: written: {done or 'none'}", file=sys.stderr)
            print(
                f"plane: failed at {names[relation_plan.failing(missing, written)]}",
                file=sys.stderr,
            )
            raise
    return report


async def task_lifecycle(call: Call, project: str, namespace: argparse.Namespace) -> str:
    from plane_toolchain.lifecycle import LifecycleSession, summary

    if not hasattr(namespace, "lifecycle"):
        namespace.lifecycle = LifecycleSession(call)
    arguments = {
        "if_unchanged_since": namespace.if_unchanged_since,
        "explicit": getattr(namespace, "project", None),
    }
    fields = {
        "pause": ("done", "remaining", "next_step"),
        "block": ("question", "options", "keep_active"),
        "finish": ("done", "release", "comment"),
        "start": ("comment",),
        "unblock": ("comment",),
    }.get(namespace.action, ())
    arguments.update({field: getattr(namespace, field) for field in fields})
    result = await getattr(namespace.lifecycle, namespace.action)(
        project, namespace.ref, **arguments
    )
    return summary(result)


# Hosted module statuses, as the hosted module tool documents them.
MODULE_STATUSES = ("backlog", "planned", "in-progress", "paused", "completed", "cancelled")
# Module fields a create or update may send; lead and members are member UUIDs.
MODULE_FIELDS = ("name", "description", "status", "start_date", "target_date", "lead", "members")
# Module fields a list or show returns, so a read stays lean.
MODULE_READ = ("id", "name", "description", "status", "start_date", "target_date", "lead")


def module_id(value: str) -> str:
    if not is_uuid(value):
        raise UsageError("Module must be a UUID; module list shows each module's id")
    return canonical(value)


def validate_module(namespace: argparse.Namespace) -> None:
    """Check module arguments before any connection, so the hosted tool sees valid input."""
    if namespace.action in {
        "show",
        "update",
        "add",
        "remove",
        "tasks",
        "archive",
        "unarchive",
        "delete",
    }:
        namespace.module_id = module_id(namespace.module_id)
    if namespace.action in {"archive", "delete"}:
        require_destructive(getattr(namespace, "destructive", None))
    if namespace.action in {"add", "remove"}:
        if not namespace.tasks:
            raise UsageError("Name at least one task")
        for ref in namespace.tasks:
            task_reference(ref)
        if len({ref.upper() for ref in namespace.tasks}) != len(namespace.tasks):
            raise UsageError("Module tasks must be distinct")
    if namespace.action not in {"create", "update"}:
        return
    if namespace.name is not None and not namespace.name.strip():
        raise UsageError("--name must not be empty")
    if namespace.status is not None and namespace.status not in MODULE_STATUSES:
        raise UsageError("Status must be one of " + ", ".join(MODULE_STATUSES))
    for option in ("start_date", "target_date"):
        value = getattr(namespace, option)
        if value is not None:
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                    raise ValueError
                date.fromisoformat(value)
            except ValueError:
                raise UsageError("Dates must be YYYY-MM-DD") from None
    if namespace.members is not None and not namespace.members:
        # The hosted tool ignores an empty member list, so it cannot clear members.
        raise UsageError("members must name at least one member")
    people = ([namespace.lead] if namespace.lead is not None else []) + list(
        namespace.members or []
    )
    if any(not is_uuid(person) for person in people):
        raise UsageError("Lead and members must be member UUIDs")
    if namespace.lead is not None:
        namespace.lead = canonical(namespace.lead)
    if namespace.members is not None:
        namespace.members = [canonical(member) for member in namespace.members]
    if namespace.action == "update" and all(
        getattr(namespace, field) is None for field in MODULE_FIELDS
    ):
        raise UsageError("Nothing to update")


def lean_module(module: Any, *, archived: bool = False) -> dict:
    """The module's lean fields, plus archived_at when the module is archived."""
    if not isinstance(module, dict):
        raise ReadbackError
    keys = (*MODULE_READ, "archived_at") if archived else MODULE_READ
    return {key: module[key] for key in keys if module.get(key) is not None}


def module_sent(namespace: argparse.Namespace) -> dict:
    sent = {
        field: getattr(namespace, field)
        for field in MODULE_FIELDS
        if getattr(namespace, field) is not None
    }
    if "members" in sent:
        # The hosted tool takes member ids as one comma-separated string.
        sent["members"] = ",".join(sent["members"])
    return sent


def module_holds(stored: Any, sent: dict) -> bool:
    """Say whether a module object carries every value sent."""
    from plane_toolchain.lifecycle import identifier

    if not isinstance(stored, dict):
        return False
    for field, value in sent.items():
        found = stored.get(field)
        if field == "members":
            wanted = {canonical(item) for item in (value or "").split(",") if item}
            if {canonical(str(identifier(item))) for item in found or []} != wanted:
                return False
        elif field == "lead":
            lead = identifier(found)
            if (canonical(str(lead)) if lead else "") != (canonical(value) if value else ""):
                return False
        elif field in {"name", "description"}:
            if str(found or "").strip() != str(value or "").strip():
                return False
        elif found != value:
            return False
    return True


def module_stored(stored: Any, sent: dict) -> dict:
    """Return the lean module when a response with a module id holds every value sent."""
    if not isinstance(stored, dict) or not is_uuid(str(stored.get("id") or "")):
        raise ReadbackError(
            "The module response has no module id, so the write cannot be read back by id"
        )
    if not module_holds(stored, sent):
        raise ReadbackError
    return lean_module(stored)


async def module_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """List the open modules, or with archived the archived ones, each with its archived_at."""
    arguments = {"action": "list", "project_id": project}
    archived = getattr(namespace, "archived", None) is True
    if archived:
        arguments["archived"] = True
    rows = await paginated(call, "module", arguments)
    return [lean_module(row, archived=archived) for row in rows]


async def module_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Show one module. Plane answers a retrieve of an archived module with HTTP 404, so a
    refused read falls back to the archived list before the module is called missing."""
    try:
        stored = await call(
            "module",
            {"action": "retrieve", "project_id": project, "module_id": namespace.module_id},
        )
    except (AccessError, ClientRefused) as refused:
        if isinstance(refused, ClientRefused) and refused.status not in {403, 404}:
            raise
        found = await module_archived(call, project, namespace.module_id)
        if found is None:
            raise UsageError(
                "Module not found in this project, open or archived; module list shows the ids"
            ) from None
        return lean_module(found, archived=True)
    return lean_module(stored, archived=bool(stored.get("archived_at")))


async def module_create(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    sent = module_sent(namespace)
    stored = await call("module", {"action": "create", "project_id": project, **sent})
    if (
        isinstance(stored, dict)
        and is_uuid(str(stored.get("id") or ""))
        and not module_holds(stored, sent)
    ):
        # The response names the module but omits a sent value, so one retrieve decides.
        module_id = canonical(stored["id"])
        stored = await call(
            "module",
            {
                "action": "retrieve",
                "project_id": project,
                "module_id": module_id,
                "fields": ",".join(MODULE_READ),
            },
        )
        if not isinstance(stored, dict) or canonical(str(stored.get("id") or "")) != module_id:
            raise ReadbackError
    return module_stored(stored, sent)


async def module_update(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    sent = module_sent(namespace)
    ids = {"project_id": project, "module_id": namespace.module_id}
    stored = await call("module", {"action": "update", **ids, **sent})
    if (
        isinstance(stored, dict)
        and is_uuid(str(stored.get("id") or ""))
        and module_holds(stored, sent)
    ):
        return lean_module(stored)
    # The hosted update can return a module with a null id or missing fields, which
    # proves nothing, so one retrieve decides whether the write stuck.
    stored = await call("module", {"action": "retrieve", **ids, "fields": ",".join(MODULE_READ)})
    if (
        not isinstance(stored, dict)
        or canonical(str(stored.get("id") or "")) != canonical(ids["module_id"])
        or not module_holds(stored, sent)
    ):
        raise ReadbackError
    return lean_module(stored)


async def module_members(call: Call, ids: dict) -> set[str]:
    rows = await paginated(call, "module", {"action": "list_workitems", **ids, "fields": "id"})
    return {canonical(row["id"]) for row in rows if isinstance(row, dict) and row.get("id")}


async def module_look(call: Call, ids: dict) -> dict | None:
    """The stored module, or None when Plane answers 403 or 404 for it in this project.

    Plane answers 403 for a deleted object and also for one this key may not read, so a caller
    treats None as proof of absence only for a module it read successfully a moment before."""
    try:
        stored = await call("module", {"action": "retrieve", **ids})
    except AccessError:
        return None
    except ClientRefused as refused:
        if refused.status in {403, 404}:
            return None
        raise
    if not isinstance(stored, dict) or canonical(str(stored.get("id") or "")) != ids["module_id"]:
        raise ReadbackError
    return stored


async def module_archived(call: Call, project: str, module: str) -> dict | None:
    """The module's row in the project's archived list, or None when it is not archived.

    Plane answers a retrieve of an archived module with HTTP 404, so the archived list is the
    only place that shows it and its archived_at."""
    rows = await paginated(
        call, "module", {"action": "list", "project_id": project, "archived": True}
    )
    for row in rows:
        if isinstance(row, dict) and canonical(str(row.get("id") or "")) == module:
            return row if row.get("archived_at") else None
    return None


ARCHIVABLE = ("completed", "cancelled")


async def module_archive(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Archive one module, then check the archived list shows it with archived_at set.

    Plane archives only a completed or cancelled module and answers HTTP 400 for any other."""
    require_destructive(getattr(namespace, "destructive", None))
    ids = {"project_id": project, "module_id": namespace.module_id}
    before = await module_look(call, ids)
    if before is None:
        found = await module_archived(call, project, ids["module_id"])
        if found is None:
            raise UsageError("Module not found in project; nothing was changed")
        return {
            "module": ids["module_id"],
            "name": found.get("name"),
            "status": "already archived",
            "verified": "Nothing was sent: the archived list shows archived_at set to "
            + str(found["archived_at"]),
        }
    if before.get("archived_at"):
        return {
            "module": ids["module_id"],
            "name": before.get("name"),
            "status": "already archived",
            "verified": f"Nothing was sent: the read showed archived_at set to {before['archived_at']}",
        }
    if before.get("status") not in ARCHIVABLE:
        raise UsageError(
            f"Module status is {before.get('status')}; Plane archives only a completed or "
            "cancelled module. Nothing was changed"
        )
    try:
        await call("module", {"action": "archive", **ids})
    except ClientRefused as refused:
        if refused.status == 400:
            raise UsageError("Plane refused the archive (HTTP 400). Nothing was changed") from None
        raise
    after = await module_archived(call, project, ids["module_id"])
    if after is None:
        raise ReadbackError
    return {
        "module": ids["module_id"],
        "name": before.get("name"),
        "status": "archived",
        "verified": f"The archived list shows archived_at set to {after['archived_at']}",
    }


async def module_unarchive(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Restore one archived module, then check it left the archived list and reads as open.

    Only the archived list shows an archived module, so that list decides whether there is
    anything to restore. A module that is not archived is reported unchanged and nothing is sent."""
    ids = {"project_id": project, "module_id": namespace.module_id}
    before = await module_archived(call, project, ids["module_id"])
    if before is None:
        found = await module_look(call, ids)
        if found is None:
            raise UsageError("Module not found in project; nothing was changed")
        return {
            "module": ids["module_id"],
            "name": found.get("name"),
            "status": "already open",
            "verified": "Nothing was sent: the archived list does not show the module",
        }
    await call("module", {"action": "unarchive", **ids})
    if await module_archived(call, project, ids["module_id"]) is not None:
        raise ReadbackError
    after = await module_look(call, ids)
    if after is None or after.get("archived_at"):
        raise ReadbackError
    return {
        "module": ids["module_id"],
        "name": before.get("name"),
        "status": "unarchived",
        "verified": "The archived list no longer shows the module and a read shows archived_at empty",
    }


async def module_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Delete one module, then check it is in neither the open nor the archived list.

    A module that is archived cannot be deleted: Plane answers its retrieve with 404, so it must
    be unarchived first. Plane keeps the module's work items."""
    require_destructive(getattr(namespace, "destructive", None))
    ids = {"project_id": project, "module_id": namespace.module_id}
    before = await module_look(call, ids)
    if before is None:
        if await module_archived(call, project, ids["module_id"]) is not None:
            raise UsageError(
                "Module is archived and must be unarchived before it can be deleted. "
                "Nothing was changed"
            )
        return {
            "module": ids["module_id"],
            "status": "already absent",
            "verified": "Nothing was sent: the module is in neither the open nor the archived "
            "list of this project",
        }
    await call("module", {"action": "delete", **ids})
    after = await module_look(call, ids)
    archived = await module_archived(call, project, ids["module_id"])
    status = deletion_status(True, after is not None or archived is not None)
    return {
        "module": ids["module_id"],
        "name": before.get("name"),
        "status": status,
        "verified": "The follow-up read finds the module in neither the open nor the archived list",
    }


TASK_ARCHIVE_FIELDS = "id,name,state,sequence_id,archived_at"


async def task_look(call: Call, ids: dict) -> tuple[dict | None, int | None]:
    """The stored task and None, or None and the HTTP status (403 or 404) Plane answered with.

    Plane answers a retrieve of an archived task with 404 and a deleted one with 403 or 404, so
    a caller never reads an empty result as proof of absence without the archived list."""
    try:
        stored = await call(
            "workitem", {"action": "retrieve", **ids, "fields": TASK_ARCHIVE_FIELDS}
        )
    except AccessError:
        return None, 403
    except ClientRefused as refused:
        if refused.status in {403, 404}:
            return None, refused.status
        raise
    if not isinstance(stored, dict) or canonical(str(stored.get("id") or "")) != ids["workitem_id"]:
        raise ReadbackError
    return stored, None


async def task_archived_rows(call: Call, project: str) -> list[dict]:
    """The project's archived tasks as id, name, sequence_id and archived_at."""
    return await paginated(
        call,
        "workitem",
        {
            "action": "list_archived",
            "project_id": project,
            "fields": "id,name,sequence_id,archived_at",
        },
    )


async def task_archived(call: Call, project: str, workitem: str) -> dict | None:
    """The task's row in the project's archived list, or None when it is not archived."""
    for row in await task_archived_rows(call, project):
        if isinstance(row, dict) and canonical(str(row.get("id") or "")) == workitem:
            return row if row.get("archived_at") else None
    return None


async def project_prefix(call: Call, project: str) -> str | None:
    """The project's identifier, such as PTC, or None when the project list does not show it."""
    for row in await paginated(call, "project", {"action": "list"}):
        if isinstance(row, dict) and canonical(str(row.get("id") or "")) == project:
            return row.get("identifier")
    return None


async def task_removal_target(
    call: Call, project: str, namespace: argparse.Namespace
) -> tuple[str, str, dict | None] | None:
    """Return the project, the task id and the task's archived row when Plane hides it.

    An identifier of an archived task cannot be retrieved, so it is matched by its sequence
    number in the archived list of the project its prefix names."""
    explicit = getattr(namespace, "project", None)
    try:
        project_id, workitem_id = await resolve_task(call, project, namespace.ref, explicit)
    except (AccessError, ClientRefused) as refused:
        if (not isinstance(refused, AccessError) and refused.status not in {403, 404}) or is_uuid(
            namespace.ref
        ):
            raise
        prefix, number = namespace.ref.upper().rsplit("-", 1)
        for row in await paginated(call, "project", {"action": "list"}):
            if not isinstance(row, dict) or str(row.get("identifier") or "").upper() != prefix:
                continue
            project_id = canonical(str(row["id"]))
            if explicit and canonical(explicit) != project_id:
                raise UsageError("Task is not in the --project given") from None
            for found in await task_archived_rows(call, project_id):
                if isinstance(found, dict) and str(found.get("sequence_id")) == number:
                    return project_id, canonical(str(found["id"])), found
        return None
    return project_id, workitem_id, None


async def task_state_group(call: Call, project: str, stored: dict) -> str | None:
    """The group of the task's state, read from the state field or the project's states."""
    state = stored.get("state")
    if isinstance(state, dict):
        return state.get("group")
    for row in await paginated(call, "state", {"action": "list", "project_id": project}):
        if isinstance(row, dict) and canonical(str(row.get("id") or "")) == canonical(str(state)):
            return row.get("group")
    return None


async def task_label(call: Call, project: str, ref: str, workitem: str, stored: dict) -> dict:
    """The identifier, id and name that every task removal confirmation starts with."""
    sequence = stored.get("sequence_id")
    identifier = ref.upper() if not is_uuid(ref) else None
    if identifier is None and sequence is not None:
        prefix = await project_prefix(call, project)
        identifier = f"{prefix}-{sequence}" if prefix else None
    return {"task": identifier or workitem, "id": workitem, "name": stored.get("name")}


async def task_archive(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Archive one task, then check the archived list shows it with archived_at set.

    Plane archives only a task whose state is in the completed or cancelled group and answers
    HTTP 400 for any other, so a task in another state is refused before the write."""
    require_destructive(getattr(namespace, "destructive", None))
    target = await task_removal_target(call, project, namespace)
    if target is None:
        raise UsageError("Task not found; nothing was changed")
    project_id, workitem_id, hidden = target
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    before = None
    if hidden is None:
        before, _ = await task_look(call, ids)
        if before is None:
            hidden = await task_archived(call, project_id, workitem_id)
            if hidden is None:
                raise UsageError("Task not found in project; nothing was changed")
    if hidden is not None:
        return {
            **await task_label(call, project_id, namespace.ref, workitem_id, hidden),
            "status": "already archived",
            "verified": "Nothing was sent: the archived list shows archived_at set to "
            + str(hidden["archived_at"]),
        }
    if before.get("archived_at"):
        return {
            **await task_label(call, project_id, namespace.ref, workitem_id, before),
            "status": "already archived",
            "verified": f"Nothing was sent: the read showed archived_at set to {before['archived_at']}",
        }
    group = await task_state_group(call, project_id, before)
    if group not in ARCHIVABLE:
        raise UsageError(
            f"Task state group is {group}; Plane archives only a task in a completed or "
            "cancelled state. Nothing was changed"
        )
    label = await task_label(call, project_id, namespace.ref, workitem_id, before)
    try:
        await call("workitem", {"action": "archive", **ids})
    except ClientRefused as refused:
        if refused.status == 400:
            raise UsageError("Plane refused the archive (HTTP 400). Nothing was changed") from None
        raise
    after = await task_archived(call, project_id, workitem_id)
    if after is None:
        raise ReadbackError
    return {
        **label,
        "status": "archived",
        "verified": f"The archived list shows archived_at set to {after['archived_at']}",
    }


async def task_unarchive(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Restore one archived task, then check it left the archived list and reads as open.

    The hosted tool has no unarchive action; archive with archive false restores a task. Plane
    answers a retrieve of an archived task with 404, so the archived list finds it first."""
    target = await task_removal_target(call, project, namespace)
    if target is None:
        raise UsageError("Task not found; nothing was changed")
    project_id, workitem_id, hidden = target
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    if hidden is None:
        hidden = await task_archived(call, project_id, workitem_id)
    if hidden is None:
        before, _ = await task_look(call, ids)
        if before is None:
            raise UsageError("Task not found in project; nothing was changed")
        return {
            **await task_label(call, project_id, namespace.ref, workitem_id, before),
            "status": "already open",
            "verified": "Nothing was sent: the archived list does not show the task",
        }
    label = await task_label(call, project_id, namespace.ref, workitem_id, hidden)
    await call("workitem", {"action": "archive", **ids, "archive": False})
    if await task_archived(call, project_id, workitem_id) is not None:
        raise ReadbackError
    after, _ = await task_look(call, ids)
    if after is None or after.get("archived_at"):
        raise ReadbackError
    return {
        **label,
        "status": "unarchived",
        "verified": "The archived list no longer shows the task and a read shows archived_at empty",
    }


async def task_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Delete one task, then read it again and check it is neither readable nor archived.

    A task that is archived cannot be deleted: Plane answers its retrieve with 404 and the
    transport refuses a delete it could not read first, so it must be unarchived first."""
    require_destructive(getattr(namespace, "destructive", None))
    target = await task_removal_target(call, project, namespace)
    if target is None:
        return {
            "task": namespace.ref.upper(),
            "status": "already absent",
            "verified": "Nothing was sent: the identifier resolves to no readable or archived task",
        }
    project_id, workitem_id, hidden = target
    ids = {"project_id": project_id, "workitem_id": workitem_id}
    before = None
    if hidden is None:
        before, _ = await task_look(call, ids)
    if before is None:
        if hidden is not None or await task_archived(call, project_id, workitem_id) is not None:
            raise UsageError(
                "Task is archived and must be unarchived before it can be deleted. "
                "Nothing was changed"
            )
        return {
            "task": namespace.ref if not is_uuid(namespace.ref) else workitem_id,
            "id": workitem_id,
            "status": "already absent",
            "verified": "Nothing was sent: the task is neither readable nor archived in this project",
        }
    label = await task_label(call, project_id, namespace.ref, workitem_id, before)
    await call("workitem", {"action": "delete", **ids})
    after, answered = await task_look(call, ids)
    archived = await task_archived(call, project_id, workitem_id)
    status = deletion_status(True, after is not None or archived is not None)
    return {
        **label,
        "status": status,
        "verified": f"The follow-up read answered HTTP {answered}, which confirms the task is gone, "
        "and the archived list does not show it",
    }


async def module_tasks(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Add tasks to a module, or remove them, and confirm membership by reading it back."""
    explicit = getattr(namespace, "project", None)
    target = canonical(explicit or project)
    tasks = []
    for ref in namespace.tasks:
        found_project, uuid = await resolve_task(call, target, ref, explicit)
        if found_project != target:
            raise UsageError(f"Task {ref} is not in the module's project")
        tasks.append(uuid)
    if len(set(tasks)) != len(tasks):
        raise UsageError("Module tasks must be distinct")
    ids = {"project_id": target, "module_id": namespace.module_id}
    found = await call("module", {"action": "retrieve", **ids})
    if not isinstance(found, dict) or canonical(str(found.get("id") or "")) != ids["module_id"]:
        raise UsageError("Module not found in project")
    adding = namespace.action == "add"
    before = await module_members(call, ids)
    pending = [uuid for uuid in tasks if (uuid in before) != adding]
    if pending:
        key = "add_ids" if adding else "remove_ids"
        await call("module", {"action": "manage_workitems", **ids, key: ",".join(pending)})
        after = await module_members(call, ids)
        if any((uuid in after) != adding for uuid in tasks):
            raise ReadbackError
    return {"module_id": ids["module_id"], "changed": len(pending), "tasks": tasks}


def validate_intake(namespace: argparse.Namespace) -> None:
    """Check Intake arguments that need no connection; the session checks the rest."""
    for option in ("ref", "of"):
        if getattr(namespace, option, None) is not None:
            task_reference(getattr(namespace, option))
    if namespace.action == "delete":
        require_destructive(namespace.destructive)
    if namespace.action == "add":
        from plane_toolchain.write_commands import task_body

        namespace.markdown = markdown_body(namespace)
        if namespace.markdown is None:
            raise UsageError("--md or --md-file is required")
        task_body(namespace.markdown)
        if not namespace.name.strip():
            raise UsageError("--name must not be empty")


def intake_session(call: Call, namespace: argparse.Namespace):
    from plane_toolchain.intake import IntakeSession

    if not hasattr(namespace, "intake_session"):
        namespace.intake_session = IntakeSession(
            call, root=getattr(namespace, "root", None), reader=reader(call, namespace)
        )
    return namespace.intake_session


async def intake_list(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await intake_session(call, namespace).list(
        project,
        status=namespace.status,
        per_page=namespace.per_page,
        cursor=namespace.cursor,
        complete=namespace.complete,
    )


async def intake_show(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await intake_session(call, namespace).show(project, namespace.ref)


async def intake_add(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await intake_session(call, namespace).add(
        project, namespace.name, namespace.priority, namespace.markdown, force=namespace.force
    )


async def intake_delete(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await intake_session(call, namespace).delete(
        project, namespace.ref, getattr(namespace, "destructive", None)
    )


async def intake_triage(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    session = intake_session(call, namespace)
    if namespace.action == "snooze":
        return await session.snooze(project, namespace.ref, namespace.until)
    if namespace.action == "duplicate":
        return await session.duplicate(project, namespace.ref, namespace.of)
    return await getattr(session, namespace.action)(project, namespace.ref)


def config_session(call: Call, namespace: argparse.Namespace):
    from plane_toolchain.config_writes import ConfigSession

    if not hasattr(namespace, "config_session"):
        namespace.config_session = ConfigSession(
            call, reader(call, namespace).resolver, root=getattr(namespace, "root", None)
        )
    return namespace.config_session


async def task_config_write(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    session = config_session(call, namespace)
    # The option --group is stored as state_group because the parser's own group is the verb group.
    fields = {
        key: getattr(namespace, option)
        for key, option in (
            ("name", "name"),
            ("color", "color"),
            ("group", "state_group"),
            ("description", "description"),
            ("parent", "parent"),
        )
        if hasattr(namespace, option)
    }
    destructive = getattr(namespace, "destructive", None)
    if namespace.action == "state_delete":
        return await session.state_delete(project, namespace.state, destructive)
    if namespace.action == "label_delete":
        return await session.label_delete(project, namespace.label, destructive)
    if namespace.action == "state_create":
        return await session.state_create(project, **fields)
    if namespace.action == "label_create":
        return await session.label_create(project, **fields)
    if namespace.action == "state_update":
        return await session.state_update(project, namespace.state, **fields)
    return await session.label_update(project, namespace.label, **fields)


PROJECT_FIELDS = ("name", "identifier", "description")
PROJECT_FEATURES = ("cycles", "modules", "views", "pages", "intakes")
PROJECT_READ = ("id", "name", "identifier", "description", "archived_at")


def validate_project(namespace: argparse.Namespace) -> None:
    """Check project arguments before any connection."""
    action = namespace.action
    if action == "archive":
        require_destructive(getattr(namespace, "destructive", None))
    if action in {"create", "update"}:
        for field in ("name", "identifier"):
            value = getattr(namespace, field, None)
            if value is not None and not value.strip():
                raise UsageError(f"{field} must not be empty")
    if action == "create" and (namespace.name is None or namespace.identifier is None):
        raise UsageError("create needs name and identifier")
    if action == "update":
        if namespace.identifier is not None:
            raise UsageError("identifier cannot be changed after creation")
        if namespace.name is None and namespace.description is None:
            raise UsageError("Nothing to update")
    if action == "update_features" and all(
        getattr(namespace, feature, None) is None for feature in PROJECT_FEATURES
    ):
        raise UsageError("Name at least one feature to turn on or off")


def project_sent(namespace: argparse.Namespace, names: tuple[str, ...]) -> dict:
    return {
        name: getattr(namespace, name)
        for name in names
        if getattr(namespace, name, None) is not None
    }


def project_holds(stored: Any, sent: dict) -> bool:
    if not isinstance(stored, dict):
        return False
    return all(
        str(stored.get(key) or "").strip() == str(value).strip()
        if isinstance(value, str)
        else stored.get(key) == value
        for key, value in sent.items()
    )


def lean_project(project: Any) -> dict:
    if not isinstance(project, dict):
        raise ReadbackError
    return {key: project[key] for key in PROJECT_READ if project.get(key) is not None}


async def project_write(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Create or update a project; a stored response that holds every value is the proof."""
    sent = project_sent(namespace, PROJECT_FIELDS)
    ids = {} if namespace.action == "create" else {"project_id": project}
    stored = await call("project", {"action": namespace.action, **ids, **sent})
    if (
        isinstance(stored, dict)
        and is_uuid(str(stored.get("id") or ""))
        and project_holds(stored, sent)
    ):
        return lean_project(stored)
    if not isinstance(stored, dict) or not is_uuid(str(stored.get("id") or "")):
        raise ReadbackError(
            "The project response has no project id, so the write cannot be read back by id"
        )
    found = await call("project", {"action": "retrieve", "project_id": stored["id"]})
    if not project_holds(found, sent):
        raise ReadbackError
    return lean_project(found)


async def project_archiving(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Archive or unarchive a project and check archived_at on the stored object."""
    archive = namespace.action == "archive"
    if archive:
        require_destructive(getattr(namespace, "destructive", None))
    stored = await call("project", {"action": namespace.action, "project_id": project})
    if not (isinstance(stored, dict) and "archived_at" in stored):
        try:
            stored = await call("project", {"action": "retrieve", "project_id": project})
        except (ClientRefused, AccessError) as error:
            # An archived project may be hidden from retrieve, so a refused read proves nothing.
            raise ReadbackError from error
    if not isinstance(stored, dict) or bool(stored.get("archived_at")) != archive:
        raise ReadbackError
    return {"project": project, "status": namespace.action + "d", **lean_project(stored)}


async def project_worklog_summary(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    return await call("project", {"action": "worklog_summary", "project_id": project})


async def project_update_features(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    """Change feature switches; the stored response or a get_features read must show them."""
    sent = project_sent(namespace, PROJECT_FEATURES)
    ids = {"project_id": project}
    stored = await call("project", {"action": "update_features", **ids, **sent})
    if not project_holds(stored, sent):
        stored = await call("project", {"action": "get_features", **ids})
        if not project_holds(stored, sent):
            raise ReadbackError
    return {"project": project, **{key: stored[key] for key in sent}}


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
