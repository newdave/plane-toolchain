"""The task archive and delete verbs: destructive flag, archived list and read-back checks."""

import json

from test_cli import OTHER, PROJECT, W1, W2, Fake, run

from plane_toolchain.connection import AccessError, ClientRefused

TASK = W1
DONE_STATE = W2
OPEN_STATE = OTHER
STATES = {
    "results": [
        {"id": DONE_STATE, "name": "Done", "group": "completed"},
        {"id": OPEN_STATE, "name": "Backlog", "group": "backlog"},
    ],
    "next_page_results": False,
}
DONE = {"id": TASK, "name": "Example", "state": DONE_STATE, "sequence_id": 7}
OPEN = dict(DONE, state=OPEN_STATE)
ARCHIVED = {"id": TASK, "name": "Example", "sequence_id": 7, "archived_at": "2026-12-12"}
PROJECTS = {"results": [{"id": PROJECT, "identifier": "ABC"}], "next_page_results": False}


def page(*rows):
    return {"results": list(rows), "next_page_results": False}


def gone(status=404):
    return ClientRefused(status)


def removal(action, ref=TASK, *flags):
    return ["task", action, ref, *flags]


def sent(fake):
    return [call[1]["action"] for call in fake.calls]


def test_archive_confirms_with_the_archived_list(tmp_path):
    fake = Fake([DONE, STATES, PROJECTS, {"archived": True}, page(ARCHIVED)])
    code, out, err = run(removal("archive", TASK, "--destructive"), fake, tmp_path)
    assert code == 0, err
    assert sent(fake) == ["retrieve", "list", "list", "archive", "list_archived"]
    assert fake.calls[3][1] == {"action": "archive", "project_id": PROJECT, "workitem_id": TASK}
    result = json.loads(out)
    assert (result["task"], result["id"], result["name"]) == ("ABC-7", TASK, "Example")
    assert result["status"] == "archived" and "archived_at set to 2026-12-12" in result["verified"]


def test_archive_by_identifier_names_the_identifier(tmp_path):
    fake = Fake([{"id": TASK, "project": PROJECT}, DONE, STATES, None, page(ARCHIVED)])
    code, out, err = run(removal("archive", "abc-7", "--destructive"), fake, tmp_path)
    assert code == 0, err
    assert json.loads(out)["task"] == "ABC-7"


def test_archive_of_an_archived_task_is_unchanged_and_sends_no_archive(tmp_path):
    fake = Fake([gone(), page(ARCHIVED), PROJECTS])
    code, out, err = run(removal("archive", TASK, "--destructive"), fake, tmp_path)
    assert code == 0, err
    assert sent(fake) == ["retrieve", "list_archived", "list"]
    assert json.loads(out)["status"] == "already archived"


def test_archive_by_identifier_of_an_archived_task_is_unchanged(tmp_path):
    fake = Fake([gone(), PROJECTS, page(ARCHIVED)])
    code, out, err = run(removal("archive", "ABC-7", "--destructive"), fake, tmp_path)
    assert code == 0, err
    result = json.loads(out)
    assert (result["task"], result["status"]) == ("ABC-7", "already archived")
    assert "archive" not in sent(fake)


def test_archive_of_a_task_in_neither_list_sends_nothing(tmp_path):
    fake = Fake([gone(), page()])
    code, _, err = run(removal("archive", TASK, "--destructive"), fake, tmp_path)
    assert code == 2 and "Task not found in project" in err
    assert sent(fake) == ["retrieve", "list_archived"]


def test_archive_of_a_task_in_another_project_than_the_one_given_is_refused(tmp_path):
    fake = Fake([{"id": TASK, "project": OTHER}])
    code, _, err = run(
        removal("archive", "ABC-7", "--destructive", "--project", PROJECT), fake, tmp_path
    )
    assert code == 2 and "not in the --project given" in err
    assert sent(fake) == ["retrieve_by_identifier"]


def test_archive_of_an_open_state_is_refused_before_any_archive(tmp_path):
    fake = Fake([OPEN, STATES])
    code, _, err = run(removal("archive", TASK, "--destructive"), fake, tmp_path)
    assert code == 2 and "completed or cancelled" in err and "Nothing was changed" in err
    assert "archive" not in sent(fake)


def test_archive_answered_with_http_400_is_nothing_changed(tmp_path):
    fake = Fake([DONE, STATES, PROJECTS, gone(400)])
    code, _, err = run(removal("archive", TASK, "--destructive"), fake, tmp_path)
    assert code == 2 and "Nothing was changed" in err


