"""Reading and writing project files, the install receipt and the plan of what to install."""

import hashlib
import os
import re
import tempfile
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from .constants import (
    KNOWN_SELFHOSTED_SKILL_SHA256,
    HELPER_PATHS,
    KNOWN_SKILL_SHA256,
    SELFHOSTED_SKILL,
    SELFHOSTED_SKILL_PATHS,
    SKILL,
    SKILL_PATHS,
)
from .kinds import Changed, KINDS, insert_file, load, member, section_kinds


def read(path):
    """Text exactly as stored: UTF-8, line endings untouched. None when missing."""
    if not path.exists():
        return None
    try:
        with path.open(encoding="utf-8", newline="") as source:
            return source.read()
    except UnicodeDecodeError:
        raise ValueError(f"{path.name}: not valid UTF-8; refusing to change it") from None


def fingerprint(text):
    """SHA-256 of a file's text, None for a missing file; records the state before apply."""
    return None if text is None else hashlib.sha256(text.encode()).hexdigest()


def write(path, text, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".install-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
            output.write(text)
        if path.exists():
            mode = path.stat().st_mode & 0o777
        os.chmod(tmp, mode or (0o755 if text.startswith("#!") else 0o644))
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def guard(target, rel):
    """Refuse symlinks anywhere between the target root and the file."""
    parts = Path(rel).parts
    if Path(rel).is_absolute() or ".." in parts or not parts:
        raise ValueError(f"{rel}: outside target")
    path = target / rel
    for part in (path, *path.parents):
        if part == target:
            return path
        if part.is_symlink():
            if part == path and rel in ("CLAUDE.md", "AGENTS.md"):
                raise ValueError(
                    f"{rel}: is a symlink, and the installer never writes through symlinks. "
                    "Replace the link with a plain file (for CLAUDE.md, one containing "
                    "'@AGENTS.md' next to the real AGENTS.md), then run the installer again."
                )
            raise ValueError(f"{rel}: refusing symlinked installation path")
    raise ValueError(f"{rel}: outside target")


# Every path plan() can produce; a receipt naming any other path is not ours.
PLANNED = {
    ".plane/plane.sh",
    *HELPER_PATHS,
    ".plane/.gitignore",
    "config/.gitignore",
    "AGENTS.md",
    "CLAUDE.md",
    ".mcp.json",
    ".claude/settings.json",
    ".codex/config.toml",
    ".codex/hooks.json",
    ".grok/config.toml",
    ".agents/mcp_config.json",
    *SKILL_PATHS,
    *SELFHOSTED_SKILL_PATHS,
}


def settings_kind(target, preapprove=True):
    """Pre-approval is recorded as its own kind, so revert removes `plane` only when apply
    added it. Receipts from before it (hooks-json), installs that found it listed and installs
    that declined it never touch the list. Unreadable settings fall through; apply then
    refuses with the reason."""
    if not preapprove:
        return "hooks-json"
    try:
        text = read(guard(target, ".claude/settings.json"))
        servers = load(text).get("enabledMcpjsonServers", [])
        return "hooks-json" if isinstance(servers, list) and "plane" in servers else "settings-json"
    except ValueError:
        return "settings-json"


def linked(target, rel):
    """True when the path, or a directory between it and the target, is a symlink."""
    path = target / rel
    return any(part.is_symlink() for part in (path, *path.parents) if part.is_relative_to(target))


def skill_kind(rel, kind):
    """Receipt kind of one skill file: kind itself for SKILL.md, "skill/<name>" for a section."""
    name = Path(rel).name
    return kind if name == "SKILL.md" else f"skill/{name}"


def helper_kind(rel):
    """Receipt kind of one sourced helper: "helper/<name>"."""
    return f"helper/{Path(rel).name}"


def is_skill_kind(kind):
    return kind in ("skill", "skill-selfhosted") or kind.startswith("skill/")


def skill_paths(target, selected_paths=SKILL_PATHS):
    """Skill copies to write. A client skills directory that is a symlink to the other
    client's real skills directory shares that copy; any other symlink is refused by guard."""
    paths = list(selected_paths)
    root = target.resolve()
    for rel in selected_paths:
        skills = Path(rel).parents[1]
        others = {Path(other).parents[1] for other in selected_paths} - {skills}
        if not (target / skills).is_symlink() or linked(target, skills.parent):
            continue
        try:
            real = (target / skills).resolve()
        except (OSError, RuntimeError):  # a symlink loop; guard refuses it
            continue
        if any(real == root / o and not linked(target, o) for o in others):
            paths.remove(rel)
    return paths


def plan(target, preapprove=True, platform="cloud"):
    """Return (relative path, kind) pairs for this target's current layout."""
    claude = read(guard(target, "CLAUDE.md"))
    steps = [
        # The helpers go first, so a launcher is never installed ahead of what it sources.
        *((rel, helper_kind(rel)) for rel in HELPER_PATHS),
        (".plane/plane.sh", "shim"),
        ("config/.gitignore", "ignore"),
        ("AGENTS.md", "block"),
    ]
    if claude is None:
        steps.append(("CLAUDE.md", "include"))
    elif not re.search(r"(?m)^@AGENTS\.md\s*$", claude):
        steps.append(("CLAUDE.md", "block"))
    selected = SELFHOSTED_SKILL_PATHS if platform == "selfhosted" else SKILL_PATHS
    alternate = SKILL_PATHS if platform == "selfhosted" else SELFHOSTED_SKILL_PATHS
    if any((target / rel).exists() or (target / rel).is_symlink() for rel in alternate):
        raise ValueError(
            "another Plane platform skill exists; revert or remove it before switching"
        )
    if platform == "cloud":
        steps.extend(
            [
                (".mcp.json", "mcp-json"),
                (".codex/config.toml", "codex-toml"),
                (".grok/config.toml", "grok-toml"),
                (".agents/mcp_config.json", "mcp-json"),
            ]
        )
    else:
        selfhosted_connection(target)
    return steps + [
        (".claude/settings.json", settings_kind(target, preapprove)),
        (".codex/hooks.json", "hooks-json"),
        *(
            (rel, skill_kind(rel, "skill-selfhosted" if platform == "selfhosted" else "skill"))
            for rel in skill_paths(target, selected)
        ),
    ]


def installation_kinds(receipt, force=False):
    """Resolve the skill from the recorded platform; old receipts default to Cloud.

    force relaxes only the skill kinds' refusal to overwrite a pre-existing, unrecorded
    file at the same path; every other kind keeps refusing regardless of force."""
    platform = receipt.get("platform", "cloud")
    base = (
        {
            **KINDS,
            "skill": insert_file(
                SKILL, also=(SKILL.replace("\n", "\r\n"),), digests=KNOWN_SKILL_SHA256, force=True
            ),
            **section_kinds(force=True),
        }
        if force
        else KINDS
    )
    if platform == "cloud":
        return base
    if platform != "selfhosted":
        raise ValueError("Invalid installation platform")
    return {
        **base,
        "skill-selfhosted": insert_file(
            SELFHOSTED_SKILL,
            also=(SELFHOSTED_SKILL.replace("\n", "\r\n"),),
            digests=KNOWN_SELFHOSTED_SKILL_SHA256,
            force=force,
        ),
    }


def selfhosted_connection(target):
    """Validate owner-managed client entries without copying their private endpoints."""
    claude_data = load(read(guard(target, ".mcp.json")))
    codex_data = tomllib.loads(read(guard(target, ".codex/config.toml")) or "")
    claude = member(claude_data, "mcpServers", dict, default={}).get("plane", {})
    codex = member(codex_data, "mcp_servers", dict, default={}).get("plane", {})
    urls = [entry.get("url") if isinstance(entry, dict) else None for entry in (claude, codex)]
    if not isinstance(urls[0], str) or urls[0] != urls[1]:
        raise ValueError(
            "selfhosted requires matching owner-managed HTTPS plane MCP entries in both clients"
        )
    url = urls[0]
    try:
        parts = urlsplit(url)
        valid = (
            parts.scheme == "https"
            and parts.hostname
            and parts.port != 0
            and "@" not in parts.netloc
            and not parts.query
            and not parts.fragment
            and parts.hostname.lower().rstrip(".")
            not in {"plane.so", "mcp.plane.so", "app.plane.so"}
            and not any(ord(c) < 33 or ord(c) == 127 or c in '"\\' for c in url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(
            "selfhosted requires credential-free HTTPS endpoints outside Plane's hosted service"
        )


def reverted(target, receipt):
    """Return {path: new text or None}; raise Changed when anything was edited."""
    entries = receipt.get("entries")
    if receipt.get("version") != 1 or not isinstance(entries, dict) or not entries:
        raise ValueError("Invalid installation receipt")
    if not set(entries) <= PLANNED:
        raise ValueError("Invalid installation receipt")
    kinds = installation_kinds(receipt)
    result = {}
    pending = receipt.get("pending") is True
    for rel, entry in entries.items():
        if not isinstance(entry, dict) or entry.get("kind") not in kinds:
            raise ValueError("Invalid installation receipt")
        text = read(guard(target, rel))
        # An interrupted revert marks each entry once restored, and records the text it
        # leaves behind first, so a change made just before the crash still counts as done.
        if entry.get("reverted") is True or (
            "after" in entry and fingerprint(text) == entry["after"]
        ):
            continue
        # A pending receipt marks each file done once written. A file not marked may be
        # unreached (still as before, or edited by the user since): it is never touched.
        unreached = pending and entry.get("done") is not True
        if unreached and (text is None or fingerprint(text) == entry.get("before", False)):
            continue
        if text is None:
            raise Changed(f"{rel}: removed since installation")
        try:
            left = kinds[entry["kind"]][1](text, entry.get("created") is True)
            # A skill file that --force overwrote goes back to the text it had.
            result[rel] = entry.get("original") if left is None else left
        except (ValueError, tomllib.TOMLDecodeError) as error:
            if unreached:
                continue
            raise Changed(f"{rel}: {error}") from None
    return result
