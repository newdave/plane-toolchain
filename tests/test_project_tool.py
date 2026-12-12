"""The project tool: owner-gated configuration writes, destructive archive, and stored proof."""

import asyncio
import json

import pytest
from test_cli import ENV, PROJECT, Fake, run

from plane_toolchain import owner_gate
from plane_toolchain.cli_commands import UsageError
from plane_toolchain.connection import ACCESS_REFUSED, AccessError, ClientRefused
from plane_toolchain.verbs import ARGUMENTS, COVERED

NEW = "00000000-0000-4000-8000-0000000000c1"
GATED = ("create", "update", "unarchive", "update_features")
ARGV = {
    "create": ["--name", "Docs", "--identifier", "DOC"],
    "update": ["--name", "Renamed"],
    "unarchive": [],
    "update_features": ["--modules", "--no-intakes"],
}


def enable(tmp_path):
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config/local.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")


def test_every_project_verb_is_declared_and_covered():
    for verb in (*GATED, "archive", "worklog_summary"):
        assert ("project", verb) in ARGUMENTS
        assert verb in COVERED["project"]
    assert COVERED["project"]["create"] == "project create"
    for verb in GATED:
        assert ("project", verb) in owner_gate.GATED
    assert ("project", "archive") not in owner_gate.GATED


@pytest.mark.parametrize("verb", GATED)
def test_cli_refuses_each_configuration_write_without_the_switch(tmp_path, verb):
    fake = Fake([])
    env = ENV | {"PLANE_AGENT_CONFIG_WRITES": "true"}
    code, _, err = run(["project", verb, *ARGV[verb]], fake, tmp_path, env=env)
    assert code == 2 and "PLANE_AGENT_CONFIG_WRITES" in err
    assert fake.entered == 0 and fake.calls == []


def test_create_is_verified_from_the_stored_response(tmp_path):
    enable(tmp_path)
    stored = {"id": NEW, "name": "Docs", "identifier": "DOC", "description": ""}
    fake = Fake([stored])
    code, out, _ = run(["project", "create", *ARGV["create"]], fake, tmp_path)
    assert code == 0 and json.loads(out)["id"] == NEW
    assert fake.calls == [("project", {"action": "create", "name": "Docs", "identifier": "DOC"})]


def test_update_reads_back_only_when_the_response_cannot_prove_it(tmp_path):
    enable(tmp_path)
    fake = Fake([{"id": PROJECT, "name": "Old"}, {"id": PROJECT, "name": "Renamed"}])
    code, out, _ = run(["project", "update", *ARGV["update"]], fake, tmp_path)
    assert code == 0 and json.loads(out)["name"] == "Renamed"
    assert [call[1]["action"] for call in fake.calls] == ["update", "retrieve"]
    fake = Fake([{"id": PROJECT, "name": "Renamed"}])
    assert run(["project", "update", *ARGV["update"]], fake, tmp_path)[0] == 0
    assert len(fake.calls) == 1


def test_update_that_never_lands_fails(tmp_path):
    enable(tmp_path)
    fake = Fake([{"id": PROJECT, "name": "Old"}, {"id": PROJECT, "name": "Old"}])
    assert run(["project", "update", *ARGV["update"]], fake, tmp_path)[0] != 0


def test_archive_needs_destructive_and_no_switch(tmp_path):
    fake = Fake([])
    code, _, err = run(["project", "archive"], fake, tmp_path)
    assert code == 2 and "destructive" in err.lower() and fake.calls == []
    fake = Fake([{"id": PROJECT, "archived_at": "2026-12-12T00:00:00Z"}])
    code, out, _ = run(["project", "archive", "--destructive"], fake, tmp_path)
    assert code == 0 and json.loads(out)["status"] == "archived"
    assert fake.calls == [("project", {"action": "archive", "project_id": PROJECT})]


def test_archive_proven_by_reading_the_archived_project_back(tmp_path):
    # Plane Cloud still serves an archived project from retrieve with archived_at set,
    # while project list leaves it out, so retrieve is the proof (checked live, PTC-396).
    fake = Fake([{"id": PROJECT}, {"id": PROJECT, "archived_at": "2026-12-12T17:46:16Z"}])
    code, out, _ = run(["project", "archive", "--destructive"], fake, tmp_path)
    assert code == 0 and json.loads(out)["status"] == "archived"
    assert [call[1]["action"] for call in fake.calls] == ["archive", "retrieve"]


