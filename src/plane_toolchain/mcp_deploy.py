"""Reversible owner-approved MCP entry-point update; leave Docker settings intact."""

import ast
import hashlib
import json
import os
import pathlib
import stat
import subprocess
import sys
import time
from pathlib import Path

from plane_toolchain.legacy import (
    MCP,
    MCP_BACKUP_NAME,
    MCP_RECEIPT_NAME,
    NEUTRAL_MCP_BACKUP_NAME,
    NEUTRAL_MCP_RECEIPT_NAME,
    refusal,
)
from plane_toolchain.remote import (
    docker,
    guarded,
    hold_sigterm,
    program,
    release_sigterm,
    require_env,
    run_remote,
    say,
    validate_container_name,
    validate_host,
)


def git_tracked(root):
    """Return whether git tracks the host entry point; refuse when git cannot run."""
    try:
        result = subprocess.run(  # noqa: S603 - fixed git argv
            ["git", "-C", str(root), "ls-files", "--error-unmatch", "server.py"],  # noqa: S607 - git on PATH
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        raise ValueError(
            "Cannot run git to check the entry point; install git on the host"
        ) from None
    return result.returncode == 0


# sha256 of src/plane_toolchain/ce_tools.py at each released tag. A host entry point matching one
# was written by this toolchain even when its receipt is stale, so apply and revert may overwrite
# it. Shipped into the remote program. Every release that changes ce_tools.py appends its digest
# (tests/test_mcp_deploy.py checks this against the git tags; see CONTRIBUTING.md).
RELEASED_ENTRY_POINT_DIGESTS = (
    "1f37e0237fd6dabf9b141697d8220f533cb96067ccd6820b27a619167d905777",  # v0.1.0
    "3251a424debf574af740455e95abc4861c8edc7d2b4953fc2f29aa33700dc855",  # v0.2.0, v0.2.1
    "03902b5cd9c390c9b9fb07c75e4cd16ae7055ad02b86106ed8d798f98efef08c",  # v0.3.0 to v0.3.2
    "c0093a9f090704486570c0b3116decd524c3a13288ac47a2ba3adc7686b813d6",  # v0.4.0
    "858ae35eaf2e8bfef130769238afdbb5580cb45b9e95a154119708914745fd07",  # v0.5.0
    "5430d8b8ef62a4e48909d1f17443945e75103e2306868c65f0214a7d24ff853a",  # v0.5.1
)


# The plane-mcp-server and plane-sdk versions ce_tools.py was reviewed against (docs/extensions.md).
# `check` warns when the container differs; uv.lock pins the same plane-sdk for the contract test
# (tests/test_sdk_contract.py). Shipped into the remote program.
TESTED_VERSIONS = {"plane-mcp-server": "0.3.7", "plane-sdk": "0.3.3"}


def sha256(value):
    return hashlib.sha256(value).hexdigest()


def rewrite(target, content):
    """Overwrite target in place so the bind-mounted inode survives; flush and fsync.

    Deliberately not atomic: `server.py` is bind-mounted into the MCP container, and os.replace
    would give it a new inode the container may never see. A crash between truncate and fsync
    leaves an empty file or a prefix of `content`; `deploy` recognises that state through its
    pending receipt (or a prefix of the backup) and recovers from the backup, so apply and
    revert both still work. The backup (`NEUTRAL_MCP_BACKUP_NAME`, see legacy.py) holds the
    upstream original, not the previous install.
    """
    with open(target, "r+b") as handle:
        handle.truncate(0)
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


def write_atomic(path, data, mode=None):
    """Write str or bytes next to path, fsync, then os.replace: readers see old or new, never partial.

    A stale or symlinked temporary file is unlinked (the link, never its target) and a fresh one
    is created exclusively without following symlinks, then always given a mode before it is
    renamed into place: `mode`, else the mode of the regular file it replaces, else 0600 (private).
    """
    temporary = str(path) + ".tmp"
    if mode is None:
        try:
            held = os.lstat(path)  # lstat: a symlink target mode is never inherited
        except FileNotFoundError:
            held = None
        regular = held is not None and stat.S_ISREG(held.st_mode)
        mode = held.st_mode & 0o777 if regular else 0o600
    try:
        os.unlink(temporary)
    except FileNotFoundError:
        pass
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(temporary, flags, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data.encode() if isinstance(data, str) else data)
        handle.flush()
        os.fchmod(handle.fileno(), mode)
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    # Sync the directory so a power loss cannot bring back the older file.
    fsync_directory(pathlib.Path(path).parent)


def fsync_directory(directory):
    """Sync a directory so a rename or unlink survives power loss."""
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def legacy_state(root):
    """Sorted legacy-named files present in root: backup, receipt, receipt temp. Names only."""
    names = (MCP_BACKUP_NAME, MCP_RECEIPT_NAME, MCP_RECEIPT_NAME + ".tmp")
    return sorted(name for name in names if os.path.lexists(root / name))


def owned_digests(recorded):
    """Digests of entry points this tool may overwrite: installed, plus previous if pending."""
    digests = {recorded.get("installed")}
    if recorded.get("pending"):
        digests.add(recorded.get("previous"))
    digests.discard(None)
    return digests


def overwritable(current, recorded):
    """Whether apply or revert may replace current: receipt-owned or a shipped release (stale receipt).

    Only apply and revert use this; check compares bytes exactly and never calls it.
    """
    digest = sha256(current)
    return digest in owned_digests(recorded) or digest in RELEASED_ENTRY_POINT_DIGESTS


def interrupted_write(current, desired, recorded, backup):
    """Return whether current is what a killed in-place write of server.py leaves behind.

    That is an empty file or a prefix of the bytes being written: the desired entry point while
    the receipt is pending for it, or the backup while the receipt is pending or marked
    `reverting` (a killed apply rollback or revert writes one of those first). With a final
    receipt a shortened file is a host edit and never matches, nor does any foreign content.
    """
    if recorded.get("pending") and recorded.get("installed") == sha256(desired):
        if desired.startswith(current):
            return True
    marked = recorded.get("pending") or recorded.get("reverting")
    return bool(marked) and backup is not None and backup.startswith(current)


def plain_entry_point(content):
    """Return whether content is a bare upstream-style entry point (no defs or classes)."""
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError):
        return False
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    names |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    defs = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    return "get_header_mcp" in names and not any(isinstance(n, defs) for n in ast.walk(tree))


