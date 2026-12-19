"""One per-session resolver for the state, label and member names of a project."""

from typing import Any

from plane_toolchain.errors import UsageError
from plane_toolchain.write_outcome import Call
from plane_toolchain.connection import paginated
from plane_toolchain.ids import canonical, is_uuid

TOOLS = {"state": "state", "labels": "label", "assignees": "member"}


def row_name(row: dict) -> str:
    return row.get("name") or row.get("display_name") or row.get("first_name") or row["id"]


def member_person(row: dict) -> dict:
    """Flatten one hosted member row to the person, keeping the membership's role.

    The hosted server nests the person under ``member`` and gives the row the id of the
    membership; older rows are the person already. A display name that looks like an email
    address becomes the first name, so no message or lookup can print an address.
    """
    nested = row.get("member")
    if isinstance(nested, dict):
        role = {key: row[key] for key in ("role", "role_slug") if key in row}
        row = {**nested, **role, "id": row.get("member_id") or nested.get("id")}
    if "@" in (row.get("display_name") or ""):
        row = {**row, "display_name": row.get("first_name")}
    return row


def same_id(value: str) -> str:
    """A UUID in canonical form, or any other id unchanged, for comparing ids."""
    return canonical(value) if is_uuid(value) else value


class NameResolver:
    """Resolve names and ids against the real project, caching each list for the session.

    A list is fetched again when a lookup misses and the cached copy is older than the
    request, and callers about to write pass ``fresh=True`` to start from a new copy.
    """

    def __init__(self, call: Call):
        self.call = call
        self.cache: dict[tuple[str, str], list[dict]] = {}
        self.missed: set[tuple[str, str, str]] = set()

    async def rows(self, project: str, kind: str, *, fresh: bool = False) -> list[dict]:
        key = (canonical(project), kind)
        if fresh or key not in self.cache:
            if kind == "assignees":
                rows: Any = await self.call(
                    TOOLS[kind], {"action": "list_project", "project_id": key[0]}
                )
                if isinstance(rows, dict):
                    rows = rows.get("results", [])
                rows = [member_person(row) for row in rows]
            else:
                rows = await paginated(
                    self.call, TOOLS[kind], {"action": "list", "project_id": key[0]}
                )
            self.cache[key] = list(rows)
            self.missed = {miss for miss in self.missed if miss[:2] != key}
        return self.cache[key]

    def forget(self, project: str, kind: str) -> None:
        """Drop one cached list so the next lookup loads it again, without a request now."""
        self.cache.pop((canonical(project), kind), None)

    async def find(self, project: str, kind: str, match, *, fresh: bool = False) -> list[dict]:
        """Return the rows `match` accepts, fetching once more when the cache holds none."""
        reloaded = fresh or (canonical(project), kind) not in self.cache
        found = [row for row in await self.rows(project, kind, fresh=fresh) if match(row)]
        if not found and not reloaded:
            found = [row for row in await self.rows(project, kind, fresh=True) if match(row)]
        return found

    async def display(self, project: str, kind: str, value: Any) -> str:
        """Return the name for an id, falling back to the id when the project lacks it."""
        if isinstance(value, dict):
            name = value.get("name") or value.get("display_name")
            if name:
                self.remember(project, kind, value["id"] if "id" in value else "", name)
                return name
            value = value.get("id")
        key = (canonical(project), kind)
        miss = (*key, str(value))
        if miss in self.missed:
            return value
        found = await self.find(project, kind, lambda row: row["id"] == value)
        if not found:
            self.missed.add(miss)
            return value
        return row_name(found[0])

    def cached(self, project: str, kind: str, identity: str) -> dict | None:
        """Return the row already loaded for an id, without a request; None when absent."""
        wanted = same_id(identity)
        rows = self.cache.get((canonical(project), kind), [])
        return next((row for row in rows if same_id(str(row.get("id"))) == wanted), None)

    def remember(self, project: str, kind: str, identity: str, name: str) -> None:
        rows = self.cache.setdefault((canonical(project), kind), [])
        if not any(row["id"] == identity for row in rows):
            rows.append({"id": identity, "name": name})

    async def state_id(self, project: str, value: str, *, fresh: bool = True) -> str:
        """Resolve a state UUID or a name to a state of this project, refusing ambiguity."""
        if is_uuid(value):
            wanted = canonical(value)
            found = await self.find(
                project, "state", lambda row: canonical(row["id"]) == wanted, fresh=fresh
            )
            if not found:
                raise UsageError(f"State {value} is not a state of this project")
            return found[0]["id"]
        folded = value.strip().casefold()
        found = await self.find(
            project, "state", lambda row: row["name"].casefold() == folded, fresh=fresh
        )
        if len(found) > 1:
            listed = ", ".join(f"{row['name']} ({row.get('group')}, {row['id']})" for row in found)
            raise UsageError(f"State name {value} is ambiguous; candidates: {listed}")
        if not found:
            names = ", ".join(row["name"] for row in self.cache[(canonical(project), "state")])
            raise UsageError(f"Unknown state {value}; states of this project: {names or '(none)'}")
        return found[0]["id"]

    async def state_for(self, project: str, name: str, group: str) -> str:
        """Choose a lifecycle state inside its group, preferring an exact name match there."""
        states = [
            row for row in await self.rows(project, "state", fresh=True) if row["group"] == group
        ]
        named = [row for row in states if row["name"].casefold() == name.casefold()]
        candidates = named or states
        if len(candidates) != 1:
            names = ", ".join(row["name"] for row in candidates) or "(none)"
            raise UsageError(f"Cannot resolve {name}; candidates: {names}")
        return candidates[0]["id"]

    async def label_id(self, project: str, name: str) -> str:
        """Resolve a label by its exact name."""
        found = await self.find(project, "labels", lambda row: row["name"] == name, fresh=True)
        if len(found) != 1:
            raise UsageError(f"label {name} not found; run the installer's label step")
        return found[0]["id"]

    async def member_id(self, project: str, value: str) -> str:
        """Resolve `me`, an email address or a display name to one member of this project.

        Messages name members by display name only, so no email address is ever reported."""
        from plane_toolchain.command_support import current_member

        rows = await self.rows(project, "assignees", fresh=True)
        text = value.strip().casefold()
        if text == "me":
            mine = (await current_member(self.call))["id"]
            if not any(canonical(row["id"]) == canonical(mine) for row in rows):
                raise UsageError("You are not a member of this project")
            return mine
        if "@" in text:
            found = [row for row in rows if (row.get("email") or "").casefold() == text]
            if not found:
                raise UsageError("No member of this project has that email address")
        else:
            found = [row for row in rows if row_name(row).casefold() == text]
            if not found:
                names = ", ".join(row_name(row) for row in rows) or "(none)"
                raise UsageError(f"Unknown member {value}; members of this project: {names}")
        if len(found) > 1:
            names = ", ".join(row_name(row) for row in found)
            raise UsageError(
                f"Member name {value} is ambiguous; {len(found)} members share it: {names}"
            )
        return found[0]["id"]
