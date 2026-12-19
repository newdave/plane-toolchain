"""The apply command: install the integration into a project."""

import json
import tomllib

from .constants import DIRECTORIES, RECEIPT
from .localenv import local_env, local_path, missing_values, relative_toolchain
from .release import deploy
from .receipt import (
    PLANNED,
    fingerprint,
    guard,
    installation_kinds,
    is_skill_kind,
    linked,
    plan,
    read,
    reverted,
    write,
)
from .update import UPDATE_INTERRUPTED, outdated


def apply(
    target,
    values=None,
    toolchain=None,
    preapprove=True,
    platform=None,
    replace_toolchain=False,
    force=False,
):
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
    print(f"Toolchain: {deploy(platform, target, replace_toolchain)}")
    if platform == "selfhosted":
        metadata = {"platform": platform}
    kinds = installation_kinds(metadata, force=force)
    changes, entries = {}, {}
    if resumed is None:
        for rel, kind in plan(target, preapprove, platform):
            old = read(guard(target, rel))
            try:
                changes[rel] = kinds[kind][0](old)
            except (ValueError, tomllib.TOMLDecodeError) as error:
                raise ValueError(f"{rel}: {error}") from None
            entries[rel] = {"kind": kind, "created": old is None, "before": fingerprint(old)}
            if old is not None and is_skill_kind(kind):
                entries[rel]["original"] = old  # only --force gets here; revert restores it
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
                    if is_skill_kind(entry["kind"]):
                        entry["original"] = old
            try:
                changes[rel] = kinds[entry["kind"]][0](old)
            except (ValueError, tomllib.TOMLDecodeError) as error:
                raise ValueError(f"{rel}: {error}") from None
        done = {k: v for k, v in entries.items() if v.get("done") is True}
        if done:
            reverted(target, {**resumed, "entries": done, "pending": False})
    local = local_path(target)
    shown = local.relative_to(target).as_posix()
    # A new install pins no PLANE_TOOLCHAIN, so the shim finds the deployed copy at run time.
    # Only a caller that names a toolchain explicitly gets a pin.
    pin = None if toolchain is None else relative_toolchain(toolchain, target)
    seeded = None if local.exists() else local_env(pin, values or {})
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