def container_versions(docker, container):
    """Return one operator line per tested package: its version in the container, with a warning
    when it differs from TESTED_VERSIONS or cannot be read. Read-only; never raises on a failed
    read, so the entry point comparison still decides the exit status."""
    script = (
        "import importlib.metadata as m\n"
        "for n in " + repr(tuple(TESTED_VERSIONS)) + ":\n"
        "    try:\n"
        "        print(n, m.version(n))\n"
        "    except m.PackageNotFoundError:\n"
        "        print(n, '-')\n"
    )
    try:
        out = docker("exec", container, "python", "-c", script, check=False, timeout=30).decode()
    except Exception:
        out = ""
    found = dict(line.split(" ", 1) for line in out.splitlines() if line.count(" ") == 1)
    lines = []
    for name, tested in TESTED_VERSIONS.items():
        version = found.get(name, "-")
        if version == "-":
            lines.append(f"WARNING: {name} version unreadable in the container (tested {tested})")
        elif version != tested:
            lines.append(f"WARNING: {name} {version} differs from tested {tested}; retest ce_tools")
        else:
            lines.append(f"{name} {version} (tested)")
    return lines


def inspect_state(docker, container):
    """Return (running, restarting, health status or None, restart count); no config leaves."""
    document = json.loads(docker("inspect", container))[0]
    state = document["State"]
    health = (state.get("Health") or {}).get("Status")
    return (
        bool(state.get("Running")),
        bool(state.get("Restarting")),
        health,
        document.get("RestartCount", 0),
    )


def wait_healthy(probe, sleep, attempts=45, stable=5):
    """Poll until running, not restarting, healthy and stable; True on success.

    With a healthcheck, two consecutive healthy probes pass. Without one, good probes
    must span `stable` seconds. A slow healthcheck (long interval or start_period) may
    need more attempts than the default 45.
    """
    baseline = None
    good = 0
    for attempt in range(attempts):
        if attempt:
            sleep(1)
        try:
            running, restarting, health, count = probe()
        except Exception:  # noqa: BLE001 - a failed probe counts as not yet healthy
            good = 0
            continue
        if baseline is None:
            baseline = count
        if count != baseline:
            return False
        ok = running and not restarting and health in (None, "healthy")
        good = good + 1 if ok else 0
        if good >= (2 if health else stable + 1):
            return True
    return False


