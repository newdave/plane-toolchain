"""Per-action help for the facade tools, served locally by each tool's `help` action.

The tool listing names only each tool's actions, so a client that loads every schema at the
start of a session pays for the names and not for every argument and rule. An agent asks for
the detail of the actions it uses with `help`, which makes no hosted call."""

from plane_toolchain.cli_commands import UsageError
from plane_toolchain.ids import COUNT_GROUPS

# Notes that hold for every action of a tool. They are returned with any help for that tool.
NOTES = {
    "task": (
        "Every action takes an optional project UUID; otherwise the configured project is used. "
        "ref is a task identifier such as ABC-12 or a UUID. Bodies are Markdown both ways."
    ),
    "page": (
        "Every action takes an optional project UUID. Bodies are Markdown both ways; never send "
        "or expect HTML."
    ),
    "comment": (
        "Every action takes an optional project UUID. Bodies are Markdown both ways; never send "
        "or expect HTML."
    ),
    "relation": (
        "Every action takes an optional project UUID. ref and others are task identifiers or "
        "UUIDs. type is blocking, blocked_by (the default), start_before, start_after, "
        "finish_before or finish_after, from the first task's point of view."
    ),
    "project": (
        "Every action takes an optional project UUID; otherwise the configured project is used. "
        "create makes a new project and ignores it."
    ),
    "module": (
        "Every action takes an optional project UUID. status is backlog, planned, in-progress, "
        "paused, completed or cancelled. Dates are YYYY-MM-DD; lead and members are member "
        "UUIDs."
    ),
    "intake": (
        "Every action takes an optional project UUID. ref and of are task identifiers or UUIDs "
        "of this project. accept, decline, snooze, duplicate and delete are refused unless the "
        "owner set PLANE_AGENT_CONFIG_WRITES=true in config/local.env."
    ),
}

LIFECYCLE = (
    " Lifecycle verbs accept if_unchanged_since and return the confirmed fields; no read is "
    "needed after them."
)
COMMENT = (
    " The optional Markdown comment is posted once after the change is verified; the result "
    "adds comment_id, or comment_error when only the comment failed (do not repeat the change)."
)
CONFIG = (
    " Changes shared configuration, so it is refused unless the owner set "
    "PLANE_AGENT_CONFIG_WRITES=true in config/local.env. color is #RRGGBB; group is backlog, "
    "unstarted, started, completed or cancelled."
)
ON_REQUEST = " Only on the owner's request."

