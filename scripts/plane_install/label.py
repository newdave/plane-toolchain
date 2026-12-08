"""The label command: create the awaiting-decision label in the Plane project."""

import asyncio
import json
import os

from .constants import LABEL, RECEIPT
from .localenv import local_path
from .receipt import guard, write
from .update import outdated


def hosted_connection(env):
    """Return the hosted MCP connection used by the toolchain's own commands."""
    from plane_toolchain import connection  # noqa: PLC0415 - only the label step needs it

    return connection.connection(env)


def label_environment(target, env):
    """Return the environment for the label step; refuse before any network call.

    Connection values come from the environment first, then from the target's ignored
    config/local.env through the toolchain's session reader, which never takes a URL from a
    tracked or symlinked file. The API key comes only from the environment.
    """
    local = local_path(target)
    if not local.is_file():
        raise ValueError(f"{local.relative_to(target).as_posix()} not found; run apply first")
    try:
        from plane_toolchain import cli  # noqa: PLC0415 - only the label step needs it
    except ImportError:
        raise ValueError(
            "The label step needs the toolchain's Python environment; run it with "
            "'mise run owner:project:label'"
        ) from None
    return cli.environment(env, target)


async def hosted_labels(call, project):
    """Return every label of the project through the hosted MCP connection."""
    from plane_toolchain.connection import paginated  # noqa: PLC0415

    return await paginated(call, "label", {"action": "list", "project_id": project})


async def ensure_label(call, project):
    """Create awaiting-decision when absent, then reread it. Return (label, created) or None
    when a same-named label has another definition."""
    found = [x for x in await hosted_labels(call, project) if x.get("name") == LABEL["name"]]
    if found:
        if any(found[0].get(k) != v for k, v in LABEL.items()):
            return None
        return found[0], False
    listing = await call("tools/list", {})
    schema = next((t for t in listing["tools"] if t["name"] == "label"), {})
    properties = schema.get("inputSchema", {}).get("properties", {})
    wanted = {"action", "project_id", *LABEL}
    if "create" not in properties.get("action", {}).get("enum", ()) or wanted - set(properties):
        raise ValueError("The hosted label tool cannot create labels; create it in Plane")
    await call("label", {"action": "create", "project_id": project, **LABEL})
    found = [x for x in await hosted_labels(call, project) if x.get("name") == LABEL["name"]]
    if len(found) != 1 or any(found[0].get(k) != v for k, v in LABEL.items()):
        raise ValueError("Label write could not be verified by rereading; check Plane")
    return found[0], True


def label(target, env=None, client=None):
    """Ensure the awaiting-decision label exists in the target's Plane project.

    The step uses the hosted MCP connection, like the facade, so the key goes only to
    PLANE_MCP_URL (Plane Cloud unless the environment or an untracked local.env sets it).
    client(env) returns an async context manager yielding the MCP tool caller; tests inject
    a fake.
    """
    target = target.resolve(strict=True)
    receipt_path = guard(target, RECEIPT)
    if not receipt_path.is_file():
        raise ValueError("No installation receipt; run apply first")
    receipt = json.loads(receipt_path.read_text())
    if receipt.get("reverting") is True:
        raise ValueError("A revert was interrupted; run revert again to finish it")
    if receipt.get("pending") is True:
        raise ValueError("Installation was interrupted; run apply again to finish it")
    if receipt.get("platform") == "selfhosted":
        raise ValueError("For selfhosted label setup, use the configured self-hosted MCP server")
    for note in outdated(target, receipt):
        print(note)
    merged = label_environment(target, dict(os.environ if env is None else env))
    from plane_toolchain.settings import Settings  # noqa: PLC0415

    project = Settings.from_env(merged).project

    async def work():
        async with (client or hosted_connection)(merged) as call:
            return await ensure_label(call, project)

    outcome = asyncio.run(work())
    if outcome is None:
        print(
            f"Label {LABEL['name']} exists with a different colour or description; "
            "left unchanged. Reconcile it in Plane."
        )
        return
    existing, created = outcome
    if created:
        print(f"Created and verified label {LABEL['name']} ({existing['id']})")
    else:
        print(f"Label {LABEL['name']} already exists ({existing['id']}); nothing created")
    receipt["label"] = {"name": LABEL["name"], "id": existing["id"]}
    write(receipt_path, json.dumps(receipt, indent=2) + "\n")
