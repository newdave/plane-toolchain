"""The update command: refresh an installation to the files of this release."""

import hashlib
import json
import tomllib
from pathlib import Path

from .constants import (
    BLOCK,
    CODEX_BLOCK,
    DIRECTORIES,
    HOSTED_BLOCK,
    HOSTED_CODEX_BLOCK,
    HELPER_PATHS,
    HELPERS,
    HOSTED_MCP_ENTRY,
    KNOWN_HELPER_SHA256,
    KNOWN_SHIM_SHA256,
    KNOWN_SELFHOSTED_SKILL_SHA256,
    KNOWN_SKILL_SECTION_SHA256,
    KNOWN_SKILL_SHA256,
    LEGACY_BLOCK,
    BATCHING_BLOCK,
    MERGE_NOT_DONE_BLOCK,
    LEGACY_CODEX_BLOCK,
    MCP_ENTRY,
    PRE_CONFIG_BLOCK,
    RECEIPT,
    SELFHOSTED_BLOCK,
    SELFHOSTED_SKILL,
    SELFHOSTED_SKILL_PATHS,
    SHIM,
    SKILL,
    SKILL_PATHS,
    SKILL_SECTIONS,
)
from .kinds import (
    Changed,
    HELPER_DIGESTS,
    SHIM_DIGESTS,
    dump,
    eol,
    load,
    refresh_hook,
    sha256_text,
    shim_digest,
    variants,
)
from .localenv import local_path, with_relative_toolchain
from .release import deploy
from .receipt import (
    PLANNED,
    fingerprint,
    guard,
    helper_kind,
    installation_kinds,
    linked,
    read,
    skill_kind,
    skill_paths,
    write,
)


KNOWN_SKILLS = {
    "skill": KNOWN_SKILL_SHA256,
    "skill-selfhosted": KNOWN_SELFHOSTED_SKILL_SHA256,
    **{f"skill/{name}": digests for name, digests in KNOWN_SKILL_SECTION_SHA256.items()},
}


def is_hosted_entry(kind, text):
    """Whether an MCP registration still holds the earlier hosted OAuth entry, which update
    replaces with the local facade."""
    if kind == "mcp-json":
        try:
            return load(text).get("mcpServers", {}).get("plane") == HOSTED_MCP_ENTRY
        except (ValueError, AttributeError):
            return False
    return kind == "codex-toml" and HOSTED_CODEX_BLOCK in text


def outdated(target, receipt):
    """Notes on an intact install that predates the current files; never rewrite anything."""
    notes = []
    for rel, entry in receipt["entries"].items():
        text = read(target / rel)
        if text is None:
            continue
        if entry["kind"] == "block" and BLOCK not in text and LEGACY_BLOCK in text:
            notes.append(
                f"{rel}: Plane block predates the awaiting-decision rule. Run update "
                "to get the current block."
            )
        elif entry["kind"] == "block" and BLOCK not in text and HOSTED_BLOCK in text:
            notes.append(
                f"{rel}: Plane block predates the local facade and its write-verification rule. "
                "Run update to get the current block."
            )
        elif entry["kind"] == "block" and BLOCK not in text and MERGE_NOT_DONE_BLOCK in text:
            notes.append(
                f"{rel}: Plane block keeps merged work open until a release. Run update "
                "to get the current block."
            )
        elif entry["kind"] == "block" and BLOCK not in text and BATCHING_BLOCK in text:
            notes.append(
                f"{rel}: Plane block does not yet tell agents to batch independent calls. "
                "Run update to get the current block."
            )
        elif entry["kind"] == "block" and BLOCK not in text and PRE_CONFIG_BLOCK in text:
            notes.append(
                f"{rel}: Plane block still names .plane/ for local values (now config/). "
                "Run update to get the current block."
            )
        elif entry["kind"] == "block" and BLOCK not in text and SELFHOSTED_BLOCK in text:
            notes.append(
                f"{rel}: Plane block is from a release before v0.6.0. Run update "
                "to get the current block."
            )
        if (
            entry["kind"] in KNOWN_SKILLS
            and hashlib.sha256(text.encode()).hexdigest() in KNOWN_SKILLS[entry["kind"]]
        ):
            notes.append(
                f"{rel}: skill is not the current version. Run update to update this installation."
            )
        if is_hosted_entry(entry["kind"], text):
            notes.append(
                f"{rel}: plane entry is the hosted OAuth server, not the local facade. "
                "Run update to update this installation."
            )
        if entry["kind"] in ("hooks-json", "settings-json"):
            try:
                stale = refresh_hook(text) not in (None, text)
            except ValueError:
                stale = False  # an unreadable file is reported below or by doctor
            if stale:
                notes.append(
                    f"{rel}: SessionStart hook does not find an installation in a subdirectory. "
                    "Run update to update this installation."
                )
        if entry["kind"] == "shim" and text != SHIM:
            if shim_digest(text) in SHIM_DIGESTS:
                notes.append(
                    f"{rel}: shim is not the current version. Run update "
                    "to update this installation."
                )
        name = entry["kind"].removeprefix("helper/")
        if entry["kind"].startswith("helper/") and name in HELPERS and text != HELPERS[name]:
            if shim_digest(text) in HELPER_DIGESTS[name]:
                notes.append(
                    f"{rel}: launcher helper is not the current version. Run update "
                    "to update this installation."
                )
        if (
            rel == ".claude/settings.json"
            and entry["kind"] == "hooks-json"
            and entry.get("approval") != "declined"
        ):
            try:
                servers = load(text).get("enabledMcpjsonServers")
            except ValueError:
                notes.append(f"{rel}: not a JSON object; cannot check the pre-approval of plane.")
                continue
            if not isinstance(servers, list) or "plane" not in servers:
                notes.append(
                    f"{rel}: plane is not pre-approved in enabledMcpjsonServers. Revert, then "
                    "apply again to update this installation."
                )
    return notes