def deploy(data, docker, tracked, probe=None, sleep=time.sleep):
    """Run one operation on the host entry point; return the operator message.

    docker(*args, **kw) -> bytes raises on failure unless check=False;
    tracked(root) -> bool never raises; probe() -> inspect_state tuple; sleep(seconds).
    """
    root = pathlib.Path(data["directory"]).resolve(strict=True)
    # Tripwire: refuse legacy-named state before reading or changing anything.
    found = legacy_state(root)
    if found:
        raise ValueError(refusal(found))
    target = root / "server.py"
    if target.is_symlink() or not target.is_file():
        raise ValueError("Expected regular MCP entry point")
    if tracked(root):
        raise ValueError("Refusing to edit tracked host file")
    current = target.read_bytes()
    operation = data["operation"]
    desired = data["source"].encode()
    compile(desired, str(target), "exec")
    if operation == "check":
        for line in container_versions(docker, data["container"]):
            say(line)
        if current != desired:
            raise ValueError("MCP compatibility entry point differs")
        return "MCP entry point verified"
    backup = root / NEUTRAL_MCP_BACKUP_NAME
    receipt = root / NEUTRAL_MCP_RECEIPT_NAME
    old_receipt = receipt.read_text() if receipt.exists() else None
    try:
        recorded = json.loads(old_receipt) if old_receipt is not None else {}
    except ValueError:
        raise ValueError("Receipt unreadable; reconcile") from None
    if not isinstance(recorded, dict):
        raise ValueError("Receipt unreadable; reconcile")
    if backup.exists() and "original" in recorded:
        if sha256(backup.read_bytes()) != recorded["original"]:
            raise ValueError("Backup does not match the recorded original; reconcile")
    if operation == "apply":
        repairing = current == desired and bool(recorded.get("pending")) and backup.exists()
        if repairing:
            # Killed after the rewrite and before the restart: the container may still run the
            # old code. Restart and health-check like a normal apply; a failure restores the backup.
            # That backup is the original, so a repaired upgrade rolls back to the original, not
            # to the previous version.
            current = backup.read_bytes()
        elif current == desired and recorded.get("pending"):
            # New bytes but no backup to roll back to: restarting could not be undone.
            raise ValueError("Pending receipt without backup; reconcile")
        elif current == desired:
            # Repair a missing or stale receipt (no restart: nothing pending).
            final = {"installed": sha256(desired)}
            if backup.exists():
                final["original"] = sha256(backup.read_bytes())
                if recorded != final or not receipt.exists():
                    write_atomic(receipt, json.dumps(final))
            return "MCP compatibility entry point already applied"
        elif backup.exists():
            saved = backup.read_bytes()
            if current != saved and not overwritable(current, recorded):
                if not interrupted_write(current, desired, recorded, saved):
                    raise ValueError("Host entry point changed; preserve it and reconcile")
                # Killed mid-write: the backup is the safe state to return to on failure.
                current = saved
        else:
            # Digest first: a receipt that recorded the original is authoritative.
            if "original" in recorded:
                known = sha256(current) == recorded["original"]
            else:
                known = plain_entry_point(current)
            if not known:
                raise ValueError("Unexpected original entry point; review before replacing")
            write_atomic(backup, current, target.stat().st_mode & 0o777)
        content = desired
    elif operation == "revert":
        if not backup.exists() or not receipt.exists():
            raise ValueError("No compatibility backup available")
        previous = backup.read_bytes()
        if current == previous:
            if "reverting" in recorded:  # killed after the rewrite: the marker has no meaning now
                recorded.pop("reverting")
                write_atomic(receipt, json.dumps(recorded))
            return "Original MCP entry point already restored"
        if not overwritable(current, recorded):
            if not interrupted_write(current, desired, recorded, previous):
                raise ValueError("Host entry point changed; refusing overwrite")
            current = previous  # Killed mid-write; a failed revert must not restore the stub.
        content = previous
    else:
        raise ValueError("Expected apply, revert or check")
    if probe is None:

        def probe():
            return inspect_state(docker, data["container"])

    def restore_receipt():
        if old_receipt is not None:
            write_atomic(receipt, old_receipt)
        elif receipt.exists():
            receipt.unlink()

    def restore():
        """Put the previous bytes and receipt back, restart; return whether MCP came back.

        Callers hold SIGTERM off around this (`hold_sigterm`), so it and their report finish first.
        """
        rewrite(target, current)
        restore_receipt()
        try:
            docker("restart", data["container"], stdout=subprocess.DEVNULL)
            restarted = True
        except (RuntimeError, subprocess.CalledProcessError) as failure:
            # RuntimeError is a timeout; docker() names the command only, never a container.
            say(
                str(failure) if isinstance(failure, RuntimeError) else "docker restart failed",
                sys.stderr,
            )
            restarted = False
        # A restart that timed out or failed has an unknown outcome, so it never reports the
        # previous entry point as restored: health is still awaited (callers say "still
        # unhealthy"), but the answer is False.
        return wait_healthy(probe, sleep) and restarted

    if operation == "apply":
        # Pending receipt first: a kill during restart or health wait stays recoverable, since
        # revert and apply accept either the new or the previous digest while it is pending.
        pending = {
            "installed": sha256(content),
            "previous": recorded.get("previous") if repairing else recorded.get("installed"),
            "original": sha256(backup.read_bytes()),
            "pending": True,
        }
        write_atomic(receipt, json.dumps(pending))
    else:
        # A kill mid-revert leaves a prefix of the backup; this marker is what lets a later
        # apply or revert recognise it (a final receipt never does).
        write_atomic(receipt, json.dumps(dict(recorded, reverting=True)))
    # This file contains code only; Docker credentials and configuration stay untouched.
    try:
        rewrite(target, content)
    except BaseException as error:
        mask = hold_sigterm()
        try:
            rewrite(target, current)
            restore_receipt()
        finally:
            release_sigterm(mask, error)
        raise
    try:
        docker("restart", data["container"], stdout=subprocess.DEVNULL)
        healthy = wait_healthy(probe, sleep)
    except BaseException as error:
        mask = hold_sigterm()  # A SIGTERM now waits until the rollback and its report are done.
        try:
            if not restore():
                say("MCP still unhealthy after rollback", sys.stderr)
        finally:
            release_sigterm(mask, error)
        raise
    if not healthy:
        mask = hold_sigterm()
        failure = None
        try:
            came_back = restore()
            failure = RuntimeError(
                "MCP did not become healthy; previous entry point restored"
                + ("" if came_back else "; MCP still unhealthy")
            )
        finally:
            release_sigterm(mask, failure)
        raise failure
    if operation == "apply":
        final = {"installed": sha256(content), "original": sha256(backup.read_bytes())}
        write_atomic(receipt, json.dumps(final))
    else:
        # Clear the `reverting` marker: the receipt is as before the revert.
        if "reverting" in recorded:  # a recovered revert: the old receipt carried the marker
            recorded.pop("reverting")
            write_atomic(receipt, json.dumps(recorded))
        else:
            restore_receipt()
    if target.read_bytes() != content:
        raise ValueError("Entry point write not verified")
    return "MCP entry point " + operation + " verified; verify authenticated MCP access separately"


