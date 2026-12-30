"""Task lifecycle transitions shared by the CLI and facade."""

import hashlib
from datetime import date
from html import escape

from plane_toolchain import relation_plan
from plane_toolchain.connection import cause_of
from plane_toolchain.command_support import body_text, task_reference
from plane_toolchain.errors import UsageError
from plane_toolchain.write_outcome import ReadbackError, with_identity
from plane_toolchain.connection import paginated
from plane_toolchain.ids import canonical, is_uuid
from plane_toolchain.names import NameResolver


class ConflictError(Exception):
    """The caller's snapshot differs from the current task or Page body."""

    def __str__(self):
        return str(self.args[0]) if self.args else "task changed since your read; read it again"


def today() -> str:
    return date.today().isoformat()


def identifier(value):
    return value.get("id") if isinstance(value, dict) else value


def labels(item):
    return {identifier(value) for value in item.get("labels") or []}


def normal(field, value):
    """Reduce a stored or requested field to a comparable form."""
    if field == "labels":
        return {identifier(item) for item in value}
    if field in ("start_date", "target_date"):
        return str(value)[:10]
    return identifier(value)


def summary(result: dict) -> str:
    """Render a lifecycle result as the one plain line the CLI prints."""
    line = _outcome_line(result)
    if result.get("comment_error"):
        return f"{line}; the comment was not posted ({result['comment_error']}), do not repeat the change"
    if result.get("comment_id"):
        return f"{line}; comment {result['comment_id']}"
    return line


def _outcome_line(result: dict) -> str:
    task, outcome = result["task"], result["outcome"]
    if outcome == "started":
        return f"{task} started, start_date {result['start_date']}"
    if outcome == "finished":
        previous = result.get("previous_target_date")
        suffix = f", previous target_date {previous}" if previous else ""
        return f"{task} finished, target_date {result['target_date']}{suffix}"
    return f"{task} {outcome}"