HELP = {
    ("task", "show"): (
        "show(ref, fields?, section?). ref may be a list of up to 10 refs, which returns "
        '{"tasks":[{"ref",...fields or "error"}]}. fields may name description for the Markdown '
        "body; section returns one section of it."
        " fields is a comma-separated string or a list of strings."
    ),
    ("task", "list"): (
        "list(fields?, pql?, per_page?, cursor?, complete?). Without complete true the result "
        "is one page: results, total_count, and next_cursor only when another page exists; with "
        "complete true it is a plain list of rows."
        " fields is a comma-separated string or a list of strings."
    ),
    ("task", "count"): (
        "count(pql?, group_by?). group_by is one of: " + ", ".join(COUNT_GROUPS) + ". state means "
        "state_id."
    ),
    ("task", "search"): "search(query) finds task names in the project.",
    ("task", "projects"): "projects() lists the workspace's projects.",
    ("task", "states"): "states() lists the project's states.",
    ("task", "labels"): "labels() lists the project's labels.",
    ("task", "state_show"): (
        "state_show(state) returns one state by name or UUID: id, name, group, color and "
        "description where set."
    ),
    ("task", "label_show"): (
        "label_show(label) returns one label by exact name or UUID: id, name, color, description "
        "and parent where set."
    ),
    ("task", "label_tasks"): (
        "label_tasks(label, fields?, per_page?, cursor?, complete?) lists the tasks that carry "
        "one label, found by exact name or UUID, in the same shape as list."
        " fields is a comma-separated string or a list of strings."
    ),
    ("task", "archived"): (
        "archived(fields?, per_page?, cursor?, pql?, complete?) lists the archived tasks in the "
        "same shape as list, with archived_at by default."
        " fields is a comma-separated string or a list of strings."
    ),
    ("task", "unarchive"): (
        "unarchive(ref) restores an archived task, found by identifier or UUID, and checks it "
        "left the archived list. A task that is not archived is reported unchanged."
    ),
    ("task", "members"): "members() lists the project's members.",
    ("task", "types"): (
        "types() lists the project's work item types as id, name, description and is_active. "
        "A project that uses no custom types returns an empty list."
    ),
    ("task", "history"): (
        "history(ref, per_page?, cursor?, complete?) lists one task's change history, oldest first. "
        "Each row has id, created_at, actor (a display name), verb, field, old_value, new_value and "
        "comment, a short summary such as updated the state to. Without complete true the result is "
        "results, total_count, and next_cursor only when another page exists; with complete true it "
        "is a plain list of rows."
    ),
    ("task", "pql"): (
        "pql(detail?) returns the hosted PQL syntax reference as detail and reference. detail is "
        "brief, the default compact field and operator list, or full, which adds functions, common "
        "mistakes and worked examples. Read it before composing a pql filter for list or count."
    ),
    ("task", "me"): "me() returns the member that the API key belongs to.",
    ("task", "create"): (
        "create(name, priority, markdown, module?, dependencies?, parent?, state?, labels?, "
        "assignees?, start?). priority is urgent, high, medium or low. labels and assignees are "
        "lists of names; state is a name; dependencies are tasks that block the new one. start "
        "true applies the start rules and excludes state. awaiting-decision is refused as a "
        "label."
    ),
    ("task", "update"): (
        "update(ref, then any of name, state, priority, add_label, remove_label, assign, "
        "unassign, parent or clear_parent true in one call; or section and markdown to replace "
        "one description section)."
    ),
    ("task", "repair"): (
        "repair(ref) removes empty list items and whitespace between blocks. repair(all or "
        "every_project, apply?) finds them in the project or workspace and repairs only with "
        "apply true."
    ),
    ("task", "archive"): "archive(ref, destructive true)." + ON_REQUEST,
    ("task", "delete"): "delete(ref, destructive true)." + ON_REQUEST,
    ("task", "start"): "start(ref, comment?, if_unchanged_since?)." + COMMENT + LIFECYCLE,
    ("task", "pause"): (
        "pause(ref, done, remaining, next_step, if_unchanged_since?) records progress and moves "
        "the task out of In Progress." + LIFECYCLE
    ),
    ("task", "block"): (
        "block(ref, question, options, keep_active?, if_unchanged_since?) posts the question and "
        "options, adds awaiting-decision and pauses the task unless keep_active is true."
        + LIFECYCLE
    ),
    ("task", "unblock"): "unblock(ref, comment?, if_unchanged_since?)." + COMMENT + LIFECYCLE,
    ("task", "finish"): (
        "finish(ref, done?, release?, comment?, if_unchanged_since?) links the next release's "
        "task, which it never starts. done is true or false, as a boolean or a string."
        + COMMENT
        + LIFECYCLE
    ),
    ("task", "state_create"): "state_create(name, color, group, description?)." + CONFIG,
    ("task", "state_update"): (
        "state_update(state, any of name, color, group, description)." + CONFIG
    ),
    ("task", "state_delete"): ("state_delete(state, destructive true)." + ON_REQUEST + CONFIG),
    ("task", "label_create"): ("label_create(name, color?, description?, parent?)." + CONFIG),
    ("task", "label_update"): (
        "label_update(label, any of name, color, description, parent)." + CONFIG
    ),
    ("task", "label_delete"): ("label_delete(label, destructive true)." + ON_REQUEST + CONFIG),
    ("page", "list"): "list() lists the project's Pages.",
    ("page", "show"): "show(page_id, section?).",
    ("page", "create"): (
        "create(name, body, parent_id?, access?, task?). task attaches the new Page to that "
        "task in the same call."
    ),
    ("page", "patch"): (
        "patch(page_id, body, section? or append_section?) replaces one section, or appends "
        "a new one, and keeps the rest of the body."
    ),
    ("page", "link"): "link(page_id, task) attaches a Page to a task.",
    ("page", "attached"): "attached(task) lists the Pages attached to a task.",
    ("page", "archive"): "archive(page_id, destructive true)." + ON_REQUEST,
    ("page", "delete"): "delete(page_id, destructive true)." + ON_REQUEST,
    ("page", "unlink"): "unlink(page_id, task, destructive true)." + ON_REQUEST,
    ("comment", "list"): (
        "list(ref, per_page?, cursor?, complete?). Each row has id, comment (Markdown), created_at and "
        "author, where author is the commenter's display name. Without complete true the result is "
        "results, total_count, and next_cursor only when another page exists; with complete true it "
        "is a plain list of rows."
    ),
    ("comment", "show"): (
        "show(ref, comment_id) returns one comment as id, comment (Markdown), created_at and "
        "author. A comment that belongs to another task is reported as not found on this task."
    ),
    ("comment", "add"): "add(ref, body).",
    ("comment", "update"): (
        "update(ref, comment_id, body) replaces the comment with the Markdown body, which is "
        "refused when it is HTML, and returns id and updated_at after checking the stored body."
    ),
    ("comment", "delete"): "delete(ref, comment_id, destructive true)." + ON_REQUEST,
    ("relation", "list"): "list(ref).",
    ("relation", "add"): "add(ref, others, type?).",
    ("relation", "delete"): "delete(ref, others, type?, destructive true)." + ON_REQUEST,
    ("relation", "plan"): (
        "plan(pairs, apply?). pairs contain blocked and blocker task identifiers; the plan is "
        "applied only with apply true."
    ),
    ("project", "create"): (
        "create(name, identifier, description?). identifier is the short key, such as ABC, and "
        "cannot be changed later. Returns id, name, identifier and description." + CONFIG
    ),
    ("project", "update"): (
        "update(name?, description?); name one at least. Returns the stored project." + CONFIG
    ),
    ("project", "archive"): "archive(destructive true). Returns archived_at." + ON_REQUEST,
    ("project", "unarchive"): "unarchive(). Returns the project with archived_at cleared." + CONFIG,
    ("project", "worklog_summary"): "worklog_summary(). Returns the project's logged time totals.",
    ("project", "list"): (
        "list(). Lists the workspace's projects as id, identifier and name, the same as task "
        "projects."
    ),
    ("project", "show"): (
        "show(). Returns the project's id with its name, identifier, description and archived_at "
        "where they hold a value. Pass project to show another project."
    ),
    ("project", "features"): (
        "features(). Returns the project and each feature switch as true or false: cycles, "
        "modules, views, pages and intakes, and any other switch the project reports."
    ),
    ("project", "members"): (
        "members(). Lists the project's members as id, name and role, without email addresses; "
        "the same list as task members."
    ),
    ("project", "update_features"): (
        "update_features(cycles?, modules?, views?, pages?, intakes?); each is true or false and "
        "you name at least one. Returns the stored values." + CONFIG
    ),
    ("module", "list"): (
        "list(archived?) lists the open modules, or the archived ones with archived true."
    ),
    ("module", "show"): "show(module_id).",
    ("module", "tasks"): (
        "tasks(module_id, fields?, per_page?, cursor?, complete?). fields is a comma-separated "
        "string or a list of strings. Without complete true the result is results, total_count, and "
        "next_cursor only when another page exists; with complete true it is a plain list of rows."
    ),
    ("module", "create"): (
        "create(name, description?, status?, start_date?, target_date?, lead?, members?)."
    ),
    ("module", "update"): (
        "update(module_id, any of name, description, status, start_date, target_date, lead, "
        "members)."
    ),
    ("module", "add"): "add(module_id, tasks).",
    ("module", "remove"): "remove(module_id, tasks).",
    ("module", "archive"): "archive(module_id, destructive true)." + ON_REQUEST,
    ("module", "unarchive"): (
        "unarchive(module_id) restores an archived module and checks it left the archived list. "
        "It needs the owner's switch."
    ),
    ("module", "delete"): "delete(module_id, destructive true)." + ON_REQUEST,
    ("intake", "list"): (
        "list(status?, per_page?, cursor?, complete?) gives lean rows with status words. status "
        "is pending, declined, snoozed, accepted or duplicate. Without complete true the result is "
        "results, total_count, and next_cursor only when another page exists; with complete true it "
        "is a plain list of rows."
    ),
    ("intake", "show"): "show(ref) gives the Markdown body.",
    ("intake", "add"): (
        "add(name, priority, markdown, force?) checks tasks and pending items for duplicates "
        "first; force true adds it anyway."
    ),
    ("intake", "accept"): "accept(ref).",
    ("intake", "decline"): "decline(ref).",
    ("intake", "snooze"): "snooze(ref, until YYYY-MM-DD).",
    ("intake", "duplicate"): "duplicate(ref, of).",
    ("intake", "delete"): "delete(ref, destructive true)." + ON_REQUEST,
}