def swapped(text, old, new):
    """Replace the first copy of an earlier managed block, matching the file's line endings."""
    for found, replacement in zip(variants(old), variants(new), strict=True):
        if found in text:
            return text.replace(found, replacement, 1)
    return None


def refreshed(kind, text, created, kinds):
    """The current version of an installed file's text; text itself when already current.
    Raise Changed when the text matches no version this installer ever wrote."""
    result = None
    if kind == "shim":
        digest = shim_digest(text)
        if text == SHIM or (digest is not None and digest == shim_digest(SHIM)):
            return text
        if digest in KNOWN_SHIM_SHA256:
            result = SHIM
    elif kind.startswith("helper/") and kind.removeprefix("helper/") in HELPERS:
        name = kind.removeprefix("helper/")
        digest = shim_digest(text)
        if text == HELPERS[name] or (digest is not None and digest == shim_digest(HELPERS[name])):
            return text
        if digest in KNOWN_HELPER_SHA256[name]:
            result = HELPERS[name]
    elif kind == "skill":
        if text in (SKILL, SKILL.replace("\n", "\r\n")):
            return text
        if sha256_text(text) in KNOWN_SKILL_SHA256:
            result = SKILL.replace("\n", eol(text))
    elif kind.startswith("skill/") and kind.removeprefix("skill/") in SKILL_SECTIONS:
        content = SKILL_SECTIONS[kind.removeprefix("skill/")]
        if text in (content, content.replace("\n", "\r\n")):
            return text
        if sha256_text(text) in KNOWN_SKILL_SECTION_SHA256[kind.removeprefix("skill/")]:
            result = content.replace("\n", eol(text))
    elif kind == "skill-selfhosted":
        if text in (SELFHOSTED_SKILL, SELFHOSTED_SKILL.replace("\n", "\r\n")):
            return text
        if sha256_text(text) in KNOWN_SELFHOSTED_SKILL_SHA256:
            result = SELFHOSTED_SKILL.replace("\n", eol(text))
    elif kind == "block":
        if any(found in text for found in variants(BLOCK)):
            return text
        for old in (
            BATCHING_BLOCK,
            MERGE_NOT_DONE_BLOCK,
            HOSTED_BLOCK,
            PRE_CONFIG_BLOCK,
            SELFHOSTED_BLOCK,
            LEGACY_BLOCK,
        ):
            result = swapped(text, old, BLOCK) or result
    elif kind == "codex-toml":
        if any(found in text for found in variants(CODEX_BLOCK)):
            return text
        for old in (HOSTED_CODEX_BLOCK, LEGACY_CODEX_BLOCK):
            result = swapped(text, old, CODEX_BLOCK) or result
    elif kind == "mcp-json":
        data = load(text)
        servers = data.get("mcpServers")
        entry = servers.get("plane") if isinstance(servers, dict) else None
        if entry == MCP_ENTRY:
            return text
        if entry == HOSTED_MCP_ENTRY:
            servers["plane"] = MCP_ENTRY
            result = dump(data)
    elif kind in ("hooks-json", "settings-json"):
        result = refresh_hook(text)
    else:
        kinds[kind][1](text, created)  # raises when edited; nothing known to upgrade
        return text
    if result is None:
        raise Changed("matches no version this installer wrote")
    return result


