"""Both tag checks in release.yml run here against a fake gh, with every kind of tag."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
STEPS = {
    step.get("name"): step
    for step in yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"][
        "publish"
    ]["steps"]
}
BEFORE = "Require the release tag to point at the release commit"
AFTER = "Verify the published release"
COMMIT, OTHER, TAG, OUTER = ("c" * 40, "d" * 40, "a" * 40, "b" * 40)
GH = """#!/usr/bin/env python3
import json, os, sys
if sys.argv[1] == "release":
    sys.exit(0)
found = json.loads(os.environ["OBJECTS"]).get(sys.argv[2])
if found is None:
    sys.exit(1)
print("\\t".join(found))
"""


def check(tmp_path, step, objects):
    gh = tmp_path / "gh"
    gh.write_text(GH)
    gh.chmod(0o755)
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "REPO": "example/demo",
        "TAG": "v1.2.3",
        "SHA": COMMIT,
        "OBJECTS": json.dumps({f"repos/example/demo/git/{k}": v for k, v in objects.items()}),
    }
    command = ["bash", "-c", STEPS[step]["run"]]
    return subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)  # noqa: S603


def lightweight(sha):
    return {"ref/tags/v1.2.3": ["commit", sha]}


def annotated(sha):
    return {"ref/tags/v1.2.3": ["tag", TAG], f"tags/{TAG}": ["commit", sha]}


def nested(sha):
    return {
        "ref/tags/v1.2.3": ["tag", OUTER],
        f"tags/{OUTER}": ["tag", TAG],
        f"tags/{TAG}": ["commit", sha],
    }


@pytest.mark.parametrize("step", [BEFORE, AFTER])
@pytest.mark.parametrize("kind", [lightweight, annotated, nested])
def test_a_tag_on_the_release_commit_passes_both_checks(tmp_path, step, kind):
    done = check(tmp_path, step, kind(COMMIT))
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("step", [BEFORE, AFTER])
@pytest.mark.parametrize("kind", [lightweight, annotated])
def test_a_tag_on_another_commit_fails(tmp_path, step, kind):
    done = check(tmp_path, step, kind(OTHER))
    assert done.returncode == 1 and f"points at {OTHER}, expected {COMMIT}" in done.stdout


@pytest.mark.parametrize(
    "objects", [{}, {"ref/tags/v1.2.3": ["tag", TAG]}, {"ref/tags/v1.2.3": ["tree", TAG]}]
)
def test_a_tag_that_names_no_readable_commit_stops_the_publication(tmp_path, objects):
    done = check(tmp_path, BEFORE, objects)
    assert done.returncode == 1 and "::error::" in done.stderr
