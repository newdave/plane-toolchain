"""Set, remove and report the Plane Actions variables and secret on a GitHub repository.

    github_plane_config.py apply CHECKOUT REPO [--force-secret]
                                                 # needs PLANE_MCP_URL, PLANE_WORKSPACE,
                                                 # PLANE_PROJECT and PLANE_API_KEY in the env
    github_plane_config.py revert CHECKOUT [REPO] [--force-secret]
    github_plane_config.py check REPO

REPO is [HOST[:PORT]/]OWNER/REPO and is always passed to gh with -R, never taken from
`gh repo set-default`. The API key is read from the environment and goes to
`gh secret set` on stdin: never argv, a file or output. Variable values also go on stdin.
The receipt lives in a git-ignored directory of CHECKOUT because it names the repository.
It records the secret's update time from GitHub, so a secret rotated after apply is neither
overwritten nor deleted unless the owner passes --force-secret.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from plane_toolchain.settings import Settings

RECEIPT = Path(".agent-state/plane-toolchain/github-config.json")
VARIABLES = ("PLANE_ENABLED", "PLANE_MCP_URL", "PLANE_WORKSPACE", "PLANE_PROJECT")
SECRET_NAME = "PLANE_API_KEY"  # noqa: S105 - a name, not a value
# No part starts with "-", so gh can never read a value as an option.
REPO = re.compile(
    r"(?:[A-Za-z0-9][A-Za-z0-9.-]*"
    r"(?::(?:[1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5]))?"
    r"/)?"
    r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*"
)
RECEIPT_KEYS = {"repo", "variables", "secret", "secret_updated_at"}
HASH = re.compile(r"[0-9a-f]{64}")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def repository(value):
    if not REPO.fullmatch(value):
        raise ValueError("Expected a repository as [HOST[:PORT]/]OWNER/REPO")
    return value


def gh(repo, *args, data=None):
    """Run gh against repo and return stdout. Never echoes gh's output on failure."""
    env = {k: v for k, v in os.environ.items() if k != SECRET_NAME}
    env["GH_PROMPT_DISABLED"] = "1"
    kwargs = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, repo validated by REPO
            ["gh", *args, "-R", repo],  # noqa: S607
            capture_output=True,
            text=True,
            env=env,
            **kwargs,
        )
    except OSError:
        raise ValueError("Cannot run gh") from None
    if done.returncode:
        raise ValueError(f"gh {args[0]} {args[1]} failed (exit {done.returncode})")
    return done.stdout


def listing(repo):
    """Return ({variable name: value}, {secret name: update time}) currently on repo."""
    try:
        variables = json.loads(gh(repo, "variable", "list", "--json", "name,value"))
        secret_list = json.loads(gh(repo, "secret", "list", "--json", "name,updatedAt"))
        return (
            {v["name"]: v["value"] for v in variables},
            {s["name"]: s["updatedAt"] for s in secret_list},
        )
    except (json.JSONDecodeError, KeyError, TypeError):
        raise ValueError("Unexpected gh output") from None


