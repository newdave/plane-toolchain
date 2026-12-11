"""Every released plane-tasks skill is recognised by the installer through a committed fixture.

The manifest tests/fixtures/plane-tasks-skill-releases.json lists each fixture with its SHA-256
digest and the release tags that shipped it. The first two tests need no git history. The tag
test compares the skill in every release tag with the manifest and is skipped when the checkout
has no release tags, for example in a shallow clone.
"""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures"
MANIFEST = json.loads((FIXTURES / "plane-tasks-skill-releases.json").read_text())["releases"]
SKILL_FILE = "templates/project/skills/plane-tasks/SKILL.md"
installer = load_installer()


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True)  # noqa: S603, S607


def test_manifest_digests_match_their_fixtures():
    for entry in MANIFEST:
        assert (
            hashlib.sha256((FIXTURES / entry["fixture"]).read_bytes()).hexdigest()
            == (entry["sha256"])
        ), entry["fixture"]


def test_installer_recognises_every_manifest_entry_in_both_line_endings():
    for entry in MANIFEST:
        text = (FIXTURES / entry["fixture"]).read_text()
        for form in (text, text.replace("\n", "\r\n")):
            assert hashlib.sha256(form.encode()).hexdigest() in installer["KNOWN_SKILL_SHA256"], (
                entry["fixture"]
            )


def release_tags():
    listing = git("tag", "--list", "v[0-9]*")
    return listing.stdout.decode().split() if listing.returncode == 0 else []


def test_every_released_skill_has_a_fixture():
    tags = release_tags()
    if not tags:
        pytest.skip("no release tags in this checkout (shallow clone); run git fetch --tags")
    recognised = {entry["sha256"] for entry in MANIFEST}
    recognised.add(hashlib.sha256(installer["SKILL"].encode()).hexdigest())
    missing = []
    for tag in tags:
        shown = git("show", f"{tag}:{SKILL_FILE}")
        if shown.returncode != 0:
            continue
        if hashlib.sha256(shown.stdout).hexdigest() not in recognised:
            missing.append(tag)
    assert not missing, (
        f"Released tags {missing} ship a plane-tasks skill without a fixture. Save it with "
        f"git show <tag>:{SKILL_FILE}, add the fixture, its two digests in constants.py and "
        "an entry in tests/fixtures/plane-tasks-skill-releases.json."
    )
