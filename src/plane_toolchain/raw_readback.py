"""Read-back for the hosted writes that only ``raw`` can reach (PTC-383).

Decision 0007 makes a hosted create or update response that returns the stored object the
verification of that write, and decision 0009 settles an uncertain outcome by reading. ``raw``
applies the same rule to the write actions below, which have a hosted retrieve counterpart: the
response is used when it carries every field that was sent, one retrieve limited to those fields
decides otherwise, and a write the stored object does not confirm is a read-back error, never a
success. Every other raw write has no verified counterpart here and is listed as unverified in
docs/facade.md.
"""

from typing import Any

from plane_toolchain.cli_commands import Call, ReadbackError, body_text
from plane_toolchain.ids import canonical, is_uuid

# (hosted tool, action) -> the argument that names the object in both the write and the retrieve.
VERIFIED = {
    ("workitem", "update"): "workitem_id",
    ("module", "create"): "module_id",
    ("module", "update"): "module_id",
    ("cycle", "create"): "cycle_id",
    ("cycle", "update"): "cycle_id",
}
# Retrieves that accept a sparse `fields` argument; the others return the whole object.
SPARSE = {"workitem"}
# Arguments that name or shape the request rather than a stored field.
REQUEST_ONLY = {"action", "project_id", "fields", "expand"}


def identity(value: Any) -> Any:
    """The id of a nested object, or the value itself."""
    return value.get("id") if isinstance(value, dict) else value


def same(field: str, stored: Any, sent: Any) -> bool:
    """Compare one stored field with the value that was sent."""
    if field.endswith("_html"):
        return isinstance(stored, str) and body_text(stored) == body_text(sent)
    if sent is None:
        return stored is None
    if isinstance(stored, list):
        wanted = sent.split(",") if isinstance(sent, str) else sent
        return {str(identity(item)).lower() for item in stored} == {
            str(item).lower() for item in wanted
        }
    stored = identity(stored)
    if stored is None:
        return False
    if isinstance(sent, str) and is_uuid(sent):
        return is_uuid(str(stored)) and canonical(str(stored)) == canonical(sent)
    if isinstance(sent, str):
        return str(stored).strip() == sent.strip()
    return stored == sent


async def confirm(call: Call, tool: str, action: str, arguments: dict, result: Any) -> Any:
    """Return the verified identity and changed fields of a raw write, or ``result`` untouched.

    A write without a retrieve counterpart in ``VERIFIED`` is returned as the hosted tool
    answered it. A create is confirmed through the id its response returns.
    """
    key = VERIFIED.get((tool, action))
    if key is None:
        return result
    sent = {k: v for k, v in arguments.items() if k not in REQUEST_ONLY and k != key}
    if action == "create":
        found = result.get("id") if isinstance(result, dict) else None
        if not found or not is_uuid(str(found)):
            raise ReadbackError
        arguments = {**arguments, key: found}
    target = canonical(str(arguments[key]))

    def decided(stored: Any) -> bool:
        return (
            isinstance(stored, dict)
            and is_uuid(str(stored.get("id")))
            and canonical(str(stored["id"])) == target
            and all(
                field in stored and same(field, stored[field], value)
                for field, value in sent.items()
            )
        )

    stored = result
    if not decided(stored):
        retrieve = {"action": "retrieve", key: arguments[key]}
        if arguments.get("project_id") is not None:
            retrieve["project_id"] = arguments["project_id"]
        if tool in SPARSE:
            retrieve["fields"] = ",".join(["id", *sent])
        stored = await call(tool, retrieve)
        if not decided(stored):
            raise ReadbackError
    return {"id": stored["id"], **{field: stored[field] for field in sent}}
