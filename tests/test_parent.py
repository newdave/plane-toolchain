import json

import pytest
from plane_toolchain.markdown import to_html
from test_cli import Fake, run, OTHER, PROJECT, W1, W2

BODY = "## Context\n\nWhy.\n\n## Scope\n\n* Change\n\n## Acceptance\n\n* Works"
FOREIGN = "00000000-0000-0000-0000-0000000000f1"
IDS = {"project_id": PROJECT, "workitem_id": OTHER}


def node(uuid, parent=None, project=PROJECT):
    return {"id": uuid, "project": project, "parent": parent}


def writes(fake):
    return [a for _, a in fake.calls if a["action"] in {"update", "create"}]


def update(fake, tmp_path, *extra, task=OTHER):
    return run(["task", "update", task, *extra], fake, tmp_path)


def test_update_sets_a_parent_and_verifies_by_readback(tmp_path):
    fake = Fake([node(W1), {"id": OTHER, "parent": None}, {}, {"id": OTHER, "parent": W1}])
    code, out, err = update(fake, tmp_path, "--parent", W1)
    assert code == 0, err
    assert json.loads(out) == {"id": OTHER, "parent": W1}
    assert writes(fake) == [{"action": "update", **IDS, "parent": W1}]
    assert fake.calls[0][1]["fields"] == "id,project,parent"


def test_update_resolves_an_identifier_in_the_same_project(tmp_path):
    fake = Fake(
        [{"id": W1, "project": PROJECT}, node(W1), {"parent": None}, {}, {"parent": {"id": W1}}]
    )
    code, out, err = update(fake, tmp_path, "--parent", "ptc-9".upper())
    assert code == 0, err
    assert fake.calls[0][1] == {"action": "retrieve_by_identifier", "workitem_identifier": "PTC-9"}
    assert json.loads(out)["parent"] == W1


def test_update_changes_an_existing_parent(tmp_path):
    fake = Fake([node(W2), {"parent": W1}, {}, {"id": OTHER, "parent": W2}])
    assert update(fake, tmp_path, "--parent", W2)[0] == 0
    assert writes(fake)[0]["parent"] == W2


def test_update_with_the_parent_already_set_writes_nothing(tmp_path):
    fake = Fake([node(W1), {"parent": W1}, {"id": OTHER, "parent": W1}])
    assert update(fake, tmp_path, "--parent", W1)[0] == 0
    assert writes(fake) == []


def test_update_clears_the_parent_with_an_explicit_flag(tmp_path):
    fake = Fake([{"id": OTHER, "parent": W1}, {}, {"id": OTHER, "parent": None}])
    code, out, err = update(fake, tmp_path, "--clear-parent")
    assert code == 0, err
    assert writes(fake) == [{"action": "update", **IDS, "parent": None}]
    assert json.loads(out) == {"id": OTHER, "parent": None}


def test_update_clearing_an_absent_parent_writes_nothing(tmp_path):
    fake = Fake([{"id": OTHER, "parent": None}, {"id": OTHER, "parent": None}])
    assert update(fake, tmp_path, "--clear-parent")[0] == 0
    assert writes(fake) == []


def test_update_readback_with_the_wrong_parent_exits_5(tmp_path):
    fake = Fake([node(W1), {"parent": None}, {}, {"id": OTHER, "parent": W2}])
    code, _, err = update(fake, tmp_path, "--parent", W1)
    assert code == 5 and err.startswith("plane: write not confirmed")


def test_update_readback_that_still_has_a_parent_after_clearing_exits_5(tmp_path):
    fake = Fake([{"parent": W1}, {}, {"id": OTHER, "parent": W1}])
    assert update(fake, tmp_path, "--clear-parent")[0] == 5


def test_update_readback_without_a_parent_field_is_not_trusted(tmp_path):
    fake = Fake([{"id": OTHER}])
    assert update(fake, tmp_path, "--clear-parent")[0] == 5
    assert writes(fake) == []


def test_update_refuses_the_task_as_its_own_parent_before_any_call(tmp_path):
    fake = Fake()
    code, _, err = update(fake, tmp_path, "--parent", OTHER)
    assert code == 2 and "own parent" in err
    assert writes(fake) == []


def test_update_refuses_a_parent_identifier_that_resolves_to_the_task(tmp_path):
    fake = Fake([{"id": OTHER, "project": PROJECT}])
    code, _, err = update(fake, tmp_path, "--parent", "PTC-2")
    assert code == 2 and "own parent" in err
    assert writes(fake) == []


def test_update_refuses_a_cycle_through_a_deeper_ancestor(tmp_path):
    fake = Fake([node(W1, W2), node(W2, OTHER)])
    code, _, err = update(fake, tmp_path, "--parent", W1)
    assert code == 2 and "ancestor" in err
    assert writes(fake) == []


def test_update_refuses_the_direct_child_as_the_parent(tmp_path):
    fake = Fake([node(W1, OTHER)])
    code, _, err = update(fake, tmp_path, "--parent", W1)
    assert code == 2 and "ancestor" in err
    assert writes(fake) == []


