"""Scenario scripts for the write benchmark: one facade script and one direct script per scenario.

Each scenario is an async function taking a ``Driver``. The same function holds the facade path
(``d.profile == "facade"``) and the direct hosted path for both agent profiles. The expert profile
sends sparse ``fields``, uses state and label UUIDs cached during setup and never re-reads after a
write. The typical profile sends no ``fields``, looks states up before every change and re-reads
the object after every write.
"""

from datetime import date

from plane_toolchain.connection import ToolError
from plane_toolchain.write_commands import markdown_html

FACADE, EXPERT, TYPICAL = "facade", "expert", "typical"

TASK_MD = """## Context

Benchmark task for the facade versus direct MCP token comparison. It is deleted after the run.

## Scope

- Create a task through one access path.
- Edit one section, add a comment and change its state.

## Acceptance

- Every write returns a stored object.
- The benchmark records request and response sizes for each call.
"""
OLD_SCOPE = "- Create a task through one access path.\n- Edit one section, add a comment and change its state.\n"
SCOPE_MD = "- Create a task through one access path.\n- Edit the Scope section with a replacement list.\n- Add a comment and move the task to a started state.\n"
COMMENT_MD = "Benchmark comment: the **Scope** section was replaced and the task is moving on."
PAGE_MD = """## Purpose

Benchmark Page for the facade versus direct MCP token comparison.

## Method

- Create the Page through one access path.
- Replace the Findings section.

## Findings

Not measured yet.
"""
FINDINGS_MD = "- The facade accepts Markdown and patches one section.\n- The direct path sends the whole body as HTML.\n"
EVIDENCE_MD = "Evidence: the benchmark checks passed and the change is merged.\n\n- Tests: passed.\n- Review: done."
MODULE_DESCRIPTION = "Benchmark module for the facade versus direct MCP token comparison."
MODULE_DESCRIPTION_EDITED = "Benchmark module, description edited during the comparison run."
INVALID_PQL = "this is ((not valid"
LIST_PQL = 'priority = "low"'
BLOCK_QUESTION = "Which option should the benchmark take?"
BLOCK_OPTIONS = ["Option A", "Option B"]


def large_page_markdown(sections: int = 12) -> str:
    """A Page of roughly six kilobytes whose last section is Findings."""
    paragraph = (
        "This paragraph stands in for planning prose that a real Page carries: context, "
        "constraints, decisions taken and open questions, written in plain sentences so that "
        "the body has a realistic size when a whole-body update is sent."
    )
    parts = [
        f"## Section {n:02d}\n\n{paragraph}\n\n- First point of section {n}.\n- Second point of section {n}.\n"
        for n in range(sections)
    ]
    return "\n".join(parts) + "\n## Findings\n\nNot measured yet.\n"


def rows_of(result):
    return result["results"] if isinstance(result, dict) and "results" in result else result


def pick(rows, group):
    return next(row for row in rows_of(rows) if row.get("group") == group)


def swapped(markdown: str, old: str, new: str) -> str:
    return markdown.replace(old, new)


async def reread(d, tool, key, identity, **extra):
    """The typical profile re-reads an object in full after every write."""
    if d.profile == TYPICAL:
        await d.call(tool, d.hosted_args(tool, "retrieve", **{key: identity}, **extra))


async def state_id(d, group):
    """Cached UUID for expert and facade runs; a lookup before every change for the typical one."""
    if d.profile != TYPICAL:
        return d.ctx["states"][group]
    rows = await d.call(
        "state", d.hosted_args("state", "list"), need=lambda r: (pick(r, group)["id"],)
    )
    return pick(rows, group)["id"]


async def lookup_task(d):
    """The typical profile reads the task before changing it; the others rely on what they know."""
    if d.profile == TYPICAL:
        await d.call("workitem", d.hosted_args("workitem", "retrieve", workitem_id=d.ctx["task"]))


async def update_task(d, **changes):
    task = d.ctx["task"]
    await d.call(
        "workitem", d.hosted_args("workitem", "update", workitem_id=task, **changes), write=True
    )
    await reread(d, "workitem", "workitem_id", task)


