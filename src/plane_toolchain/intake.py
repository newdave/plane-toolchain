"""Intake verbs shared by the shell CLI and the MCP facade.

Reads are open. Adding an item checks for duplicates first. Triage decisions and deletion change
the shared queue, so they run only while the owner's switch is on (see ``owner_gate``), and a
deletion also needs destructive true. Every write is verified: by the hosted response when it returns the stored record, and otherwise by reading the record back once. References resolve inside the configured project, and the
hosted ``source`` and ``source_email`` fields are never sent.
"""

import datetime
import re
from pathlib import Path
from typing import Any

from plane_toolchain import owner_gate
from plane_toolchain.cli_commands import (
    Call,
    PartialWriteError,
    ReadbackError,
    UsageError,
    deletion_status,
    require_destructive,
    resolve_task,
)
from plane_toolchain.connection import AccessError, ClientRefused, paginated
from plane_toolchain.ids import canonical, is_uuid
from plane_toolchain.lean_reads import MAX_PAGE_SIZE, ReadSession
from plane_toolchain.markdown import structure, to_markdown
from plane_toolchain.write_commands import task_body, warn_size

STATUS_WORDS = {-2: "pending", -1: "declined", 0: "snoozed", 1: "accepted", 2: "duplicate"}
STATUS_CODES = {word: code for code, word in STATUS_WORDS.items()}
PRIORITIES = ("urgent", "high", "medium", "low")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
DISABLED = (
    "Intake is not enabled for this project; the owner turns it on in the project's "
    "features settings. Nothing was written"
)