UPDATE_HINT = (
    "left unchanged because it matches no version this installer wrote. Restore the installed "
    "text or remove your edits, then run revert and apply again to refresh it."
)

UPDATE_INTERRUPTED = "An update was interrupted; run update again to finish it"


def installed_receipt(target, resume_update=False):
    """(receipt path, receipt, kinds) of a finished installation; refuse anything else.

    With resume_update, the pending receipt of an interrupted update is returned as well."""
    receipt_path = guard(target, RECEIPT)
    if not receipt_path.exists():
        raise ValueError("No installation receipt; run apply first")
    receipt = json.loads(receipt_path.read_text())
    entries = receipt.get("entries") if isinstance(receipt, dict) else None
    if not isinstance(entries, dict) or receipt.get("version") != 1 or not entries:
        raise ValueError("Invalid installation receipt")
    if not set(entries) <= PLANNED:
        raise ValueError("Invalid installation receipt")
    if receipt.get("reverting") is True:
        raise ValueError("A revert was interrupted; run revert again to finish it")
    if receipt.get("pending") is True and receipt.get("updating") is True:
        if not resume_update:
            raise ValueError(UPDATE_INTERRUPTED)
    elif receipt.get("pending") is True:
        raise ValueError("Installation was interrupted; run apply again to finish it")
    kinds = installation_kinds(receipt)
    for entry in entries.values():
        if not isinstance(entry, dict) or entry.get("kind") not in kinds:
            raise ValueError("Invalid installation receipt")
    return receipt_path, receipt, kinds


def new_directories(target, receipt, rels):
    """The receipt's created directories plus those that writing rels will create."""
    directories = list(receipt.get("directories", []))
    for rel in rels:
        for parent in reversed(Path(rel).parents):
            name = parent.as_posix()
            if (
                name in DIRECTORIES
                and name not in directories
                and not (target / name).exists()
                and not linked(target, name)
            ):
                directories.append(name)
    return directories


def platform_skill(receipt):
    """(kind, candidate paths) of the skill for the recorded platform."""
    if receipt.get("platform", "cloud") == "selfhosted":
        return "skill-selfhosted", SELFHOSTED_SKILL_PATHS
    return "skill", SKILL_PATHS


def additions(target, receipt, kinds):
    """(path, kind) pairs the current installer places that this receipt does not record."""
    kind, skills = platform_skill(receipt)
    paths = [(rel, helper_kind(rel)) for rel in HELPER_PATHS]
    if receipt.get("skills") != "uninstalled":
        paths += [(rel, skill_kind(rel, kind)) for rel in skill_paths(target, skills)]
    if kind == "skill":
        paths += [(".grok/config.toml", "grok-toml"), (".agents/mcp_config.json", "mcp-json")]
    return [(rel, kind) for rel, kind in paths if rel not in receipt["entries"] and kind in kinds]


def settled_update(target, receipt):
    """The finished receipt an interrupted update leaves behind, before update runs again.

    A file the update was adding stays recorded once it was written, and is dropped while it
    still has its earlier content, so the repeated update adds it afresh. Everything else was
    installed before the update began and keeps its entry."""
    adding = receipt.get("adding")
    if not isinstance(adding, list) or not set(adding) <= set(receipt["entries"]):
        raise ValueError("Invalid installation receipt")
    entries = {}
    for rel, entry in receipt["entries"].items():
        entry = {k: v for k, v in entry.items() if k not in ("done", "before")}
        if rel in adding:
            before = receipt["entries"][rel].get("before", False)
            text = read(guard(target, rel))
            if text is None or fingerprint(text) == before:
                continue
        entries[rel] = entry
    settled = {k: v for k, v in receipt.items() if k not in ("pending", "updating", "adding")}
    return {**settled, "entries": entries}


