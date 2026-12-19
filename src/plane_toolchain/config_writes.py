"""Owner-gated creation and update of a project's states and labels.

States and labels are configuration that every human on the project shares, and the lifecycle
verbs depend on them: ``start``, ``pause`` and ``finish`` resolve the states In Progress, Backlog
and Done inside their groups, and ``block`` uses the label awaiting-decision. These verbs
therefore run only while the owner's switch is on (see ``owner_gate``), refuse names that would
make that resolution ambiguous, warn when a change touches a state or label the lifecycle uses,
verify every changed field, from the write response when it returns the stored object and otherwise by one retrieve, and drop the shared name cache so the next lookup loads a fresh copy.
Deleting a state or label is a separate verb that also needs the destructive flag, refuses the
states and the label that the lifecycle verbs depend on, and reads the catalogue again afterwards.
Archiving stays behind ``raw`` with the destructive flag.
"""

import re
from pathlib import Path
from typing import Any

from plane_toolchain import owner_gate
from plane_toolchain.command_support import deletion_status, require_destructive
from plane_toolchain.errors import UsageError
from plane_toolchain.write_outcome import Call, ReadbackError
from plane_toolchain.ids import canonical, is_uuid
from plane_toolchain.names import NameResolver

GROUPS = ("backlog", "unstarted", "started", "completed", "cancelled")
COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")
LABEL = "awaiting-decision"
# The states the lifecycle verbs resolve: (name, group), as lifecycle.py asks NameResolver.state_for.
LIFECYCLE_STATES = (("In Progress", "started"), ("Backlog", "backlog"), ("Done", "completed"))
STATE_FIELDS = ("name", "color", "group", "description")
LABEL_FIELDS = ("name", "color", "description", "parent")


def folded(text: Any) -> str:
    return str(text or "").strip().casefold()


def resolves(states: list[dict], name: str, group: str) -> str | None:
    """The id the lifecycle would choose for ``name`` in ``group``, or None when it cannot.

    This mirrors ``NameResolver.state_for`` so that a change is judged by what the verbs will do."""
    inside = [row for row in states if row.get("group") == group]
    named = [row for row in inside if folded(row.get("name")) == name.casefold()]
    chosen = named or inside
    return chosen[0]["id"] if len(chosen) == 1 else None


def broken(states: list[dict]) -> set[str]:
    return {name for name, group in LIFECYCLE_STATES if resolves(states, name, group) is None}


def check_text(options: dict[str, Any]) -> None:
    """Refuse values that the hosted project would store differently, before any connection."""
    if "name" in options and not str(options["name"]).strip():
        raise UsageError("name must not be empty")
    colour = options.get("color")
    if colour is not None and not COLOUR.fullmatch(colour):
        raise UsageError("color must be a hex code such as #EF4444")
    group = options.get("group")
    if group is not None and group not in GROUPS:
        raise UsageError(f"group must be one of {', '.join(GROUPS)}")