def normal(text: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").casefold()))


def same_topic(left: Any, right: Any) -> bool:
    """True when two names are equal, or one holds the other and has at least three words."""
    a, b = normal(left), normal(right)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    return len(short.split()) >= 3 and f" {short} " in f" {long} "


def detail(record: Any) -> dict:
    found = record.get("issue_detail") if isinstance(record, dict) else None
    return found if isinstance(found, dict) else {}


def lean(record: dict) -> dict:
    """The fields an agent needs to find and triage an item; no status numbers, no source."""
    item = detail(record)
    row = {
        "id": record.get("id"),
        "issue": record.get("issue"),
        "sequence_id": item.get("sequence_id"),
        "name": item.get("name"),
        "status": STATUS_WORDS.get(record.get("status"), record.get("status")),
        "priority": item.get("priority"),
        "snoozed_till": record.get("snoozed_till"),
        "duplicate_to": record.get("duplicate_to"),
    }
    return {key: value for key, value in row.items() if value is not None}


class IntakeSession:
    """Intake reads, the checked add and the owner-gated triage verbs for one hosted session."""

    def __init__(
        self,
        call: Call,
        *,
        root: Path | None = None,
        reader: ReadSession | None = None,
        today=datetime.date.today,
    ):
        self.call = call
        self.root = root
        self.reader = reader or ReadSession(call)
        self.today = today
        self.features: dict[str, bool] = {}

    async def require_enabled(self, project: str) -> None:
        """Fail early, with one cached project lookup, when Intake is off for the project."""
        key = canonical(project)
        if key not in self.features:
            found = await self.call("project", {"action": "get_features", "project_id": key})
            self.features[key] = isinstance(found, dict) and found.get("intakes") is True
        if not self.features[key]:
            raise UsageError(DISABLED)

    async def issue(self, project: str, ref: str) -> str:
        """The work item UUID of a task reference in this project (the record's `issue`)."""
        _, uuid = await resolve_task(self.call, project, ref, project)
        return uuid

    async def retrieve(self, project: str, issue: str) -> dict:
        record = await self.call(
            "intake", {"action": "retrieve", "project_id": project, "workitem_id": issue}
        )
        if not isinstance(record, dict) or not record.get("id"):
            raise ReadbackError
        owner = record.get("project") or detail(record).get("project")
        if owner and canonical(str(owner)) != canonical(project):
            raise UsageError("Intake item is not in this project")
        return record

    async def list(
        self, project: str, *, status=None, per_page=MAX_PAGE_SIZE, cursor=None, complete=False
    ):
        if status is not None and status not in STATUS_CODES:
            raise UsageError("status must be pending, declined, snoozed, accepted or duplicate")
        if per_page < 1:
            raise UsageError("per_page must be positive")
        if complete and cursor:
            raise UsageError("Cannot combine complete and cursor")
        arguments = {"action": "list", "project_id": project}
        # The hosted list has no status filter, so a filtered list scans every page.
        if complete or status:
            rows = await paginated(self.call, "intake", arguments)
            page: dict = {}
        else:
            arguments["per_page"] = min(per_page, MAX_PAGE_SIZE)
            if cursor:
                arguments["cursor"] = cursor
            page = await self.call("intake", arguments)
            rows = page.get("results", []) if isinstance(page, dict) else page
        rows = [lean(row) for row in rows]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        if complete or status:
            return rows
        extra = {k: page[k] for k in ("next_cursor", "next_page_results") if k in page}
        return {"results": rows, **extra}

    async def show(self, project: str, ref: str):
        issue = await self.issue(project, ref)
        record = await self.retrieve(project, issue)
        try:
            description = to_markdown(detail(record).get("description_html") or "")
        except ValueError as error:
            raise UsageError(str(error)) from None
        return {**lean(record), "description": description}

    async def duplicates(self, project: str, name: str):
        """Describe each task or pending Intake item of this project that matches the name."""
        found: dict[str, str] = {}
        searched = await self.reader.task_search(project, name)
        for row in searched["results"]:
            # The hosted search is fuzzy, so keep only names that match by the same rule.
            if same_topic(name, row.get("name")):
                found[row["id"]] = f"task {row['identifier']} ({row['name']})"
        for row in await self.list(project, status="pending"):
            if same_topic(name, row.get("name")) and row.get("issue") not in found:
                found[row.get("issue")] = (
                    f"pending Intake item {row.get('sequence_id')} ({row['name']})"
                )
        return list(found.values())

    async def add(self, project: str, name: str, priority: str, markdown: str, *, force=False):
        if not name.strip():
            raise UsageError("name must not be empty")
        if priority not in PRIORITIES:
            raise UsageError("priority must be urgent, high, medium or low")
        html = task_body(markdown)
        await self.require_enabled(project)
        if not force:
            matches = await self.duplicates(project, name)
            if matches:
                raise UsageError(
                    "Possible duplicates: "
                    + "; ".join(matches)
                    + ". Nothing was added; pass force true only after checking they differ"
                )
        warn_size(html)
        sent = {"name": name, "priority": priority, "description_html": html}
        created = await self.call("intake", {"action": "create", "project_id": project, **sent})
        issue = created.get("issue") if isinstance(created, dict) else None
        if not issue or not is_uuid(issue):
            raise ReadbackError
        stored = detail(created)
        if "description_html" not in stored:
            created = await self.retrieve(project, issue)
            stored = detail(created)
        if (
            created.get("status") != STATUS_CODES["pending"]
            or stored.get("name") != name
            or stored.get("priority") != priority
            or structure(stored.get("description_html") or "") != structure(html)
        ):
            raise PartialWriteError(issue)
        return lean(created)

    async def triage(self, project, ref, verb, status, *, until=None, of=None):
        owner_gate.require(self.root, f"intake {verb}")
        sent: dict = {}
        if verb == "snooze":
            if not (isinstance(until, str) and DATE.fullmatch(until)):
                raise UsageError("until must be a date written YYYY-MM-DD")
            try:
                day = datetime.date.fromisoformat(until)
            except ValueError:
                raise UsageError("until must be a real calendar date") from None
            if day <= self.today():
                raise UsageError("until must be after today")
            sent["snoozed_till"] = f"{until}T00:00:00Z"
        await self.require_enabled(project)
        issue = await self.issue(project, ref)
        target = None
        if verb == "duplicate":
            target = await self.issue(project, of)
            if target == issue:
                raise UsageError("An item cannot be a duplicate of itself")
            found = await self.call(
                "workitem",
                {
                    "action": "retrieve",
                    "project_id": project,
                    "workitem_id": target,
                    "fields": "id",
                },
            )
            if (
                not isinstance(found, dict)
                or not is_uuid(str(found.get("id")))
                or canonical(found["id"]) != target
            ):
                raise UsageError("The duplicate target is not a task of this project")
            sent["duplicate_to"] = target
        await self.retrieve(project, issue)
        written = await self.call(
            "intake",
            {
                "action": "update",
                "project_id": project,
                "workitem_id": issue,
                "status": status,
                **sent,
            },
        )

        def holds(record: Any) -> bool:
            if not isinstance(record, dict):
                return False
            named = record.get("issue")
            named = named.get("id") if isinstance(named, dict) else named
            if not is_uuid(str(named or "")) or canonical(str(named)) != canonical(issue):
                return False
            ok = record.get("status") == status
            if verb == "snooze":
                ok = ok and str(record.get("snoozed_till") or "")[:10] == until
            if verb == "duplicate":
                dup = record.get("duplicate_to")
                dup = dup.get("id") if isinstance(dup, dict) else dup
                ok = ok and is_uuid(str(dup or "")) and canonical(str(dup)) == target
            return ok

        # Decision 0007: a response that holds the stored record is the verification.
        record = written
        if not holds(record):
            record = await self.retrieve(project, issue)
            if not holds(record):
                raise ReadbackError
        return lean(record)

    async def accept(self, project: str, ref: str):
        return await self.triage(project, ref, "accept", 1)

    async def decline(self, project: str, ref: str):
        return await self.triage(project, ref, "decline", -1)

    async def snooze(self, project: str, ref: str, until: str):
        return await self.triage(project, ref, "snooze", 0, until=until)

    async def duplicate(self, project: str, ref: str, of: str):
        return await self.triage(project, ref, "duplicate", 2, of=of)

    async def look(self, project: str, issue: str) -> tuple[dict | None, int | None]:
        """The stored record, or None and the status when Plane answers 403 or 404 for it.

        Plane answers 403 for a deleted object, and also for one this key may not read, so the
        caller treats a 403 as proof of absence only after a read that succeeded."""
        try:
            return await self.retrieve(project, issue), None
        except AccessError:
            return None, 403
        except ClientRefused as refused:
            if refused.status in {403, 404}:
                return None, refused.status
            raise

    async def delete(self, project: str, ref: str, destructive: Any = False):
        """Delete one Intake item, then read it again; an item already gone is left unchanged."""
        require_destructive(destructive)
        owner_gate.require(self.root, "intake delete")
        await self.require_enabled(project)
        issue = await self.issue(project, ref)
        before, answer = await self.look(project, issue)
        if before is not None:
            await self.call(
                "intake", {"action": "delete", "project_id": project, "workitem_id": issue}
            )
            after, answer = await self.look(project, issue)
        else:
            after = None
        outcome = deletion_status(before is not None, after is not None)
        shown = lean(before) if before is not None else {"issue": issue}
        shown.pop("status", None)
        if before is None:
            seen = "Nothing was sent: the read before the delete did not find the item"
        elif answer == 403:
            seen = (
                "Plane answered the follow-up read with HTTP 403, "
                "which the transport treats as confirmation"
            )
        else:
            seen = "The follow-up read no longer finds the item"
        return {**shown, "outcome": outcome, "verified": seen}