REMOTE = program(
    ["ast", "hashlib", "json", "os", "pathlib", "stat", "subprocess", "sys", "time"],
    [
        docker,
        git_tracked,
        sha256,
        rewrite,
        write_atomic,
        hold_sigterm,
        release_sigterm,
        fsync_directory,
        legacy_state,
        refusal,
        owned_digests,
        overwritable,
        interrupted_write,
        plain_entry_point,
        container_versions,
        inspect_state,
        wait_healthy,
        deploy,
    ],
    guarded("say(deploy(json.load(sys.stdin), docker, git_tracked))\n"),
    {
        **MCP,
        "RELEASED_ENTRY_POINT_DIGESTS": RELEASED_ENTRY_POINT_DIGESTS,
        "TESTED_VERSIONS": TESTED_VERSIONS,
    },
)


def main():
    operation = sys.argv[1]
    host, directory = require_env("PLANE_MCP_SSH", "PLANE_MCP_DIRECTORY")
    container = os.environ.get("PLANE_MCP_CONTAINER", "plane-mcp")
    try:
        validate_host(host)
        validate_container_name(container)
        if not directory.startswith("/"):
            raise ValueError
    except ValueError:
        raise ValueError("Invalid MCP deployment destination") from None
    payload = {
        "operation": operation,
        "directory": directory,
        "container": container,
        "source": Path(__file__).with_name("ce_tools.py").read_text(),
    }
    run_remote(host, REMOTE, payload)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print(
            "MCP deployment failed before or during SSH. No runtime configuration logged.",
            file=sys.stderr,
        )
        sys.exit(1)
