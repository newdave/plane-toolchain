"""The file kinds: how each installed artefact is inserted and removed again."""

import hashlib
import json
import tomllib

from .constants import (
    BLOCK,
    CODEX_BLOCK,
    CONFIG_IGNORE,
    GITIGNORE,
    GROK_BLOCK,
    HOOK_GROUP,
    KNOWN_HOOK_GROUPS,
    HOSTED_BLOCK,
    HOSTED_CODEX_BLOCK,
    HOSTED_MCP_ENTRY,
    KNOWN_SHIM_SHA256,
    KNOWN_SKILL_SECTION_SHA256,
    KNOWN_SKILL_SHA256,
    LEGACY_BLOCK,
    BATCHING_BLOCK,
    MERGE_NOT_DONE_BLOCK,
    LEGACY_CODEX_BLOCK,
    MARKER,
    MCP_ENTRY,
    PRE_CONFIG_BLOCK,
    SELFHOSTED_BLOCK,
    SHIM,
    HELPERS,
    KNOWN_HELPER_SHA256,
    SKILL,
    SKILL_SECTIONS,
)


class Changed(ValueError):
    """An installed artefact no longer matches what the installer wrote."""


def shim_is_line_safe(text):
    """True when per-line whitespace cannot change what bash does with the text.

    Conservative: refuses a here-doc, any quote spanning lines, a backslash before a newline, a
    `#` inside `${...}` or right after an operator, and anything it cannot follow.
    """
    if "<<" in text:
        return False
    quote, depth, boundary, i = None, 0, True, 0
    while i < len(text):
        c = text[i]
        if c == "\n" and quote:
            return False
        if quote is None:
            if c == "\\":
                if text[i + 1 : i + 2] == "\n":
                    return False
                i += 2
                boundary = False
                continue
            if c == "#" and boundary:
                if depth:
                    return False
                i = text.find("\n", i)
                if i < 0:
                    break
                continue
            if c == "#" and text[i - 1 : i] in tuple("|&()<>{}`"):
                return False
            if c == "$" and text[i + 1 : i + 2] == "'":
                quote = "$'"
                i += 2
                continue
            if c == "$" and text[i + 1 : i + 2] == "{":
                depth += 1
                i += 2
                boundary = False
                continue
            if c == "{" and depth:
                depth += 1
            elif c == "}" and depth:
                depth -= 1
            elif c in "'\"":
                quote = c
            boundary = c in " \t\n;"
        elif quote == "'":
            if c == "'":
                quote, boundary = None, False
        else:
            if c == "\\":
                if text[i + 1 : i + 2] == "\n":
                    return False
                i += 1
            elif c == quote[-1]:
                quote, boundary = None, False
        i += 1
    return quote is None and depth == 0


def normalise_shim(text):
    """Shim text with line endings and per-line indentation and trailing blanks removed.

    This covers every re-indentation a shfmt hook makes (`-i N`, tabs, `-ci`). Comments and the
    words on each line are untouched. Returns None when a quoted string or here-doc spans
    lines, where whitespace is content and must match exactly.
    """
    text = text.replace("\r\n", "\n")
    if not shim_is_line_safe(text):
        return None
    lines = []
    for line in text.split("\n"):
        bare = line.rstrip(" \t")
        if bare != line and bare.endswith("\\"):
            return None  # `\ ` escapes a space; stripping it would make a line continuation
        lines.append(bare.lstrip(" \t"))
    return "\n".join(lines)


def shim_digest(text):
    """SHA-256 of the normalised shim, or None when it cannot be normalised safely."""
    norm = normalise_shim(text)
    return None if norm is None else hashlib.sha256(norm.encode()).hexdigest()


# Every shim revert accepts: earlier versions, and the current one re-indented. Never None, which
# `shim_digest` returns for text it cannot normalise safely.
SHIM_DIGESTS = (KNOWN_SHIM_SHA256 | {shim_digest(SHIM)}) - {None}

