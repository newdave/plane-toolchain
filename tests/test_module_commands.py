"""The module verbs: local validation, lean reads and verified writes."""

import json

import pytest
from test_cli import OTHER, PROJECT, W1, W2, Fake, run

MODULE = W2
STORED = {
    "id": MODULE,
    "name": "Facade",
    "description": "Local server",
    "status": "planned",
    "start_date": "2026-12-01",
    "target_date": None,
    "lead": W1,
    "members": [W1, OTHER],
    "view_props": {},
}
LEAN = {
    key: STORED[key]
    for key in ("id", "name", "description", "status", "start_date", "target_date", "lead")
    if STORED[key] is not None
}


def page(*rows):
    return {"results": list(rows), "next_page_results": False}


def test_list_and_show_return_lean_modules(tmp_path):
    fake = Fake([page(STORED), STORED])
    code, out, err = run(["module", "list"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out) == [LEAN]
    code, out, _ = run(["module", "show", MODULE.upper()], fake, tmp_path)
    assert code == 0 and json.loads(out) == LEAN
    assert fake.calls[-1] == (
        "module",
        {"action": "retrieve", "project_id": PROJECT, "module_id": MODULE},
    )


def test_create_sends_fields_and_checks_the_stored_module(tmp_path):
    fake = Fake([STORED])
    code, out, err = run(
        ["module", "create", "--name", "Facade", "--description", "Local server"]
        + ["--status", "planned", "--start-date", "2026-12-01", "--lead", W1]
        + ["--member", W1, "--member", OTHER],
        fake,
        tmp_path,
    )
    assert code == 0, err
    assert json.loads(out) == LEAN
    sent = fake.calls[0][1]
    assert sent["action"] == "create" and sent["members"] == f"{W1},{OTHER}"
    assert "target_date" not in sent


def test_update_that_does_not_stick_is_a_readback_failure(tmp_path):
    fake = Fake([dict(STORED, status="planned"), dict(STORED, status="planned")])
    code, _, err = run(["module", "update", MODULE, "--status", "paused"], fake, tmp_path)
    assert code == 5 and "readback" in err
    assert len(fake.calls) == 2


def test_update_with_a_matching_response_makes_no_extra_call(tmp_path):
    fake = Fake([dict(STORED, status="paused")])
    code, out, err = run(["module", "update", MODULE, "--status", "paused"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out)["status"] == "paused" and len(fake.calls) == 1


def test_update_with_a_null_id_response_is_confirmed_by_one_retrieve(tmp_path):
    hollow = {"id": None, "name": "Facade", "description": "New", "status": "paused"}
    fake = Fake([hollow, dict(STORED, description="New", status="paused")])
    argv = ["module", "update", MODULE, "--description", "New", "--status", "paused"]
    code, out, err = run(argv, fake, tmp_path)
    assert code == 0, err
    assert json.loads(out)["id"] == MODULE
    assert fake.calls[1] == (
        "module",
        {
            "action": "retrieve",
            "project_id": PROJECT,
            "module_id": MODULE,
            "fields": "id,name,description,status,start_date,target_date,lead",
        },
    )


def test_update_with_a_null_id_response_fails_when_the_retrieve_differs(tmp_path):
    hollow = {"id": None, "status": "paused"}
    fake = Fake([hollow, dict(STORED, status="planned")])
    code, _, err = run(["module", "update", MODULE, "--status", "paused"], fake, tmp_path)
    assert code == 5 and "readback" in err
    assert len(fake.calls) == 2


def test_create_without_a_module_id_fails_closed(tmp_path):
    fake = Fake([dict(STORED, id=None)])
    code, _, err = run(["module", "create", "--name", "Facade"], fake, tmp_path)
    assert code == 5 and "no module id" in err
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    "argv",
    [
        ["module", "show", "bad"],
        ["module", "create", "--name", " "],
        ["module", "create", "--name", "X", "--start-date", "2026-1-5"],
        ["module", "create", "--name", "X", "--lead", "bad"],
        ["module", "create", "--name", "X", "--target-date", "2026-W01-1"],
        ["module", "create", "--name", "X", "--target-date", "2026-02-30"],
        ["module", "update", MODULE],
        ["module", "add", MODULE, "bad"],
        ["module", "add", MODULE, "PTC-1", "ptc-1"],
    ],
)
def test_invalid_module_arguments_never_connect(tmp_path, argv):
    fake = Fake()
    code, _, _ = run(argv, fake, tmp_path)
    assert code == 2 and fake.entered == 0


def test_add_writes_only_missing_tasks_and_reads_membership_back(tmp_path):
    fake = Fake(
        [
            {"project": PROJECT, "id": W1},
            STORED,
            page({"id": OTHER}),
            None,
            page({"id": OTHER}, {"id": W1}),
        ]
    )
    code, out, err = run(["module", "add", MODULE, "PTC-1", OTHER], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out) == {"module_id": MODULE, "changed": 1, "tasks": [W1, OTHER]}
    write = fake.calls[3][1]
    assert write["action"] == "manage_workitems" and write["add_ids"] == W1


def test_remove_that_does_not_stick_is_not_retried(tmp_path):
    fake = Fake([STORED, page({"id": OTHER}), None, page({"id": OTHER})])
    code, _, err = run(["module", "remove", MODULE, OTHER], fake, tmp_path)
    assert code == 5, err
    assert [a["action"] for _, a in fake.calls].count("manage_workitems") == 1
    assert fake.calls[2][1]["remove_ids"] == OTHER


def test_add_refuses_a_task_from_another_project(tmp_path):
    fake = Fake([{"project": W1, "id": OTHER}])
    code, _, err = run(["module", "add", MODULE, "ABC-1"], fake, tmp_path)
    assert code == 2 and "not in the module's project" in err
    assert len(fake.calls) == 1


def test_already_member_add_writes_nothing(tmp_path):
    fake = Fake([STORED, page({"id": OTHER})])
    code, out, _ = run(["module", "add", MODULE, OTHER], fake, tmp_path)
    assert code == 0 and json.loads(out)["changed"] == 0
    assert all(a["action"] != "manage_workitems" for _, a in fake.calls)


# ----- archive and delete -----

DONE = dict(STORED, status="completed")
ARCHIVED = dict(DONE, archived_at="2026-12-12T00:00:00Z")


def removal(action, *flags):
    return ["module", action, MODULE, *flags]


def sent(fake):
    return [
        call[1]["action"] + (":archived" if call[1].get("archived") else "") for call in fake.calls
    ]


def absent(status=404):
    from plane_toolchain.connection import ClientRefused

    return ClientRefused(status)


def test_archive_checks_the_archived_list_for_archived_at(tmp_path):
    fake = Fake([DONE, None, page(ARCHIVED)])
    code, out, err = run(removal("archive", "--destructive"), fake, tmp_path)
    assert code == 0, err
    assert sent(fake) == ["retrieve", "archive", "list:archived"]
    assert fake.calls[1] == (
        "module",
        {"action": "archive", "project_id": PROJECT, "module_id": MODULE},
    )
    result = json.loads(out)
    assert (result["module"], result["name"], result["status"]) == (MODULE, "Facade", "archived")
    assert "archived_at set to 2026-12-12" in result["verified"]


def test_archive_of_an_archived_module_is_unchanged_and_sends_no_archive(tmp_path):
    fake = Fake([absent(), page(ARCHIVED)])
    code, out, _ = run(removal("archive", "--destructive"), fake, tmp_path)
    assert code == 0 and sent(fake) == ["retrieve", "list:archived"]
    assert json.loads(out)["status"] == "already archived"


def test_archive_of_a_module_in_neither_list_sends_nothing(tmp_path):
    fake = Fake([absent(), page()])
    code, _, err = run(removal("archive", "--destructive"), fake, tmp_path)
    assert code == 2 and "Module not found in project" in err
    assert sent(fake) == ["retrieve", "list:archived"]


def test_archive_of_an_open_module_is_refused_before_any_archive(tmp_path):
    fake = Fake([STORED])
    code, _, err = run(removal("archive", "--destructive"), fake, tmp_path)
    assert code == 2 and "completed or cancelled" in err and "Nothing was changed" in err
    assert sent(fake) == ["retrieve"]


def test_archive_answered_with_http_400_is_nothing_changed(tmp_path):
    fake = Fake([DONE, absent(400)])
    code, _, err = run(removal("archive", "--destructive"), fake, tmp_path)
    assert code == 2 and "Nothing was changed" in err
    assert sent(fake) == ["retrieve", "archive"]


def test_archive_without_destructive_makes_no_request(tmp_path):
    fake = Fake()
    code, _, err = run(removal("archive"), fake, tmp_path)
    assert code == 2 and "Destructive hosted action" in err
    assert fake.entered == 0 and fake.calls == []


def test_archive_that_the_archived_list_does_not_show_fails_verification(tmp_path):
    fake = Fake([DONE, None, page()])
    code, _, err = run(removal("archive", "--destructive"), fake, tmp_path)
    assert code == 5 and "readback" in err


def test_delete_removes_the_module_and_checks_both_lists(tmp_path):
    fake = Fake([STORED, {"deleted": True}, absent(), page()])
    code, out, err = run(removal("delete", "--destructive"), fake, tmp_path)
    assert code == 0, err
    assert sent(fake) == ["retrieve", "delete", "retrieve", "list:archived"]
    assert fake.calls[1][1] == {"action": "delete", "project_id": PROJECT, "module_id": MODULE}
    result = json.loads(out)
    assert (result["module"], result["name"], result["status"]) == (MODULE, "Facade", "deleted")
    assert "neither" in result["verified"]


def test_delete_of_a_module_in_neither_list_is_unchanged_and_sends_no_delete(tmp_path):
    fake = Fake([absent(), page()])
    code, out, _ = run(removal("delete", "--destructive"), fake, tmp_path)
    assert code == 0 and sent(fake) == ["retrieve", "list:archived"]
    assert json.loads(out)["status"] == "already absent"


def test_delete_of_a_module_answered_403_and_in_neither_list_sends_no_delete(tmp_path):
    from plane_toolchain.connection import AccessError

    fake = Fake([AccessError("Plane refused access"), page()])
    code, out, _ = run(removal("delete", "--destructive"), fake, tmp_path)
    assert code == 0 and sent(fake) == ["retrieve", "list:archived"]
    assert json.loads(out)["status"] == "already absent"


def test_delete_of_an_archived_module_is_refused_and_sends_no_delete(tmp_path):
    fake = Fake([absent(), page(ARCHIVED)])
    code, _, err = run(removal("delete", "--destructive"), fake, tmp_path)
    assert code == 2 and "unarchived" in err and "Nothing was changed" in err
    assert sent(fake) == ["retrieve", "list:archived"]


def test_delete_without_destructive_makes_no_request(tmp_path):
    fake = Fake()
    code, _, err = run(removal("delete"), fake, tmp_path)
    assert code == 2 and "Destructive hosted action" in err
    assert fake.entered == 0 and fake.calls == []


def test_delete_still_readable_afterwards_fails_verification(tmp_path):
    fake = Fake([STORED, {"deleted": True}, STORED, page()])
    code, _, err = run(removal("delete", "--destructive"), fake, tmp_path)
    assert code == 5 and "readback" in err


def test_delete_that_leaves_the_module_in_the_archived_list_fails_verification(tmp_path):
    fake = Fake([STORED, {"deleted": True}, absent(), page(ARCHIVED)])
    code, _, err = run(removal("delete", "--destructive"), fake, tmp_path)
    assert code == 5 and "readback" in err


def test_a_server_error_on_the_read_is_not_taken_for_absence(tmp_path):
    from plane_toolchain.connection import ServerError

    fake = Fake([ServerError(500)])
    code, _, _ = run(removal("delete", "--destructive"), fake, tmp_path)
    assert code != 0 and sent(fake) == ["retrieve"]