async def sc_task_create(d):
    name = d.name("task")
    if d.facade:
        created = await d.call(
            "task",
            d.verb("create", name=name, priority="low", markdown=TASK_MD),
            write=True,
            need=lambda r: (r["id"],),
        )
    else:
        created = await d.call(
            "workitem",
            d.hosted_args(
                "workitem",
                "create",
                name=name,
                priority="low",
                description_html=markdown_html(TASK_MD),
            ),
            write=True,
            need=lambda r: (r["id"],),
        )
    d.created("task", created["id"])
    d.ctx["task"] = created["id"]
    await reread(d, "workitem", "workitem_id", created["id"])


async def sc_task_edit(d):
    task = d.ctx["task"]
    if d.facade:
        await d.call(
            "task", d.verb("update", ref=task, section="Scope", markdown=SCOPE_MD), write=True
        )
        return
    await d.call(
        "workitem",
        d.hosted_args("workitem", "retrieve", workitem_id=task, fields="description_html"),
        need=("Create a task through one access path.",),
    )
    new_html = markdown_html(swapped(TASK_MD, OLD_SCOPE, SCOPE_MD))
    await update_task(d, description_html=new_html)


async def sc_task_comment(d):
    task = d.ctx["task"]
    if d.facade:
        await d.call("comment", d.verb("add", ref=task, body=COMMENT_MD), write=True)
        return
    await d.call(
        "workitem_comment",
        d.hosted_args(
            "workitem_comment", "create", workitem_id=task, comment_html=markdown_html(COMMENT_MD)
        ),
        write=True,
    )
    if d.profile == TYPICAL:
        await d.call(
            "workitem_comment", d.hosted_args("workitem_comment", "list", workitem_id=task)
        )


async def sc_task_status(d):
    """The facade's own verb against a plain hosted state update."""
    if d.facade:
        await d.call("task", d.verb("start", ref=d.ctx["task"]), write=True)
        return
    with d.batch():
        await lookup_task(d)
        state = await state_id(d, "started")
    await update_task(d, state=state)


async def sc_task_state_update(d):
    """Like for like: a state update through both paths."""
    group = d.ctx["alternate_group"]
    if d.facade:
        await d.call(
            "task", d.verb("update", ref=d.ctx["task"], state=d.ctx["states"][group]), write=True
        )
        return
    with d.batch():
        await lookup_task(d)
        state = await state_id(d, group)
    await update_task(d, state=state)


async def sc_task_show(d):
    task = d.ctx["task"]
    if d.facade:
        await d.call("task", d.verb("show", ref=task))
    elif d.profile == EXPERT:
        await d.call(
            "workitem",
            d.hosted_args(
                "workitem", "retrieve", workitem_id=task, fields="id,name,state,priority"
            ),
        )
    else:
        await d.call("workitem", d.hosted_args("workitem", "retrieve", workitem_id=task))


async def sc_task_list_pql(d):
    if d.facade:
        await d.call("task", d.verb("list", pql=LIST_PQL, fields="id,name", per_page=10))
    else:
        await d.call(
            "workitem",
            d.hosted_args("workitem", "list", pql=LIST_PQL, fields="id,name", per_page=10),
        )


async def sc_task_count(d):
    if d.facade:
        await d.call("task", d.verb("count", group_by="state_id"))
    else:
        await d.call("workitem", d.hosted_args("workitem", "count", group_by="state_id"))


async def sc_task_start(d):
    task = d.ctx["task"]
    if d.facade:
        await d.call("task", d.verb("start", ref=task), write=True)
        return
    with d.batch():
        await lookup_task(d)
        state = await state_id(d, "started")
    await update_task(d, state=state, start_date=date.today().isoformat())


