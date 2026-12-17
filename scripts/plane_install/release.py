"""The toolchain copy that apply and update deploy into the user data directory.

The file set comes from scripts/release-files.txt, the list that scripts/build-release-archives.sh
packages, so a deployed copy holds the same files as the release archive for its platform. The
list is read from the running toolchain, which works from a clone and from an extracted release
alike (an extracted release has no .git)."""

import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from .constants import SOURCE

MANIFEST = "scripts/release-files.txt"

# The shim searches platforms in this order and uses the first that has a release.
PLATFORMS = ("cloud", "selfhosted", "stdio")

# Seconds to wait for `mise trust`, which takes a lock on mise's trust store.
TRUST_TIMEOUT = 30


def release_files(root=SOURCE):
    """Sorted relative paths of the runtime and installer files under root."""
    files = set()
    for line in (root / MANIFEST).read_text().splitlines():
        fields = line.split()
        if not fields or fields[0].startswith("#"):
            continue
        if len(fields) != 2 or fields[0] not in ("runtime", "installer"):
            raise ValueError(f"{MANIFEST}: cannot read the line {line!r}")
        pattern = fields[1]
        found = sorted(root.glob(pattern)) if "*" in pattern else [root / pattern]
        paths = [p for p in found if p.is_file()]
        if not paths:
            raise ValueError(f"The toolchain at {root} lacks {pattern}, which a release ships")
        files.update(p.relative_to(root).as_posix() for p in paths)
    return sorted(files)


def toolchain_version(root=SOURCE):
    return tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]


def home_directory(env=None, home=None):
    env = os.environ if env is None else env
    return Path(home) if home is not None else Path(env.get("HOME") or Path.home())


def data_directory(env=None, home=None):
    """XDG_DATA_HOME, or ~/.local/share when that is unset or empty, as the shim reads it."""
    env = os.environ if env is None else env
    if env.get("XDG_DATA_HOME"):
        return Path(env["XDG_DATA_HOME"])
    return home_directory(env, home) / ".local/share"


def release_name(platform, root=SOURCE):
    return f"plane-mcp-{platform}-v{toolchain_version(root)}"


def same_content(directory, files, root=SOURCE):
    """Whether every release file in directory is byte for byte the file under root."""
    for rel in files:
        copy = directory / rel
        if not copy.is_file() or copy.read_bytes() != (root / rel).read_bytes():
            return False
    return True


def trust(directory):
    """Mark the toolchain's mise.toml as trusted, by running `mise trust` inside directory.

    The shim runs uv from the toolchain directory, and mise refuses a configuration with
    templates, an environment and hooks until it is trusted. mise is optional, so nothing
    happens without it, and a failure is reported without stopping the installer."""
    mise = shutil.which("mise")
    config = directory / "mise.toml"
    if not mise or not config.is_file():
        return
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv
            [mise, "trust", "--quiet", str(config)],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=TRUST_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        print(f"mise trust did not finish in {directory} within {TRUST_TIMEOUT} seconds")
        return
    except OSError as error:
        print(f"Could not run mise trust in {directory}: {error}")
        return
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        reason = lines[-1] if lines else f"exit status {done.returncode}"
        print(f"mise trust failed in {directory}: {reason}")


def deploy(platform, target, replace=False, env=None, home=None):
    """Deploy this toolchain into the data directory and trust its mise configuration.

    Return the path of the copy. The trust step runs for a new copy, a reused copy and a
    toolchain that already runs from that directory, so an earlier deployment gains it on the
    next apply or update."""
    destination = place(platform, target, replace, env, home)
    trust(destination)
    return destination


def place(platform, target, replace=False, env=None, home=None):
    """Make sure the data directory holds this toolchain as plane-mcp-<platform>-v<version>.

    Return its path. It does nothing when the running toolchain already is that directory, and
    reuses a copy whose release files are identical. A copy with other content stops the
    installer unless replace is set. The copy is built in a temporary directory beside the
    destination and renamed into place, so the shim never sees a half-written release."""
    data = data_directory(env, home)
    project = target.resolve()
    if data.resolve() == project or data.resolve().is_relative_to(project):
        raise ValueError(
            f"The data directory {data} lies inside the project; set XDG_DATA_HOME to a "
            "directory outside it"
        )
    destination = data / release_name(platform)
    if destination.exists() and destination.resolve() == SOURCE.resolve():
        return destination
    files = release_files()
    if destination.exists():
        if same_content(destination, files):
            return destination
        if not replace:
            raise ValueError(
                f"{destination} already exists with different content, for example a development "
                "clone or an earlier build with the same version. It was left unchanged. Remove "
                "it, or run again with --replace-toolchain to replace it."
            )
    data.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".plane-mcp-", dir=data))
    staging.chmod(0o755)
    retired = None
    try:
        for rel in files:
            copy = staging / rel
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SOURCE / rel, copy)
            shutil.copymode(SOURCE / rel, copy)
        if destination.exists():
            retired = data / f".plane-mcp-old-{os.getpid()}"
            destination.rename(retired)
        staging.rename(destination)
    except BaseException:
        if retired is not None and not destination.exists():
            retired.rename(destination)
            retired = None
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        if retired is not None:
            shutil.rmtree(retired, ignore_errors=True)
    return destination


def release_key(path):
    """Numeric sort key of a release directory's version, so 0.10.0 sorts after 0.9.0.

    Like the shim, it ignores non-digits inside a part."""
    version = Path(str(path)).name.rpartition("-v")[2]
    return tuple(int(re.sub(r"\D", "", part) or 0) for part in version.split("."))


def search_order(env=None, home=None):
    """(path, description) of each location the shim tries when PLANE_TOOLCHAIN is not set."""
    data = data_directory(env, home)
    home = home_directory(env, home)
    candidates = [(data / "plane-toolchain", f"plane-toolchain in {data}")]
    for platform in PLATFORMS:
        usable = [
            p
            for p in data.glob(f"plane-mcp-{platform}-v*")
            if (p / "src/plane_toolchain/session.py").is_file()
        ]
        if usable:
            candidates.append(
                (max(usable, key=release_key), f"the newest {platform} release in {data}")
            )
            break
    candidates += [
        (home / "Projects/plane-toolchain", "~/Projects/plane-toolchain"),
        (home / "src/plane-toolchain", "~/src/plane-toolchain"),
    ]
    return candidates


def resolve_without_pin(env=None, home=None):
    """(path, why) of the toolchain the shim picks when nothing pins PLANE_TOOLCHAIN, else None."""
    for path, why in search_order(env, home):
        if (path / "src/plane_toolchain/session.py").is_file():
            return path, why
    return None