RAW = (
    "raw(tool, action, arguments, project?, destructive?, full?) runs one hosted action that has "
    "no verb. Use read for a hosted tool without action. Pass only that action's supported "
    "arguments; sparse read fields are required where supported. project_id defaults to the "
    "configured project (or the one project names) when the hosted action documents it, and an "
    "explicit project_id must be that same project. Bodies are Markdown both ways: write "
    "Markdown in any `*_html` argument, which the facade converts and refuses when it already "
    "is HTML, and read `description` and `comment` in place of `description_html` and "
    "`comment_html`, with the stripped, binary and JSON body copies left out. Archive, delete "
    "and remove actions need destructive true, only on the owner's request. A create or update "
    "whose hosted tool also documents a retrieve is verified from its response or one sparse "
    "retrieve and returns the id and the confirmed fields; a mismatch is a read-back error, so "
    "do not read back afterwards. Page create and "
    "update results are trimmed to id, name, access, updated_at, body_length and body_sha256, "
    "and a failed PQL query returns its error with a short hint; pass full true to keep every "
    "other hosted field, including the body copies and a Page write's body check, unchanged."
)


def actions(tool):
    return [action for group, action in HELP if group == tool]


def help_text(tool, action=None):
    """The help for one action of a tool, or for all of them when action is None."""
    if tool == "raw":
        return RAW
    if action is not None and not isinstance(action, str):
        raise UsageError("help takes action as a string")
    if action is None:
        lines = [HELP[(tool, name)] for name in actions(tool)]
    elif (tool, action) in HELP:
        lines = [HELP[(tool, action)]]
    else:
        raise UsageError(f"Unknown {tool} action; actions are " + ", ".join(actions(tool)))
    return "\n".join([NOTES[tool], *lines])