async def sc_task_pause(d):
    task = d.ctx["task"]
    if d.facade:
        await d.call(
            "task",
            d.verb(
                "pause",
                ref=task,
                done="Benchmark step",
                remaining="Next step",
                next_step="Continue",
            ),
            write=True,
        )
        return
    await lookup_task(d)
    html = "<ul><li><strong>Done:</strong> Benchmark step</li><li><strong>Remaining:</strong> Next step</li><li><strong>Next:</strong> Continue</li></ul>"
    state = await state_id(d, "backlog")
    if d.profile == TYPICAL:
        await d.call(
            "workitem_comment", d.hosted_args("workitem_comment", "list", workitem_id=task)
        )
    await d.call(
        "workitem_comment",
        d.hosted_args("workitem_comment", "create", workitem_id=task, comment_html=html),
        write=True,
    )
    await update_task(d, state=state)


async def label_id(d):
    if d.profile != TYPICAL:
        return d.ctx["label"]
    rows = await d.call(
        "label",
        d.hosted_args("label", "list"),
        need=lambda r: (next(x for x in rows_of(r) if x["name"] == "awaiting-decision")["id"],),
    )
    return next(x for x in rows_of(rows) if x["name"] == "awaiting-decision")["id"]


async def sc_task_block(d):
    task = d.ctx["task"]
    if d.facade:
        await d.call(
            "task",
            d.verb("block", ref=task, question=BLOCK_QUESTION, options=BLOCK_OPTIONS),
            write=True,
        )
        return
    await lookup_task(d)
    label, state = await label_id(d), await state_id(d, "backlog")
    html = (
        "<p><strong>"
        + BLOCK_QUESTION
        + "</strong></p><ul>"
        + "".join(f"<li>{o}</li>" for o in BLOCK_OPTIONS)
        + "</ul>"
    )
    await d.call(
        "workitem_comment",
        d.hosted_args("workitem_comment", "create", workitem_id=task, comment_html=html),
        write=True,
    )
    await d.call(
        "workitem",
        d.hosted_args("workitem", "manage_label", workitem_id=task, add_label_id=label),
        write=True,
    )
    await update_task(d, state=state)


async def sc_task_unblock(d):
    task = d.ctx["task"]
    if d.facade:
        await d.call("task", d.verb("unblock", ref=task), write=True)
        return
    await lookup_task(d)
    label = await label_id(d)
    await d.call(
        "workitem",
        d.hosted_args("workitem", "manage_label", workitem_id=task, remove_label_id=label),
        write=True,
    )
    await reread(d, "workitem", "workitem_id", task)


async def sc_task_finish(d):
    task = d.ctx["task"]
    if d.facade:
        await d.call("task", d.verb("finish", ref=task, done=True), write=True)
        return
    with d.batch():
        await lookup_task(d)
        state = await state_id(d, "completed")
    await update_task(d, target_date=date.today().isoformat(), state=state)


async def sc_relation_add(d):
    task, other = d.ctx["task"], d.ctx["task2"]
    if d.facade:
        await d.call(
            "relation", d.verb("add", ref=task, others=[other], type="blocked_by"), write=True
        )
        return
    if d.profile == TYPICAL:
        await d.call("workitem", d.hosted_args("workitem", "retrieve", workitem_id=other))
    await d.call(
        "workitem_relation",
        d.hosted_args(
            "workitem_relation",
            "create",
            workitem_id=task,
            workitem_ids=[other],
            relation_type="blocked_by",
        ),
        write=True,
    )
    if d.profile == TYPICAL:
        await d.call(
            "workitem_relation", d.hosted_args("workitem_relation", "list", workitem_id=task)
        )


async def create_page(d, name, markdown):
    if d.facade:
        created = await d.call(
            "page",
            d.verb("create", name=name, body=markdown),
            write=True,
            need=lambda r: (r["id"],),
        )
    else:
        created = await d.call(
            "page",
            d.hosted_args(
                "page", "create", name=name, access=1, description_html=markdown_html(markdown)
            ),
            write=True,
            need=lambda r: (r["id"],),
        )
    d.created("page", created["id"])
    return created["id"]


async def sc_page_create(d):
    page = await create_page(d, d.name("page"), PAGE_MD)
    d.ctx["page"] = page
    await reread(d, "page", "page_id", page)


