"""The read verbs for search, module tasks, projects, states, labels and members."""

import asyncio
import json

import pytest
from test_cli import OTHER, PROJECT, W1, W2, Fake, run

from plane_toolchain.cli_commands import UsageError
from plane_toolchain.lean_reads import ReadSession
from plane_toolchain.verbs import ARGUMENTS, VerbSession

ROW = {
    "id": W1,
    "name": "Add read verbs",
    "sequence_id": 274,
    "project__identifier": "PTC",
    "project_id": PROJECT,
    "workspace__slug": "w",
    "type_id": None,
}
FOREIGN = dict(ROW, id=W2, sequence_id=9, project__identifier="OTH", project_id=OTHER)
MEMBER = {
    "id": W1,
    "display_name": "dave",
    "email": "dave@example.com",
    "first_name": "Dave",
    "role": 20,
    "role_slug": "admin",
    "is_bot": False,
}
HIDDEN = dict(MEMBER, id=W2, display_name="eve@example.com", first_name="Eve", email="e@x.io")


def page(*rows):
    return {"results": list(rows), "next_page_results": False}


def test_search_keeps_only_the_configured_project_and_sends_only_the_query(tmp_path):
    fake = Fake([{"issues": [ROW, FOREIGN, {"name": "no project", "id": OTHER}]}])
    code, out, err = run(["task", "search", "read verbs"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out) == {
        "results": [{"id": W1, "identifier": "PTC-274", "name": "Add read verbs"}],
        "other_projects_omitted": 2,
    }
    assert fake.calls == [("workitem", {"action": "search", "query": "read verbs"})]


def test_search_without_other_projects_reports_no_omission(tmp_path):
    fake = Fake([{"issues": [ROW]}])
    code, out, _ = run(["task", "search", "verbs"], fake, tmp_path)
    assert code == 0 and "other_projects_omitted" not in json.loads(out)


def test_search_refuses_a_blank_query():
    async def call(name, arguments):
        raise AssertionError("no call expected")

    with pytest.raises(UsageError):
        asyncio.run(ReadSession(call).task_search(PROJECT, "  "))


def test_module_tasks_lists_lean_rows_and_passes_the_cursor(tmp_path):
    rows = {
        "results": [
            {"id": W1, "name": "A", "state": {"id": W1, "name": "Todo"}, "priority": "high"}
        ],
        "next_page_results": True,
        "next_cursor": "c2",
    }
    fake = Fake([rows])
    code, out, err = run(["module", "tasks", W2.upper(), "--cursor", "c1"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out)["next_cursor"] == "c2"
    name, arguments = fake.calls[0]
    assert name == "module"
    assert arguments == {
        "action": "list_workitems",
        "project_id": PROJECT,
        "module_id": W2,
        "fields": "name,state,priority",
        "per_page": 100,
        "expand": "state",
        "cursor": "c1",
    }


def test_module_tasks_all_follows_cursors(tmp_path):
    first = {"results": [{"id": W1, "name": "A"}], "next_page_results": True, "next_cursor": "c2"}
    second = {"results": [{"id": W2, "name": "B"}], "next_page_results": False}
    fake = Fake([first, second])
    code, out, err = run(["module", "tasks", W2, "--all", "--fields", "name"], fake, tmp_path)
    assert code == 0, err
    assert [row["name"] for row in json.loads(out)] == ["A", "B"]
    assert fake.calls[1][1]["cursor"] == "c2"


def test_module_tasks_needs_a_module_uuid(tmp_path):
    code, _, err = run(["module", "tasks", "bad"], Fake(), tmp_path)
    assert code == 2 and "UUID" in err


def test_projects_follow_cursors_and_stay_lean(tmp_path):
    first = {
        "results": [{"id": PROJECT, "identifier": "PTC", "name": "Toolchain", "network": 2}],
        "next_page_results": True,
        "next_cursor": "c2",
    }
    second = page({"id": OTHER, "identifier": "OTH", "name": "Other", "description": "x"})
    fake = Fake([first, second])
    code, out, err = run(["task", "projects"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out) == [
        {"id": PROJECT, "identifier": "PTC", "name": "Toolchain"},
        {"id": OTHER, "identifier": "OTH", "name": "Other"},
    ]
    assert fake.calls[1][1]["cursor"] == "c2"


def test_states_and_labels_are_lean(tmp_path):
    states = page({"id": W1, "name": "Todo", "group": "unstarted", "color": "#fff", "sequence": 1})
    code, out, _ = run(["task", "states"], Fake([states]), tmp_path)
    assert json.loads(out) == [{"id": W1, "name": "Todo", "group": "unstarted"}]
    labels = page({"id": W2, "name": "bug", "color": "#f00", "description": "x"})
    code, out, _ = run(["task", "labels"], Fake([labels]), tmp_path)
    assert json.loads(out) == [{"id": W2, "name": "bug"}]


def test_state_show_resolves_a_name_and_returns_a_sparse_row(tmp_path):
    states = page({"id": W1, "name": "Todo", "group": "unstarted"})
    stored = {
        "id": W1,
        "name": "Todo",
        "group": "unstarted",
        "color": "#fff",
        "description": "",
        "sequence": 3,
    }
    fake = Fake([states, stored])
    code, out, err = run(["task", "state_show", "todo"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out) == {"id": W1, "name": "Todo", "group": "unstarted", "color": "#fff"}
    assert fake.calls[-1] == (
        "state",
        {"action": "retrieve", "project_id": PROJECT, "state_id": W1},
    )


def test_label_show_resolves_a_name_or_uuid_and_returns_a_sparse_row(tmp_path):
    labels = page({"id": W2, "name": "bug"})
    stored = {"id": W2, "name": "bug", "color": "#f00", "description": "x", "parent": None}
    for ref in ("bug", W2):
        fake = Fake([labels, stored])
        code, out, err = run(["task", "label_show", ref], fake, tmp_path)
        assert code == 0, err
        assert json.loads(out) == {"id": W2, "name": "bug", "color": "#f00", "description": "x"}
        assert fake.calls[-1] == (
            "label",
            {"action": "retrieve", "project_id": PROJECT, "label_id": W2},
        )


def test_label_tasks_resolves_the_label_and_filters_by_its_uuid(tmp_path):
    labels = page({"id": W2, "name": "bug"})
    rows = {
        "results": [
            {"id": W1, "name": "A", "state": {"id": W1, "name": "Todo"}, "priority": "high"}
        ],
        "next_page_results": True,
        "next_cursor": "c2",
    }
    for ref in ("bug", W2.upper()):
        fake = Fake([labels, rows])
        code, out, err = run(["task", "label_tasks", ref, "--cursor", "c1"], fake, tmp_path)
        assert code == 0, err
        assert json.loads(out)["next_cursor"] == "c2"
        assert fake.calls[-1] == (
            "workitem",
            {
                "action": "list",
                "project_id": PROJECT,
                "fields": "name,state,priority",
                "per_page": 100,
                "expand": "state",
                "cursor": "c1",
                "pql": f'label = "{W2}"',
            },
        )


def test_label_tasks_all_follows_cursors(tmp_path):
    first = {"results": [{"id": W1, "name": "A"}], "next_page_results": True, "next_cursor": "c2"}
    second = {"results": [{"id": W2, "name": "B"}], "next_page_results": False}
    fake = Fake([page({"id": W2, "name": "bug"}), first, second])
    code, out, err = run(
        ["task", "label_tasks", "bug", "--all", "--fields", "name"], fake, tmp_path
    )
    assert code == 0, err
    assert [row["name"] for row in json.loads(out)] == ["A", "B"]
    assert fake.calls[-1][1]["cursor"] == "c2"


def test_label_tasks_for_an_unknown_label_is_a_clear_error_without_a_list(tmp_path):
    fake = Fake([page({"id": W1, "name": "bug"})])
    code, _, err = run(["task", "label_tasks", "nothing"], fake, tmp_path)
    assert code != 0 and "Unknown label" in err and "bug" in err
    assert [name for name, _ in fake.calls] == ["label"]


@pytest.mark.parametrize("verb", ["state_show", "label_show"])
def test_an_unknown_state_or_label_is_a_clear_error_without_a_retrieve(tmp_path, verb):
    fake = Fake([page({"id": W1, "name": "Todo"})])
    code, _, err = run(["task", verb, "nothing"], fake, tmp_path)
    assert code != 0 and "Unknown" in err and "Todo" in err
    assert [name for name, _ in fake.calls] == [verb.split("_")[0]]


def test_members_never_include_emails(tmp_path):
    fake = Fake([[MEMBER, HIDDEN]])
    code, out, err = run(["task", "members"], fake, tmp_path)
    assert code == 0, err
    assert "@" not in out and "email" not in out
    assert json.loads(out) == [
        {"id": W1, "name": "dave", "role": "admin"},
        {"id": W2, "name": "Eve", "role": "admin"},
    ]


def test_project_members_matches_task_members_and_hides_emails(tmp_path):
    fake = Fake([[MEMBER, HIDDEN]])
    code, out, err = run(["project", "members"], fake, tmp_path)
    assert code == 0, err
    assert "@" not in out and "email" not in out
    assert json.loads(out) == [
        {"id": W1, "name": "dave", "role": "admin"},
        {"id": W2, "name": "Eve", "role": "admin"},
    ]
    assert [name for name, _ in fake.calls] == ["member"]


def test_project_list_matches_task_projects(tmp_path):
    rows = [{"id": W1, "identifier": "ABC", "name": "Example", "network": 2}]
    fake = Fake([page(*rows)])
    code, out, err = run(["project", "list"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out) == [{"id": W1, "identifier": "ABC", "name": "Example"}]


def test_project_show_keeps_only_the_lean_fields_that_hold_a_value(tmp_path):
    stored = {
        "id": PROJECT,
        "name": "Example",
        "identifier": "ABC",
        "description": "",
        "timezone": "UTC",
        "archived_at": None,
    }
    code, out, err = run(["project", "show"], Fake([stored]), tmp_path)
    assert code == 0, err
    assert json.loads(out) == {"id": PROJECT, "name": "Example", "identifier": "ABC"}


def test_project_show_refuses_a_response_for_another_project(tmp_path):
    code, _, err = run(["project", "show"], Fake([{"id": W1, "name": "Other"}]), tmp_path)
    assert code != 0 and "requested object" in err


def test_project_features_returns_every_switch_the_host_reports(tmp_path):
    reported = {"cycles": False, "modules": True, "intakes": True, "epics": True, "name": "x"}
    fake = Fake([reported])
    code, out, err = run(["project", "features"], fake, tmp_path)
    assert code == 0, err
    assert json.loads(out) == {
        "project": json.loads(out)["project"],
        "cycles": False,
        "modules": True,
        "intakes": True,
        "epics": True,
    }
    assert fake.calls[0][1]["action"] == "get_features"


def test_project_features_refuses_a_response_that_is_not_an_object(tmp_path):
    code, _, err = run(["project", "features"], Fake([None]), tmp_path)
    assert code != 0 and "features" in err


def test_facade_routes_serve_every_new_verb():
    keys = {("task", name) for name in ("search", "projects", "states", "labels", "members")}
    keys |= {("project", name) for name in ("list", "show", "features", "members")}
    keys.add(("module", "tasks"))
    keys.add(("task", "label_tasks"))
    assert keys <= ARGUMENTS.keys()
    routes = VerbSession(None).routes()
    assert keys <= routes.keys()


def test_facade_executes_search_and_module_tasks():
    calls = []

    async def call(name, arguments):
        calls.append((name, arguments))
        if name == "workitem":
            return {"issues": [ROW, FOREIGN]}
        return page({"id": W1, "name": "A", "state": {"id": W1, "name": "Todo"}, "priority": "low"})

    session = VerbSession(call)
    found = asyncio.run(session.execute("task", "search", {"query": "x"}, PROJECT))
    assert [row["identifier"] for row in found["results"]] == ["PTC-274"]
    listed = asyncio.run(session.execute("module", "tasks", {"module_id": W2}, PROJECT))
    assert listed["results"][0]["name"] == "A"
    assert calls[1][1]["module_id"] == W2
