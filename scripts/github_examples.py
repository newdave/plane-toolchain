"""Install/remove example workflows without overwriting another project's work."""

import hashlib
import json
import os
import sys
from pathlib import Path

RECEIPT = Path(".agent-state/plane-toolchain/workflows.json")
WORKFLOWS = Path(".github/workflows")
# The files --force overwrote, byte for byte, so that revert can put them back.
REPLACED = RECEIPT.parent / "replaced"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def contained(target, relative):
    """Return target/relative after refusing a symlink in any component below target."""
    current = target
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("Refusing symlinked installation paths")
    if current.exists() and not current.resolve().is_relative_to(target):
        raise ValueError("Refusing installation paths outside the target")
    return current


def stage(temporary, data):
    """Create temporary exclusively (never through a symlink) and write data to it."""
    if temporary.is_symlink():
        raise ValueError("Refusing symlinked installation paths")
    temporary.unlink(missing_ok=True)  # a stale temp file from an interrupted run
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(temporary, flags, 0o644)
    except OSError:
        raise ValueError("Cannot create a temporary file safely") from None
    with os.fdopen(descriptor, "wb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def write_atomic(path, data):
    """Write data to path through a temporary sibling so a crash never leaves a partial file."""
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        stage(temporary, data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def place(destination, name, data, force=False):
    """Create destination/name from data. Refuses an existing file unless force is set, in
    which case it is atomically replaced; a symlinked destination is always refused."""
    temporary = destination / f".{name}.tmp"
    final = destination / name
    try:
        stage(temporary, data)
        try:
            os.link(temporary, final)  # fails if final exists: no overwrite
        except FileExistsError:
            if not force:
                raise ValueError("Workflow file already exists; refusing overwrite") from None
            if final.is_symlink():
                raise ValueError("Refusing symlinked installation paths") from None
            os.replace(temporary, final)
        except OSError:
            raise ValueError(
                "This filesystem does not support hard links; cannot install"
            ) from None
    finally:
        temporary.unlink(missing_ok=True)


def install(operation, target, force=False):
    target = target.resolve(strict=True)
    receipt = contained(target, RECEIPT)
    replaced = contained(target, REPLACED)
    destination = contained(target, WORKFLOWS)
    source = Path(__file__).resolve().parents[1] / "examples/github"
    files = {path.name: path for path in sorted(source.glob("*.yml"))}
    current = {name: digest(path) for name, path in files.items()}
    if operation == "apply":
        if receipt.exists():
            saved = json.loads(receipt.read_text())
            if saved != current:
                raise ValueError(
                    "Installed examples are outdated or differ from this checkout; "
                    "revert, then apply again"
                )
            missing = [name for name in saved if not (destination / name).exists()]
            for name in saved:
                path = destination / name
                if path.exists() and (path.is_symlink() or digest(path) != saved[name]):
                    raise ValueError("Installed files changed; preserve and reconcile them")
            if not missing:
                print("Workflow examples already installed")
                return
            for name in missing:
                place(destination, name, files[name].read_bytes(), force=force)
            print("Completed an interrupted installation; review before committing")
            return
        if not force and any(
            (destination / name).exists() or (destination / name).is_symlink() for name in files
        ):
            raise ValueError("Workflow file already exists; refusing overwrite")
        destination.mkdir(parents=True, exist_ok=True)
        receipt.parent.mkdir(parents=True, exist_ok=True)
        for name in files:
            copy, existing = contained(target, REPLACED / name), destination / name
            if existing.is_symlink():
                raise ValueError("Refusing symlinked installation paths")
            copy.unlink(missing_ok=True)  # left behind by an earlier installation
            if existing.exists():
                replaced.mkdir(exist_ok=True)
                write_atomic(copy, existing.read_bytes())
        # The receipt lists every file before any is placed, so an interrupted apply is
        # visible and can be completed or reverted instead of leaving unrecorded files.
        write_atomic(receipt, (json.dumps(current, indent=2) + "\n").encode())
        for name, path in files.items():
            place(destination, name, path.read_bytes(), force=force)
        print(f"Installed {len(files)} workflow examples; review before committing")
    elif operation == "revert":
        if not receipt.exists():
            print("No installation receipt; nothing removed")
            return
        saved = json.loads(receipt.read_text())
        if not saved or set(saved) - set(files):
            raise ValueError("Invalid installation receipt")
        copies = {name: contained(target, REPLACED / name) for name in saved}
        copies = {name: copy for name, copy in copies.items() if copy.is_file()}
        for name, value in saved.items():
            path = destination / name
            if not path.exists() and not path.is_symlink():
                continue  # an interrupted apply never placed this file
            if name in copies and not path.is_symlink() and digest(path) == digest(copies[name]):
                continue  # not overwritten yet, or already restored by an interrupted revert
            if path.is_symlink() or not path.is_file() or digest(path) != value:
                raise ValueError("Installed file changed; refusing removal")
        for name in saved:
            if name in copies:
                destination.mkdir(parents=True, exist_ok=True)
                write_atomic(destination / name, copies[name].read_bytes())
            else:
                (destination / name).unlink(missing_ok=True)
        # The copies go last: until the receipt is gone, a repeated revert still needs them.
        receipt.unlink()
        for copy in copies.values():
            copy.unlink()
        # Best-effort: only ever removes a directory that is now empty, never one still
        # holding something else, so a pre-existing directory is never lost either way.
        for path in (
            destination,
            destination.parent,
            replaced,
            receipt.parent,
            receipt.parent.parent,
        ):
            if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
                try:
                    path.rmdir()
                except OSError:
                    pass
        print("Removed unchanged workflow examples")
    else:
        raise ValueError("Expected apply or revert")


if __name__ == "__main__":
    argv = [arg for arg in sys.argv[1:] if arg != "--force"]
    force = len(argv) != len(sys.argv) - 1
    if len(argv) != 2:
        sys.exit("Expected apply/revert, target checkout path and optionally --force")
    install(argv[0], Path(argv[1]), force=force)
