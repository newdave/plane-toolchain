"""Install/remove Plane MCP and task-management integration in another project.

Stdlib only, so an external checkout can run it with any python3 >= 3.11:

    python3 /path/to/plane-toolchain/scripts/install_project.py apply .
    python3 /path/to/plane-toolchain/scripts/install_project.py label .
    python3 /path/to/plane-toolchain/scripts/install_project.py doctor . [--fix]
    python3 /path/to/plane-toolchain/scripts/install_project.py skills-install .
    python3 /path/to/plane-toolchain/scripts/install_project.py revert .

Every change is recorded in .plane/install.json. Apply never overwrites existing
Plane configuration; revert removes only what is still exactly as installed.
"""

import argparse
import asyncio
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

SOURCE = Path(__file__).resolve().parents[1]
TEMPLATES = SOURCE / "templates/project"
RECEIPT = ".plane/install.json"
MARKER = "<!-- plane-toolchain:begin"
BLOCK = (TEMPLATES / "AGENTS.md").read_text()
# Block as installed before the values moved from .plane/ to config/. Revert accepts it, and
# apply reports it as outdated without rewriting it.
PRE_CONFIG_BLOCK = (TEMPLATES / "AGENTS.md.pre-config").read_text()
# Block as installed before the verification rule of decision 0007 (PTC-199).
HOSTED_BLOCK = (TEMPLATES / "AGENTS.md.v7").read_text()
# Plane block as installed by PTC-48, before the awaiting-decision rule. Installs made then
# still carry it: revert accepts it, and apply reports it as outdated without rewriting it.
LEGACY_BLOCK = (
    "<!-- plane-toolchain:begin (managed by scripts/install_project.py; edit outside this block) -->\n"
    "## Task management: Plane\n"
    "\n"
    "Plane is the authoritative system for this project's scope, acceptance criteria, dependencies and status.\n"
    "\n"
    "- Use the `plane` MCP server for every task read and write. Reread each write to verify it.\n"
    "- Do not keep a parallel backlog in repository files, TODO comments or agent todo lists.\n"
    '- Treat "tasks" or "the queue" as this project\'s Plane work items.\n'
    "- Move a work item to In Progress only while it is actively worked on.\n"
    "- Move it to Done only when its acceptance criteria are met. A merged PR alone is not Done.\n"
    "- Store specs, plans and other planning narratives as project Pages, not repository files.\n"
    "- Keep Plane endpoints, project IDs and credentials out of committed files. Non-secret values go in ignored `.plane/local.env`. The API key comes from the environment or SOPS-encrypted `.plane/plane.enc.env`.\n"
    "- Check the local switch with `.plane/plane.sh status`. Change it with `.plane/plane.sh enable` or `disable`.\n"
    "<!-- plane-toolchain:end -->\n"
)
SHIM = (TEMPLATES / "plane.sh").read_text()
SKILL = (TEMPLATES / "skills/plane-tasks/SKILL.md").read_text(encoding="utf-8")
SELFHOSTED_SKILL = (TEMPLATES / "skills/plane-tasks-selfhosted/SKILL.md").read_text(
    encoding="utf-8"
)
SELFHOSTED_SKILL_PATHS = (
    ".claude/skills/plane-tasks-selfhosted/SKILL.md",
    ".agents/skills/plane-tasks-selfhosted/SKILL.md",
)
# One copy per client: Claude Code reads .claude/skills, Codex and other agents .agents/skills.
SKILL_PATHS = (".claude/skills/plane-tasks/SKILL.md", ".agents/skills/plane-tasks/SKILL.md")
# Earlier plane-tasks skill versions, so revert and the outdated notice still recognise an
# installation from an earlier release. Each is the SHA-256 of a previously committed
# templates/project/skills/plane-tasks/SKILL.md (git log --follow on main), in LF and CRLF
# form; the current template is excluded (it matches by text). TO ADD A VERSION: when SKILL.md
# changes, keep the outgoing template here (both forms) with a fixture under tests/fixtures;
# the test checks the set equals exactly the digests of the fixture forms.
KNOWN_SKILL_SHA256 = {
    # Long hosted-MCP skill (PTC-198), LF.
    "83fa94ade7f0665f8d849179a9b823c173e69a38cdda475529c2658b93c089ac",
    # Long hosted-MCP skill, CRLF.
    "fadbd947fec8c2db0659a0e8bb1a9da0ccd01b3284cd1222c2fc14967df675fc",
    # Full tool catalogue skill (PTC-190), LF.
    "53c74e3ec0df8c365c78eedb9ec188fff893e4a74afbaf2b5c075c7fe7295dd0",
    # Full tool catalogue skill, CRLF.
    "d8a9a658e9d887bd1eef0a82ce366adea2a844b0afc78e0bd519dd2b797e4bbf",
    # Lean reads skill (PTC-189), LF.
    "726efabe28fa5554d49dca5b03b8db51a06552a8247517c36b64db1eb41ca1c9",
    # Lean reads skill, CRLF.
    "abe715f92f0b8abe3961f7f49361528c0fcd1b0afaa037b4f3c77284cba4fc9a",
    # Plane Cloud Pro skill (PTC-75), LF.
    "5796b8674d94d2d7e9f10b2941040c81c5d0b9fbbf9b9e2e545703201ae0759f",
    # Plane Cloud Pro skill, CRLF.
    "1749ee0b6e4fb5947f0b4d1a882b001c6345033c2a1756d10a2aaafebf54213e",
    # First Cloud skill (ad8644d), LF.
    "248a0feff78a70394e99b6f6da1fefb8fdae833f1f41ab5bf3fe03692050e181",
    # First Cloud skill, CRLF.
    "7131abc289f8668a908d0c2db068b412ecd40d8577103d9c0d6c924f2df7ef8e",
    # Last CE skill (34b8e33), LF.
    "19063f559d055c70e1d792d3a53acd425d556de52e7dfd45c68850ce83fd1517",
    # Last CE skill, CRLF.
    "43c93174a65ea6998093a20a4cec6381d54ba244f65a33765e12c54833f062ac",
    # Earlier released skill (c72e54e), LF.
    "e85070da2d1bddcba43c2b68b59a15314d1b8139cbba7c907e5780a4e05a3e91",
    # Latest released skill, CRLF.
    "39e41b28499fa858e4de94c22dcef0e709cb4290919829c436e09b23e37c90d8",
    # Earlier released skill (18027bb), LF.
    "99d85ad66741ab203e914781c8f8cdbff905574489d923d066234669f8e827d4",
    # Earlier released skill, CRLF.
    "9714c20986a5d2ec4c91772619dae8cfbf91ef9df2ceed3bf15e314ee8389e0b",
    # First Cloud skill (ad8644d), LF.
    "248a0feff78a70394e99b6f6da1fefb8fdae833f1f41ab5bf3fe03692050e181",
    # First Cloud skill, CRLF.
    "7131abc289f8668a908d0c2db068b412ecd40d8577103d9c0d6c924f2df7ef8e",
}
# SHA-256 of `shim_digest` (shim text with line endings, indentation and trailing blanks
# normalised) for every earlier shim version revert and the outdated notice accept. A target
# shfmt hook can re-indent the shim in any style (`-i N`, tabs, `-ci`); all of them hash the same.
# Any real content change hashes differently and is refused: `git checkout` (or reconcile by
# hand) .plane/plane.sh before revert. The current template is matched by SHIM_DIGESTS (its exact text by `text != content`).
# shfmt also splits one-line `{ ...; }` blocks, so the raw legacy and pre-shfmt shims differ
# from their shfmt forms. TO ADD A VERSION: when plane.sh changes, record the outgoing
# template's `shim_digest` here with a comment naming the version; it needs no fixture files.
# First run test_current_shim_is_line_safe and the whitespace-guard tests on that template: a
# digest is only safe to record if `shim_is_line_safe` is True for it.
KNOWN_SHIM_SHA256 = {
    # Shim before a relative PLANE_TOOLCHAIN was resolved against its local.env (PTC-220).
    "f2c82108546e283659d8648ae7e44903a93e324db78ac3583509c71a8141658e",
    # Shim before it kept the age key variables from the toolchain (PTC-225).
    "6051b24ed9fb52f628e2fcfe8e69e5012f0ae6d23bce669319e197ec4ac72420",
    # Shim before it searched the usual deployment locations (PTC-231).
    "f648c432964de26a1a003f8e5c54635909f73e7840a86c64d99f880593ef8433",
    # Shim before it refused a toolchain inside the project (PTC-221).
    "845e9721677c7e558b250494e8994537d9a526d6f90f7f84c233992594739d58",
    # Shim before the doctor and skills subcommands (PTC-217, PTC-218).
    "06e35aa39cf39e63486edf24ae0cdebb36f50af9534c146d6f453f6895fdc732",
    # Shim before it could run in place as the toolchain checkout's own launcher (PTC-214).
    "d09dd4abb03946afcd8df8735c01283003413aabfeed09b0e24f675681007efa",
    # Shim before the mcp and cli subcommands returned (PTC-199).
    "8ce63ed6b77567cf6d17243e43514cabab03d26f1a12fceb9bd155d5d40e8785",
    # PTC-48 shim (before the worktree fallback), as committed.
    "2a69b70be40af7382b24b451c05abe82ba00096b90d6f0e051729a75e35f365f",
    # PTC-48 shim after shfmt split its one-line blocks.
    "1b2b3c433ab51abfaeb4e6afeda571760aa1b02b03af7cdd05183eafaa245941",
    # Shim before PTC-54 (PTC-47 worktree fallback), as committed.
    "410a38ee600ce6bd5ecbdf957147d2ff8a2cc8c227764959b3fb2b8bd6dff39e",
    # PTC-54 shim before VIRTUAL_ENV clearing; also the shfmt form of the one above.
    "ad0dc15b4bf4313753e81087f9a9b0213e42e71624b87e26773c7106a1c9002d",
    # Shim before PTC-76 PLANE_TOOLCHAIN quote stripping.
    "c9988cb07cc0aa7ef1f64a7e51fa51d03fc8d1b11bdab908588b86792a597eaf",
    # Shim before values moved from .plane/ to config/.
    "bd2e746a754eb1a714b48135e8762dac31944cbe377a5ee781f24ebaf29b3eb6",
    # Shim before the prompt subcommand (PTC-126).
    "3a8d45936fdf925b083c0d6ca38830f967e44c096fb56cee93435a1ecfccbc4a",
    # Shim before the mcp subcommand was removed (Plane Cloud OAuth, PTC-75).
    "7c875112fca2ff9df21d9b61689d338b3c4e044f91cd65de76d4465cf295b996",
}
SETTING_NAMES = ("PLANE_MCP_URL", "PLANE_WORKSPACE", "PLANE_PROJECT")
# Installs before the move kept the values in .plane/ behind this file; revert still removes it.
GITIGNORE = (
    "# Local Plane values, secrets and switch state; never commit them.\n"
    "local.env\n*.enc.env\nenable-backup.json\n.plane-*\n.backup-*\n"
)
# Appended to config/.gitignore, where the values, the encrypted key and the switch baseline live.
CONFIG_IGNORE = (
    "# plane-toolchain:begin\n"
    "# Local Plane values, secrets and switch state; never commit them.\n"
    "local.env\n*.enc.env\nenable-backup.json\n.plane-*\n.backup-*\n"
    "# plane-toolchain:end\n"
)
# Ignored files the installer never creates but leaves behind on revert.
LOCAL_FILES = ("local.env", "plane.enc.env", "enable-backup.json")
# The local stdio facade, started by the shim; it reads PLANE_API_KEY from the environment.
MCP_ENTRY = {"command": "bash", "args": [".plane/plane.sh", "mcp"]}
# The hosted OAuth entry (PTC-75 to PTC-198); revert still recognises it.
HOSTED_MCP_ENTRY = {"type": "http", "url": "https://mcp.plane.so/http/mcp"}
HOOK_GROUP = {
    "hooks": [
        {
            "type": "command",
            "command": 'f="$(git rev-parse --show-toplevel)/.plane/plane.sh"; '
            '[ ! -f "$f" ] || bash "$f" session',
            "timeout": 5,
        }
    ]
}
LEGACY_CODEX_BLOCK = (
    "# plane-toolchain:begin\n"
    "[mcp_servers.plane]\n"
    'command = "bash"\n'
    'args = [".plane/plane.sh", "mcp"]\n'
    "# plane-toolchain:end\n"
)
# Codex passes only the variables named here to a stdio server.
CODEX_BLOCK = (
    "# plane-toolchain:begin\n"
    "[mcp_servers.plane]\n"
    'command = "bash"\n'
    'args = [".plane/plane.sh", "mcp"]\n'
    'env_vars = ["PLANE_API_KEY", "PLANE_TOOLCHAIN", "SOPS_AGE_KEY", "SOPS_AGE_KEY_FILE", "XDG_CONFIG_HOME"]\n'
    "# plane-toolchain:end\n"
)
# Grok Build reads project MCP servers from .grok/config.toml. No env block: the shim resolves the key.
GROK_BLOCK = (
    "# plane-toolchain:begin\n"
    "[mcp_servers.plane]\n"
    'command = "bash"\n'
    'args = [".plane/plane.sh", "mcp"]\n'
    "# plane-toolchain:end\n"
)
HOSTED_CODEX_BLOCK = (
    "# plane-toolchain:begin\n"
    "[mcp_servers.plane]\n"
    'url = "https://mcp.plane.so/http/mcp"\n'
    "# plane-toolchain:end\n"
)
# Must match the awaiting-decision label definition used in the toolchain's own project.
LABEL = {
    "name": "awaiting-decision",
    "color": "#EF4444",
    "description": "Agent is blocked until a human answers the question in the latest comment.",
}
# Directories the installer may create and, once empty, remove again (children before parents).
DIRECTORIES = (
    ".plane",
    "config",
    ".claude",
    ".codex",
    ".grok",
    ".agents",
    ".claude/skills",
    ".agents/skills",
    ".claude/skills/plane-tasks",
    ".agents/skills/plane-tasks",
    ".claude/skills/plane-tasks-selfhosted",
    ".agents/skills/plane-tasks-selfhosted",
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


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def insert_file(content, *, reuse=False, also=(), digests=(), digest=sha256_text):
    def insert(old):
        # Revert keeps an identical .gitignore while ignored local files remain.
        if old is not None and not (reuse and old == content):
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
    for block in (BLOCK, HOSTED_BLOCK, PRE_CONFIG_BLOCK, LEGACY_BLOCK):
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
    if HOOK_GROUP in groups:
        raise ValueError("already has the Plane SessionStart hook")
    groups.append(HOOK_GROUP)
    return dump(data)


def remove_hook(text, created, data=None):
    data = load(text) if data is None else data
    hooks = data.get("hooks", {})
    groups = hooks.get("SessionStart", []) if isinstance(hooks, dict) else None
    if not isinstance(groups, list) or HOOK_GROUP not in groups:
        raise Changed("Plane SessionStart hook changed since installation")
    groups.remove(HOOK_GROUP)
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
}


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