@pytest.mark.parametrize("refusal", [ClientRefused(404), AccessError(ACCESS_REFUSED)])
def test_archive_whose_readback_is_refused_never_claims_nothing_changed(tmp_path, refusal):
    # Plane may answer an archive without archived_at and then hide the archived project
    # from retrieve, as it does for archived modules; the archive may have happened.
    fake = Fake([None, refusal])
    code, _, err = run(["project", "archive", "--destructive"], fake, tmp_path)
    assert code == 5
    assert "nothing was changed" not in err


def test_unarchive_checks_archived_at_is_cleared(tmp_path):
    enable(tmp_path)
    fake = Fake([{"id": PROJECT, "archived_at": None}])
    code, out, _ = run(["project", "unarchive"], fake, tmp_path)
    assert code == 0 and json.loads(out)["status"] == "unarchived"


def test_update_features_verifies_and_falls_back_to_get_features(tmp_path):
    enable(tmp_path)
    fake = Fake([None, {"modules": True, "intakes": False}])
    code, out, _ = run(["project", "update_features", *ARGV["update_features"]], fake, tmp_path)
    assert code == 0 and json.loads(out) == {"project": PROJECT, "modules": True, "intakes": False}
    assert fake.calls[0][1]["modules"] is True and fake.calls[1][1]["action"] == "get_features"


def test_worklog_summary_is_an_ungated_read(tmp_path):
    fake = Fake([{"total": 60}])
    code, out, _ = run(["project", "worklog_summary"], fake, tmp_path)
    assert code == 0 and json.loads(out) == {"total": 60}


def test_facade_refuses_without_switch_and_archive_without_destructive(tmp_path):
    from test_facade import unit_core

    async def attempt():
        core, host, _ = unit_core(tmp_path)
        async with core:
            for action, arguments in (
                ("create", {"name": "x", "identifier": "X"}),
                ("update_features", {"modules": True}),
            ):
                with pytest.raises(Exception, match="PLANE_AGENT_CONFIG_WRITES"):
                    await core.execute("project", action, arguments)
            with pytest.raises(Exception, match="estructive"):
                await core.execute("project", "archive", {})
            enable(tmp_path)
            result = await core.execute("project", "update", {"name": "Example"})
            assert result["name"] == "Example"

    asyncio.run(attempt())


def test_validation_refusals():
    from argparse import Namespace

    from plane_toolchain.cli_commands import validate

    base = dict(group="project", project=None, name=None, identifier=None, description=None)
    for action, extra in (
        ("create", {"name": "x"}),
        ("update", {}),
        ("update", {"identifier": "X", "name": "y"}),
        ("update_features", {}),
    ):
        with pytest.raises(UsageError):
            validate(Namespace(**{**base, **extra}, action=action))


def test_raw_keeps_uncovered_project_fields_behind_the_owner_switch(tmp_path):
    # The verbs cover name, description and five feature switches; raw still reaches the rest
    # of the hosted fields, such as timezone or the epics switch, but only while the owner's
    # configuration switch is on, because they change shared project configuration.
    from plane_toolchain.connection import ToolError
    from test_facade import unit_core

    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            for action, arguments, message in [
                ("update", {"name": "New"}, "Use project update"),
                ("update", {"description_html": "New text"}, "Use project update"),
                ("update", {"identifier": "NEW"}, "Use project update"),
                ("update_features", {"modules": True}, "Use project update_features"),
                ("update", {"name": "New", "timezone": "UTC"}, "Separate verb-covered"),
                ("update_features", {"modules": True, "epics": True}, "Separate verb-covered"),
                ("update", {"timezone": "UTC"}, "PLANE_AGENT_CONFIG_WRITES"),
                ("update_features", {"epics": True}, "PLANE_AGENT_CONFIG_WRITES"),
            ]:
                with pytest.raises(ToolError, match=message):
                    await core.execute("raw", action, dict(tool="project", arguments=arguments))
            assert host.calls == []
            enable(tmp_path)
            await core.execute("raw", "update", dict(tool="project", arguments={"timezone": "UTC"}))
            await core.execute(
                "raw", "update_features", dict(tool="project", arguments={"epics": True})
            )
        assert [call["tool"] for call in host.calls] == ["project", "project"]

    asyncio.run(go())
