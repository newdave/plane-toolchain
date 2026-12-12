"""Read-back for the hosted writes that only ``raw`` can reach (PTC-383).

Decision 0007 makes a hosted create or update response that returns the stored object the
verification of that write, and decision 0009 settles an uncertain outcome by reading. ``raw``
applies the same rule to every create and update action whose hosted tool also documents a
``retrieve`` action: the response is used when it carries every field that was sent, one
retrieve limited to those fields decides otherwise, and a write the stored object does not
confirm is a read-back error, never a success. The tool's own ``Actions:`` description names
the arguments of each action, so the identity of the object is read from there and no table of
tools is kept. A tool whose description documents no retrieve, and every other action (such as
``manage_label``), has no counterpart, so its answer is returned as the hosted tool gave it and
docs/facade.md lists it as unverified.
"""

from typing import Any

from plane_toolchain.cli_commands import Call, ReadbackError
from plane_toolchain.ids import canonical, is_uuid
from plane_toolchain.markdown import structure

WRITES = {"create", "update"}
# Arguments that shape a request rather than name a stored field.
REQUEST_ONLY = {"action", "fields", "expand"}


def identity(value: Any) -> Any:
    """The id of a nested object, or the value itself."""
    return value.get("id") if isinstance(value, dict) else value


def subset(stored: Any, sent: Any) -> bool:
    """Say whether a stored object holds every key of a sent object, ids compared as ids."""
    if isinstance(sent, dict):
        if not isinstance(stored, dict):
            return False
        return all(key in stored and subset(stored[key], value) for key, value in sent.items())
    if isinstance(sent, list):
        return (
            isinstance(stored, list)
            and len(stored) == len(sent)
            and all(subset(a, b) for a, b in zip(stored, sent, strict=True))
        )
    if isinstance(sent, str) and is_uuid(sent):
        return isinstance(stored, str) and is_uuid(stored) and canonical(stored) == canonical(sent)
    return stored == sent


def same(field: str, stored: Any, sent: Any) -> bool:
    """Compare one stored field with the value that was sent."""
    if field.endswith("_html"):
        return isinstance(stored, str) and structure(stored) == structure(sent)
    if sent is None or sent == [] or (field == "priority" and sent == "none"):
        # Plane stores "nothing" as null, an empty list or the word none.
        return stored in (None, [], "none", "")
    if isinstance(sent, dict):
        return subset(stored, sent)
    if isinstance(stored, list):
        wanted = sent.split(",") if isinstance(sent, str) else sent
        return {str(identity(item)).lower() for item in stored} == {
            str(item).lower() for item in wanted
        }
    stored = identity(stored)
    if stored is None:
        return False
    if field.endswith("_date") and isinstance(sent, str):
        # Plane may store a date as a date-time, so only the day is compared.
        return str(stored)[:10] == sent[:10]
    if isinstance(sent, str) and is_uuid(sent):
        return is_uuid(str(stored)) and canonical(str(stored)) == canonical(sent)
    if isinstance(sent, str):
        return str(stored).strip() == sent.strip()
    return stored == sent


def counterpart(tool: str, action: str, arguments: dict, documented: dict):
    """Return ``(identities, own)`` for a write the retrieve can check, or ``None``.

    ``identities`` are the ``*_id`` arguments the retrieve documents and the request carries.
    ``own`` names the argument that holds the object's own id: for an update it is the one
    named after the tool, for a create it is the single ``*_id`` argument the request lacks,
    and the response id fills it.
    """
    if action not in WRITES or "retrieve" not in documented:
        return None
    ids = sorted(name for name in documented["retrieve"] if name.endswith("_id"))
    present = {name: arguments[name] for name in ids if arguments.get(name) is not None}
    if action == "create":
        missing = [name for name in ids if name not in present and name != "project_id"]
        return (present, missing[0]) if len(missing) == 1 else None
    names = [f"{tool}_id", f"{tool.split('_')[-1]}_id"]
    own = next((name for name in names if name in present), None)
    return (present, own) if own else None


async def confirm(
    call: Call, tool: str, action: str, arguments: dict, result: Any, documented: dict
) -> Any:
    """Return the verified identity and changed fields of a raw write, or ``result`` untouched."""
    found = counterpart(tool, action, arguments, documented)
    if found is None:
        return result
    identities, own = found
    if action == "create":
        created = result.get("id") if isinstance(result, dict) else None
        if not created or not is_uuid(str(created)):
            raise ReadbackError
        identities = {**identities, own: created}
    target = canonical(str(identities[own]))
    # Identity arguments and request controls are not stored fields.
    sent = {
        k: v
        for k, v in arguments.items()
        if k not in REQUEST_ONLY and k not in identities and k != "project_id"
    }

    def decided(stored: Any, *, final: bool) -> bool:
        if not (
            isinstance(stored, dict)
            and is_uuid(str(stored.get("id")))
            and canonical(str(stored["id"])) == target
        ):
            return False
        # A sent argument that the full stored object does not carry at all is write-only (it
        # shapes the request, such as a notify flag), so only the retrieve may skip it.
        return all(
            (final and field not in stored)
            or (field in stored and same(field, stored[field], value))
            for field, value in sent.items()
        )

    stored = result
    if not decided(stored, final=False):
        retrieve = {"action": "retrieve", **identities}
        if "fields" in documented["retrieve"] and sent:
            retrieve["fields"] = ",".join(["id", *sent])
        stored = await call(tool, retrieve)
        if not decided(stored, final=True):
            raise ReadbackError
    return {"id": stored["id"], **{field: stored[field] for field in sent if field in stored}}