class LifecycleSession:
    """One hosted session, with project state and label catalogues remembered."""

    def __init__(self, call, names=None):
        self.call = call
        self.names = names or NameResolver(call)

    async def state_for(self, project, name, group):
        return await self.names.state_for(project, name, group)

    async def label_id(self, project):
        return await self.names.label_id(project, "awaiting-decision")

    def state_view(self, project, state):
        """Name and group of a state from the session cache, or its id when not cached."""
        row = self.names.cached(project, "state", str(state))
        if row and row.get("name"):
            return {"name": row["name"], "group": row.get("group")}
        return {"id": state}

    @staticmethod
    def result(ref, ids, outcome, **fields):
        """The stored fields a lifecycle verb verified, ready for the facade to return."""
        return {"task": ref, "id": ids["workitem_id"], "outcome": outcome, **fields}

    async def current(self, project, ref, if_unchanged_since=None, explicit=None):
        task_reference(ref)
        arguments = {"fields": "id,project,state,start_date,target_date,labels,updated_at"}
        if is_uuid(ref):
            arguments.update(action="retrieve", project_id=project, workitem_id=canonical(ref))
        else:
            arguments.update(action="retrieve_by_identifier", workitem_identifier=ref.upper())
        item = await self.call("workitem", arguments)
        if not is_uuid(ref) and not item.get("project"):
            raise ReadbackError
        actual = identifier(item.get("project")) or project
        if explicit and (not item.get("project") or canonical(explicit) != canonical(actual)):
            raise UsageError("Task is not in the --project given")
        if if_unchanged_since is not None and item.get("updated_at") != if_unchanged_since:
            raise ConflictError
        workitem = canonical(ref) if is_uuid(ref) else item.get("id")
        if not workitem:
            raise ReadbackError
        return {"project_id": actual, "workitem_id": workitem}, item

    async def update(self, ids, changes):
        """Write the changes, then prove every changed field from the stored work item.

        The hosted update response may omit a field or hold null for it, so it is
        accepted only when each changed field is present and equal. Otherwise one
        retrieve limited to the changed fields decides. A differing value is an error.
        """
        result = await self.call("workitem", {"action": "update", **ids, **changes})
        verdict = self.compare(result, changes)
        if verdict is None:
            result = await self.call(
                "workitem", {"action": "retrieve", **ids, "fields": ",".join(changes)}
            )
            verdict = self.compare(result, changes)
        if verdict is not True:
            raise ReadbackError

    @staticmethod
    def compare(result, changes):
        """Return True when all fields match, False on a mismatch, None when unproven."""
        if not isinstance(result, dict):
            return None
        unproven = False
        for field, wanted in changes.items():
            if result.get(field) is None:
                unproven = True
            elif normal(field, result[field]) != normal(field, wanted):
                return False
        return None if unproven else True

    async def posted(self, ids, source, digest, html, reuse_existing=False):
        """Return the comment this transition already posted, or None.

        List rows carry no external identity, so only a comment with the same text is read. A read
        that does not show that comment raises, because "not posted" would post it again.
        """
        wanted = body_text(html)
        rows = await paginated(self.call, "workitem_comment", {"action": "list", **ids})
        for row in rows:
            if body_text(row.get("comment_html")) != wanted:
                continue
            comment = await with_identity(self.call, ids, row)
            if (
                not isinstance(comment, dict)
                or str(comment.get("id")) != str(row.get("id"))
                or comment.get("comment_html") is None
            ):
                raise ReadbackError
            if body_text(comment["comment_html"]) != wanted:
                continue
            if comment.get("external_source") == source and (
                reuse_existing or comment.get("external_id") == digest
            ):
                return comment
        return None

    async def comment(self, ids, action, html, snapshot, reuse_existing=False):
        # A snapshot identifies a new occurrence. A pending label or completed state
        # also lets retries reuse the comment after a partial transition.
        digest = hashlib.sha256(
            (ids["workitem_id"] + action + html + str(snapshot)).encode()
        ).hexdigest()
        source = f"plane-toolchain-lifecycle-{action}"
        existing = await self.posted(ids, source, digest, html, reuse_existing)
        if existing is not None:
            return False, existing.get("id")
        result = await self.call(
            "workitem_comment",
            {
                "action": "create",
                **ids,
                "comment_html": html,
                "external_source": source,
                "external_id": digest,
            },
        )
        if result is None:
            result = await self.posted(ids, source, digest, html)
        elif isinstance(result, dict) and result.get("id"):
            result = await with_identity(self.call, ids, result)
        if (
            not isinstance(result, dict)
            or not result.get("id")
            or result.get("external_source") != source
            or result.get("external_id") != digest
            or (
                "comment_html" not in result or body_text(result["comment_html"]) != body_text(html)
            )
        ):
            raise ReadbackError
        return True, result["id"]

    async def evidence(self, ids, action, html, item, fields):
        """Post the optional evidence comment after the state change is verified.

        A failure here must not hide the verified change, so it is reported in the
        result instead of raised; the caller then knows not to repeat the change.
        """
        if html is None:
            return fields
        try:
            created, comment_id = await self.comment(
                ids, action, html, item.get("updated_at"), reuse_existing=True
            )
        except Exception as error:
            return {**fields, "comment_posted": False, "comment_error": cause_of(error)}
        return {**fields, "comment_posted": created, "comment_id": comment_id}

    @staticmethod
    def evidence_html(comment):
        """Convert the optional Markdown comment before any write, so a bad one fails early."""
        if comment is None:
            return None
        if not comment.strip():
            raise UsageError("comment must not be empty")
        from plane_toolchain.write_commands import markdown_html

        return markdown_html(comment)

    async def start(self, project, ref, *, comment=None, if_unchanged_since=None, explicit=None):
        html = self.evidence_html(comment)
        ids, item = await self.current(project, ref, if_unchanged_since, explicit)
        state = await self.state_for(ids["project_id"], "In Progress", "started")
        changes = {}
        if identifier(item.get("state")) != state:
            changes["state"] = state
        day = today()
        if not item.get("start_date") or item["start_date"] > day:
            changes["start_date"] = day
        fields = {
            "state": self.state_view(ids["project_id"], state),
            "start_date": str(changes.get("start_date") or item.get("start_date"))[:10],
        }
        if not changes:
            fields = await self.evidence(ids, "start", html, item, fields)
            return self.result(ref, ids, "unchanged", **fields)
        await self.update(ids, changes)
        fields = await self.evidence(ids, "start", html, item, fields)
        return self.result(ref, ids, "started", **fields)

    async def pause(
        self, project, ref, *, done, remaining, next_step, if_unchanged_since=None, explicit=None
    ):
        if not all(text.strip() for text in (done, remaining, next_step)):
            raise UsageError("--done, --remaining and --next must not be empty")
        ids, item = await self.current(project, ref, if_unchanged_since, explicit)
        state = await self.state_for(ids["project_id"], "Backlog", "backlog")
        needs_state = identifier(item.get("state")) != state
        html = (
            "<ul>"
            + "".join(
                f"<li><strong>{name}:</strong> {escape(value)}</li>"
                for name, value in (("Done", done), ("Remaining", remaining), ("Next", next_step))
            )
            + "</ul>"
        )
        created, _ = await self.comment(
            ids, "pause", html, item.get("updated_at"), reuse_existing=not needs_state
        )
        if needs_state:
            await self.update(ids, {"state": state})
        fields = {"state": self.state_view(ids["project_id"], state), "comment_posted": created}
        if not created and not needs_state:
            return self.result(ref, ids, "unchanged", **fields)
        return self.result(ref, ids, "paused", **fields)

    async def block(
        self,
        project,
        ref,
        *,
        question,
        options,
        keep_active=False,
        if_unchanged_since=None,
        explicit=None,
    ):
        if (
            not question.strip()
            or len(options) < 2
            or any(not option.strip() for option in options)
        ):
            raise UsageError("block needs a question and at least two non-empty options")
        ids, item = await self.current(project, ref, if_unchanged_since, explicit)
        label = await self.label_id(ids["project_id"])
        state = (
            None if keep_active else await self.state_for(ids["project_id"], "Backlog", "backlog")
        )
        needs_state = state is not None and identifier(item.get("state")) != state
        html = (
            f"<p><strong>{escape(question)}</strong></p><ul>"
            + "".join(f"<li>{escape(option)}</li>" for option in options)
            + "</ul>"
        )
        created, _ = await self.comment(
            ids, "block", html, item.get("updated_at"), reuse_existing=label in labels(item)
        )
        fields = {"awaiting_decision": True, "comment_posted": created}
        if state is not None:
            fields["state"] = self.state_view(ids["project_id"], state)
        if label in labels(item) and not needs_state and not created:
            return self.result(ref, ids, "unchanged", **fields)
        if label not in labels(item):
            await self.call("workitem", {"action": "manage_label", **ids, "add_label_id": label})
        if needs_state:
            await self.update(ids, {"state": state})
        result = await self.call(
            "workitem", {"action": "retrieve", **ids, "fields": "labels,state"}
        )
        if (
            not isinstance(result, dict)
            or "labels" not in result
            or label not in labels(result)
            or (state is not None and identifier(result.get("state")) != state)
        ):
            raise ReadbackError
        return self.result(ref, ids, "blocked", **fields)

    async def unblock(self, project, ref, *, comment=None, if_unchanged_since=None, explicit=None):
        html = self.evidence_html(comment)
        ids, item = await self.current(project, ref, if_unchanged_since, explicit)
        label = await self.label_id(ids["project_id"])
        if label not in labels(item):
            fields = await self.evidence(ids, "unblock", html, item, {"awaiting_decision": False})
            return self.result(ref, ids, "unchanged", **fields)
        await self.call("workitem", {"action": "manage_label", **ids, "remove_label_id": label})
        result = await self.call("workitem", {"action": "retrieve", **ids, "fields": "labels"})
        if not isinstance(result, dict) or "labels" not in result or label in labels(result):
            raise ReadbackError
        fields = await self.evidence(ids, "unblock", html, item, {"awaiting_decision": False})
        return self.result(ref, ids, "unblocked", **fields)

    async def link_release(self, ids, release, explicit):
        """Record that the release task is blocked by the finished task, and nothing else.

        The release task keeps its state and dates: linking a change to a release never
        starts the release. A release task that is already closed is refused, because the
        change must then go to the task for the next release."""
        release_ids, item = await self.current(ids["project_id"], release, None, explicit)
        if release_ids["workitem_id"] == ids["workitem_id"]:
            raise UsageError("A task cannot be its own release task")
        if canonical(release_ids["project_id"]) != canonical(ids["project_id"]):
            raise UsageError("The release task must be in the task's project")
        states = await self.names.rows(ids["project_id"], "state")
        group = next(
            (s.get("group") for s in states if s.get("id") == identifier(item.get("state"))),
            None,
        )
        if group in ("completed", "cancelled"):
            raise UsageError(
                f"Release task {release} is closed; link the task for the next release instead"
            )
        release_id, task_id = release_ids["workitem_id"], ids["workitem_id"]
        listing = await self.call(
            "workitem_relation",
            {"action": "list", "project_id": ids["project_id"], "workitem_id": release_id},
        )
        if task_id in {i for i, _ in relation_plan.rows(listing, "blocked_by")}:
            return
        # The new link makes a cycle only if the task already depends on the release task,
        # so only the task's blocked_by chain is read, not everything the release ships.
        _, edges = await relation_plan.walk(self.call, ids["project_id"], [task_id], blocking=False)
        relation_plan.refuse_cycle(edges | {(release_id, task_id)})
        await relation_plan.apply(
            self.call, ids["project_id"], {release_ids["workitem_id"]: [ids["workitem_id"]]}
        )

    async def finish(
        self,
        project,
        ref,
        *,
        done=False,
        release=None,
        comment=None,
        if_unchanged_since=None,
        explicit=None,
    ):
        html = self.evidence_html(comment)
        if release is not None and not done:
            raise UsageError("release needs done: link a release task when the task is Done")
        ids, item = await self.current(project, ref, if_unchanged_since, explicit)
        # The link goes first, so a task never reaches Done without its release handoff and a
        # rerun after a failed state write still finds the link in place.
        if release is not None:
            await self.link_release(ids, release, explicit)
        changes = {}
        day = today()
        if item.get("target_date") != day:
            changes["target_date"] = day
        fields = {"target_date": day}
        if release is not None:
            fields["release"] = {"task": release, "blocked_by": ref}
        if done:
            state = await self.state_for(ids["project_id"], "Done", "completed")
            if identifier(item.get("state")) != state:
                changes["state"] = state
        if not changes:
            if done:
                fields["state"] = self.state_view(ids["project_id"], state)
            fields = await self.evidence(ids, "finish", html, item, fields)
            return self.result(ref, ids, "unchanged", **fields)
        await self.update(ids, changes)
        if item.get("target_date"):
            fields["previous_target_date"] = str(item["target_date"])[:10]
        if done:
            fields["state"] = self.state_view(ids["project_id"], state)
        fields = await self.evidence(ids, "finish", html, item, fields)
        return self.result(ref, ids, "finished", **fields)
