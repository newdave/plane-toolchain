"""The archived reads and the unarchive verbs for modules and tasks."""

import asyncio
import json

import pytest
from support_facade_host import ITEM, PROJECT as HOST_PROJECT
from test_cli import ENV, PROJECT, W1, W2, Fake, run
from test_facade import unit_core

from plane_toolchain import owner_gate
from plane_toolchain.connection import ClientRefused, ToolError
from plane_toolchain.verbs import ARGUMENTS, COVERED

MODULE = W2
TASK = W1
OPEN_MODULE = {"id": MODULE, "name": "Facade", "status": "completed"}
ARCHIVED_MODULE = dict(OPEN_MODULE, archived_at="2026-12-12T00:00:00Z")
ARCHIVED_TASK = {"id": TASK, "name": "Example", "sequence_id": 7, "archived_at": "2026-12-12"}
OPEN_TASK = {"id": TASK, "name": "Example", "sequence_id": 7, "archived_at": None}
PROJECTS = {"results": [{"id": PROJECT, "identifier": "ABC"}], "next_page_results": False}


def page(*rows):
    return {"results": list(rows), "next_page_results": False}


def refused(status=404):
    return ClientRefused(status)


def enable(tmp_path):
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config/local.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")


def sent(fake):
    return [
        call[1]["action"] + (":archived" if call[1].get("archived") else "") for call in fake.calls
    ]


def test_every_new_verb_is_declared_and_covered():
    assert ARGUMENTS[("module", "list")] == {"archived"}
    assert ("module", "unarchive") in ARGUMENTS and ("task", "unarchive") in ARGUMENTS
    assert ("task", "archived") in ARGUMENTS
    assert COVERED["module"]["unarchive"] == "module unarchive"
    assert COVERED["workitem"]["list_archived"] == "task archived"
    assert ("module", "unarchive") in owner_gate.GATED
    assert ("task", "unarchive") not in owner_gate.GATED


def test_module_list_sends_archived_only_when_asked_and_shows_archived_at(tmp_path):
    fake = Fake([page(OPEN_MODULE), page(ARCHIVED_MODULE)])
    code, out, err = run(["module", "list"], fake, tmp_path)
    assert code == 0, err
    assert "archived" not in fake.calls[0][1] and "archived_at" not in json.loads(out)[0]
    code, out, err = run(["module", "list", "--archived"], fake, tmp_path)
    assert code == 0, err
    assert fake.calls[1][1]["archived"] is True
    assert json.loads(out)[0]["archived_at"] == "2026-12-12T00:00:00Z"


def test_module_show_of_an_archived_module_falls_back_to_the_archived_list(tmp_path):
    fake = Fake([refused(404), page(ARCHIVED_MODULE)])
    code, out, err = run(["module", "show", MODULE], fake, tmp_path)
    assert code == 0, err
    assert sent(fake) == ["retrieve", "list:archived"]
    assert json.loads(out)["archived_at"] == "2026-12-12T00:00:00Z"


def test_module_show_of_a_missing_module_says_it_is_in_neither_list(tmp_path):
    fake = Fake([refused(404), page()])
    code, _, err = run(["module", "show", MODULE], fake, tmp_path)
    assert code == 2 and "open or archived" in err


def test_module_show_of_a_name_points_at_module_list(tmp_path):
    fake = Fake()
    code, _, err = run(["module", "show", "Facade"], fake, tmp_path)
    assert code == 2 and "module list" in err and fake.entered == 0


def test_module_unarchive_needs_the_owners_switch(tmp_path):
    fake = Fake()
    env = ENV | {"PLANE_AGENT_CONFIG_WRITES": "true"}
    code, _, err = run(["module", "unarchive", MODULE], fake, tmp_path, env=env)
    assert code == 2 and "PLANE_AGENT_CONFIG_WRITES" in err
    assert fake.entered == 0 and fake.calls == []


def test_module_unarchive_restores_and_checks_both_reads(tmp_path):
    enable(tmp_path)
    fake = Fake([page(ARCHIVED_MODULE), None, page(), OPEN_MODULE])
    code, out, err = run(["module", "unarchive", MODULE], fake, tmp_path)
    assert code == 0, err
    assert sent(fake) == ["list:archived", "unarchive", "list:archived", "retrieve"]
    assert fake.calls[1][1] == {"action": "unarchive", "project_id": PROJECT, "module_id": MODULE}
    result = json.loads(out)
    assert (result["module"], result["name"], result["status"]) == (MODULE, "Facade", "unarchived")


def test_module_unarchive_of_an_open_module_sends_nothing(tmp_path):
    enable(tmp_path)
    fake = Fake([page(), OPEN_MODULE])
    code, out, err = run(["module", "unarchive", MODULE], fake, tmp_path)
    assert code == 0, err
    assert sent(fake) == ["list:archived", "retrieve"]
    assert json.loads(out)["status"] == "already open"


def test_module_unarchive_of_an_unknown_module_is_refused(tmp_path):
    enable(tmp_path)
    fake = Fake([page(), refused(404)])
    code, _, err = run(["module", "unarchive", MODULE], fake, tmp_path)
    assert code == 2 and "Module not found" in err


def test_module_unarchive_that_leaves_the_module_listed_fails_verification(tmp_path):
    enable(tmp_path)
    fake = Fake([page(ARCHIVED_MODULE), None, page(ARCHIVED_MODULE)])
    code, _, err = run(["module", "unarchive", MODULE], fake, tmp_path)
    assert code == 5 and "readback" in err