class ConfigSession:
    """The state and label writes for one hosted session, behind the owner's switch."""

    def __init__(self, call: Call, names: NameResolver, root: Path | None = None):
        self.call = call
        self.names = names
        self.root = root

    @staticmethod
    def holds(stored: Any, identity: str, wanted: dict, *, present: bool = False) -> bool:
        """Say whether an object carries the identity and every wanted value.

        A write response must also name every wanted field, since an omitted field proves nothing.
        """
        if not isinstance(stored, dict) or not is_uuid(str(stored.get("id"))):
            return False
        if canonical(str(stored["id"])) != canonical(identity):
            return False
        for field, value in wanted.items():
            if present and field not in stored:
                return False
            found = stored.get(field)
            if field == "color":
                same = folded(found) == folded(value)
            elif field == "parent":
                same = bool(found) and canonical(str(found)) == canonical(value)
            else:
                same = str(found or "").strip() == str(value).strip()
            if not same:
                return False
        return True

    async def read_back(
        self, tool: str, key: str, project: str, identity: str, wanted: dict, written: Any = None
    ):
        """Return the stored object, from the write response when it proves every wanted field.

        Decision 0007 makes a write response that returns the stored object the verification, so
        no read follows it. A response that omits a field, or holds another value, is decided by
        one retrieve. The cached lists are stale after any write, so they are dropped and the
        next lookup loads a fresh copy.
        """
        stored = written
        if not self.holds(stored, identity, wanted, present=True):
            stored = await self.call(
                tool, {"action": "retrieve", "project_id": project, key: identity}
            )
            if not self.holds(stored, identity, wanted):
                raise ReadbackError
        self.names.forget(project, "state" if tool == "state" else "labels")
        return stored

    # States

    def state_checks(self, states: list[dict], target: str | None, name: str, group: str):
        """Refuse a name or group that makes lifecycle resolution ambiguous; return warnings."""
        for row in states:
            if row["id"] != target and folded(row["name"]) == folded(name):
                raise UsageError(
                    f"A state named {row['name']} already exists ({row.get('group')}); a second "
                    "state with the same name would make state names ambiguous"
                )
        for lifecycle, lifecycle_group in LIFECYCLE_STATES:
            if folded(name) == lifecycle.casefold() and group != lifecycle_group:
                raise UsageError(
                    f"A state named {lifecycle} must be in the {lifecycle_group} group, because "
                    f"the lifecycle verbs look for it there; {group} would make it ambiguous"
                )
        after = [row for row in states if row["id"] != target]
        after.append({"id": target or "new", "name": name, "group": group})
        newly = sorted(broken(after) - broken(states))
        if newly:
            raise UsageError(
                f"This change would leave the lifecycle verbs unable to resolve {', '.join(newly)}; "
                "choose a name or group that keeps one matching state in the lifecycle group"
            )
        warnings = []
        if target is not None:
            for lifecycle, lifecycle_group in LIFECYCLE_STATES:
                if resolves(states, lifecycle, lifecycle_group) == target:
                    warnings.append(
                        f"{lifecycle} is the {lifecycle_group} state that task start, pause, "
                        "block and finish use; check that they still resolve it"
                    )
        return warnings

    async def state_create(
        self, project: str, name: str, color: str, group: str, description: str | None = None
    ):
        owner_gate.require(self.root, "task state_create")
        wanted = {"name": name.strip(), "color": color, "group": group}
        if description is not None:
            wanted["description"] = description
        check_text(wanted)
        states = await self.names.rows(project, "state", fresh=True)
        warnings = self.state_checks(states, None, wanted["name"], group)
        created = await self.call("state", {"action": "create", "project_id": project, **wanted})
        if not isinstance(created, dict) or not is_uuid(str(created.get("id"))):
            raise ReadbackError
        stored = await self.read_back("state", "state_id", project, created["id"], wanted, created)
        return lean(stored, STATE_FIELDS, warnings)

    async def state_update(self, project: str, state: str, **changes: str | None):
        owner_gate.require(self.root, "task state_update")
        wanted = {key: value for key, value in changes.items() if value is not None}
        if not wanted:
            raise UsageError("Give at least one of name, color, group and description")
        if "name" in wanted:
            wanted["name"] = wanted["name"].strip()
        check_text(wanted)
        identity = await self.names.state_id(project, state)
        states = await self.names.rows(project, "state")
        current = next(row for row in states if row["id"] == identity)
        name = wanted.get("name", current["name"])
        group = wanted.get("group", current.get("group"))
        warnings = self.state_checks(states, identity, name, group)
        written = await self.call(
            "state", {"action": "update", "project_id": project, "state_id": identity, **wanted}
        )
        stored = await self.read_back("state", "state_id", project, identity, wanted, written)
        return lean(stored, STATE_FIELDS, warnings)

    # Labels

    async def label_parent(self, labels: list[dict], parent: str, target: str | None) -> str:
        """Resolve a parent label by exact name or UUID, refusing itself and any cycle."""
        if is_uuid(parent):
            found = [row for row in labels if canonical(row["id"]) == canonical(parent)]
        else:
            found = [row for row in labels if row["name"] == parent]
        if len(found) != 1:
            raise UsageError(f"Parent {parent} is not exactly one label of this project")
        chain = found[0]
        by_id = {row["id"]: row for row in labels}
        seen = set()
        while chain is not None and chain["id"] not in seen:
            if chain["id"] == target:
                raise UsageError("A label cannot be its own ancestor")
            seen.add(chain["id"])
            above = chain.get("parent")
            chain = by_id.get(above) if above else None
        return found[0]["id"]

    def label_checks(self, labels: list[dict], target: str | None, name: str):
        for row in labels:
            if row["id"] != target and folded(row["name"]) == folded(name):
                raise UsageError(
                    f"A label named {row['name']} already exists; a label that differs only by "
                    "case would make label names ambiguous"
                )
        if folded(name) == LABEL and name != LABEL:
            raise UsageError(
                f"The block verb uses the label {LABEL} exactly; {name} differs by case"
            )
        warnings = []
        if target is not None:
            current = next(row for row in labels if row["id"] == target)
            if current["name"] == LABEL and name != LABEL:
                warnings.append(f"{LABEL} is the label that task block and unblock use")
        return warnings

    async def label_create(
        self,
        project: str,
        name: str,
        color: str | None = None,
        description: str | None = None,
        parent: str | None = None,
    ):
        owner_gate.require(self.root, "task label_create")
        wanted = {"name": name.strip()}
        wanted |= {
            key: value
            for key, value in (("color", color), ("description", description))
            if value is not None
        }
        check_text(wanted)
        labels = await self.names.rows(project, "labels", fresh=True)
        warnings = self.label_checks(labels, None, wanted["name"])
        if parent is not None:
            wanted["parent"] = await self.label_parent(labels, parent, None)
        created = await self.call("label", {"action": "create", "project_id": project, **wanted})
        if not isinstance(created, dict) or not is_uuid(str(created.get("id"))):
            raise ReadbackError
        stored = await self.read_back("label", "label_id", project, created["id"], wanted, created)
        return lean(stored, LABEL_FIELDS, warnings)

    async def label_update(self, project: str, label: str, **changes: str | None):
        owner_gate.require(self.root, "task label_update")
        wanted = {key: value for key, value in changes.items() if value is not None}
        if not wanted:
            raise UsageError("Give at least one of name, color, description and parent")
        if "name" in wanted:
            wanted["name"] = wanted["name"].strip()
        check_text(wanted)
        labels = await self.names.rows(project, "labels", fresh=True)
        if is_uuid(label):
            found = [row for row in labels if canonical(row["id"]) == canonical(label)]
        else:
            found = [row for row in labels if row["name"] == label]
        if len(found) != 1:
            raise UsageError(f"Label {label} is not exactly one label of this project")
        identity = found[0]["id"]
        warnings = self.label_checks(labels, identity, wanted.get("name", found[0]["name"]))
        if "parent" in wanted:
            wanted["parent"] = await self.label_parent(labels, wanted["parent"], identity)
        written = await self.call(
            "label", {"action": "update", "project_id": project, "label_id": identity, **wanted}
        )
        stored = await self.read_back("label", "label_id", project, identity, wanted, written)
        return lean(stored, LABEL_FIELDS, warnings)

    # Deletes

    async def work_item_count(self, project: str, state: str) -> int:
        """Count the project's work items in a state; refuse to guess when the answer is unclear."""
        result = await self.call(
            "workitem", {"action": "count", "project_id": project, "pql": f'state = "{state}"'}
        )
        count = result.get("count", result.get("total_count")) if isinstance(result, dict) else None
        if isinstance(count, bool) or not isinstance(count, int):
            raise UsageError(
                "The number of work items in this state could not be read, so it was not deleted. "
                "Nothing was changed"
            )
        return count

    def removal(self, kind: str, identity: str | None, name: str, before: bool, after: bool):
        shown = {"id": identity, "name": name} if identity else {"name": name}
        status = deletion_status(before, after)
        if not before:
            seen = f"Nothing was sent: the read before the delete did not list the {kind}"
        else:
            seen = f"The follow-up read of the project's {kind}s no longer lists it"
        return {**shown, "status": status, "verified": seen}

    async def state_delete(self, project: str, state: str, destructive: object = False):
        """Delete one state that no lifecycle verb needs and no work item holds."""
        require_destructive(destructive)
        owner_gate.require(self.root, "task state_delete")
        states = await self.names.rows(project, "state", fresh=True)
        if is_uuid(state):
            found = [row for row in states if canonical(row["id"]) == canonical(state)]
        else:
            found = [row for row in states if folded(row["name"]) == folded(state)]
        if len(found) > 1:
            raise UsageError(f"State name {state} is ambiguous; give the state UUID")
        if not found:
            return self.removal("state", None, state, False, False)
        row = found[0]
        for lifecycle, group in LIFECYCLE_STATES:
            if resolves(states, lifecycle, group) == row["id"]:
                raise UsageError(
                    f"{row['name']} is the {group} state that task start, pause, block and finish "
                    "use, so it cannot be deleted. Nothing was changed"
                )
        remaining = [other for other in states if other["id"] != row["id"]]
        if broken(remaining) - broken(states):
            raise UsageError(
                f"Deleting {row['name']} would leave the lifecycle verbs unable to resolve a "
                "state. Nothing was changed"
            )
        held = await self.work_item_count(project, row["id"])
        if held:
            raise UsageError(
                f"State {row['name']} still holds {held} work item(s); move them to another "
                "state first. Nothing was changed"
            )
        await self.call("state", {"action": "delete", "project_id": project, "state_id": row["id"]})
        after = await self.names.rows(project, "state", fresh=True)
        present = any(canonical(other["id"]) == canonical(row["id"]) for other in after)
        return self.removal("state", row["id"], row["name"], True, present)

    async def label_delete(self, project: str, label: str, destructive: object = False):
        """Delete one label other than awaiting-decision, which task block depends on."""
        require_destructive(destructive)
        owner_gate.require(self.root, "task label_delete")
        labels = await self.names.rows(project, "labels", fresh=True)
        if is_uuid(label):
            found = [row for row in labels if canonical(row["id"]) == canonical(label)]
        else:
            found = [row for row in labels if row["name"] == label]
        if folded(label) == LABEL or any(folded(row["name"]) == LABEL for row in found):
            raise UsageError(
                f"{LABEL} is the label that task block and unblock use, so it cannot be "
                "deleted. Nothing was changed"
            )
        if len(found) > 1:
            raise UsageError(f"Label {label} is ambiguous; give the label UUID")
        if not found:
            return self.removal("label", None, label, False, False)
        row = found[0]
        await self.call("label", {"action": "delete", "project_id": project, "label_id": row["id"]})
        after = await self.names.rows(project, "labels", fresh=True)
        present = any(canonical(other["id"]) == canonical(row["id"]) for other in after)
        return self.removal("label", row["id"], row["name"], True, present)


def lean(stored: dict, fields: tuple[str, ...], warnings: list[str]) -> dict:
    result = {"id": stored["id"]}
    result |= {field: stored[field] for field in fields if stored.get(field)}
    if warnings:
        result["warnings"] = warnings
    return result