def update(target, replace_toolchain=False):
    """Bring an intact install up to the current files without reverting it.

    Files that equal an earlier installer version are replaced, files the current installer adds
    are installed, and anything edited is left alone and named. Receipt entries for files that
    already existed stay as they are, so revert still restores the original project. In
    config/local.env it only rewrites PLANE_TOOLCHAIN: an absolute value that names this toolchain
    becomes relative, and a value that names an extracted release directory is removed, so the
    shim finds the toolchain that update deploys into the user data directory. It never touches
    the other values or the encrypted key."""
    target = target.resolve(strict=True)
    receipt_path, receipt, kinds = installed_receipt(target, resume_update=True)
    platform = receipt.get("platform", "cloud")
    print(f"Toolchain: {deploy(platform, target, replace_toolchain)}")
    if receipt.get("pending") is True:
        receipt = settled_update(target, receipt)
        write(receipt_path, json.dumps(receipt, indent=2) + "\n")
        print("Finishing an interrupted update")
    entries = receipt["entries"]
    changes, added, restored, notes = {}, {}, set(), []
    for rel, entry in entries.items():
        text = read(guard(target, rel))
        if text is None:
            # The launcher cannot start without its helpers and points here to restore one.
            name = entry["kind"].removeprefix("helper/")
            if entry["kind"].startswith("helper/") and name in HELPERS:
                changes[rel] = HELPERS[name]
                restored.add(rel)
            else:
                notes.append(f"{rel}: missing; update leaves it alone.")
            continue
        try:
            new = refreshed(entry["kind"], text, entry.get("created") is True, kinds)
        except (ValueError, tomllib.TOMLDecodeError):
            notes.append(f"{rel}: {UPDATE_HINT}")
            continue
        if new != text:
            changes[rel] = new
    for rel, kind in additions(target, receipt, kinds):
        try:
            old = read(guard(target, rel))
            changes[rel] = kinds[kind][0](old)
        except (ValueError, tomllib.TOMLDecodeError) as error:
            notes.append(f"{rel}: not added, {error}.")
            continue
        added[rel] = {"kind": kind, "created": old is None, "before": fingerprint(old)}
    local = local_path(target)
    text = read(local)
    if text is not None and (moved := with_relative_toolchain(text, target, notes)) != text:
        changes[local.relative_to(target).as_posix()] = moved
    if not changes:
        print("Plane integration already up to date; nothing changed.")
        for note in notes:
            print(note)
        return
    # New and restored files go first: a launcher is never written ahead of its helpers.
    first = {rel: text for rel, text in changes.items() if rel in added or rel in restored}
    changes = {**first, **changes}
    directories = new_directories(target, receipt, added)
    final = {**receipt, "directories": directories, "entries": {**entries, **added}}
    if added:
        # Record new files first, as pending, so a crash leaves something revert can finish
        # and a repeated update can settle. Existing entries are marked done: they are installed
        # files whose earlier and current versions both revert.
        marked = {k: {**v, "done": True} for k, v in entries.items()}
        pending = {
            **final,
            "entries": {**marked, **added},
            "pending": True,
            "updating": True,
            "adding": sorted(added),
        }
        write(receipt_path, json.dumps(pending, indent=2) + "\n")
    for rel, text in changes.items():
        write(target / rel, text)
        if rel in added:
            added[rel]["done"] = True
            write(receipt_path, json.dumps(pending, indent=2) + "\n")
    for entry in added.values():
        entry.pop("before", None)
        entry.pop("done", None)
    if added:
        write(receipt_path, json.dumps(final, indent=2) + "\n")
    for rel in changes:
        verb = "Added" if rel in added else "Restored" if rel in restored else "Updated"
        print(f"{verb} {rel}")
    for note in notes:
        print(note)
    print("Updated Plane integration; review the diff before committing.")