async def edit_page(d, page, markdown):
    if d.facade:
        await d.call(
            "page",
            d.verb("patch", page_id=page, section="Findings", markdown=FINDINGS_MD),
            write=True,
        )
        return
    await d.call("page", d.hosted_args("page", "retrieve", page_id=page), need=("Findings",))
    new_html = markdown_html(swapped(markdown, "Not measured yet.\n", FINDINGS_MD))
    await d.call(
        "page", d.hosted_args("page", "update", page_id=page, description_html=new_html), write=True
    )
    await reread(d, "page", "page_id", page)


async def sc_page_edit(d):
    await edit_page(d, d.ctx["page"], PAGE_MD)


async def sc_page_edit_large(d):
    await edit_page(d, d.ctx["bigpage"], large_page_markdown())


async def sc_module_create(d):
    name = d.name("module")
    if d.facade:
        created = await d.call(
            "module",
            d.verb("create", name=name, description=MODULE_DESCRIPTION, status="planned"),
            write=True,
            need=lambda r: (r["id"],),
        )
    else:
        created = await d.call(
            "module",
            d.hosted_args(
                "module", "create", name=name, description=MODULE_DESCRIPTION, status="planned"
            ),
            write=True,
            need=lambda r: (r["id"],),
        )
    d.created("module", created["id"])
    d.ctx["module"] = created["id"]
    await reread(d, "module", "module_id", created["id"])


async def module_change(d, **changes):
    module = d.ctx["module"]
    if d.facade:
        await d.call("module", d.verb("update", module_id=module, **changes), write=True)
        return
    if d.profile == TYPICAL:
        await d.call("module", d.hosted_args("module", "retrieve", module_id=module))
    await d.call(
        "module", d.hosted_args("module", "update", module_id=module, **changes), write=True
    )
    await reread(d, "module", "module_id", module)


async def sc_module_edit(d):
    await module_change(d, description=MODULE_DESCRIPTION_EDITED)


async def sc_module_status(d):
    await module_change(d, status="in-progress")


async def sc_module_add_task(d):
    module, task = d.ctx["module"], d.ctx["task"]
    if d.facade:
        await d.call("module", d.verb("add", module_id=module, tasks=[task]), write=True)
        return
    await d.call(
        "module",
        d.hosted_args("module", "manage_workitems", module_id=module, add_ids=task),
        write=True,
    )
    if d.profile == TYPICAL:
        await d.call("module", d.hosted_args("module", "list_workitems", module_id=module))


async def sc_invalid_pql(d):
    """An invalid query is an expected error; its size is what the scenario measures."""
    if d.facade:
        await d.call(
            "task",
            d.verb("list", pql=INVALID_PQL, fields="id,name", per_page=10),
            expect_error=True,
        )
    else:
        await d.call(
            "workitem",
            d.hosted_args("workitem", "list", pql=INVALID_PQL, fields="id,name", per_page=10),
            expect_error=True,
        )


# ----- the verbs added after the first benchmark, each run cold and then warm -----


async def prepared_attachment(d):
    """Unmeasured: attach the large Page to the task once, so the attached read has a result."""
    if d.ctx.get("attached"):
        return
    with d.prepare():
        if d.facade:
            await d.call(
                "page", d.verb("link", page_id=d.ctx["bigpage"], task=d.ctx["task"]), write=True
            )
        else:
            await d.call(
                "page",
                d.hosted_args(
                    "page",
                    "attach_to_workitem",
                    workitem_id=d.ctx["task"],
                    page_id=d.ctx["bigpage"],
                ),
                write=True,
            )
    d.ctx["attached"] = True


async def sc_search(d):
    query = d.run_id
    if d.facade:
        await d.call("task", d.verb("search", query=query))
    else:
        await d.call("workitem", {"action": "search", "query": query})


async def sc_module_tasks(d):
    module = d.ctx["module"]
    if d.facade:
        await d.call("module", d.verb("tasks", module_id=module))
    elif d.profile == EXPERT:
        await d.call(
            "module",
            d.hosted_args(
                "module",
                "list_workitems",
                module_id=module,
                fields="id,name,state",
                expand="state",
                per_page=100,
            ),
        )
    else:
        await d.call("module", d.hosted_args("module", "list_workitems", module_id=module))