def test_task_archived_lists_with_the_archived_action_and_archived_at(tmp_path):
    fake = Fake([page(ARCHIVED_TASK)])
    code, out, err = run(["task", "archived", "--fields", "name,archived_at"], fake, tmp_path)
    assert code == 0, err
    sent_arguments = fake.calls[0][1]
    assert sent_arguments["action"] == "list_archived" and sent_arguments["per_page"] == 100
    assert json.loads(out)["results"] == [{"name": "Example", "archived_at": "2026-12-12"}]


def test_task_archived_defaults_to_the_task_list_fields_and_archived_at(tmp_path):
    fake = Fake([page()])
    code, _, err = run(["task", "archived"], fake, tmp_path)
    assert code == 0, err
    assert fake.calls[0][1]["fields"] == "name,state,priority,archived_at"


def test_task_unarchive_sends_archive_false_and_checks_both_reads(tmp_path):
    fake = Fake([page(ARCHIVED_TASK), PROJECTS, None, page(), OPEN_TASK])
    code, out, err = run(["task", "unarchive", TASK], fake, tmp_path)
    assert code == 0, err
    assert sent(fake) == ["list_archived", "list", "archive", "list_archived", "retrieve"]
    assert fake.calls[2][1] == {
        "action": "archive",
        "project_id": PROJECT,
        "workitem_id": TASK,
        "archive": False,
    }
    result = json.loads(out)
    assert (result["task"], result["id"], result["status"]) == ("ABC-7", TASK, "unarchived")


def test_task_unarchive_by_identifier_finds_the_task_in_the_archived_list(tmp_path):
    fake = Fake([refused(404), PROJECTS, page(ARCHIVED_TASK), None, page(), OPEN_TASK])
    code, out, err = run(["task", "unarchive", "abc-7"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out)["task"] == "ABC-7" and "archive" in sent(fake)


def test_task_unarchive_of_an_open_task_sends_nothing(tmp_path):
    fake = Fake([page(), OPEN_TASK, PROJECTS])
    code, out, err = run(["task", "unarchive", TASK], fake, tmp_path)
    assert code == 0, err
    assert "archive" not in sent(fake)
    assert json.loads(out)["status"] == "already open"


def test_task_unarchive_of_an_unknown_task_is_refused(tmp_path):
    fake = Fake([page(), refused(404)])
    code, _, err = run(["task", "unarchive", TASK], fake, tmp_path)
    assert code == 2 and "Task not found" in err


def test_task_unarchive_that_leaves_the_task_listed_fails_verification(tmp_path):
    fake = Fake([page(ARCHIVED_TASK), PROJECTS, None, page(ARCHIVED_TASK)])
    code, _, err = run(["task", "unarchive", TASK], fake, tmp_path)
    assert code == 5 and "readback" in err


def test_task_unarchive_needs_no_destructive_flag(tmp_path):
    fake = Fake([page(), OPEN_TASK, PROJECTS])
    code, _, err = run(["task", "unarchive", TASK], fake, tmp_path)
    assert code == 0 and "Destructive" not in err


def test_the_facade_unarchives_a_task_and_lists_it_while_archived(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        host.item["archived_at"] = "2026-12-12"
        async with core:
            listed = await core.execute("task", "archived", {"fields": "name,archived_at"})
            assert listed["results"] == [{"name": "Example", "archived_at": "2026-12-12"}]
            result = await core.execute("task", "unarchive", {"ref": ITEM})
            assert result["status"] == "unarchived" and host.item["archived_at"] is None
            again = await core.execute("task", "unarchive", {"ref": ITEM})
            assert again["status"] == "already open"

    asyncio.run(go())


def test_the_facade_lists_and_unarchives_a_module_behind_the_switch(tmp_path):
    async def go():
        core, host, _ = unit_core(tmp_path)
        host.module["archived_at"] = "2026-12-12T00:00:00Z"
        host.module["status"] = "completed"
        async with core:
            with pytest.raises(ToolError, match="PLANE_AGENT_CONFIG_WRITES"):
                await core.execute("module", "unarchive", {"module_id": HOST_PROJECT})
            enable(tmp_path)
            listed = await core.execute("module", "list", {"archived": True})
            assert listed[0]["archived_at"] == "2026-12-12T00:00:00Z"
            result = await core.execute("module", "unarchive", {"module_id": HOST_PROJECT})
            assert result["status"] == "unarchived" and not host.module["archived_at"]
            with pytest.raises(ToolError, match="Invalid JSON type"):
                await core.execute("module", "list", {"archived": "true"})

    asyncio.run(go())


@pytest.mark.parametrize(
    ("tool", "action", "arguments", "verb"),
    [
        ("module", "list", {"archived": True}, "module list with archived true"),
        ("module", "unarchive", {"module_id": MODULE}, "module unarchive"),
        ("workitem", "list_archived", {}, "task archived"),
        ("workitem", "archive", {"workitem_id": TASK, "archive": False}, "task unarchive"),
    ],
)
def test_raw_redirects_each_archived_read_and_unarchive_to_its_verb(
    tmp_path, tool, action, arguments, verb
):
    async def go():
        core, host, _ = unit_core(tmp_path)
        async with core:
            with pytest.raises(ToolError, match=f"Use {verb}"):
                await core.execute(
                    "raw", action, dict(tool=tool, arguments=arguments, destructive=True)
                )
        assert host.calls == []

    asyncio.run(go())
