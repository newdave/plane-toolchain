"""The skills-install, skills-uninstall and skills-update commands."""

import json

from .constants import SELFHOSTED_SKILL_PATHS, SKILL_PATHS
from .receipt import guard, is_skill_kind, read, skill_kind, skill_paths, write
from .update import UPDATE_HINT, installed_receipt, new_directories, platform_skill, refreshed


def write_receipt(path, receipt):
    write(path, json.dumps(receipt, indent=2) + "\n")


def stray_skills(target, receipt):
    """Copies of the other platform's skill, which would load beside the recorded one."""
    _, paths = platform_skill(receipt)
    other = SELFHOSTED_SKILL_PATHS if paths == SKILL_PATHS else SKILL_PATHS
    return [rel for rel in other if (target / rel).is_file()]


def skills(target, action, force=False):
    """Install, uninstall or update the platform skill of an intact installation.

    Every copy is recorded in the receipt, so revert stays exact. Uninstall removes only
    unchanged copies and records the choice, so update does not add the skill back. Install
    leaves a pre-existing, unrecorded file alone unless force is set, which overwrites it and
    keeps its text in the receipt; uninstall and revert put that text back."""
    if action not in ("install", "uninstall", "update"):
        raise ValueError("skills action must be install, uninstall or update")
    target = target.resolve(strict=True)
    receipt_path, receipt, kinds = installed_receipt(target)
    entries = receipt["entries"]
    kind, paths = platform_skill(receipt)
    recorded = [rel for rel, entry in entries.items() if is_skill_kind(entry["kind"])]
    changes, notes = {}, []
    if action == "install":
        receipt.pop("skills", None)
        added, originals = [], {}
        for rel in skill_paths(target, paths):
            text = read(guard(target, rel))
            if rel in entries:
                # Removed by hand, or an interrupted install.
                if text is None or text == entries[rel].get("original"):
                    changes[rel] = kinds[skill_kind(rel, kind)][0](None)
            elif text is not None:
                if not force:
                    notes.append(f"{rel}: exists but is not recorded; left unchanged.")
                    continue
                notes.append(f"{rel}: existed but was not recorded; overwritten (--force).")
                originals[rel] = text
                changes[rel] = kinds[skill_kind(rel, kind)][0](None)
                added.append(rel)
            else:
                changes[rel] = kinds[skill_kind(rel, kind)][0](None)
                added.append(rel)
        receipt["directories"] = new_directories(target, receipt, added)
        for rel in added:
            entries[rel] = {"kind": skill_kind(rel, kind), "created": rel not in originals}
            if rel in originals:
                entries[rel]["original"] = originals[rel]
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
            original = entries[rel].get("original")
            if text is not None and text != original:
                try:
                    kinds[entries[rel]["kind"]][1](text, True)
                except ValueError:
                    notes.append(f"{rel}: changed since installation; left in place.")
                    continue
                if original is not None:
                    write(path, original)
                    print(f"Restored {rel}")
                    removed.append(rel)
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
        # A skill file that this release adds, such as a section file beside an earlier
        # single-file SKILL.md, is installed and recorded like skills install would.
        added = []
        for rel in skill_paths(target, paths) if recorded else []:
            if rel in entries:
                continue
            if read(guard(target, rel)) is not None:
                notes.append(f"{rel}: exists but is not recorded; left unchanged.")
                continue
            changes[rel] = kinds[skill_kind(rel, kind)][0](None)
            added.append(rel)
        if added:
            receipt["directories"] = new_directories(target, receipt, added)
            for rel in added:
                entries[rel] = {"kind": skill_kind(rel, kind), "created": True}
            # The receipt goes first, as in install, so skills install can restore a copy it lacks.
            write_receipt(receipt_path, receipt)
        for rel, text in changes.items():
            write(target / rel, text)
            print(f"{'Added' if rel in added else 'Updated'} {rel}")
        if not recorded:
            print("No Plane skill is installed; run skills install to add it.")
        elif not changes:
            print("Plane skill already up to date; nothing changed.")
    for rel in stray_skills(target, receipt):
        notes.append(f"{rel}: skill for the other platform also loads here; remove it.")
    for note in notes:
        print(note)