async def sc_projects(d):
    if d.facade:
        await d.call("task", d.verb("projects"))
    else:
        await d.call("project", {"action": "list"})


async def sc_states(d):
    if d.facade:
        await d.call("task", d.verb("states"))
    else:
        await d.call("state", d.hosted_args("state", "list"))


async def sc_labels(d):
    if d.facade:
        await d.call("task", d.verb("labels"))
    else:
        await d.call("label", d.hosted_args("label", "list"))


async def sc_members(d):
    if d.facade:
        await d.call("task", d.verb("members"))
    else:
        await d.call("member", d.hosted_args("member", "list_project"))


async def sc_task_me(d):
    if d.facade:
        await d.call("task", d.verb("me"))
    else:
        await d.call("member", {"action": "me"})


async def sc_parent(d):
    """Create a child with a parent, clear the parent, then set it again."""
    parent, name = d.ctx["task2"], d.name("child task")
    if d.facade:
        created = await d.call(
            "task",
            d.verb("create", name=name, priority="low", markdown=TASK_MD, parent=parent),
            write=True,
            need=lambda r: (r["id"],),
        )
    else:
        created = await d.call(
            "workitem",
            d.hosted_args(
                "workitem",
                "create",
                name=name,
                priority="low",
                description_html=markdown_html(TASK_MD),
                parent=parent,
            ),
            write=True,
            need=lambda r: (r["id"],),
        )
    child = created["id"]
    d.created("task", child)
    await reread(d, "workitem", "workitem_id", child)
    if d.facade:
        await d.call("task", d.verb("update", ref=child, clear_parent=True), write=True)
        await d.call("task", d.verb("update", ref=child, parent=parent), write=True)
        return
    for target in (None, parent):
        await d.call(
            "workitem",
            d.hosted_args("workitem", "update", workitem_id=child, parent=target),
            write=True,
        )
        await reread(d, "workitem", "workitem_id", child)


async def sc_state_name(d):
    """Move the task to a named state and back; the facade takes the names, direct calls UUIDs."""
    task = d.ctx["task"]
    for group in ("started", d.ctx["alternate_group"]):
        if d.facade:
            name = d.ctx["state_names"][group]
            await d.call("task", d.verb("update", ref=task, state=name), write=True)
            continue
        with d.batch():
            await lookup_task(d)
            state = await state_id(d, group)
        await update_task(d, state=state)


async def plain_label_id(d):
    """The id of the label the label_name scenarios add; the typical agent looks it up by name."""
    if d.profile != TYPICAL:
        return d.ctx["plain_label"]
    name = d.ctx["label_name"]
    rows = await d.call(
        "label",
        d.hosted_args("label", "list"),
        need=lambda r: (next(x for x in rows_of(r) if x["name"] == name)["id"],),
    )
    return next(x for x in rows_of(rows) if x["name"] == name)["id"]


async def sc_label_name(d):
    """Add an ordinary label by name and remove it again.

    The facade refuses awaiting-decision by name, because it belongs to task block and unblock,
    so setup picks another label and the scenarios are skipped when the project has none."""
    task = d.ctx["task"]
    if d.facade:
        name = d.ctx["label_name"]
        await d.call("task", d.verb("update", ref=task, add_label=name), write=True)
        await d.call("task", d.verb("update", ref=task, remove_label=name), write=True)
        return
    for key in ("add_label_id", "remove_label_id"):
        with d.batch():
            await lookup_task(d)
            label = await plain_label_id(d)
        await d.call(
            "workitem",
            d.hosted_args("workitem", "manage_label", workitem_id=task, **{key: label}),
            write=True,
        )
        await reread(d, "workitem", "workitem_id", task)


