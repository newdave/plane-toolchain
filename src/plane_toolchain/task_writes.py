"""Handlers that create, update and repair tasks, or move them through their lifecycle."""

import argparse
from typing import Any
from plane_toolchain.ids import canonical, is_uuid
from plane_toolchain.write_outcome import (
    Call,
    ReadbackError,
    failed,
    read_back,
    same,
    settled_write,
    unconfirmed,
)
from plane_toolchain.command_support import (
    member_view,
    resolve_task,
    task_reference,
)
from plane_toolchain.errors import PartialUpdateError, UsageError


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
            raise UsageError(
                f"{LIFECYCLE_LABEL} belongs to task block and task unblock. Create the task "
                "without it, then call task block with ref, question and at least two options"
            )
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
    for value, instead in (
        (add, "call task block with ref, question and at least two options"),
        (remove, "call task unblock with ref"),
    ):
        if value is not None and not value.strip():
            raise UsageError("A label name must not be empty")
        if value is not None and value.strip().casefold() == LIFECYCLE_LABEL:
            raise UsageError(f"{LIFECYCLE_LABEL} belongs to task block and task unblock; {instead}")
    if add is not None and add == remove:
        raise UsageError("Add and remove name the same label")
    for value in (assign, unassign):
        if value is not None and not value.strip():
            raise UsageError("A member name must not be empty")
    if (
        assign is not None
        and unassign is not None
        and assign.strip().casefold() == unassign.strip().casefold()
    ):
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

    wanted = {"parent": target}
    fields = {**ids, "fields": "id,parent"}
    item = await call("workitem", {"action": "retrieve", **fields})
    if not isinstance(item, dict) or "parent" not in item:
        raise ReadbackError
    if unconfirmed(item, wanted):
        old = {"parent": identifier(item["parent"])}
        written = await settled_write(
            call, {"action": "update", **ids, "parent": target}, ids, old, wanted
        )
        item, missing = await read_back(call, "workitem", fields, written, wanted)
        if missing:
            raise ReadbackError
    return {"id": item.get("id") or ids["workitem_id"], "parent": target}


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
    written = None
    if wanted != current:
        key = "add_user_id" if assign is not None else "remove_user_id"
        written = await settled_write(
            call,
            {"action": "manage_assignee", **ids, key: member},
            ids,
            {"assignees": current},
            {"assignees": wanted},
        )
    item, missing = await read_back(
        call, "workitem", {**ids, "fields": "id,assignees"}, written, {"assignees": wanted}
    )
    if missing:
        raise ReadbackError
    return {"id": item.get("id"), "assignees": [member_view(v) for v in item["assignees"] or []]}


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
    written = None
    if wanted != labels(before):
        sent = {"add_label_id": add_id, "remove_label_id": remove_id}
        written = await settled_write(
            call,
            {"action": "manage_label", **ids, **{k: v for k, v in sent.items() if v}},
            ids,
            {"labels": labels(before)},
            {"labels": wanted},
        )
    item, missing = await read_back(
        call, "workitem", {**ids, "fields": "id,labels"}, written, {"labels": wanted}
    )
    if missing:
        raise ReadbackError
    return {"id": item.get("id") or ids["workitem_id"], "labels": item["labels"]}


async def task_update_combined(call: Call, namespace: argparse.Namespace, ids: dict) -> Any:
    """Apply field, label, assignee and parent changes together, then prove them in one read.

    Every name resolves before the first write, so an unknown name changes nothing. The
    writes go in a fixed order: one update for the fields and parent, one manage_label,
    then manage_assignee to assign and to unassign. A write is never retried; when one
    fails, PartialUpdateError names what was applied, what failed and what was not tried. A
    rate limit counts as an unknown outcome, because a hosted tool may make several requests.
    """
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
    sent = {f: v for f, v in fields.items() if not same(f, before[f], v)}
    if fields:
        # Only state and parent changes can be settled by reading them back.
        settle = (
            ({f: identifier(before[f]) for f in sent}, dict(sent))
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
            except Exception as error:
                raise PartialUpdateError(
                    applied, changes, failed(error), pending, cause=error
                ) from None
        applied.extend(changes)

    # Decision 0007: one read limited to the written fields decides unless the last answer holds
    # them all. Only the field update returns the task, so any other combination is read once.
    try:
        item, missing = await read_back(
            call, "workitem", {**ids, "fields": ",".join(["id", *read])}, written, wanted
        )
    except Exception as error:
        raise PartialUpdateError(applied, outcome="unreadable", cause=error) from None
    if not isinstance(item, dict) or any(field not in item for field in read):
        raise PartialUpdateError(applied, outcome="unreadable")
    if missing:
        raise PartialUpdateError(applied, unconfirmed=missing)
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
    from plane_toolchain.lifecycle import identifier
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
            {"state": identifier(before["state"])},
            {"state": sent["state"]},
        )
    else:
        written = await call("workitem", {"action": "update", **ids, **sent})

    item, missing = await read_back(
        call, "workitem", {**ids, "fields": ",".join(["id", *sent])}, written, sent
    )
    if missing:
        raise ReadbackError
    from plane_toolchain.markdown import result_markdown

    result = {"id": item.get("id") or workitem_id, **{f: item.get(f) for f in sent}}
    return result_markdown(result)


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
