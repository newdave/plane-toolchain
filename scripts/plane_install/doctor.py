"""The doctor command: report and optionally repair a project installation."""

import json
import os
import subprocess
import tomllib
from pathlib import Path

from .constants import HELPER_PATHS, RECEIPT
from .kinds import load
from .localenv import env_values, release_version, session_reader
from .release import data_directory, resolve_without_pin
from .receipt import read, reverted, skill_paths
from .skills import stray_skills
from .update import installed_receipt, outdated, platform_skill, update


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
    found += [
        (
            "problem",
            f"{rel}: launcher helper is not installed, so .plane/plane.sh cannot run. Run update.",
        )
        for rel in HELPER_PATHS
        if rel not in receipt["entries"]
    ]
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


def local_findings(target, env, installed, home=None):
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
                "config/local.env is missing. Create it with PLANE_WORKSPACE, PLANE_PROJECT and "
                "PLANE_ENABLED, as docs/project-install.md describes.",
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
    if toolchain and (base / toolchain / "src/plane_toolchain/session.py").is_file():
        found.append(
            (
                "info",
                f"Toolchain: {(base / toolchain).resolve()}, because PLANE_TOOLCHAIN names it.",
            )
        )
    elif not toolchain:
        resolved = resolve_without_pin(env, home)
        if resolved:
            found.append(("info", f"Toolchain: {resolved[0]}, found as {resolved[1]}."))
        else:
            data = data_directory(env, home)
            found.append(
                (
                    "problem",
                    "PLANE_TOOLCHAIN is not set and no toolchain is deployed. Run the installer's "  # noqa: S608
                    f"apply or update command from a release or clone to deploy one in {data}, "
                    "or set PLANE_TOOLCHAIN in config/local.env.",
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
        + local_findings(target, env, installed, home)
        + project_server_findings(target)
        + user_findings(target, env, home)
    )
    for level, message in findings:
        print(f"{level}: {message}")
    problems = sum(level == "problem" for level, _ in findings)
    warnings = sum(level == "warning" for level, _ in findings)
    if problems or warnings:
        print(f"{problems} problem(s), {warnings} warning(s).")
    else:
        print("No conflicting Plane configuration found.")
    return 1 if problems else 0