# The same for each helper: earlier versions and the current one re-indented, never None.
HELPER_DIGESTS = {
    name: (KNOWN_HELPER_SHA256[name] | {shim_digest(text)}) - {None}
    for name, text in HELPERS.items()
}


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def insert_file(content, *, reuse=False, also=(), digests=(), digest=sha256_text, force=False):
    def insert(old):
        # Revert keeps an identical .gitignore while ignored local files remain.
        if old is not None and not force and not (reuse and old == content):
            raise ValueError("already exists; refusing overwrite")
        return content

    def remove(text, created):
        known = digest(text) in digests
        if text != content and text not in also and not known:
            raise Changed("changed since installation")
        return None

    return insert, remove


def eol(old):
    """Line ending of existing text: CRLF when it has any, else LF."""
    return "\r\n" if old and "\r\n" in old else "\n"


def insert_block(old):
    if old is not None and MARKER in old:
        raise ValueError("already contains a plane-toolchain block")
    return separate(old) + BLOCK.replace("\n", eol(old))


def separate(old):
    """Return existing text followed by one blank line, keeping its own line endings."""
    if not old or not old.strip():
        return ""
    ending = eol(old)
    return (old if old.endswith("\n") else old + ending) + ending


def variants(block):
    """The block with LF endings and with CRLF endings."""
    return (block, block.replace("\n", "\r\n"))


def strip(text, block, created):
    """Remove an appended block and its separator; None when nothing else remains."""
    for ending, found in zip(("\n", "\r\n"), variants(block), strict=True):
        if found in text:
            separated = ending + found
            text = (
                text.replace(separated, "", 1) if separated in text else text.replace(found, "", 1)
            )
            break
    return None if created and not text.strip() else text


def remove_block(text, created):
    for block in (
        BLOCK,
        BATCHING_BLOCK,
        MERGE_NOT_DONE_BLOCK,
        HOSTED_BLOCK,
        PRE_CONFIG_BLOCK,
        SELFHOSTED_BLOCK,
        LEGACY_BLOCK,
    ):
        if any(found in text for found in variants(block)):
            return strip(text, block, created)
    raise Changed("Plane block changed since installation")


def load(old):
    """Parse a JSON object artefact. Revert compares parsed values, never bytes, so a
    formatter's layout changes (indent, spacing, trailing newline) are accepted."""
    data = json.loads(old) if old is not None else {}
    if not isinstance(data, dict):
        raise ValueError("is not a JSON object")
    return data


