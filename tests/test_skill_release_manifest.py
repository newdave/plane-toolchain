"""Every released plane-tasks and plane-tasks-selfhosted skill is recognised through a fixture.

The manifest tests/fixtures/plane-tasks-skill-releases.json lists each fixture with its SHA-256
digest and the release tags that shipped it. The first two tests need no git history. The tag
test compares the skill in every release tag with the manifest and is skipped when the checkout
has no release tags, for example in a shallow clone. The self-hosted skill has its own manifest,
tests/fixtures/plane-tasks-selfhosted-skill-releases.json, checked the same way.

The launcher, its helpers and the AGENTS.md block of every release tag must be recognised too.
"""

import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures"
MANIFEST = json.loads((FIXTURES / "plane-tasks-skill-releases.json").read_text())["releases"]
SELFHOSTED_MANIFEST = json.loads(
    (FIXTURES / "plane-tasks-selfhosted-skill-releases.json").read_text()
)["releases"]
SKILL_FILE = "skills/plane-tasks/SKILL.md"
SELFHOSTED_SKILL_FILE = "skills/plane-tasks-selfhosted/SKILL.md"
installer = load_installer()


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True)  # noqa: S603, S607


def show(tag, path):
    """The file in a tag. Earlier releases kept the skills under templates/project/."""
    shown = git("show", f"{tag}:{path}")
    return shown if shown.returncode == 0 else git("show", f"{tag}:templates/project/{path}")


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
        shown = show(tag, SKILL_FILE)
        if shown.returncode != 0:
            continue
        if hashlib.sha256(shown.stdout).hexdigest() not in recognised:
            missing.append(tag)
    assert not missing, (
        f"Released tags {missing} ship a plane-tasks skill without a fixture. Save it with "
        f"git show <tag>:{SKILL_FILE}, add the fixture, its two digests in constants.py and "
        "an entry in tests/fixtures/plane-tasks-skill-releases.json."
    )


def test_every_released_skill_section_file_is_recognised():
    """A section file changed after a release must keep that release's digest, so that
    update replaces an unchanged earlier copy instead of reporting it as edited."""
    tags = release_tags()
    if not tags:
        pytest.skip("no release tags in this checkout (shallow clone); run git fetch --tags")
    missing = []
    for name, current in installer["SKILL_SECTIONS"].items():
        recognised = installer["KNOWN_SKILL_SECTION_SHA256"][name] | {
            hashlib.sha256(current.encode()).hexdigest()
        }
        for tag in tags:
            shown = show(tag, f"skills/plane-tasks/{name}")
            if shown.returncode == 0 and hashlib.sha256(shown.stdout).hexdigest() not in recognised:
                missing.append(f"{tag}:{name}")
    assert not missing, (
        "Released section files with no digest in KNOWN_SKILL_SECTION_SHA256: " + ", ".join(missing)
    )


def test_selfhosted_manifest_digests_match_their_fixtures():
    for entry in SELFHOSTED_MANIFEST:
        assert (
            hashlib.sha256((FIXTURES / entry["fixture"]).read_bytes()).hexdigest()
            == (entry["sha256"])
        ), entry["fixture"]


def test_installer_recognises_every_selfhosted_manifest_entry_in_both_line_endings():
    current = hashlib.sha256(installer["SELFHOSTED_SKILL"].encode()).hexdigest()
    known = installer["KNOWN_SELFHOSTED_SKILL_SHA256"]
    for entry in SELFHOSTED_MANIFEST:
        text = (FIXTURES / entry["fixture"]).read_text()
        if entry["sha256"] == current:
            # The current template matches by text, so it is deliberately not in the list.
            assert entry["sha256"] not in known, entry["fixture"]
            continue
        for form in (text, text.replace("\n", "\r\n")):
            assert hashlib.sha256(form.encode()).hexdigest() in known, entry["fixture"]


def test_selfhosted_known_digests_are_only_manifest_forms():
    forms = set()
    for entry in SELFHOSTED_MANIFEST:
        text = (FIXTURES / entry["fixture"]).read_text()
        forms |= {
            hashlib.sha256(f.encode()).hexdigest() for f in (text, text.replace("\n", "\r\n"))
        }
    assert installer["KNOWN_SELFHOSTED_SKILL_SHA256"] <= forms


def test_every_released_selfhosted_skill_has_a_fixture():
    tags = release_tags()
    if not tags:
        pytest.skip("no release tags in this checkout (shallow clone); run git fetch --tags")
    recognised = {entry["sha256"] for entry in SELFHOSTED_MANIFEST}
    recognised.add(hashlib.sha256(installer["SELFHOSTED_SKILL"].encode()).hexdigest())
    missing = []
    for tag in tags:
        shown = show(tag, SELFHOSTED_SKILL_FILE)
        if shown.returncode != 0 or not shown.stdout:
            continue
        if hashlib.sha256(shown.stdout).hexdigest() not in recognised:
            missing.append(tag)
    assert not missing, (
        f"Released tags {missing} ship a plane-tasks-selfhosted skill without a fixture. Save it "
        f"with git show <tag>:{SELFHOSTED_SKILL_FILE}, add the fixture, its two digests in "
        "KNOWN_SELFHOSTED_SKILL_SHA256 and an entry in "
        "tests/fixtures/plane-tasks-selfhosted-skill-releases.json."
    )


def released(path):
    """(tag, text) for every release tag that ships the template."""
    tags = release_tags()
    if not tags:
        pytest.skip("no release tags in this checkout (shallow clone); run git fetch --tags")
    shown = ((tag, git("show", f"{tag}:templates/project/{path}")) for tag in tags)
    return [(tag, done.stdout.decode()) for tag, done in shown if done.returncode == 0]


def assert_replaced_and_removed(kind, path, current):
    """update brings each released text to the current one, and revert removes it."""
    kinds = installer["KINDS"]
    found = released(path)
    unknown = []
    for tag, text in found:
        try:
            removed = kinds[kind][1](text, True)
            new = installer["refreshed"](kind, text, True, kinds)
        except ValueError:
            unknown.append(tag)
            continue
        assert removed is None, tag
        assert new == current, tag
    assert not unknown, (
        f"Release tags {unknown} ship a templates/project/{path} that the installer does not "
        "recognise. CONTRIBUTING.md (Recognising earlier releases) says how to record it."
    )
    return found


def test_every_released_launcher_updates_and_reverts():
    assert assert_replaced_and_removed("shim", "plane.sh", installer["SHIM"])


@pytest.mark.parametrize("name", sorted(installer["HELPERS"]))
def test_every_released_launcher_helper_updates_and_reverts(name):
    assert_replaced_and_removed(f"helper/{name}", f"lib/{name}", installer["HELPERS"][name])


def test_every_released_agents_block_updates_and_reverts():
    assert assert_replaced_and_removed("block", "AGENTS.md", installer["BLOCK"])


def test_no_digest_is_recorded_twice():
    source = (ROOT / "scripts/plane_install/constants.py").read_text()
    digests = re.findall(r'"([0-9a-f]{64})"', source)
    assert digests
    assert sorted({d for d in digests if digests.count(d) > 1}) == []