def test_archive_without_destructive_makes_no_request(tmp_path):
    fake = Fake()
    code, _, err = run(removal("archive"), fake, tmp_path)
    assert code == 2 and "Destructive hosted action" in err
    assert fake.entered == 0 and fake.calls == []


def test_archive_that_the_archived_list_does_not_show_fails_verification(tmp_path):
    fake = Fake([DONE, STATES, PROJECTS, None, page()])
    code, _, err = run(removal("archive", TASK, "--destructive"), fake, tmp_path)
    assert code == 5 and "readback" in err


def test_delete_removes_the_task_and_reads_it_again(tmp_path):
    fake = Fake([DONE, PROJECTS, {"deleted": True}, gone(), page()])
    code, out, err = run(removal("delete", TASK, "--destructive"), fake, tmp_path)
    assert code == 0, err
    assert sent(fake) == ["retrieve", "list", "delete", "retrieve", "list_archived"]
    assert fake.calls[2][1] == {"action": "delete", "project_id": PROJECT, "workitem_id": TASK}
    result = json.loads(out)
    assert (result["task"], result["id"], result["status"]) == ("ABC-7", TASK, "deleted")
    assert "HTTP 404" in result["verified"]


def test_delete_answered_403_afterwards_counts_as_gone(tmp_path):
    fake = Fake([DONE, PROJECTS, {"deleted": True}, AccessError("Plane refused access"), page()])
    code, out, err = run(removal("delete", TASK, "--destructive"), fake, tmp_path)
    assert code == 0, err
    assert "HTTP 403" in json.loads(out)["verified"]


def test_delete_of_a_task_in_neither_list_is_unchanged_and_sends_no_delete(tmp_path):
    fake = Fake([gone(), page()])
    code, out, err = run(removal("delete", TASK, "--destructive"), fake, tmp_path)
    assert code == 0, err
    assert json.loads(out)["status"] == "already absent"
    assert "delete" not in sent(fake)


def test_delete_of_an_archived_task_is_refused_and_sends_no_delete(tmp_path):
    fake = Fake([gone(), page(ARCHIVED)])
    code, _, err = run(removal("delete", TASK, "--destructive"), fake, tmp_path)
    assert code == 2 and "unarchived" in err and "Nothing was changed" in err
    assert "delete" not in sent(fake)


def test_delete_of_a_task_in_another_project_than_the_one_given_is_refused(tmp_path):
    fake = Fake([{"id": TASK, "project": OTHER}])
    code, _, err = run(
        removal("delete", "ABC-7", "--destructive", "--project", PROJECT), fake, tmp_path
    )
    assert code == 2 and "not in the --project given" in err
    assert "delete" not in sent(fake)


def test_delete_without_destructive_makes_no_request(tmp_path):
    fake = Fake()
    code, _, err = run(removal("delete"), fake, tmp_path)
    assert code == 2 and "Destructive hosted action" in err
    assert fake.entered == 0 and fake.calls == []


def test_delete_still_readable_afterwards_fails_verification(tmp_path):
    fake = Fake([DONE, PROJECTS, {"deleted": True}, DONE, page()])
    code, _, err = run(removal("delete", TASK, "--destructive"), fake, tmp_path)
    assert code == 5 and "readback" in err


def test_delete_that_leaves_the_task_archived_fails_verification(tmp_path):
    fake = Fake([DONE, PROJECTS, {"deleted": True}, gone(), page(ARCHIVED)])
    code, _, err = run(removal("delete", TASK, "--destructive"), fake, tmp_path)
    assert code == 5 and "readback" in err


def test_delete_of_an_identifier_that_resolves_to_nothing_is_unchanged(tmp_path):
    fake = Fake([gone(), PROJECTS, page()])
    code, out, err = run(removal("delete", "ABC-7", "--destructive"), fake, tmp_path)
    assert code == 0, err
    assert json.loads(out)["status"] == "already absent"
    assert "delete" not in sent(fake)


def test_archive_of_an_identifier_answered_403_looks_in_the_archived_list(tmp_path):
    fake = Fake([AccessError("Plane refused access"), PROJECTS, page(ARCHIVED)])
    code, out, err = run(removal("archive", "ABC-7", "--destructive"), fake, tmp_path)
    assert code == 0, err
    assert json.loads(out)["status"] == "already archived"