def dump(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def member(data, key, kind, *, default):
    """Return data[key], inserting the default when absent; refuse any other type."""
    value = data.setdefault(key, default)
    if not isinstance(value, kind):
        what = "a JSON object" if kind is dict else "a list"
        raise ValueError(f"{key} is not {what}")
    return value


def insert_server(old):
    data = load(old)
    servers = member(data, "mcpServers", dict, default={})
    if "plane" in servers:
        raise ValueError("already defines a plane MCP server")
    servers["plane"] = MCP_ENTRY
    return dump(data)


def remove_server(text, created):
    data = load(text)
    servers = data.get("mcpServers", {})
    if not isinstance(servers, dict) or servers.get("plane") not in (MCP_ENTRY, HOSTED_MCP_ENTRY):
        raise Changed("plane MCP server changed since installation")
    del servers["plane"]
    if not servers:
        del data["mcpServers"]
    return None if created and not data else dump(data)


def insert_hook(old):
    data = load(old)
    groups = member(member(data, "hooks", dict, default={}), "SessionStart", list, default=[])
    if any(group in groups for group in (HOOK_GROUP, *KNOWN_HOOK_GROUPS)):
        raise ValueError("already has the Plane SessionStart hook")
    groups.append(HOOK_GROUP)
    return dump(data)


def refresh_hook(text):
    """The settings text with an earlier Plane hook replaced; None without any Plane hook."""
    data = load(text)
    hooks = data.get("hooks")
    groups = hooks.get("SessionStart") if isinstance(hooks, dict) else None
    if not isinstance(groups, list):
        return None
    if HOOK_GROUP in groups:
        return text
    for old in KNOWN_HOOK_GROUPS:
        if old in groups:
            groups[groups.index(old)] = HOOK_GROUP
            return dump(data)
    return None


def remove_hook(text, created, data=None):
    data = load(text) if data is None else data
    hooks = data.get("hooks", {})
    groups = hooks.get("SessionStart", []) if isinstance(hooks, dict) else None
    installed = [
        group
        for group in (HOOK_GROUP, *KNOWN_HOOK_GROUPS)
        if isinstance(groups, list) and group in groups
    ]
    if not installed:
        raise Changed("Plane SessionStart hook changed since installation")
    groups.remove(installed[0])
    if not groups:
        del data["hooks"]["SessionStart"]
    if not data["hooks"]:
        del data["hooks"]
    return None if created and not data else dump(data)


def approved(data):
    """Return the enabledMcpjsonServers list; refuse any other shape."""
    servers = data.setdefault("enabledMcpjsonServers", [])
    if not isinstance(servers, list):
        raise ValueError("enabledMcpjsonServers is not a list")
    return servers


def insert_settings(old):
    """Hook plus pre-approval of the plane MCP server, so Claude does not prompt for it."""
    data = load(old)
    approved(data).append("plane")
    return insert_hook(dump(data))


def remove_settings(text, created):
    """Drop the hook and the plane approval this install added; other edits stay."""
    data = load(text)
    servers = data.get("enabledMcpjsonServers")
    if isinstance(servers, list) and "plane" in servers:
        servers.remove("plane")
    if servers == []:
        del data["enabledMcpjsonServers"]
    return remove_hook(None, created, data)


def insert_codex(old):
    if "plane" in tomllib.loads(old or "").get("mcp_servers", {}):
        raise ValueError("already defines a plane MCP server")
    text = separate(old) + CODEX_BLOCK.replace("\n", eol(old))
    tomllib.loads(text)
    return text


def remove_codex(text, created):
    for block in (CODEX_BLOCK, HOSTED_CODEX_BLOCK, LEGACY_CODEX_BLOCK):
        if any(found in text for found in variants(block)):
            return strip(text, block, created)
    raise Changed("plane MCP server changed since installation")


def insert_grok(old):
    if "plane" in tomllib.loads(old or "").get("mcp_servers", {}):
        raise ValueError("already defines a plane MCP server")
    text = separate(old) + GROK_BLOCK.replace("\n", eol(old))
    tomllib.loads(text)
    return text


def remove_grok(text, created):
    if not any(found in text for found in variants(GROK_BLOCK)):
        raise Changed("plane MCP server changed since installation")
    return strip(text, GROK_BLOCK, created)


def insert_ignore(old):
    # Revert keeps the block while ignored local files remain, so an intact one is reused.
    if old is not None and any(found in old for found in variants(CONFIG_IGNORE)):
        return old
    return separate(old) + CONFIG_IGNORE.replace("\n", eol(old))


def remove_ignore(text, created):
    if not any(found in text for found in variants(CONFIG_IGNORE)):
        raise Changed("Plane ignore block changed since installation")
    return strip(text, CONFIG_IGNORE, created or not text.replace(CONFIG_IGNORE, "").strip())


def section_kinds(force=False):
    """One kind for each plane-tasks section file, named "skill/<file name>"."""
    return {
        f"skill/{name}": insert_file(
            text,
            also=(text.replace("\n", "\r\n"),),
            digests=KNOWN_SKILL_SECTION_SHA256[name],
            force=force,
        )
        for name, text in SKILL_SECTIONS.items()
    }


def helper_kinds():
    """One kind for each sourced helper, named "helper/<file name>"; shfmt may re-indent them."""
    return {
        f"helper/{name}": insert_file(text, digests=HELPER_DIGESTS[name], digest=shim_digest)
        for name, text in HELPERS.items()
    }


KINDS = {
    "ignore": (insert_ignore, remove_ignore),
    "shim": insert_file(SHIM, digests=SHIM_DIGESTS, digest=shim_digest),
    "gitignore": insert_file(GITIGNORE, reuse=True),
    "include": insert_file("@AGENTS.md\n"),
    # A checkout with autocrlf, or an editor, may have converted the line endings; accept those.
    "skill": insert_file(SKILL, also=(SKILL.replace("\n", "\r\n"),), digests=KNOWN_SKILL_SHA256),
    "block": (insert_block, remove_block),
    "mcp-json": (insert_server, remove_server),
    "hooks-json": (insert_hook, remove_hook),
    "settings-json": (insert_settings, remove_settings),
    "codex-toml": (insert_codex, remove_codex),
    "grok-toml": (insert_grok, remove_grok),
    **section_kinds(),
    **helper_kinds(),
}