async def sc_assignee(d):
    """Assign the authenticated member to the task and unassign them again."""
    task = d.ctx["task"]
    if d.facade:
        await d.call("task", d.verb("update", ref=task, assign="me"), write=True)
        await d.call("task", d.verb("update", ref=task, unassign="me"), write=True)
        return
    for key in ("add_user_id", "remove_user_id"):
        member = d.ctx["me"]
        if d.profile == TYPICAL:
            with d.batch():
                await lookup_task(d)
                me = await d.call("member", {"action": "me"}, need=lambda r: (r["id"],))
            member = me["id"]
        await d.call(
            "workitem",
            d.hosted_args("workitem", "manage_assignee", workitem_id=task, **{key: member}),
            write=True,
        )
        await reread(d, "workitem", "workitem_id", task)


async def sc_page_attached(d):
    await prepared_attachment(d)
    task = d.ctx["task"]
    if d.facade:
        await d.call("page", d.verb("attached", task=task))
    else:
        await d.call("page", d.hosted_args("page", "list_workitem_pages", workitem_id=task))


# The combined facade arguments the workflow scenarios try first. A facade that refuses them gets
# the same work as separate calls, and the report says which form each run used.
COMBINED = {
    "create_setup": "task create with a label, an assignee and start",
    "finish_comment": "task finish with an evidence comment",
    "page_task": "page create linked to a task",
}


async def fresh_task(d):
    """An unmeasured task of its own for a workflow that must not reuse the shared one."""
    name = d.name("workflow task")
    with d.prepare():
        if d.facade:
            created = await d.call(
                "task", d.verb("create", name=name, priority="low", markdown=TASK_MD), write=True
            )
        else:
            created = await d.call(
                "workitem",
                d.hosted_args(
                    "workitem",
                    "create",
                    name=name,
                    priority="low",
                    description_html=markdown_html(TASK_MD),
                ),
                write=True,
            )
    d.created("task", created["id"])
    return created["id"]


async def sc_workflow_task_setup(d):
    """Create a task and set it up: a label, the assignee and a start."""
    name = d.name("workflow setup task")
    if d.facade:
        label = d.ctx["label_name"]
        created = await d.attempt(
            "create_setup",
            "task",
            d.verb(
                "create",
                name=name,
                priority="low",
                markdown=TASK_MD,
                labels=[label],
                assignees=["me"],
                start=True,
            ),
            write=True,
            need=lambda r: (r["id"],),
        )
        if created is not None:
            d.created("task", created["id"])
            return
        created = await d.call(
            "task",
            d.verb("create", name=name, priority="low", markdown=TASK_MD),
            write=True,
            need=lambda r: (r["id"],),
        )
        task = created["id"]
        d.created("task", task)
        await d.call("task", d.verb("update", ref=task, add_label=label, assign="me"), write=True)
        await d.call("task", d.verb("start", ref=task), write=True)
        return
    created = await d.call(
        "workitem",
        d.hosted_args(
            "workitem",
            "create",
            name=name,
            priority="low",
            description_html=markdown_html(TASK_MD),
        ),
        write=True,
        need=lambda r: (r["id"],),
    )
    task = created["id"]
    d.created("task", task)
    await reread(d, "workitem", "workitem_id", task)
    with d.batch():
        await lookup_task_of(d, task)
        label = await plain_label_id(d)
    await d.call(
        "workitem",
        d.hosted_args("workitem", "manage_label", workitem_id=task, add_label_id=label),
        write=True,
    )
    await reread(d, "workitem", "workitem_id", task)
    member = d.ctx["me"]
    if d.profile == TYPICAL:
        member = (await d.call("member", {"action": "me"}, need=lambda r: (r["id"],)))["id"]
    await d.call(
        "workitem",
        d.hosted_args("workitem", "manage_assignee", workitem_id=task, add_user_id=member),
        write=True,
    )
    await reread(d, "workitem", "workitem_id", task)
    with d.batch():
        await lookup_task_of(d, task)
        state = await state_id(d, "started")
    await d.call(
        "workitem",
        d.hosted_args(
            "workitem",
            "update",
            workitem_id=task,
            state=state,
            start_date=date.today().isoformat(),
        ),
        write=True,
    )
    await reread(d, "workitem", "workitem_id", task)


