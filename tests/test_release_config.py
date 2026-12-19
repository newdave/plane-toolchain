"""release-please, the version files, the workflows and the ruleset must agree."""

import json
import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = json.loads((ROOT / "release-please-config.json").read_text())["packages"]["."]


def test_one_version_across_pyproject_manifest_and_lockfile():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    manifest = json.loads((ROOT / ".release-please-manifest.json").read_text())
    assert manifest == {".": version}
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    root = next(p for p in lock["package"] if p["name"] == "plane-toolchain")
    assert root["version"] == version


def test_release_please_bumps_the_files_that_carry_the_version():
    assert PACKAGE["release-type"] == "python"
    # Tags stay `vX.Y.Z`, the form the pin docs and the archive names use.
    assert PACKAGE["include-v-in-tag"] is True
    assert PACKAGE["include-component-in-tag"] is False
    # `uv sync --locked` fails when uv.lock disagrees with pyproject.toml.
    [lock] = PACKAGE["extra-files"]
    assert (lock["type"], lock["path"]) == ("toml", "uv.lock")
    assert "plane-toolchain" in lock["jsonpath"]


def test_releases_are_drafted_then_published_after_the_gate():
    # GitHub tags a draft only when it is published. Without a tag at draft time, release-please
    # cannot find the previous release and the next release pull request lists the whole history.
    assert PACKAGE["draft"] is True
    assert PACKAGE["force-tag-creation"] is True
    release = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    assert set(release[True]) == {"workflow_call"}
    publish = release["jobs"]["publish"]
    assert publish["needs"] == "release-please"
    # publish finds the draft itself, so the next push retries a failed publish.
    assert "if" not in publish
    assert release["jobs"]["release-please"]["permissions"].get("actions") == "write"


def test_ci_calls_release_only_on_pushes_after_check():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    job = ci["jobs"]["release"]
    assert job["needs"] == "check"
    assert job["if"] == "github.event_name == 'push'"
    assert job["uses"] == "./.github/workflows/release.yml"
    # The release pull request gets its required `check` from this trigger.
    assert "workflow_dispatch" in ci[True]
    dispatch = (ROOT / ".github/workflows/release.yml").read_text()
    assert "gh workflow run ci.yml" in dispatch
    branch = f"release-please--branches--main--components--{PACKAGE['package-name']}"
    assert re.search(rf"BRANCH: {branch}$", dispatch, re.M)
    # Only the release branch may post `check` from a manual run.
    assert f"refs/heads/{branch}" in (ROOT / ".github/workflows/ci.yml").read_text()


def test_release_please_uses_the_optional_token_and_falls_back_to_github_token():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    release = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    # ci.yml forwards the secret explicitly; `secrets: inherit` would hand over every secret.
    assert ci["jobs"]["release"]["secrets"] == {
        "RELEASE_PLEASE_TOKEN": "${{ secrets.RELEASE_PLEASE_TOKEN }}"
    }
    declared = release[True]["workflow_call"]["secrets"]
    assert declared == {"RELEASE_PLEASE_TOKEN": {"required": False}}
    # GitHub expression text the workflow must contain; none of these strings is a credential.
    when_configured = "${{ secrets.RELEASE_PLEASE_TOKEN != '' }}"
    configured_or_default = "${{ secrets.RELEASE_PLEASE_TOKEN || github.token }}"
    default_only = "${{ github.token }}"
    job = release["jobs"]["release-please"]
    assert job["env"]["HAS_RELEASE_TOKEN"] == when_configured
    steps = job["steps"]
    action = next(s for s in steps if s.get("uses", "").startswith("googleapis/release-please"))
    assert action["with"]["token"] == configured_or_default
    # With the token the release pull request starts its own CI, so the dispatch is skipped.
    dispatch = next(s for s in steps if s.get("name") == "Run CI on the release pull request")
    assert dispatch["if"] == "env.HAS_RELEASE_TOKEN != 'true'"
    assert dispatch["env"]["GH_TOKEN"] == default_only


def test_ruleset_still_requires_the_check_the_release_pr_dispatch_provides():
    rules = json.loads((ROOT / ".github/rulesets/main.json").read_text())["rules"]
    required = next(r for r in rules if r["type"] == "required_status_checks")
    assert [c["context"] for c in required["parameters"]["required_status_checks"]] == ["check"]


def test_publish_verifies_the_tag_before_building_or_publishing():
    steps = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]["publish"][
        "steps"
    ]
    names = [s.get("name", "") for s in steps]
    check = next(i for i, n in enumerate(names) if n.startswith("Require the release tag"))
    # The tag is checked before the archives are built and before the release leaves draft.
    assert check < names.index("Build MCP integration archives") < names.index("Publish release")
    step = steps[check]
    assert step["if"] == "steps.draft.outputs.id"
    assert step["env"]["TAG"] == "${{ steps.draft.outputs.tag }}"
    assert step["env"]["SHA"] == "${{ steps.draft.outputs.sha }}"
    script = step["run"]
    # tests/test_release_tag.py runs this script and the check after publication.
    assert "scripts/release-tag-commit.sh" in script
    assert "exit 1" in script


def test_publish_attests_and_verifies_the_archives_while_the_release_is_a_draft():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["release"]
    jobs = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]
    publish = jobs["publish"]
    # A called workflow cannot hold more than its caller grants.
    for scope in ("id-token", "attestations"):
        assert ci["permissions"][scope] == "write"
        assert publish["permissions"][scope] == "write"
        assert scope not in jobs["release-please"]["permissions"]
    steps = publish["steps"]
    names = [s.get("name", "") for s in steps]
    build = names.index("Build MCP integration archives")
    attest = names.index("Attest the archives")
    verify = names.index("Verify the attestations")
    assert build < attest < verify < names.index("Publish release")
    for step in (steps[attest], steps[verify]):
        assert step["if"] == "steps.draft.outputs.id"
    assert steps[attest]["uses"].startswith("actions/attest@")
    assert steps[attest]["with"]["subject-path"] == "${{ runner.temp }}/mcp-archives/*.zip"
    # The release runs the check that the guide gives to users.
    flags = "--signer-workflow newdave/plane-toolchain/.github/workflows/release.yml"
    assert "gh attestation verify" in steps[verify]["run"]
    assert '--signer-workflow "$REPO/.github/workflows/release.yml"' in steps[verify]["run"]
    guide = (ROOT / "docs/project-install.md").read_text()
    assert flags in guide
    assert guide.index("gh attestation verify") < guide.index("sh apply.sh /path/to/project")