def unique(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("Invalid receipt: duplicate entry")
    return dict(pairs)


def load(path):
    try:
        saved = json.loads(path.read_text(), object_pairs_hook=unique)
    except (OSError, json.JSONDecodeError):
        raise ValueError("Invalid receipt") from None
    if (
        not isinstance(saved, dict)
        or not {"repo", "variables", "secret"} <= set(saved) <= RECEIPT_KEYS
        or not (
            saved.get("secret_updated_at") is None or isinstance(saved["secret_updated_at"], str)
        )
        or not isinstance(saved["repo"], str)
        or not REPO.fullmatch(saved["repo"])
        or not isinstance(saved["secret"], bool)
        or not isinstance(saved["variables"], dict)
        or set(saved["variables"]) - set(VARIABLES)
        or not all(isinstance(h, str) and HASH.fullmatch(h) for h in saved["variables"].values())
    ):
        raise ValueError("Invalid receipt")
    return saved


def receipt_path(target):
    """Return the receipt path, refusing a symlink in any component below target."""
    current = target
    for part in RECEIPT.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("Refusing symlinked receipt paths")
    return current


def write_private(path, text):
    """Write text to path through an exclusive temp file (never a symlink), mode 0600."""
    if path.is_symlink():
        raise ValueError("Refusing symlinked receipt paths")
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.unlink(missing_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(temporary, flags, 0o600), "w") as output:
        output.write(text)
    os.replace(temporary, path)


def save(path, saved):
    path.parent.mkdir(parents=True, exist_ok=True)
    # The receipt names the repository. The ignore file stays after revert and also covers
    # the github-examples receipt in the same directory.
    write_private(path.parent / ".gitignore", "*\n")
    write_private(path, json.dumps(saved, indent=2) + "\n")


def secret_unchanged(saved, secret_names, force, action):
    """Refuse to touch a secret whose update time differs from the one recorded at apply."""
    if force or SECRET_NAME not in secret_names:
        return
    recorded = saved.get("secret_updated_at")
    if recorded is None or secret_names[SECRET_NAME] != recorded:
        raise ValueError(
            f"The secret changed since apply, or its update time was never recorded; "
            f"refusing to {action} it. Pass --force-secret to override"
        )


def apply(target, repo, env, force=False):
    settings = Settings.from_env(dict(env, PLANE_ENABLED="true"))
    values = {
        "PLANE_ENABLED": "true",
        "PLANE_MCP_URL": settings.url,
        "PLANE_WORKSPACE": settings.workspace,
        "PLANE_PROJECT": settings.project,
    }
    path = receipt_path(target)
    saved = load(path) if path.exists() else None
    if saved and saved["repo"] != repo:
        raise ValueError("The receipt belongs to another repository; revert it first")
    current, secret_names = listing(repo)
    owned = saved["variables"] if saved else {}
    for name in VARIABLES:
        if name in current and name not in owned:
            raise ValueError(f"{name} already exists and was not set by apply; refusing")
    for name, value in owned.items():
        if name in current and digest(current[name]) != value:
            raise ValueError(f"{name} changed since apply; refusing to overwrite")
    if SECRET_NAME in secret_names and not (saved and saved["secret"]):
        raise ValueError("The secret already exists and was not set by apply; refusing")
    if saved and saved["secret"]:
        secret_unchanged(saved, secret_names, force, "overwrite")
    # Record every name before setting any, so an interrupted apply can be reverted. The secret
    # is recorded up front too: apply refused a pre-existing one, so revert only removes ours.
    hashes = {name: digest(value) for name, value in values.items()}
    updated = saved.get("secret_updated_at") if saved else None
    save(
        path,
        {"repo": repo, "variables": hashes, "secret": True, "secret_updated_at": updated},
    )
    for name, value in values.items():
        gh(repo, "variable", "set", name, data=value)
    gh(repo, "secret", "set", SECRET_NAME, data=settings.key)
    # Record the update time GitHub gives the secret, so a later rotation is detectable.
    updated = listing(repo)[1].get(SECRET_NAME)
    save(
        path,
        {"repo": repo, "variables": hashes, "secret": True, "secret_updated_at": updated},
    )
    print(f"Set {len(values)} variables and the secret on {repo}")


def revert(target, repo, force=False):
    path = receipt_path(target)
    if not path.exists():
        print("No receipt; nothing removed")
        return
    saved = load(path)
    if repo and repo != saved["repo"]:
        raise ValueError("The receipt belongs to another repository")
    repo = saved["repo"]
    current, secret_names = listing(repo)
    for name, value in saved["variables"].items():
        if name in current and digest(current[name]) != value:
            raise ValueError(f"{name} changed since apply; refusing removal")
    if saved["secret"]:
        secret_unchanged(saved, secret_names, force, "delete")
    for name in saved["variables"]:
        if name in current:
            gh(repo, "variable", "delete", name)
    if saved["secret"] and SECRET_NAME in secret_names:
        gh(repo, "secret", "delete", SECRET_NAME)
    path.unlink()
    print(f"Removed what apply set on {repo}")


def check(repo):
    current, secret_names = listing(repo)
    for name in VARIABLES:
        print(f"{name}: {'set' if name in current else 'missing'}")
    print("secret:", "set" if SECRET_NAME in secret_names else "missing")


def main(argv, env):
    usage = (
        "Expected apply CHECKOUT REPO [--force-secret], "
        "revert CHECKOUT [REPO] [--force-secret] or check REPO"
    )
    if not argv:
        raise ValueError(usage)
    operation, rest = argv[0], argv[1:]
    force = operation in ("apply", "revert") and "--force-secret" in rest
    if force:
        rest = [word for word in rest if word != "--force-secret"]
    if operation == "apply" and len(rest) == 2:
        apply(Path(rest[0]).resolve(strict=True), repository(rest[1]), env, force)
    elif operation == "revert" and len(rest) in (1, 2):
        revert(Path(rest[0]).resolve(strict=True), repository(rest[1]) if rest[1:] else None, force)
    elif operation == "check" and len(rest) == 1:
        check(repository(rest[0]))
    else:
        raise ValueError(usage)


if __name__ == "__main__":
    try:
        main(sys.argv[1:], os.environ)
    except ValueError as error:
        sys.exit(str(error))