async def lookup_task_of(d, task):
    if d.profile == TYPICAL:
        await d.call("workitem", d.hosted_args("workitem", "retrieve", workitem_id=task))


async def sc_workflow_task_finish(d):
    """Finish a task with an evidence comment and check that it finished."""
    task = await fresh_task(d)
    if d.facade:
        result = await d.attempt(
            "finish_comment",
            "task",
            d.verb("finish", ref=task, done=True, comment=EVIDENCE_MD),
            write=True,
        )
        if result is None:
            await d.call("comment", d.verb("add", ref=task, body=EVIDENCE_MD), write=True)
            result = await d.call("task", d.verb("finish", ref=task, done=True), write=True)
        if not isinstance(result, dict):
            await d.call("task", d.verb("show", ref=task))
        return
    with d.batch():
        await lookup_task_of(d, task)
        state = await state_id(d, "completed")
    await d.call(
        "workitem_comment",
        d.hosted_args(
            "workitem_comment",
            "create",
            workitem_id=task,
            comment_html=markdown_html(EVIDENCE_MD),
        ),
        write=True,
    )
    await d.call(
        "workitem",
        d.hosted_args(
            "workitem",
            "update",
            workitem_id=task,
            target_date=date.today().isoformat(),
            state=state,
        ),
        write=True,
    )
    if d.profile == TYPICAL:
        await reread(d, "workitem", "workitem_id", task)
        await d.call(
            "workitem_comment", d.hosted_args("workitem_comment", "list", workitem_id=task)
        )
    else:
        await d.call(
            "workitem",
            d.hosted_args("workitem", "retrieve", workitem_id=task, fields="id,state,target_date"),
        )


async def sc_workflow_page_for_task(d):
    """Create a Page for a task: one combined call, or a create followed by a link."""
    task, name = d.ctx["task"], d.name("workflow page")
    if d.facade:
        created = await d.attempt(
            "page_task",
            "page",
            d.verb("create", name=name, body=PAGE_MD, task=task),
            write=True,
            need=lambda r: (r["id"],),
        )
        if created is not None:
            d.created("page", created["id"])
            return
        page = await create_page(d, name, PAGE_MD)
        await d.call("page", d.verb("link", page_id=page, task=task), write=True)
        return
    page = await create_page(d, name, PAGE_MD)
    await reread(d, "page", "page_id", page)
    await d.call(
        "page",
        d.hosted_args("page", "attach_to_workitem", workitem_id=task, page_id=page),
        write=True,
    )
    if d.profile == TYPICAL:
        await d.call("page", d.hosted_args("page", "list_workitem_pages", workitem_id=task))


# (verb, script, what it needs from an earlier scenario); each is run cold and then warm.
VERB_SCENARIOS = (
    ("search", sc_search, "task"),
    ("module_tasks", sc_module_tasks, "module"),
    ("projects", sc_projects, None),
    ("states", sc_states, None),
    ("labels", sc_labels, None),
    ("members", sc_members, None),
    ("task_me", sc_task_me, None),
    ("parent", sc_parent, ("task", "task2")),
    ("state_name", sc_state_name, "task"),
    ("label_name", sc_label_name, ("task", "label_name")),
    ("assignee", sc_assignee, ("task", "me")),
    ("page_attached", sc_page_attached, ("task", "bigpage")),
)


SCENARIOS = (
    ("task_create", sc_task_create),
    ("task_edit", sc_task_edit),
    ("task_comment", sc_task_comment),
    ("task_status", sc_task_status),
    ("task_state_update", sc_task_state_update),
    ("task_show", sc_task_show),
    ("task_list_pql", sc_task_list_pql),
    ("task_count", sc_task_count),
    ("task_start", sc_task_start),
    ("task_pause", sc_task_pause),
    ("task_block", sc_task_block),
    ("task_unblock", sc_task_unblock),
    ("task_finish", sc_task_finish),
    ("relation_add", sc_relation_add),
    ("page_create", sc_page_create),
    ("page_edit", sc_page_edit),
    ("page_edit_large", sc_page_edit_large),
    ("module_create", sc_module_create),
    ("module_edit", sc_module_edit),
    ("module_status", sc_module_status),
    ("module_add_task", sc_module_add_task),
    ("invalid_pql", sc_invalid_pql),
    ("workflow_task_setup", sc_workflow_task_setup),
    ("workflow_task_finish", sc_workflow_task_finish),
    ("workflow_page_for_task", sc_workflow_page_for_task),
)