def skill_paths(target, selected_paths=SKILL_PATHS):
    """Skill copies to write. A client skills directory that is a symlink to the other
    client's real skills directory shares that copy; any other symlink is refused by guard."""
    paths = list(selected_paths)
    root = target.resolve()
    for rel in selected_paths:
        skills = Path(rel).parents[1]
        others = [Path(other).parents[1] for other in selected_paths if other != rel]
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
            (rel, "skill-selfhosted" if platform == "selfhosted" else "skill")
            for rel in skill_paths(target, selected)
        ),
    ]


def installation_kinds(receipt):
    """Resolve the skill from the recorded platform; old receipts default to Cloud."""
    platform = receipt.get("platform", "cloud")
    if platform == "cloud":
        return KINDS
    if platform != "selfhosted":
        raise ValueError("Invalid installation platform")
    return {
        **KINDS,
        "skill-selfhosted": insert_file(
            SELFHOSTED_SKILL, also=(SELFHOSTED_SKILL.replace("\n", "\r\n"),)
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
            result[rel] = kinds[entry["kind"]][1](text, entry.get("created") is True)
        except (ValueError, tomllib.TOMLDecodeError) as error:
            if unreached:
                continue
            raise Changed(f"{rel}: {error}") from None
    return result


def local_env(toolchain, values):
    if any(ord(c) < 32 or ord(c) == 127 for c in str(toolchain)):
        raise ValueError("toolchain: control characters are not allowed")
    lines = [f"PLANE_TOOLCHAIN={toolchain}", "PLANE_ENABLED=false"]
    for name, value in values.items():
        if value is not None:
            if not value or any(c.isspace() or c in "\"'#$`\\" for c in value):
                raise ValueError(f"{name}: invalid value")
            lines.append(f"{name}={value}")
    return (
        "# Non-secret local Plane values. Never put PLANE_API_KEY here.\n" + "\n".join(lines) + "\n"
    )


def relative_toolchain(toolchain, target):
    """The toolchain as a path relative to the project, so local.env names no absolute path.

    plane.sh and doctor resolve it against the checkout that holds the local.env file."""
    return os.path.relpath(Path(toolchain).resolve(), target)


RELEASE_DIRECTORY = re.compile(r"plane-mcp-[a-z]+-v(\d+(?:\.\d+)*)")


def release_version(path):
    """The numeric version of a plane-mcp-<platform>-v<version> directory name, else None."""
    found = RELEASE_DIRECTORY.fullmatch(Path(str(path)).name)
    return tuple(int(part) for part in found[1].split(".")) if found else None


def with_relative_toolchain(text, target, notes=None):
    """local.env text with PLANE_TOOLCHAIN brought up to the toolchain that is running.

    An absolute value for this toolchain becomes relative. A value that names another extracted
    release directory (plane-mcp-<platform>-v<version>) is repointed to this toolchain, so the
    shim does not keep running the release that the owner just replaced; each such change adds
    a line to notes. Any other value, and every other line, is left as it is."""
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        value = env_values(line).get("PLANE_TOOLCHAIN")
        if not value:
            continue
        resolved = Path(value) if os.path.isabs(value) else target / value
        current = resolved.resolve() == SOURCE
        if (os.path.isabs(value) and current) or (
            not current and release_version(value) is not None
        ):
            ending = line[len(line.rstrip("\r\n")) :]
            relative = relative_toolchain(SOURCE, target)
            lines[index] = f"PLANE_TOOLCHAIN={relative}{ending}"
            if notes is not None and not current:
                notes.append(f"PLANE_TOOLCHAIN now names this release ({relative}), not {value}.")
    return "".join(lines)


def local_path(target):
    """config/local.env; .plane/local.env only for an install not yet moved (never both)."""
    config = guard(target, "config/local.env")
    legacy = guard(target, ".plane/local.env")
    return legacy if legacy.exists() and not config.exists() else config


def missing_values(text):
    """Names of the settings still unset or empty in local.env text (values are never shown)."""
    found = env_values(text)
    return [name for name in SETTING_NAMES if not found.get(name)]


def env_values(text):
    """The PLANE_ assignments in local.env text, normalised as the shim and session read them."""
    return dict(session_reader().assignments(text, ("PLANE_[A-Z_]+",)))


def session_reader():
    """The session module, loaded from the toolchain so the installer shares its env parser."""
    import importlib.util  # noqa: PLC0415 - only needed once

    name = "_plane_session_reader"
    if name not in sys.modules:
        path = SOURCE / "src/plane_toolchain/session.py"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def apply(target, values=None, toolchain=SOURCE, preapprove=True, platform=None):
    target = target.resolve(strict=True)
    receipt_path = guard(target, RECEIPT)
    resumed = None
    metadata = {}
    if platform not in (None, "cloud", "selfhosted"):
        raise ValueError("platform must be cloud or selfhosted")
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_text())
        recorded_platform = receipt.get("platform", "cloud")
        if platform is not None and platform != recorded_platform:
            raise ValueError("Platform changed; revert, then apply again")
        platform = recorded_platform
        if receipt.get("reverting") is True:
            raise ValueError("A revert was interrupted; run revert again to finish it")
        if receipt.get("updating") is True:
            raise ValueError(UPDATE_INTERRUPTED)
        if receipt.get("pending") is not True:
            reverted(target, receipt)
            print("Plane integration already installed")
            for note in outdated(target, receipt):
                print(note)
            return
        entries = receipt.get("entries")
        if not isinstance(entries, dict) or not set(entries) <= PLANNED:
            raise ValueError("Invalid installation receipt")
        resumed = receipt
        print("Finishing an interrupted installation")
        recorded = receipt["entries"].get(".claude/settings.json", {}).get("approval")
        if recorded and (recorded == "declined") != (not preapprove):
            print(
                f"Keeping the recorded pre-approval choice ({recorded}) from the interrupted "
                "run; revert, then apply again to change it."
            )
    platform = platform or "cloud"
    if platform == "selfhosted":
        metadata = {"platform": platform}
    kinds = installation_kinds(metadata)
    changes, entries = {}, {}
    if resumed is None:
        for rel, kind in plan(target, preapprove, platform):
            old = read(guard(target, rel))
            try:
                changes[rel] = kinds[kind][0](old)
            except (ValueError, tomllib.TOMLDecodeError) as error:
                raise ValueError(f"{rel}: {error}") from None
            entries[rel] = {"kind": kind, "created": old is None, "before": fingerprint(old)}
            if rel == ".claude/settings.json":
                # Whether apply put `plane` in enabledMcpjsonServers; revert acts on the kind.
                entries[rel]["approval"] = (
                    "added"
                    if kind == "settings-json"
                    else "declined"
                    if not preapprove
                    else "listed"
                )
        created = [
            name
            for name in DIRECTORIES
            if not (target / name).exists() and not linked(target, name)
        ]
    else:
        # Files marked done must be intact. Others get their change now, also when the user
        # edited or created them since; then the installer did not create them.
        entries, created = resumed["entries"], resumed.get("directories", [])
        for rel, entry in entries.items():
            if entry.get("done") is True:
                continue
            old = read(guard(target, rel))
            if old is not None and fingerprint(old) != entry.get("before", False):
                try:
                    kinds[entry["kind"]][1](old, entry.get("created") is True)
                    continue  # written, but the receipt was not marked before the crash
                except (ValueError, tomllib.TOMLDecodeError):
                    entry["created"] = False
            try:
                changes[rel] = kinds[entry["kind"]][0](old)
            except (ValueError, tomllib.TOMLDecodeError) as error:
                raise ValueError(f"{rel}: {error}") from None
        done = {k: v for k, v in entries.items() if v.get("done") is True}
        if done:
            reverted(target, {**resumed, "entries": done, "pending": False})
    local = local_path(target)
    shown = local.relative_to(target).as_posix()
    seeded = (
        None if local.exists() else local_env(relative_toolchain(toolchain, target), values or {})
    )
    # The pending receipt goes first, so a crash or OSError midway leaves something revert
    # (or a repeat apply) can finish from; the final receipt replaces it last.
    receipt = {"version": 1, "directories": created, "entries": entries, **metadata}
    write(receipt_path, json.dumps({**receipt, "pending": True}, indent=2) + "\n")
    for rel, text in changes.items():
        write(target / rel, text)
        entries[rel]["done"] = True
        write(receipt_path, json.dumps({**receipt, "pending": True}, indent=2) + "\n")
    if seeded is not None:
        write(local, seeded, 0o600)
    for entry in entries.values():
        entry.pop("before", None)
        entry.pop("done", None)
    write(receipt_path, json.dumps(receipt, indent=2) + "\n")
    print("Installed Plane integration; review the diff before committing.")
    missing = missing_values(seeded if seeded is not None else local.read_text())
    if missing:
        names = ", ".join(missing[:-1]) + (" and " if len(missing) > 1 else "") + missing[-1]
        print(f"Set {names} in {shown}.")
    print("Then run '.plane/plane.sh enable' and restart Codex or Claude sessions.")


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
        elif entry["kind"] == "block" and BLOCK not in text and HOSTED_BLOCK in text:
            notes.append(
                f"{rel}: Plane block predates the local facade and its write-verification rule. "
                "Revert, then apply again to get the current block."
            )
        elif entry["kind"] == "block" and BLOCK not in text and HOSTED_BLOCK in text:
            notes.append(
                f"{rel}: Plane block predates the local facade and its write-verification rule. "
                "Revert, then apply again to get the current block."
            )
        elif entry["kind"] == "block" and BLOCK not in text and PRE_CONFIG_BLOCK in text:
            notes.append(
                f"{rel}: Plane block still names .plane/ for local values (now config/). "
                "Run update to get the current block."
            )
        if (
            entry["kind"] == "skill"
            and hashlib.sha256(text.encode()).hexdigest() in KNOWN_SKILL_SHA256
        ):
            notes.append(
                f"{rel}: skill is not the current version. Run update to update this installation."
            )
        hosted = False
        if entry["kind"] == "mcp-json":
            try:
                hosted = load(text).get("mcpServers", {}).get("plane") == HOSTED_MCP_ENTRY
            except (ValueError, AttributeError):
                pass
        elif entry["kind"] == "codex-toml":
            hosted = HOSTED_CODEX_BLOCK in text
        if hosted:
            notes.append(
                f"{rel}: plane entry is the hosted OAuth server, not the local facade. "
                "Run update to update this installation."
            )
        hosted = False
        if entry["kind"] == "mcp-json":
            try:
                hosted = load(text).get("mcpServers", {}).get("plane") == HOSTED_MCP_ENTRY
            except (ValueError, AttributeError):
                pass
        elif entry["kind"] == "codex-toml":
            hosted = HOSTED_CODEX_BLOCK in text
        if hosted:
            notes.append(
                f"{rel}: plane entry is the hosted OAuth server, not the local facade. "
                "Revert, then apply again to update this installation."
            )
        hosted = False
        if entry["kind"] == "mcp-json":
            try:
                hosted = load(text).get("mcpServers", {}).get("plane") == HOSTED_MCP_ENTRY
            except (ValueError, AttributeError):
                pass
        elif entry["kind"] == "codex-toml":
            hosted = HOSTED_CODEX_BLOCK in text
        if hosted:
            notes.append(
                f"{rel}: plane entry is the hosted OAuth server, not the local facade. "
                "Revert, then apply again to update this installation."
            )
        if entry["kind"] == "shim" and text != SHIM:
            if shim_digest(text) in SHIM_DIGESTS:
                notes.append(
                    f"{rel}: shim is not the current version. Run update "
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
    elif kind == "skill":
        if text in (SKILL, SKILL.replace("\n", "\r\n")):
            return text
        if sha256_text(text) in KNOWN_SKILL_SHA256:
            result = SKILL.replace("\n", eol(text))
    elif kind == "block":
        if any(found in text for found in variants(BLOCK)):
            return text
        for old in (HOSTED_BLOCK, PRE_CONFIG_BLOCK, LEGACY_BLOCK):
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
    paths = []
    if receipt.get("skills") != "uninstalled":
        paths = [(rel, kind) for rel in skill_paths(target, skills)]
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


def update(target):
    """Bring an intact install up to the current files without reverting it.

    Files that equal an earlier installer version are replaced, files the current installer adds
    are installed, and anything edited is left alone and named. Receipt entries for files that
    already existed stay as they are, so revert still restores the original project. In
    config/local.env it only rewrites PLANE_TOOLCHAIN: an absolute value that names this toolchain
    becomes relative, and a value that names another extracted release directory is repointed to
    this toolchain. It never touches the other values or the encrypted key."""
    target = target.resolve(strict=True)
    receipt_path, receipt, kinds = installed_receipt(target, resume_update=True)
    if receipt.get("pending") is True:
        receipt = settled_update(target, receipt)
        write(receipt_path, json.dumps(receipt, indent=2) + "\n")
        print("Finishing an interrupted update")
    entries = receipt["entries"]
    changes, added, notes = {}, {}, []
    for rel, entry in entries.items():
        text = read(guard(target, rel))
        if text is None:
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
        print(f"{'Added' if rel in added else 'Updated'} {rel}")
    for note in notes:
        print(note)
    print("Updated Plane integration; review the diff before committing.")


def revert(target):
    target = target.resolve(strict=True)
    receipt_path = guard(target, RECEIPT)
    if not receipt_path.exists():
        print("No installation receipt; nothing removed")
        return
    receipt = json.loads(receipt_path.read_text())
    changes = reverted(target, receipt)
    remove_created_key(target, receipt)
    # Ignored local files (values, encrypted key, switch baseline) are the user's to delete.
    plane = target / ".plane"
    ours = {"plane.sh", ".gitignore", "install.json"}
    kept = sorted(p.name for p in plane.iterdir() if p.name not in ours)
    if kept:
        changes.pop(".plane/.gitignore", None)
    config = target / "config"
    kept_config = (
        sorted(
            p.name for p in config.iterdir() if p.name in LOCAL_FILES or p.name.endswith(".enc.env")
        )
        if config.is_dir() and not config.is_symlink()
        else []
    )
    if kept_config:
        changes.pop("config/.gitignore", None)
    # As in apply, the receipt records progress: the text each entry will be left with goes
    # in first, then each entry is marked once restored. A rerun finishes from there.
    entries = receipt["entries"]
    for rel, text in changes.items():
        entries[rel]["after"] = fingerprint(text)
    write(receipt_path, json.dumps({**receipt, "reverting": True}, indent=2) + "\n")
    for rel, text in changes.items():
        if text is None:
            (target / rel).unlink()
        else:
            write(target / rel, text)
        entries[rel]["reverted"] = True
        write(receipt_path, json.dumps({**receipt, "reverting": True}, indent=2) + "\n")
    # Client directories go only if apply created them and they are still empty real
    # directories; one that cannot be removed is left and reported, never an error. They go
    # before the receipt, which lives in .plane/ and is the last thing to leave.
    left = []
    names = [n for n in receipt.get("directories", []) if n in DIRECTORIES and n != ".plane"]
    for name in sorted(names, key=lambda n: -n.count("/")):
        path = target / name
        if path.is_symlink() or not path.is_dir() or any(path.iterdir()):
            continue
        try:
            path.rmdir()
        except OSError:
            left.append(name)
    receipt_path.unlink()
    if plane.is_dir() and not plane.is_symlink() and not any(plane.iterdir()):
        plane.rmdir()
    # An install that reused the ignore rules revert kept finds config/ already there; it goes
    # once the last of those files has, like .plane/.
    if "config/.gitignore" in entries and config.is_dir() and not config.is_symlink():
        if not any(config.iterdir()):
            config.rmdir()
    print("Removed unchanged Plane integration")
    if left:
        print("Left in place (could not remove): " + ", ".join(left))
    if kept:
        print("Kept ignored local files in .plane/: " + ", ".join(kept))
    if kept_config:
        print("Kept ignored local files in config/: " + ", ".join(kept_config))


SKILL_KINDS = ("skill", "skill-selfhosted")


def write_receipt(path, receipt):
    write(path, json.dumps(receipt, indent=2) + "\n")


def stray_skills(target, receipt):
    """Copies of the other platform's skill, which would load beside the recorded one."""
    _, paths = platform_skill(receipt)
    other = SELFHOSTED_SKILL_PATHS if paths == SKILL_PATHS else SKILL_PATHS
    return [rel for rel in other if (target / rel).is_file()]


def skills(target, action):
    """Install, uninstall or update the platform skill of an intact installation.

    Every copy is recorded in the receipt, so revert stays exact. Uninstall removes only
    unchanged copies and records the choice, so update does not add the skill back."""
    if action not in ("install", "uninstall", "update"):
        raise ValueError("skills action must be install, uninstall or update")
    target = target.resolve(strict=True)
    receipt_path, receipt, kinds = installed_receipt(target)
    entries = receipt["entries"]
    kind, paths = platform_skill(receipt)
    recorded = [rel for rel, entry in entries.items() if entry["kind"] in SKILL_KINDS]
    changes, notes = {}, []
    if action == "install":
        receipt.pop("skills", None)
        added = []
        for rel in skill_paths(target, paths):
            text = read(guard(target, rel))
            if rel in entries:
                if text is None:  # removed by hand, or an interrupted install
                    changes[rel] = kinds[kind][0](None)
            elif text is not None:
                notes.append(f"{rel}: exists but is not recorded; left unchanged.")
            else:
                changes[rel] = kinds[kind][0](None)
                added.append(rel)
        receipt["directories"] = new_directories(target, receipt, added)
        for rel in added:
            entries[rel] = {"kind": kind, "created": True}
        # The receipt goes first: a rerun restores any recorded copy it cannot find.
        write_receipt(receipt_path, receipt)
        for rel, text in changes.items():
            write(target / rel, text)
            print(f"Installed {rel}")
        if not changes:
            print("Plane skill already installed; nothing changed.")
    elif action == "uninstall":
        removed = []
        for rel in recorded:
            path = target / rel
            text = read(guard(target, rel))
            if text is not None:
                try:
                    kinds[entries[rel]["kind"]][1](text, True)
                except ValueError:
                    notes.append(f"{rel}: changed since installation; left in place.")
                    continue
                path.unlink()
                print(f"Removed {rel}")
                if path.parent.relative_to(target).as_posix() in receipt.get("directories", []):
                    try:
                        path.parent.rmdir()
                    except OSError:
                        pass
            removed.append(rel)
        # Files go first: a rerun drops any recorded copy that is already gone.
        for rel in removed:
            del entries[rel]
        receipt["skills"] = "uninstalled"
        write_receipt(receipt_path, receipt)
        if not removed:
            print("No Plane skill is installed; nothing changed.")
    else:
        for rel in recorded:
            text = read(guard(target, rel))
            if text is None:
                notes.append(f"{rel}: missing; run skills install to restore it.")
                continue
            try:
                new = refreshed(entries[rel]["kind"], text, True, kinds)
            except ValueError:
                notes.append(f"{rel}: {UPDATE_HINT}")
                continue
            if new != text:
                changes[rel] = new
        for rel, text in changes.items():
            write(target / rel, text)
            print(f"Updated {rel}")
        if not recorded:
            print("No Plane skill is installed; run skills install to add it.")
        elif not changes:
            print("Plane skill already up to date; nothing changed.")
    for rel in stray_skills(target, receipt):
        notes.append(f"{rel}: skill for the other platform also loads here; remove it.")
    for note in notes:
        print(note)


def main_checkout(target):
    """The main checkout when target is a linked git worktree, else None."""
    argv = ["git", "-C", str(target), "rev-parse", "--absolute-git-dir", "--git-common-dir"]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, check=False)  # noqa: S603
    except OSError:
        return None
    lines = result.stdout.splitlines()
    if result.returncode != 0 or len(lines) != 2:
        return None
    gitdir, common = Path(lines[0]).resolve(), (target / lines[1]).resolve()
    if gitdir == common or common.name != ".git":
        return None
    return common.parent


def plane_like(name, entry):
    """Whether an MCP server entry is a Plane server, by its name or by what it runs."""
    text = json.dumps(entry, default=str).lower()
    marks = ("plane.so", "plane.sh", "plane_toolchain", "plane-mcp")
    return "plane" in name.lower() or any(mark in text for mark in marks)


def servers_in(path):
    """{name: entry} of the MCP servers a client config file registers; {} when absent."""
    text = read(path)
    if text is None:
        return {}
    if path.suffix == ".toml":
        servers = tomllib.loads(text).get("mcp_servers")
    else:
        servers = load(text).get("mcpServers")
    return servers if isinstance(servers, dict) else {}


def installation_findings(target):
    """Findings about the receipt, the managed files and the platform skill."""
    if not (target / RECEIPT).exists():
        if (target / ".plane/plane.sh").exists():
            return [
                (
                    "problem",
                    ".plane/plane.sh exists without .plane/install.json, so this installation "
                    "cannot be updated or reverted. Remove the Plane files by hand, then run apply.",
                )
            ]
        return [("problem", "No Plane installation found; run apply.")]
    try:
        _, receipt, _ = installed_receipt(target)
    except (ValueError, OSError) as error:
        return [("problem", f"{RECEIPT}: {error}.")]
    found = []
    for rel, entry in receipt["entries"].items():
        try:
            reverted(target, {**receipt, "entries": {rel: entry}})
        except ValueError as error:
            found.append(("problem", f"{error}; revert refuses until the text is restored."))
    found += [("problem", note) for note in outdated(target, receipt)]
    if receipt.get("skills") != "uninstalled":
        try:
            wanted = skill_paths(target, platform_skill(receipt)[1])
        except ValueError as error:
            found.append(("problem", str(error)))
            wanted = []
        found += [
            ("problem", f"{rel}: Plane skill not installed; run '.plane/plane.sh skills install'.")
            for rel in wanted
            if rel not in receipt["entries"]
        ]
    found += [
        ("problem", f"{rel}: skill for the other platform loads here too. Remove its directory.")
        for rel in stray_skills(target, receipt)
    ]
    return found


def tracked(target, rel):
    """Whether git tracks rel in the checkout at target; False outside a git checkout."""
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv
            ["git", "-C", str(target), "ls-files", "--error-unmatch", "--", rel],  # noqa: S607
            capture_output=True,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0


def local_findings(target, env, installed):
    """Findings about local.env layers, plaintext keys, the toolchain and the environment."""
    found = []
    main = main_checkout(target)
    layers = [p for p in (main and main / "config/local.env", target / "config/local.env") if p]
    values = {}
    # A relative PLANE_TOOLCHAIN is relative to the checkout whose local.env holds it.
    base = target
    for path in layers:
        if path.is_file():
            layer = env_values(path.read_text())
            for number, name in session_reader().unread_lines(path.read_text()):
                found.append(
                    (
                        "problem",
                        f"{path.relative_to(path.parent.parent)} line {number}: the shim and "
                        f"session reader do not read this {name} line. Write NAME=value with "
                        "no spaces around the equals sign and matching quotes.",
                    )
                )
            if layer.get("PLANE_TOOLCHAIN"):
                base = path.parent.parent
            values.update(layer)
    legacy = target / ".plane/local.env"
    if legacy.is_file() and (target / "config/local.env").is_file():
        old = env_values(legacy.read_text())
        differ = sorted(k for k, v in old.items() if k != "PLANE_API_KEY" and values.get(k) != v)
        if differ:
            found.append(
                (
                    "problem",
                    ".plane/local.env is ignored because config/local.env exists, but it sets "
                    f"{', '.join(differ)} differently. Move the values you want into "
                    "config/local.env, then delete .plane/local.env.",
                )
            )
        else:
            found.append(
                (
                    "problem",
                    ".plane/local.env is ignored because config/local.env exists, and it adds "
                    "nothing. Delete it, or run doctor --fix.",
                )
            )
    elif installed and not legacy.is_file() and not any(p.is_file() for p in layers):
        found.append(
            (
                "problem",
                "config/local.env is missing. Create it with PLANE_TOOLCHAIN, PLANE_WORKSPACE, "
                "PLANE_PROJECT and PLANE_ENABLED, as docs/project-install.md describes.",
            )
        )
    for rel in ("config/local.env", ".plane/local.env", ".env"):
        path = target / rel
        if path.is_file() and env_values(path.read_text()).get("PLANE_API_KEY"):
            found.append(
                (
                    "problem",
                    f"{rel} holds a plaintext PLANE_API_KEY. Move the key into "
                    "config/plane.enc.env with sops, delete the line, and rotate the key if the "
                    "file was ever shared.",
                )
            )
    toolchain = env.get("PLANE_TOOLCHAIN") or values.get("PLANE_TOOLCHAIN")
    base = target if env.get("PLANE_TOOLCHAIN") else base
    if toolchain and not (base / toolchain / "src/plane_toolchain/session.py").is_file():
        found.append(
            ("problem", f"PLANE_TOOLCHAIN does not name a plane-toolchain checkout: {toolchain}")
        )
    elif toolchain:
        real = (base / toolchain).resolve()
        owners = [target.resolve(), *([main.resolve()] if main else [])]
        if any(real == owner or real.is_relative_to(owner) for owner in owners):
            found.append(
                (
                    "problem",
                    f"PLANE_TOOLCHAIN resolves inside the project ({toolchain}), so the shim "
                    "refuses it. Deploy plane-toolchain outside the project and point "
                    "PLANE_TOOLCHAIN there.",
                )
            )
    if toolchain and release_version(toolchain) is not None:
        release = (base / toolchain).resolve()
        newer = sorted(
            (
                (release_version(sibling), sibling.name)
                for sibling in release.parent.glob("plane-mcp-*-v*")
                if (sibling / "src/plane_toolchain/session.py").is_file()
                and release_version(sibling) is not None
                and release_version(sibling) > release_version(release)
            ),
        )
        if newer:
            found.append(
                (
                    "warning",
                    f"PLANE_TOOLCHAIN names {release.name}, but {newer[-1][1]} is present. Run "
                    "that release's update.sh for this project to use it.",
                )
            )
    for rel in ("config/local.env", ".plane/local.env"):
        path = target / rel
        if path.is_symlink():
            found.append(
                (
                    "problem",
                    f"{rel} is a symlink, so the shim ignores it. Replace it with a regular file.",
                )
            )
        elif path.is_file() and tracked(target, rel):
            found.append(
                (
                    "problem",
                    f"{rel} is tracked by git, so the shim ignores it. Stop tracking it with: "
                    f"git rm --cached {rel}",
                )
            )
    names = (
        "PLANE_TOOLCHAIN",
        "PLANE_MCP_URL",
        "PLANE_WORKSPACE",
        "PLANE_PROJECT",
        "PLANE_ENABLED",
    )
    found += [
        (
            "warning",
            f"{name} is set in the environment and overrides a different value in "
            "config/local.env. Unset it to use the project's value.",
        )
        for name in names
        if name in env and name in values and env[name] != values[name]
    ]
    return found


def project_server_findings(target):
    """Findings about Plane servers registered beside, or switched off against, 'plane'."""
    found = []
    for rel in (".mcp.json", ".codex/config.toml", ".grok/config.toml", ".agents/mcp_config.json"):
        try:
            servers = servers_in(target / rel)
        except (ValueError, tomllib.TOMLDecodeError):
            found.append(("problem", f"{rel}: cannot be parsed, so its servers were not checked."))
            continue
        found += [
            (
                "problem",
                f"{rel}: server '{name}' is a second Plane server beside 'plane', so agents see "
                "two sets of Plane tools. Remove it.",
            )
            for name, entry in servers.items()
            if name != "plane" and plane_like(name, entry)
        ]
    for rel in (".claude/settings.json", ".claude/settings.local.json"):
        try:
            disabled = load(read(target / rel)).get("disabledMcpjsonServers")
        except ValueError:
            continue
        if isinstance(disabled, list) and "plane" in disabled:
            found.append(
                ("problem", f"{rel}: disabledMcpjsonServers turns off the plane server. Remove it.")
            )
    return found


def user_findings(target, env, home):
    """Findings about user-level servers and skills. Doctor reports these and never edits them."""
    found = []
    claude_dir = Path(env["CLAUDE_CONFIG_DIR"]) if env.get("CLAUDE_CONFIG_DIR") else None
    try:
        data = load(read((claude_dir or home) / ".claude.json"))
    except (ValueError, OSError):
        data = {}
    servers = data.get("mcpServers")
    found += [
        (
            "warning",
            f"Claude Code user-scope server '{name}' is a Plane server that loads in every "
            f"project. Remove it with: claude mcp remove {name} -s user",
        )
        for name, entry in (servers if isinstance(servers, dict) else {}).items()
        if plane_like(name, entry)
    ]
    projects = data.get("projects")
    local = projects.get(str(target)) if isinstance(projects, dict) else None
    local = local if isinstance(local, dict) else {}
    servers = local.get("mcpServers")
    for name, entry in (servers if isinstance(servers, dict) else {}).items():
        if name == "plane":
            found.append(
                (
                    "problem",
                    "Claude Code local-scope server 'plane' replaces this project's .mcp.json "
                    "entry. Remove it in this project with: claude mcp remove plane -s local",
                )
            )
        elif plane_like(name, entry):
            found.append(
                (
                    "warning",
                    f"Claude Code local-scope server '{name}' is a second Plane server here. "
                    f"Remove it in this project with: claude mcp remove {name} -s local",
                )
            )
    disabled = local.get("disabledMcpjsonServers")
    if isinstance(disabled, list) and "plane" in disabled:
        found.append(
            (
                "problem",
                "Claude Code has turned off this project's plane server. Turn it on again "
                "with /mcp, or run: claude mcp reset-project-choices",
            )
        )
    codex_home = Path(env["CODEX_HOME"]) if env.get("CODEX_HOME") else home / ".codex"
    try:
        servers = servers_in(codex_home / "config.toml")
    except (ValueError, OSError, tomllib.TOMLDecodeError):
        servers = {}
    found += [
        (
            "warning",
            f"Codex user-level server '{name}' is a Plane server that loads in every project. "
            f"Remove it with: codex mcp remove {name}",
        )
        for name, entry in servers.items()
        if plane_like(name, entry)
    ]
    for skills_dir in (
        (claude_dir or home / ".claude") / "skills",
        home / ".agents/skills",
        codex_home / "skills",
    ):
        if skills_dir.is_dir():
            found += [
                (
                    "warning",
                    f"User-level skill {path} loads in every project and can contradict this "
                    "project's Plane skill. Remove that directory.",
                )
                for path in sorted(skills_dir.iterdir())
                if path.name.startswith("plane") and (path / "SKILL.md").is_file()
            ]
    return found


def redundant_legacy(target):
    """.plane/local.env when config/local.env makes it unused and it holds nothing else."""
    legacy, config = target / ".plane/local.env", target / "config/local.env"
    if legacy.is_symlink() or not legacy.is_file() or not config.is_file():
        return None
    old, new = env_values(legacy.read_text()), env_values(config.read_text())
    if "PLANE_API_KEY" in old or any(new.get(k) != v for k, v in old.items()):
        return None
    return legacy


def doctor(target, fix=False, env=None, home=None):
    """Report conflicting Plane configuration; return 1 while a problem remains, else 0.

    A problem breaks Plane work or makes it unpredictable; a warning is a likely surprise the
    owner may have chosen. Secret values are never shown. --fix applies only repairs inside the
    project that lose nothing: update refreshes stale installed files, and an unused
    .plane/local.env that holds no other value is deleted. User-level files are never changed."""
    target = target.resolve(strict=True)
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    if fix:
        try:
            receipt = installed_receipt(target)[1]
        except (ValueError, OSError):
            receipt = None
        if receipt is not None and outdated(target, receipt):
            update(target)
        legacy = redundant_legacy(target)
        if legacy is not None:
            legacy.unlink()
            print("Removed .plane/local.env, which config/local.env made unused.")
    installation = installation_findings(target)
    installed = (target / RECEIPT).exists()
    findings = (
        installation
        + local_findings(target, env, installed)
        + project_server_findings(target)
        + user_findings(target, env, home)
    )
    for level, message in findings:
        print(f"{level}: {message}")
    problems = sum(level == "problem" for level, _ in findings)
    if findings:
        print(f"{problems} problem(s), {len(findings) - problems} warning(s).")
    else:
        print("No conflicting Plane configuration found.")
    return 1 if problems else 0


KEY_FILE = "config/plane.enc.env"
KEY_PATTERN = re.compile(r"[A-Za-z0-9_.-]+")
KEY_NOTE = (
    "No Plane API key saved. Later, put PLANE_API_KEY in the environment of the process that "
    "starts Plane, or encrypt it with sops into config/plane.enc.env (docs/project-install.md)."
)
SOPS_URL = "https://github.com/getsops/sops"
SOPS_ARGS = ("--input-type", "dotenv", "--output-type", "dotenv")


def user_config():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def age_key_file():
    """The age key file plane.sh would use, or None. SOPS_AGE_KEY(_FILE) win."""
    if os.environ.get("SOPS_AGE_KEY"):
        return None
    given = os.environ.get("SOPS_AGE_KEY_FILE")
    if given:
        return Path(given) if Path(given).is_file() else None
    for path in (
        user_config() / "sops/age/keys.txt",
        Path.home() / "Library/Application Support/sops/age/keys.txt",
    ):
        if path.is_file():
            return path
    return None


def have_age_key():
    return bool(os.environ.get("SOPS_AGE_KEY")) or age_key_file() is not None


def sops_env():
    env = dict(os.environ)
    found = age_key_file()
    if found and not env.get("SOPS_AGE_KEY"):
        env["SOPS_AGE_KEY_FILE"] = str(found)
    return env


def decrypt_key(path):
    """PLANE_API_KEY held by an encrypted dotenv file, or None. Never prints it."""
    sops = shutil.which("sops")
    if not sops or not have_age_key():
        return None
    done = subprocess.run(  # noqa: S603
        [sops, "decrypt", *SOPS_ARGS, str(path)],
        capture_output=True,
        text=True,
        env=sops_env(),
        check=False,
    )
    if done.returncode != 0:
        return None
    for line in done.stdout.splitlines():
        if line.startswith("PLANE_API_KEY=") and len(line) > len("PLANE_API_KEY="):
            return line.split("=", 1)[1]
    return None


def key_resolves(target):
    if os.environ.get("PLANE_API_KEY"):
        return True
    main = main_checkout(target)
    paths = [target / "config/plane.enc.env", target / ".plane/plane.enc.env"]
    if main:
        paths += [main / "config/plane.enc.env", main / ".plane/plane.enc.env"]
    paths.append(user_config() / "plane-toolchain/plane.enc.env")
    return any(p.is_file() and decrypt_key(p) for p in paths)


def create_age_key():
    path = user_config() / "sops/age/keys.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(  # noqa: S603
        [shutil.which("age-keygen"), "-o", str(path)], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise ValueError("age-keygen failed; no key created")
    path.chmod(0o600)
    print(f"Created an age key at {path}")


def age_recipient():
    """Recipient from the first `# public key: age1...` line, else `age-keygen -y`."""
    env = os.environ.get("SOPS_AGE_KEY")
    found = age_key_file()
    text = env if env else (found.read_text() if found else "")
    match = re.search(r"^#\s*public key:\s*(age1[0-9a-z]+)\s*$", text, re.MULTILINE)
    if match:
        return match.group(1)
    keygen = shutil.which("age-keygen")
    done = (
        subprocess.run(  # noqa: S603
            [keygen, "-y"], input=text, capture_output=True, text=True, check=False
        )
        if keygen
        else None
    )
    out = done.stdout.strip().splitlines() if done and done.returncode == 0 else []
    if not out or not out[-1].startswith("age1"):
        raise ValueError("Could not derive an age recipient; no key saved")
    return out[-1]


def save_key(target, key):
    """Encrypt the key into config/plane.enc.env; True when the installer created the file."""
    sops = shutil.which("sops")
    if not sops:
        print(f"sops not found, so no key was saved. Install it from {SOPS_URL}. {KEY_NOTE}")
        return False
    if not have_age_key():
        if not shutil.which("age-keygen"):
            print(f"No age key and no age-keygen found, so no key was saved. {KEY_NOTE}")
            return False
        if input("No age key found. Create one now? [y/N] ").strip().lower() not in ("y", "yes"):
            print(KEY_NOTE)
            return False
        create_age_key()
    destination = guard(target, KEY_FILE)
    if destination.exists():
        print(f"{KEY_FILE} already exists; left unchanged. {KEY_NOTE}")
        return False
    done = subprocess.run(  # noqa: S603
        [
            sops,
            "encrypt",
            "--age",
            age_recipient(),
            *SOPS_ARGS,
            "/dev/stdin",
        ],
        input=f"PLANE_API_KEY={key}\n",
        capture_output=True,
        text=True,
        env=sops_env(),
        check=False,
    )
    if done.returncode != 0 or not done.stdout:
        raise ValueError("sops could not encrypt the key; nothing saved")
    write(destination, done.stdout, mode=0o600)
    destination.chmod(0o600)
    if decrypt_key(destination) != key:
        destination.unlink()
        raise ValueError("The encrypted key did not decrypt to the same value; nothing saved")
    print(f"Saved encrypted key to {KEY_FILE}")
    return True


def offer_key(target, interactive):
    """Optionally store the API key encrypted; never prompt without a terminal."""
    if key_resolves(target):
        return
    if not interactive:
        print(KEY_NOTE)
        return
    key = getpass.getpass("Paste your Plane API key (input hidden, Enter to skip): ").strip()
    if not key:
        print(KEY_NOTE)
        return
    if not KEY_PATTERN.fullmatch(key):
        print(f"The key has characters a Plane API key does not use; nothing saved. {KEY_NOTE}")
        return
    try:
        created = save_key(target, key)
    except ValueError as error:
        print(error)
        return
    if created:
        receipt_path = guard(target, RECEIPT)
        receipt = json.loads(receipt_path.read_text())
        write(receipt_path, json.dumps({**receipt, "encrypted_key": KEY_FILE}, indent=2) + "\n")


def remove_created_key(target, receipt):
    """Delete the encrypted key only when the receipt says the installer created it."""
    if receipt.get("encrypted_key") == KEY_FILE:
        path = guard(target, KEY_FILE)
        if path.is_file() and not path.is_symlink():
            path.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "operation",
        choices=[
            "apply",
            "update",
            "revert",
            "label",
            "doctor",
            "skills-install",
            "skills-uninstall",
            "skills-update",
        ],
    )
    parser.add_argument("target", type=Path, help="target project checkout")
    parser.add_argument(
        "--platform",
        choices=("cloud", "selfhosted"),
        help="apply only: target platform (default cloud)",
    )
    parser.add_argument("--url", help="hosted MCP endpoint written to config/local.env")
    parser.add_argument("--workspace", help="workspace slug written to config/local.env")
    parser.add_argument("--project", help="project UUID written to config/local.env")
    parser.add_argument(
        "--no-preapprove",
        action="store_true",
        help="apply only: do not add plane to enabledMcpjsonServers in .claude/settings.json",
    )
    parser.add_argument(
        "--no-key-prompt",
        action="store_true",
        help="apply only: never ask for the Plane API key",
    )
    parser.add_argument(
        "--fix",
        action="store_true",
        help="doctor only: apply the repairs inside the project that lose nothing",
    )
    args = parser.parse_args(argv)
    try:
        if args.operation == "apply":
            values = {
                "PLANE_MCP_URL": args.url,
                "PLANE_WORKSPACE": args.workspace,
                "PLANE_PROJECT": args.project,
            }
            apply(
                args.target,
                values,
                preapprove=not args.no_preapprove,
                platform=args.platform,
            )
            offer_key(
                args.target.resolve(strict=True),
                not args.no_key_prompt and sys.stdin.isatty(),
            )
        elif args.operation == "update":
            update(args.target)
        elif args.operation == "label":
            label(args.target)
        elif args.operation == "doctor":
            sys.exit(doctor(args.target, fix=args.fix))
        elif args.operation.startswith("skills-"):
            skills(args.target, args.operation.removeprefix("skills-"))
        else:
            revert(args.target)
    except (ValueError, OSError) as error:
        sys.exit(str(error))
    except Exception as error:  # noqa: BLE001 - one line, never a traceback
        sys.exit(f"Installer failed ({type(error).__name__}): {error}")


if __name__ == "__main__":
    main()
