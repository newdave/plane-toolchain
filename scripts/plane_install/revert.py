"""The revert command: remove what apply installed and is still unchanged."""

import json

from .constants import DIRECTORIES, HELPERS, LOCAL_FILES, RECEIPT
from .key import remove_created_key
from .receipt import fingerprint, guard, reverted, write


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
    lib = plane / "lib"
    # The helper directory is ours too, unless it holds something besides the helpers.
    if lib.is_dir() and not lib.is_symlink() and {p.name for p in lib.iterdir()} <= set(HELPERS):
        ours.add("lib")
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
    if (
        "config/.gitignore" in entries
        and config.is_dir()
        and not config.is_symlink()
        and not any(config.iterdir())
    ):
        config.rmdir()
    print("Removed unchanged Plane integration")
    if left:
        print("Left in place (could not remove): " + ", ".join(left))
    if kept:
        print("Kept ignored local files in .plane/: " + ", ".join(kept))
    if kept_config:
        print("Kept ignored local files in config/: " + ", ".join(kept_config))