def cold_then_warm(script):
    async def cold(d):
        await d.cold()
        await script(d)

    return cold, script


SCENARIOS += tuple(
    entry
    for verb, script, _ in VERB_SCENARIOS
    for entry in zip((f"{verb}_cold", f"{verb}_warm"), cold_then_warm(script), strict=True)
)
VERB_NAMES = tuple(verb for verb, _, _ in VERB_SCENARIOS)
# A warm scenario is only meaningful after its cold one, so it is skipped when that one failed.
WARM_AFTER = {f"{verb}_warm": f"{verb}_cold" for verb in VERB_NAMES}
SCENARIO_NAMES = tuple(name for name, _ in SCENARIOS)
# The scenarios that existed in the first, one-off benchmark.
EXISTING_WRITES = (
    "task_create",
    "task_edit",
    "task_comment",
    "task_status",
    "page_create",
    "page_edit",
    "module_create",
    "module_edit",
    "module_status",
)
# What each scenario needs created by an earlier one, so a failed create skips its dependants.
NEEDS = {
    "task_edit": "task",
    "task_comment": "task",
    "task_status": "task",
    "task_state_update": "task",
    "task_show": "task",
    "task_start": "task",
    "task_pause": "task",
    "task_block": "task",
    "task_unblock": "task",
    "task_finish": "task",
    "relation_add": "task",
    "module_add_task": "task",
    "workflow_task_setup": ("label_name", "me"),
    "workflow_page_for_task": "task",
    "page_edit": "page",
    "module_edit": "module",
    "module_status": "module",
    **{
        f"{verb}_{temperature}": needs
        for verb, _, needs in VERB_SCENARIOS
        if needs
        for temperature in ("cold", "warm")
    },
}


async def catalogue(d, tool):
    """A hosted list; the facade has no verb for it, so it goes through the raw tool."""
    if d.facade:
        arguments = {"action": "list", "tool": tool, "arguments": {"project_id": d.project}}
        return rows_of(await d.call("raw", arguments))
    return rows_of(await d.call(tool, d.hosted_args(tool, "list")))


async def setup(d):
    """One-off, unmeasured preparation: UUIDs the expert caches, a second task and a large Page."""
    states = await catalogue(d, "state")
    d.ctx["states"] = {row["group"]: row["id"] for row in states if row.get("group")}
    d.ctx["state_names"] = {row["group"]: row["name"] for row in states if row.get("group")}
    labels = await catalogue(d, "label")
    d.ctx["label"] = next(row["id"] for row in labels if row.get("name") == "awaiting-decision")
    plain = next((row for row in labels if row.get("name") != "awaiting-decision"), None)
    if plain is not None:
        d.ctx["plain_label"], d.ctx["label_name"] = plain["id"], plain["name"]
    name = d.name("related task")
    if d.facade:
        other = await d.call(
            "task", d.verb("create", name=name, priority="low", markdown=TASK_MD), write=True
        )
    else:
        other = await d.call(
            "workitem",
            d.hosted_args(
                "workitem",
                "create",
                name=name,
                priority="low",
                description_html=markdown_html(TASK_MD),
            ),
            write=True,
        )
    d.created("task", other["id"])
    d.ctx["task2"] = other["id"]
    d.ctx["bigpage"] = await create_page(d, d.name("large page"), large_page_markdown())
    await member_setup(d)


async def member_setup(d):
    """The authenticated member's id; without it the assignee scenarios are skipped."""
    try:
        if d.facade:
            me = await d.call("task", d.verb("me"), need=lambda r: (r["id"],))
        else:
            me = await d.call("member", {"action": "me"}, need=lambda r: (r["id"],))
    except ToolError:
        return
    d.ctx["me"] = me["id"]