def test_update_accepts_a_deep_chain_that_does_not_reach_the_task(tmp_path):
    fake = Fake([node(W1, W2), node(W2), {"parent": None}, {}, {"parent": W1}])
    assert update(fake, tmp_path, "--parent", W1)[0] == 0


def test_update_refuses_an_existing_cycle_among_ancestors(tmp_path):
    fake = Fake([node(W1, W2), node(W2, W1)])
    code, _, err = update(fake, tmp_path, "--parent", W1)
    assert code == 2 and "cycle" in err
    assert writes(fake) == []


def test_update_refuses_an_identifier_from_another_project(tmp_path):
    fake = Fake([{"id": W1, "project": FOREIGN}])
    code, _, err = update(fake, tmp_path, "--parent", "ABC-1")
    assert code == 2 and "not in the project" in err
    assert writes(fake) == []


def test_update_refuses_a_uuid_that_reads_back_from_another_project(tmp_path):
    fake = Fake([node(W1, project=FOREIGN)])
    code, _, err = update(fake, tmp_path, "--parent", W1)
    assert code == 2 and "not in the project" in err
    assert writes(fake) == []


def test_update_refuses_a_parent_that_does_not_exist(tmp_path):
    fake = Fake([{"id": W2}])
    code, _, err = update(fake, tmp_path, "--parent", W1)
    assert code == 2 and "not found" in err
    assert writes(fake) == []


def test_update_refuses_parent_and_clear_parent_together(tmp_path):
    fake = Fake()
    code, _, err = update(fake, tmp_path, "--parent", W1, "--clear-parent")
    assert code == 2 and "not both" in err
    assert fake.entered == 0


@pytest.mark.parametrize(
    "extra",
    [
        ["--name", "New"],
        ["--state", "Todo"],
        ["--priority", "high"],
        ["--html", "x"],
        ["--section", "Scope", "--md", "- a"],
        ["--add-label", "alpha"],
        ["--assign", "Ada"],
    ],
)
@pytest.mark.parametrize("parent", [["--parent", W1], ["--clear-parent"]])
def test_update_parent_change_refuses_other_changes_before_connecting(tmp_path, extra, parent):
    fake = Fake()
    code, _, err = update(fake, tmp_path, *parent, *extra)
    assert code == 2 and "cannot be combined" in err
    assert fake.entered == 0


def test_update_refuses_a_malformed_parent_before_connecting(tmp_path):
    fake = Fake()
    assert update(fake, tmp_path, "--parent", "not-a-task")[0] == 2
    assert fake.entered == 0


def created(**extra):
    return {
        "id": OTHER,
        "sequence_id": 1,
        "name": "Task",
        "priority": "high",
        "description_html": to_html(BODY),
        **extra,
    }


def create(fake, tmp_path, *extra):
    argv = ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY]
    return run([*argv, *extra], fake, tmp_path)


def test_create_sets_the_parent_and_trusts_the_write_response(tmp_path):
    fake = Fake([node(W1), created(parent=W1)])
    code, out, err = create(fake, tmp_path, "--parent", W1)
    assert code == 0, err
    assert writes(fake)[0]["parent"] == W1
    assert json.loads(out) == {"id": OTHER, "sequence_id": 1, "parent": W1}
    assert len(fake.calls) == 2


def test_create_reads_back_once_when_the_response_omits_the_parent(tmp_path):
    fake = Fake([node(W1), created(), {"id": OTHER, "parent": W1}])
    assert create(fake, tmp_path, "--parent", W1)[0] == 0
    assert fake.calls[-1][1]["fields"] == "id,parent"


def test_create_with_a_lost_parent_reports_the_created_task(tmp_path):
    fake = Fake([node(W1), created(parent=None)])
    code, _, err = create(fake, tmp_path, "--parent", W1)
    assert code != 0 and OTHER in err


def test_create_refuses_a_parent_in_another_project_before_writing(tmp_path):
    fake = Fake([{"id": W1, "project": FOREIGN}])
    code, _, err = create(fake, tmp_path, "--parent", "ABC-1")
    assert code == 2 and "not in the project" in err
    assert writes(fake) == []


def test_create_without_a_parent_sends_none(tmp_path):
    fake = Fake([created()])
    assert create(fake, tmp_path)[0] == 0
    assert "parent" not in writes(fake)[0]


def test_facade_update_accepts_parent_and_clear_parent():
    from plane_toolchain.verbs import validate_arguments

    validate_arguments("task", "update", {"ref": "PTC-1", "parent": "PTC-2"})
    validate_arguments("task", "update", {"ref": "PTC-1", "clear_parent": True})
    validate_arguments("task", "create", {"name": "x", "parent": "PTC-2"})
    from plane_toolchain.cli import UsageError

    with pytest.raises(UsageError):
        validate_arguments("task", "update", {"ref": "PTC-1", "clear_parent": None})
