import asyncio
import hashlib
import io
import json
import logging
from contextlib import asynccontextmanager

import anyio
import pytest
from plane_toolchain import command_support
from plane_toolchain.connection import ToolError
from plane_toolchain.cli import ReadbackError, UsageError, classify, environment, main

PROJECT = "00000000-0000-0000-0000-000000000001"
OTHER = "00000000-0000-0000-0000-000000000002"
KEY = "plane_api_FAKEKEY123"
ENV = {
    "PLANE_ENABLED": "true",
    "PLANE_MCP_URL": "https://plane.example.com/mcp",
    "PLANE_WORKSPACE": "example-workspace",
    "PLANE_PROJECT": PROJECT,
    "PLANE_API_KEY": KEY,
}


class Fake:
    def __init__(self, results=None, error=None):
        self.calls = []
        self.entered = 0
        self.results = list(results or [])
        self.error = error

    @asynccontextmanager
    async def connect(self, env=None):
        self.entered += 1

        async def call(name, args):
            self.calls.append((name, args))
            if self.error:
                raise self.error
            result = self.results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        yield call


def run(argv, fake, tmp, env=ENV):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, env=env, root=tmp, connect=fake.connect, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_task_list_calls_workitem_list_and_prints_json(tmp_path):
    result = {"results": [{"name": "Task", "state": None, "priority": "high"}]}
    fake = Fake([result])
    code, out, _ = run(["task", "list"], fake, tmp_path)
    assert code == 0
    assert fake.calls == [
        (
            "workitem",
            {
                "action": "list",
                "project_id": PROJECT,
                "fields": "name,state,priority",
                "expand": "state",
                "per_page": 100,
            },
        )
    ]
    assert json.loads(out) == {**result, "total_count": 1}


def test_task_list_passes_pql_and_fields(tmp_path):
    fake = Fake([{}])
    run(["task", "list", "--pql", 'priority = "high"', "--fields", "id,name"], fake, tmp_path)
    assert fake.calls == [
        (
            "workitem",
            {
                "action": "list",
                "project_id": PROJECT,
                "pql": 'priority = "high"',
                "fields": "id,name",
                "per_page": 100,
            },
        )
    ]


def test_measure_requires_explicit_project(tmp_path):
    fake = Fake()
    code, _, err = run(["measure", "--task", "PTC-7"], fake, tmp_path)
    assert (code, fake.entered) == (2, 0)
    assert "--project" in err


def test_measure_rejects_child_without_parent(tmp_path):
    fake = Fake()
    argv = ["measure", "--project", PROJECT, "--task", "PTC-7", "--child-page", PROJECT]
    code, _, err = run(argv, fake, tmp_path)
    assert (code, fake.entered) == (2, 0)
    assert "--child-page requires --page" in err


def test_measure_rejects_non_identifier_task(tmp_path):
    fake = Fake()
    code, _, _ = run(["measure", "--project", PROJECT, "--task", PROJECT], fake, tmp_path)
    assert (code, fake.entered) == (2, 0)


def test_task_list_passes_paging(tmp_path):
    fake = Fake([{}])
    run(["task", "list", "--per-page", "5", "--cursor", "c"], fake, tmp_path)
    assert fake.calls[0][1] == {
        "action": "list",
        "project_id": PROJECT,
        "per_page": 5,
        "fields": "name,state,priority",
        "expand": "state",
        "cursor": "c",
    }


def test_task_list_passes_a_pql_filter_unchanged(tmp_path):
    fake = Fake([{}])
    run(["task", "list", "--pql", 'priority = "urgent"'], fake, tmp_path)
    assert fake.calls[0][1] == {
        "action": "list",
        "project_id": PROJECT,
        "pql": 'priority = "urgent"',
        "fields": "name,state,priority",
        "expand": "state",
        "per_page": 100,
    }


def test_task_show_resolves_lowercase_identifier(tmp_path):
    fake = Fake([{"name": "Task", "state": None, "priority": "high", "project": OTHER}])
    code, out, _ = run(["task", "show", "ptc-12"], fake, tmp_path)
    assert code == 0
    assert fake.calls == [
        (
            "workitem",
            {
                "action": "retrieve_by_identifier",
                "workitem_identifier": "PTC-12",
                "fields": "id,name,state,priority,project",
                "expand": "state",
            },
        )
    ]
    assert json.loads(out) == {"name": "Task", "state": None, "priority": "high"}


def test_task_show_uuid_uses_default_project(tmp_path):
    fake = Fake([{"name": "Task"}])
    run(["task", "show", OTHER], fake, tmp_path)
    assert fake.calls == [
        (
            "workitem",
            {
                "action": "retrieve",
                "project_id": PROJECT,
                "workitem_id": OTHER,
                "fields": "id,name,state,priority",
                "expand": "state",
            },
        )
    ]


def test_task_show_rejects_bad_reference_without_connecting(tmp_path):
    fake = Fake()
    code, out, err = run(["task", "show", "not-a-ref!"], fake, tmp_path)
    assert code == 2
    assert fake.entered == 0
    assert out == ""
    assert err.startswith("plane: ")


def test_task_show_takes_several_references(tmp_path):
    fake = Fake([{"name": "A", "project": PROJECT}, {"name": "B", "project": PROJECT}])
    code, out, _ = run(["task", "show", "PTC-1", "PTC-2"], fake, tmp_path)
    assert code == 0
    assert [t["ref"] for t in json.loads(out)["tasks"]] == ["PTC-1", "PTC-2"]
    assert fake.entered == 1


def test_task_show_refuses_more_than_ten_references(tmp_path):
    fake = Fake()
    refs = [f"PTC-{n}" for n in range(1, 12)]
    code, _, err = run(["task", "show", *refs], fake, tmp_path)
    assert code == 2 and "at most 10" in err


def test_project_option_overrides_default(tmp_path):
    fake = Fake([{}, {}])
    run(["--project", OTHER, "task", "list"], fake, tmp_path)
    run(["task", "list", "--project", OTHER], fake, tmp_path)
    assert [c[1]["project_id"] for c in fake.calls] == [OTHER, OTHER]


def test_bad_project_option_is_usage_error(tmp_path):
    fake = Fake()
    code, _, _ = run(["--project", "x", "task", "list"], fake, tmp_path)
    assert code == 2
    assert fake.entered == 0


def test_disabled_plane_is_configuration_error(tmp_path):
    fake = Fake()
    code, _, err = run(["task", "list"], fake, tmp_path, {**ENV, "PLANE_ENABLED": "false"})
    assert code == 3
    assert err.startswith("plane: ")
    assert fake.entered == 0


def test_unexpected_error_hides_key_and_traceback(tmp_path):
    fake = Fake(error=RuntimeError(f"boom {KEY}"))
    code, out, err = run(["task", "list"], fake, tmp_path)
    assert code == 4
    assert (
        err
        == "plane: Plane MCP request failed; remote outcome must be checked. Cause: RuntimeError\n"
    )
    assert KEY not in out + err


def test_value_error_from_transport_is_exit_4(tmp_path):
    fake = Fake(error=ToolError("Required MCP tool unavailable"))
    code, _, err = run(["task", "list"], fake, tmp_path)
    assert code == 4
    assert err == "plane: Required MCP tool unavailable\n"


def test_argparse_usage_exit_code(tmp_path):
    assert run(["bogus"], Fake(), tmp_path)[0] == 2


def test_environment_reads_files_but_never_key_from_files(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text(f"PLANE_PROJECT={PROJECT}\nPLANE_API_KEY=x\n")
    merged = environment({}, tmp_path)
    assert merged["PLANE_PROJECT"] == PROJECT
    assert "PLANE_API_KEY" not in merged
    assert environment({"PLANE_API_KEY": KEY}, tmp_path)["PLANE_API_KEY"] == KEY
    assert environment({"PLANE_PROJECT": OTHER}, tmp_path)["PLANE_PROJECT"] == OTHER


def test_connection_validates_the_passed_environment_not_os_environ(monkeypatch):
    import asyncio

    from plane_toolchain.connection import connection

    for name in ENV:
        monkeypatch.setenv(name, ENV[name])

    async def enter(env):
        async with connection(env):
            pass

    with pytest.raises(ValueError, match="disabled"):
        asyncio.run(enter({**ENV, "PLANE_ENABLED": "false"}))


def test_environment_enabled_falls_back_to_switch(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text("PLANE_ENABLED=true\n")
    assert environment({}, tmp_path)["PLANE_ENABLED"] == "true"
    assert environment({"PLANE_ENABLED": "false"}, tmp_path)["PLANE_ENABLED"] == "false"


def grouped(error):
    """A connect whose body runs in a real anyio task group, like the transport."""

    class Grouped(Fake):
        @asynccontextmanager
        async def connect(self, env=None):
            self.entered += 1

            async def call(name, args):
                raise error

            async with anyio.create_task_group():
                yield call

    return Grouped()


def test_grouped_value_error_keeps_message_and_exit_4(tmp_path):
    fake = grouped(ToolError("Required MCP tool unavailable"))
    code, _, err = run(["task", "list"], fake, tmp_path)
    assert (code, err) == (4, "plane: Required MCP tool unavailable\n")


def test_grouped_readback_error_is_exit_5(tmp_path):
    code, _, err = run(["task", "list"], grouped(ReadbackError()), tmp_path)
    assert code == 5
    assert err.startswith("plane: write not confirmed")


def test_grouped_usage_error_is_exit_2(tmp_path):
    code, _, err = run(["task", "list"], grouped(UsageError("bad")), tmp_path)
    assert (code, err) == (2, "plane: bad\n")


def test_grouped_cancelled_error_is_exit_4_without_traceback(tmp_path):
    code, out, err = run(["task", "list"], grouped(asyncio.CancelledError()), tmp_path)
    assert code == 4
    assert (
        err
        == "plane: Plane MCP request failed; remote outcome must be checked. Cause: CancelledError\n"
    )
    assert "Traceback" not in out + err


def test_readback_outranks_value_error_in_a_group():
    group = BaseExceptionGroup("g", [ValueError("v"), ExceptionGroup("h", [ReadbackError()])])
    assert classify(group)[0] == 5


def test_missing_key_is_configuration_error_without_connecting(tmp_path):
    fake = Fake()
    env = {k: v for k, v in ENV.items() if k != "PLANE_API_KEY"}
    code, _, err = run(["task", "list"], fake, tmp_path, env)
    assert code == 3
    assert err == "plane: Missing or invalid PLANE_API_KEY\n"
    assert fake.entered == 0


def test_invalid_enabled_value_is_named(tmp_path):
    code, _, err = run(["task", "list"], Fake(), tmp_path, {**ENV, "PLANE_ENABLED": "maybe"})
    assert (code, err) == (3, "plane: Invalid PLANE_ENABLED\n")


def test_task_update_sends_only_given_fields_and_rereads(tmp_path):
    item = {"id": OTHER, "name": "New", "priority": "high"}
    fake = Fake([{}, item])
    argv = ["task", "update", OTHER, "--name", "New", "--priority", "high"]
    code, out, _ = run(argv, fake, tmp_path)
    assert code == 0
    assert fake.calls == [
        (
            "workitem",
            {
                "action": "update",
                "project_id": PROJECT,
                "workitem_id": OTHER,
                "name": "New",
                "priority": "high",
            },
        ),
        (
            "workitem",
            {
                "action": "retrieve",
                "project_id": PROJECT,
                "workitem_id": OTHER,
                "fields": "id,name,priority",
            },
        ),
    ]
    assert json.loads(out) == item


def test_task_update_state_and_html_readback(tmp_path):
    states = {"results": [{"id": OTHER, "name": "Todo", "group": "unstarted"}]}
    fake = Fake([states, {}, {"state": OTHER, "description_html": "<p>x</p>"}])
    code, _, _ = run(["task", "update", OTHER, "--state", OTHER, "--html", "x"], fake, tmp_path)
    assert code == 0
    assert fake.calls[1][1]["description_html"] == "x"


def test_task_update_state_name_resolves_before_the_write(tmp_path):
    states = {"results": [{"id": OTHER, "name": "Todo", "group": "unstarted"}]}
    fake = Fake([states, {"state": None}, {}, {"state": OTHER}])
    assert run(["task", "update", OTHER, "--state", "todo"], fake, tmp_path)[0] == 0
    assert fake.calls[2][1]["state"] == OTHER


def test_task_update_unknown_state_name_is_refused_before_any_write(tmp_path):
    states = {"results": [{"id": OTHER, "name": "Todo", "group": "unstarted"}]}
    fake = Fake([states])
    code, _, err = run(["task", "update", OTHER, "--state", "NoSuch"], fake, tmp_path)
    assert code == 2 and "Unknown state NoSuch" in err
    assert [name for name, _ in fake.calls] == ["state"]


def test_task_update_body_mismatch_exits_5(tmp_path):
    fake = Fake([{}, {"description_html": "<p>something else</p>"}])
    code, _, _ = run(["task", "update", OTHER, "--html", "<p>x</p>"], fake, tmp_path)
    assert code == 5


def test_task_update_body_normalised_by_server_is_confirmed(tmp_path):
    fake = Fake([{}, {"description_html": "<p>a &amp;  b</p>\n"}])
    code, _, _ = run(["task", "update", OTHER, "--html", "a &amp; b"], fake, tmp_path)
    assert code == 0


def test_identifier_in_another_project_than_explicit_project_is_usage_error(tmp_path):
    fake = Fake([{"id": W1, "project": OTHER}])
    code, _, err = run(["--project", PROJECT, "task", "show", "PTC-12"], fake, tmp_path)
    assert code == 2
    assert "--project" in err
    assert len(fake.calls) == 1


def test_identifier_project_wins_over_default_project_only(tmp_path):
    fake = Fake([{"id": W1, "project": OTHER}, {"id": W1}])
    code, _, _ = run(["task", "show", "PTC-12"], fake, tmp_path)
    assert code == 0


def test_task_update_without_fields_is_usage_error_without_connecting(tmp_path):
    fake = Fake()
    code, _, err = run(["task", "update", OTHER], fake, tmp_path)
    assert (code, err) == (2, "plane: Nothing to update\n")
    assert fake.entered == 0


def test_task_update_readback_mismatch_exits_5(tmp_path):
    fake = Fake([{}, {"name": "Other"}])
    code, _, err = run(["task", "update", OTHER, "--name", "New"], fake, tmp_path)
    assert code == 5
    assert err.startswith("plane: write not confirmed")


def test_comment_add_reads_file_and_confirms_response(tmp_path):
    path = tmp_path / "c.html"
    path.write_text("<p>hi</p>", encoding="utf-8")
    created = {"id": "c1", "comment_html": "<p>hi</p>"}
    fake = Fake([created])
    code, out, _ = run(["comment", "add", OTHER, "--file", str(path)], fake, tmp_path)
    assert code == 0
    assert fake.calls == [
        (
            "workitem_comment",
            {
                "action": "create",
                "project_id": PROJECT,
                "workitem_id": OTHER,
                "comment_html": "<p>hi</p>",
            },
        ),
    ]
    assert json.loads(out) == {"id": "c1"}


def test_comment_add_from_stdin(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO("<p>é</p>".encode())))
    fake = Fake([{"id": "c1", "comment_html": "<p>é</p>"}])
    code, _, _ = run(["comment", "add", OTHER, "--file", "-"], fake, tmp_path)
    assert code == 0
    assert fake.calls[0][1]["comment_html"] == "<p>é</p>"


def test_body_file_not_utf8_is_usage_error_without_connecting(tmp_path):
    path = tmp_path / "bad"
    path.write_bytes(b"\xff\xfe")
    fake = Fake()
    code, _, err = run(["comment", "add", OTHER, "--file", str(path)], fake, tmp_path)
    assert (code, err) == (2, "plane: Cannot read --html or --file\n")
    assert fake.entered == 0
    missing = run(["comment", "add", OTHER, "--file", str(tmp_path / "none")], fake, tmp_path)
    assert missing[0] == 2
    assert fake.entered == 0


def test_comment_add_requires_a_body_without_connecting(tmp_path):
    fake = Fake()
    code, _, err = run(["comment", "add", OTHER], fake, tmp_path)
    assert (code, err) == (2, "plane: --html or --file is required\n")
    assert fake.entered == 0


def test_comment_add_missing_from_listing_exits_5(tmp_path):
    fake = Fake([{"id": "c1"}, {"results": [{"id": "c0"}]}])
    code, _, _ = run(["comment", "add", OTHER, "--html", "x"], fake, tmp_path)
    assert code == 5


def test_comment_list_calls_workitem_comment_list(tmp_path):
    fake = Fake([[{"id": "c1"}]])
    code, out, _ = run(["comment", "list", OTHER], fake, tmp_path)
    assert code == 0
    assert fake.calls == [
        (
            "workitem_comment",
            {"action": "list", "project_id": PROJECT, "workitem_id": OTHER, "per_page": 100},
        )
    ]
    assert json.loads(out) == [{"id": "c1"}]


def test_writes_are_not_retried(tmp_path):
    fake = Fake(error=RuntimeError("boom"))
    code, _, _ = run(["task", "update", OTHER, "--name", "x"], fake, tmp_path)
    assert code == 4
    assert [c[1]["action"] for c in fake.calls] == ["update"]


def test_comment_add_accepts_server_paragraph_wrapping(tmp_path):
    fake = Fake([{"id": "c1", "comment_html": "<p>x</p>"}])
    code, _, _ = run(["comment", "add", OTHER, "--html", "x"], fake, tmp_path)
    assert code == 0
    assert len(fake.calls) == 1


def test_comment_add_missing_body_fails_without_listing(tmp_path):
    fake = Fake([{"id": "c1"}])
    code, _, _ = run(["comment", "add", OTHER, "--html", "x"], fake, tmp_path)
    assert code == 5
    assert len(fake.calls) == 1


def test_comment_list_passes_paging(tmp_path):
    fake = Fake([{}])
    run(["comment", "list", OTHER, "--per-page", "5", "--cursor", "c"], fake, tmp_path)
    assert fake.calls[0][1]["per_page"] == 5
    assert fake.calls[0][1]["cursor"] == "c"


def test_empty_bodies_are_usage_errors_without_connecting(tmp_path):
    empty = tmp_path / "empty"
    empty.write_text("  \n")
    fake = Fake()
    for argv in (
        ["task", "update", OTHER, "--html", ""],
        ["comment", "add", OTHER, "--file", str(empty)],
    ):
        code, _, err = run(argv, fake, tmp_path)
        assert (code, err) == (2, "plane: --html or --file must not be empty\n")
    assert fake.entered == 0


def test_priority_none_accepts_null_readback(tmp_path):
    fake = Fake([{}, {"priority": None}])
    code, _, _ = run(["task", "update", OTHER, "--priority", "none"], fake, tmp_path)
    assert code == 0


PAGE = "00000000-0000-0000-0000-0000000000a1"
W1 = "00000000-0000-0000-0000-0000000000b1"
W2 = "00000000-0000-0000-0000-0000000000b2"


def relations(kind, *ids):
    return {
        "dependencies": {kind: [{"id": i, "project_id": PROJECT} for i in ids]},
        "custom": {},
    }


PLAN_PAGE = {"id": PAGE, "name": "Plan", "access": 1, "description_html": "<p>x</p>"}


def test_page_create_private_by_default_verifies_response(tmp_path):
    fake = Fake([PLAN_PAGE])
    code, out, _ = run(["page", "create", "--name", "Plan", "--html", "<p>x</p>"], fake, tmp_path)
    assert code == 0
    assert fake.calls == [
        (
            "page",
            {
                "action": "create",
                "project_id": PROJECT,
                "name": "Plan",
                "description_html": "<p>x</p>",
                "access": 1,
            },
        ),
    ]
    assert json.loads(out)["id"] == PAGE


def test_page_create_public_flag(tmp_path):
    fake = Fake([{**PLAN_PAGE, "access": 0}])
    code, _, _ = run(
        ["page", "create", "--name", "Plan", "--html", "<p>x</p>", "--public"], fake, tmp_path
    )
    assert code == 0
    assert fake.calls[0][1]["access"] == 0


def test_page_create_name_mismatch_exits_5(tmp_path):
    fake = Fake([{**PLAN_PAGE, "name": "Other"}] * 2)
    code, _, err = run(["page", "create", "--name", "Plan", "--html", "<p>x</p>"], fake, tmp_path)
    assert code == 5
    assert err.startswith("plane: write not confirmed")


def test_page_create_access_mismatch_exits_5(tmp_path):
    fake = Fake([{**PLAN_PAGE, "access": 0}] * 2)
    code, _, _ = run(["page", "create", "--name", "Plan", "--html", "<p>x</p>"], fake, tmp_path)
    assert code == 5


def test_page_create_empty_body_readback_exits_5(tmp_path):
    fake = Fake([{**PLAN_PAGE, "description_html": "<p></p>"}] * 2)
    code, _, _ = run(["page", "create", "--name", "Plan", "--html", "<p>x</p>"], fake, tmp_path)
    assert code == 5


def test_comment_add_prints_only_id_and_created_at(tmp_path):
    created = {
        "id": "c1",
        "comment_html": "<p>hi</p>",
        "created_at": "2026-12-01T00:00:00Z",
        "actor": OTHER,
        "created_by": None,
    }
    fake = Fake([created])
    code, out, _ = run(["comment", "add", OTHER, "--html", "<p>hi</p>"], fake, tmp_path)
    assert code == 0
    assert json.loads(out) == {"id": "c1", "created_at": "2026-12-01T00:00:00Z"}


def test_page_list_prints_lean_rows_without_null_fields(tmp_path):
    row = {
        "id": PAGE,
        "name": "Plan",
        "access": 1,
        "parent_id": None,
        "archived_at": None,
        "updated_at": "2026-12-01T00:00:00Z",
        "description_html": None,
        "owned_by": None,
        "workspace": OTHER,
    }
    code, out, _ = run(["page", "list"], Fake([[row]]), tmp_path)
    assert code == 0
    assert json.loads(out) == [
        {"id": PAGE, "name": "Plan", "access": 1, "updated_at": "2026-12-01T00:00:00Z"}
    ]


def test_page_list_and_show(tmp_path):
    fake = Fake([[{"id": PAGE}], {"id": PAGE}])
    assert run(["page", "list"], fake, tmp_path)[0] == 0
    assert run(["page", "show", PAGE], fake, tmp_path)[0] == 0
    assert fake.calls == [
        ("page", {"action": "list", "project_id": PROJECT, "cursor": "", "per_page": 100}),
        ("page", {"action": "retrieve", "project_id": PROJECT, "page_id": PAGE}),
    ]


def test_page_show_rejects_non_uuid_without_connecting(tmp_path):
    fake = Fake()
    assert run(["page", "show", "nope"], fake, tmp_path)[0] == 2
    assert fake.entered == 0


def test_page_edit_is_not_a_command(tmp_path):
    fake = Fake()
    for verb in ("edit", "update"):
        assert run(["page", verb, PAGE, "--html", "<p>x</p>"], fake, tmp_path)[0] == 2
    assert fake.entered == 0


def test_relation_add_resolves_identifiers_and_confirms(tmp_path):
    listing = relations("blocked_by", W2)
    fake = Fake([{"project": OTHER, "id": W1}, {"project": OTHER, "id": W2}, {}, listing])
    code, out, _ = run(["relation", "add", "ptc-1", "PTC-2"], fake, tmp_path)
    assert code == 0
    assert fake.calls[2] == (
        "workitem_relation",
        {
            "action": "create",
            "project_id": OTHER,
            "workitem_id": W1,
            "workitem_ids": [W2],
            "relation_type": "blocked_by",
        },
    )
    assert fake.calls[3][1]["action"] == "list"
    assert json.loads(out) == {
        "id": W1,
        "relation_type": "blocked_by",
        "related": [W2],
    }


def test_relation_add_missing_from_listing_exits_5(tmp_path):
    fake = Fake([{}, relations("blocking", W1)])
    code, _, _ = run(["relation", "add", W1, W2, "--type", "blocking"], fake, tmp_path)
    assert code == 5


def test_relation_add_rejects_self_relation(tmp_path):
    fake = Fake([{"project": OTHER, "id": W1}])
    code, _, err = run(["relation", "add", W1, "PTC-1"], fake, tmp_path)
    assert code == 2
    assert [c[0] for c in fake.calls] == ["workitem"]
    assert err.startswith("plane: ")


def test_relation_add_rejects_duplicate_literals_without_connecting(tmp_path):
    fake = Fake()
    assert run(["relation", "add", W1, W2, "ptc-3", "PTC-3"], fake, tmp_path)[0] == 2
    assert fake.entered == 0


def test_relation_add_rejects_duplicates_after_resolving(tmp_path):
    fake = Fake([{"project": OTHER, "id": W1}, {"project": OTHER, "id": W2}])
    code, _, _ = run(["relation", "add", W1, W2, "PTC-2"], fake, tmp_path)
    assert code == 2
    assert all(c[0] == "workitem" for c in fake.calls)


def test_relation_list(tmp_path):
    fake = Fake([relations("blocked_by")])
    assert run(["relation", "list", W1], fake, tmp_path)[0] == 0
    assert fake.calls == [
        ("workitem_relation", {"action": "list", "project_id": PROJECT, "workitem_id": W1})
    ]


def test_relation_remove_is_not_a_command(tmp_path):
    fake = Fake()
    assert run(["relation", "remove", W1, W2], fake, tmp_path)[0] == 2
    assert fake.entered == 0


def test_missing_tool_exits_4(tmp_path):
    fake = Fake(error=ToolError("Required MCP tool unavailable"))
    code, _, err = run(["page", "list"], fake, tmp_path)
    assert code == 4
    assert err == "plane: Required MCP tool unavailable\n"


def test_relation_add_uppercase_uuid_target_confirms(tmp_path):
    fake = Fake([{}, relations("blocked_by", W2)])
    code, _, _ = run(["relation", "add", W1, W2.upper()], fake, tmp_path)
    assert code == 0
    assert fake.calls[0][1]["workitem_ids"] == [W2]


def test_relation_add_case_mixed_self_and_duplicate_rejected(tmp_path):
    fake = Fake()
    assert run(["relation", "add", W1, W1.upper()], fake, tmp_path)[0] == 2
    assert run(["relation", "add", W1, W2, W2.upper()], fake, tmp_path)[0] == 2
    assert fake.calls == []


def test_relation_add_rejects_targets_in_another_project(tmp_path):
    fake = Fake([{"project": OTHER, "id": W2}])
    code, _, err = run(["relation", "add", W1, "PTC-2"], fake, tmp_path)
    assert code == 2
    assert "one project" in err
    assert [c[0] for c in fake.calls] == ["workitem"]


def test_pydantic_validation_error_does_not_leak_server_content(tmp_path):
    from pydantic import BaseModel

    class Reply(BaseModel):
        count: int

    try:
        Reply.model_validate({"count": f"bad {KEY}"})
    except ValueError as error:
        raised = error
    assert KEY in str(raised)
    code, out, err = run(["task", "list"], Fake(error=raised), tmp_path)
    assert code == 4
    assert (
        err
        == "plane: Plane MCP request failed; remote outcome must be checked. Cause: ValidationError\n"
    )
    assert KEY not in out + err


def test_other_value_error_shows_only_its_type(tmp_path):
    code, _, err = run(["task", "list"], Fake(error=ValueError(f"x {KEY}")), tmp_path)
    assert (code, err) == (
        4,
        "plane: Plane MCP request failed; remote outcome must be checked. Cause: ValueError\n",
    )


def test_library_logging_stays_off_stderr(tmp_path, capfd):
    class Logging(Fake):
        @asynccontextmanager
        async def connect(self, env=None):
            async def call(name, args):
                try:
                    raise RuntimeError(f"body {KEY}")
                except RuntimeError:
                    logging.getLogger("mcp.client.streamable_http").exception(
                        "Error parsing JSON response"
                    )
                    raise

            yield call

    before = logging.lastResort
    code, out, err = run(["task", "list"], Logging(), tmp_path)
    captured = capfd.readouterr()
    assert code == 4
    assert (
        err
        == "plane: Plane MCP request failed; remote outcome must be checked. Cause: RuntimeError\n"
    )
    assert captured.err == "" and KEY not in captured.out
    assert logging.lastResort is before


@pytest.mark.parametrize(
    "argv,results",
    [
        (["task", "update", OTHER, "--name", "x"], []),
        (["comment", "add", OTHER, "--html", "x"], []),
        (["page", "create", "--name", "P", "--html", "x"], []),
        (["relation", "add", OTHER, PROJECT], []),
        (["module", "create", "--name", "M"], []),
        (["module", "update", OTHER, "--name", "M"], []),
        (["module", "add", OTHER, "PTC-1"], []),
        (["module", "remove", OTHER, "PTC-1"], []),
        (["page", "archive", OTHER, "--destructive"], []),
        (["page", "delete", OTHER, "--destructive"], []),
        (["page", "unlink", OTHER, "--task", OTHER, "--destructive"], []),
    ],
)
def test_interrupt_during_write_says_outcome_unknown(tmp_path, argv, results):
    code, _, err = run(argv, Fake(error=KeyboardInterrupt()), tmp_path)
    assert (code, err) == (130, "plane: interrupted; remote outcome must be checked\n")


def test_every_verb_is_classified_as_a_read_or_a_write():
    from plane_toolchain.cli import READS, WRITES
    from plane_toolchain.cli_commands import HANDLERS

    assert set(HANDLERS) == READS | WRITES
    assert not READS & WRITES


def test_interrupt_during_read_is_silent(tmp_path):
    code, _, err = run(["task", "list"], Fake(error=KeyboardInterrupt()), tmp_path)
    assert (code, err) == (130, "")


def test_name_readback_ignores_surrounding_whitespace(tmp_path):
    fake = Fake([{}, {"name": "Plan"}])
    assert run(["task", "update", OTHER, "--name", " Plan "], fake, tmp_path)[0] == 0
    fake = Fake([{**PLAN_PAGE, "name": "Plan "}])
    code, _, _ = run(["page", "create", "--name", "Plan", "--html", "<p>x</p>"], fake, tmp_path)
    assert code == 0


def test_per_page_is_positive_and_capped_at_page_size(tmp_path):
    fake = Fake([{}])
    run(["task", "list", "--per-page", "100000"], fake, tmp_path)
    assert fake.calls[0][1]["per_page"] == command_support.PAGE_SIZE
    for bad in ("0", "-3", "x"):
        fake = Fake([{}])
        code, _, _ = run(["task", "list", "--per-page", bad], fake, tmp_path)
        assert code == 2
        assert fake.calls == []


LINK_ARGV = ["page", "link", PAGE, "--task", OTHER]
LINK_IDS = {"project_id": PROJECT, "workitem_id": OTHER}
ATTACHED = [{"id": "wp1", "page": {"id": PAGE, "name": "Plan"}, "issue": OTHER}]


def link_calls(*actions):
    calls = [("page", {"action": "retrieve", "project_id": PROJECT, "page_id": PAGE})]
    for action in actions:
        extra = {"page_id": PAGE} if action == "attach_to_workitem" else {}
        calls.append(("page", {"action": action, **LINK_IDS, **extra}))
    return calls


def test_page_link_attaches_the_page_and_rereads(tmp_path):
    fake = Fake([PLAN_PAGE, [], {}, ATTACHED])
    code, out, _ = run(LINK_ARGV, fake, tmp_path)
    assert code == 0
    assert fake.calls == link_calls(
        "list_workitem_pages", "attach_to_workitem", "list_workitem_pages"
    )
    assert json.loads(out) == {"created": True, "page_id": PAGE, "title": "Plan"}


def test_page_attached_lists_lean_rows(tmp_path):
    rows = ATTACHED + [
        {"id": "wp2", "page": {"id": "p2", "name": "Spec", "x": 1}},
        "junk",
        {"id": "wp3"},
    ]
    fake = Fake([rows])
    code, out, _ = run(["page", "attached", OTHER], fake, tmp_path)
    assert code == 0
    assert fake.calls == [("page", {"action": "list_workitem_pages", **LINK_IDS})]
    assert json.loads(out) == [{"id": PAGE, "name": "Plan"}, {"id": "p2", "name": "Spec"}]


def test_page_attached_rejects_a_bad_task_without_connecting(tmp_path):
    code, _, err = run(["page", "attached", "x"], Fake([]), tmp_path)
    assert code == 2


def test_page_link_is_idempotent(tmp_path):
    fake = Fake([PLAN_PAGE, ATTACHED, ATTACHED])
    code, out, _ = run(LINK_ARGV, fake, tmp_path)
    assert code == 0
    assert fake.calls == link_calls("list_workitem_pages", "list_workitem_pages")
    assert json.loads(out)["created"] is False


def test_page_link_matches_the_page_id_case_insensitively(tmp_path):
    upper = [{"id": "wp1", "page": {"id": PAGE.upper()}}]
    fake = Fake([PLAN_PAGE, upper, upper])
    code, out, _ = run(LINK_ARGV, fake, tmp_path)
    assert code == 0
    assert json.loads(out)["created"] is False


def test_page_link_exits_5_when_the_attachment_is_not_reread(tmp_path):
    fake = Fake([PLAN_PAGE, [], {}, [{"id": "wp1", "page": {"id": "other"}}, "junk"]])
    code, _, err = run(LINK_ARGV, fake, tmp_path)
    assert code == 5
    assert err.startswith("plane: write not confirmed")


def test_page_link_missing_page_fails_before_any_link_call(tmp_path):
    fake = Fake(error=ToolError("not found"))
    code, _, _ = run(LINK_ARGV, fake, tmp_path)
    assert code != 0
    assert [name for name, _ in fake.calls] == ["page"]


def test_page_link_validates_arguments_without_connecting(tmp_path):
    for argv in (["page", "link", "nope", "--task", OTHER], ["page", "link", PAGE, "--task", "x"]):
        fake = Fake()
        code, _, _ = run(argv, fake, tmp_path)
        assert code == 2 and fake.entered == 0


def test_measure_baseline_only_prints_rows_without_workitem_calls(tmp_path):
    page = {"description_html": "<h2>Context</h2><p>Body</p>"}
    fake = Fake([{"tools": []}, page, page])
    argv = [
        "measure",
        "--project",
        PROJECT,
        "--task",
        "PTC-7",
        "--page",
        PROJECT,
        "--baseline-only",
    ]
    code, out, err = run(argv, fake, tmp_path)
    assert (code, err) == (0, "")
    assert len(json.loads(out)) == 6
    assert [name for name, args in fake.calls] == ["tools/list", "page", "page"]
    assert all(args.get("action") != "update" for name, args in fake.calls)


def test_measure_baseline_only_rejects_child_page(tmp_path):
    fake = Fake()
    argv = [
        "measure",
        "--project",
        PROJECT,
        "--task",
        "PTC-7",
        "--page",
        PROJECT,
        "--child-page",
        OTHER,
        "--baseline-only",
    ]
    code, _, err = run(argv, fake, tmp_path)
    assert (code, fake.entered) == (2, 0)
    assert "--baseline-only cannot be combined" in err


def test_lifecycle_start_cli_uses_one_item_read_and_plain_line(tmp_path, monkeypatch):
    from plane_toolchain import lifecycle

    monkeypatch.setattr(lifecycle, "today", lambda: "2026-12-05")
    item = {"id": PROJECT, "project": PROJECT, "state": "backlog", "start_date": None}
    fake = Fake(
        [
            item,
            {"results": [{"id": "active", "name": "In Progress", "group": "started"}]},
            {"state": "active", "start_date": "2026-12-05"},
        ]
    )
    code, out, err = run(["task", "start", PROJECT], fake, tmp_path)
    assert (code, err) == (0, "")
    assert out == f"{PROJECT} started, start_date 2026-12-05\n"
    assert [args["action"] for name, args in fake.calls] == ["retrieve", "list", "update"]


def test_lifecycle_conflict_has_exit_code_six_without_a_write(tmp_path):
    fake = Fake([{"id": PROJECT, "project": PROJECT, "updated_at": "new"}])
    code, _, err = run(["task", "finish", PROJECT, "--if-unchanged-since", "old"], fake, tmp_path)
    assert code == 6 and "task changed since your read" in err
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    "args",
    [
        ["task", "block", PROJECT, "--question", "Q", "--option", "A"],
        ["task", "pause", PROJECT, "--done", "", "--remaining", "B", "--next", "C"],
    ],
)
def test_lifecycle_usage_is_validated_before_connection(tmp_path, args):
    fake = Fake()
    code, _, _ = run(args, fake, tmp_path)
    assert code == 2 and fake.entered == 0


@pytest.mark.parametrize(
    "action,arguments,item,answers,expected_actions",
    [
        (
            "pause",
            ["--done", "A", "--remaining", "B", "--next", "C"],
            {"project": PROJECT, "state": "active", "updated_at": "snapshot"},
            [
                {"results": [{"id": "backlog", "name": "Backlog", "group": "backlog"}]},
                {"results": []},
                {
                    "id": "comment",
                    "comment_html": "<ul><li><strong>Done:</strong> A</li><li><strong>Remaining:</strong> B</li><li><strong>Next:</strong> C</li></ul>",
                },
                {"state": "backlog"},
            ],
            ["retrieve", "list", "list", "create", "update"],
        ),
        (
            "block",
            ["--question", "Q", "--option", "A", "--option", "B"],
            {"project": PROJECT, "state": "active", "labels": [], "updated_at": "snapshot"},
            [
                {"results": [{"id": "waiting", "name": "awaiting-decision"}]},
                {"results": [{"id": "backlog", "name": "Backlog", "group": "backlog"}]},
                {"results": []},
                {
                    "id": "comment",
                    "comment_html": "<p><strong>Q</strong></p><ul><li>A</li><li>B</li></ul>",
                },
                None,
                {"state": "backlog"},
                {"state": "backlog", "labels": ["waiting"]},
            ],
            ["retrieve", "list", "list", "list", "create", "manage_label", "update", "retrieve"],
        ),
        (
            "unblock",
            [],
            {"project": PROJECT, "labels": ["waiting"]},
            [
                {"results": [{"id": "waiting", "name": "awaiting-decision"}]},
                None,
                {"labels": []},
            ],
            ["retrieve", "list", "manage_label", "retrieve"],
        ),
        (
            "finish",
            ["--done"],
            {"project": PROJECT, "state": "active", "target_date": None},
            [
                {"results": [{"id": "done", "name": "Done", "group": "completed"}]},
                {"state": "done", "target_date": "2026-12-05"},
            ],
            ["retrieve", "list", "update"],
        ),
    ],
)
def test_lifecycle_cli_dispatches_all_verbs(
    tmp_path, monkeypatch, action, arguments, item, answers, expected_actions
):
    from plane_toolchain import lifecycle

    monkeypatch.setattr(lifecycle, "today", lambda: "2026-12-05")
    for answer in answers:
        if isinstance(answer, dict) and "comment_html" in answer:
            answer["external_source"] = f"plane-toolchain-lifecycle-{action}"
            answer["external_id"] = hashlib.sha256(
                (PROJECT + action + answer["comment_html"] + str(item.get("updated_at"))).encode()
            ).hexdigest()
    fake = Fake([item, *answers])
    code, out, err = run(["task", action, PROJECT, *arguments], fake, tmp_path)
    assert (code, err) == (0, "")
    assert out.count("\n") == 1 and out.startswith(PROJECT)
    assert [args["action"] for name, args in fake.calls] == expected_actions


def test_forbidden_surfaces_access_message_on_read_and_write(tmp_path):
    from plane_toolchain.connection import ACCESS_REFUSED, AccessError

    for argv in (["task", "list"], ["task", "update", OTHER, "--name", "x"]):
        fake = Fake(error=AccessError(ACCESS_REFUSED))
        code, _, err = run(argv, fake, tmp_path)
        assert code == 4 and ACCESS_REFUSED in err


def test_http_403_leaf_maps_to_access_message():
    from plane_toolchain.cli import classify
    from plane_toolchain.connection import ACCESS_REFUSED
    from types import SimpleNamespace

    error = RuntimeError("x")
    error.response = SimpleNamespace(status_code=403)
    assert classify(error) == (4, ACCESS_REFUSED)
    assert classify(RuntimeError("x"))[1].startswith("Plane MCP request failed")


def test_cli_accepts_any_https_endpoint_unlike_the_facade(tmp_path):
    # The facade refuses this URL on purpose (see tests/test_facade.py); the CLI does not.
    custom = dict(ENV, PLANE_MCP_URL="https://plane.example.com/mcp")
    fake = Fake([{"results": []}])
    code, _, _ = run(["task", "list"], fake, tmp_path, env=custom)
    assert code == 0
    code, _, err = run(
        ["task", "list"],
        Fake([]),
        tmp_path,
        env=dict(ENV, PLANE_MCP_URL="http://plane.example.com/mcp"),
    )
    assert code == 3 and "requires HTTPS" in err


L1 = "00000000-0000-0000-0000-0000000000a1"
L2 = "00000000-0000-0000-0000-0000000000a2"
L3 = "00000000-0000-0000-0000-0000000000a3"
LABELS = {
    "results": [
        {"id": L1, "name": "alpha"},
        {"id": L2, "name": "beta"},
        {"id": L3, "name": "awaiting-decision"},
    ]
}


def label_calls(fake):
    return [args for name, args in fake.calls if name == "workitem"]


def test_task_update_add_label_by_name_uses_manage_label_and_verifies(tmp_path):
    fake = Fake([LABELS, {"labels": [L1]}, {}, {"id": OTHER, "labels": [L1, L2]}])
    code, out, _ = run(["task", "update", OTHER, "--add-label", "beta"], fake, tmp_path)
    assert code == 0
    ids = {"project_id": PROJECT, "workitem_id": OTHER}
    assert label_calls(fake) == [
        {"action": "retrieve", **ids, "fields": "labels"},
        {"action": "manage_label", **ids, "add_label_id": L2},
        {"action": "retrieve", **ids, "fields": "id,labels"},
    ]
    assert json.loads(out)["labels"] == [L1, L2]


def test_task_update_remove_label_by_name_keeps_the_others(tmp_path):
    fake = Fake([LABELS, {"labels": [L1, L2]}, {}, {"id": OTHER, "labels": [L2]}])
    code, _, _ = run(["task", "update", OTHER, "--remove-label", "alpha"], fake, tmp_path)
    assert code == 0
    assert label_calls(fake)[1]["remove_label_id"] == L1
    assert "labels" not in label_calls(fake)[1]


def test_task_update_label_readback_that_lost_another_label_exits_5(tmp_path):
    fake = Fake([LABELS, {"labels": [L1]}, {}, {"id": OTHER, "labels": [L2]}])
    code, _, err = run(["task", "update", OTHER, "--add-label", "beta"], fake, tmp_path)
    assert code == 5 and err.startswith("plane: write not confirmed")


def test_task_update_label_already_in_place_writes_nothing(tmp_path):
    fake = Fake([LABELS, {"labels": [L1]}, {"id": OTHER, "labels": [L1]}])
    code, _, _ = run(["task", "update", OTHER, "--add-label", "alpha"], fake, tmp_path)
    assert code == 0
    assert [a["action"] for a in label_calls(fake)] == ["retrieve", "retrieve"]


@pytest.mark.parametrize(
    "extra",
    [
        ["--html", "x"],
        ["--section", "Scope", "--md", "- a"],
    ],
)
def test_task_update_label_change_refuses_other_changes_before_connecting(tmp_path, extra):
    fake = Fake()
    code, _, err = run(["task", "update", OTHER, "--add-label", "alpha", *extra], fake, tmp_path)
    assert code == 2 and "label" in err
    assert fake.entered == 0


def test_task_update_label_unknown_name_is_refused_before_any_write(tmp_path):
    fake = Fake([LABELS])
    code, _, err = run(["task", "update", OTHER, "--add-label", "nope"], fake, tmp_path)
    assert code == 2 and "nope" in err
    assert label_calls(fake) == []


@pytest.mark.parametrize("option", ["--add-label", "--remove-label"])
def test_task_update_label_leaves_awaiting_decision_to_the_lifecycle(tmp_path, option):
    fake = Fake()
    code, _, err = run(["task", "update", OTHER, option, "awaiting-decision"], fake, tmp_path)
    assert code == 2 and "task block" in err
    assert fake.entered == 0


def test_task_update_label_added_and_removed_together_is_refused(tmp_path):
    fake = Fake()
    argv = ["task", "update", OTHER, "--add-label", "alpha", "--remove-label", "alpha"]
    assert run(argv, fake, tmp_path)[0] == 2
    assert fake.entered == 0


M1 = "00000000-0000-0000-0000-0000000000b1"
M2 = "00000000-0000-0000-0000-0000000000b2"
M3 = "00000000-0000-0000-0000-0000000000b3"
MEMBERS = {
    "results": [
        {"id": M1, "display_name": "Ada", "email": "ada@example.test"},
        {"id": M2, "display_name": "Grace", "email": "grace@example.test"},
        {"id": M3, "display_name": "Grace", "email": "grace2@example.test"},
    ]
}
ME = {"id": M1, "display_name": "Ada", "email": "ada@example.test"}
IDS = {"project_id": PROJECT, "workitem_id": OTHER}


def member_calls(fake):
    return [args for name, args in fake.calls if name == "workitem"]


def test_task_me_returns_id_and_display_name_without_email(tmp_path):
    fake = Fake([ME])
    code, out, _ = run(["task", "me"], fake, tmp_path)
    assert code == 0
    assert fake.calls == [("member", {"action": "me"})]
    assert json.loads(out) == {"id": M1, "display_name": "Ada"}
    assert "example.test" not in out


def test_task_update_assign_me_uses_manage_assignee_and_verifies(tmp_path):
    fake = Fake([MEMBERS, ME, {"assignees": [M2]}, {}, {"id": OTHER, "assignees": [M2, M1]}])
    code, out, _ = run(["task", "update", OTHER, "--assign", "me"], fake, tmp_path)
    assert code == 0
    assert member_calls(fake) == [
        {"action": "retrieve", **IDS, "fields": "assignees"},
        {"action": "manage_assignee", **IDS, "add_user_id": M1},
        {"action": "retrieve", **IDS, "fields": "id,assignees"},
    ]
    assert json.loads(out)["assignees"] == [M2, M1]


def test_task_update_assignee_result_drops_the_expanded_email(tmp_path):
    stored = [{"id": M1, "display_name": "Ada", "email": "ada@example.test", "first_name": "A"}]
    fake = Fake([MEMBERS, {"assignees": []}, {}, {"id": OTHER, "assignees": stored}])
    code, out, _ = run(["task", "update", OTHER, "--assign", "Ada"], fake, tmp_path)
    assert code == 0 and "example.test" not in out
    assert json.loads(out) == {"id": OTHER, "assignees": [{"id": M1, "display_name": "Ada"}]}


def test_task_update_assign_by_display_name_and_unassign_by_email(tmp_path):
    fake = Fake([MEMBERS, {"assignees": []}, {}, {"id": OTHER, "assignees": [M1]}])
    assert run(["task", "update", OTHER, "--assign", "ada"], fake, tmp_path)[0] == 0
    assert member_calls(fake)[1]["add_user_id"] == M1
    fake = Fake([MEMBERS, {"assignees": [M1, M2]}, {}, {"id": OTHER, "assignees": [M2]}])
    argv = ["task", "update", OTHER, "--unassign", "ADA@example.test"]
    assert run(argv, fake, tmp_path)[0] == 0
    sent = member_calls(fake)[1]
    assert sent == {"action": "manage_assignee", **IDS, "remove_user_id": M1}


def test_task_update_assignee_already_in_place_writes_nothing(tmp_path):
    fake = Fake([MEMBERS, {"assignees": [{"id": M1}]}, {"id": OTHER, "assignees": [M1]}])
    assert run(["task", "update", OTHER, "--assign", "Ada"], fake, tmp_path)[0] == 0
    assert [a["action"] for a in member_calls(fake)] == ["retrieve", "retrieve"]


def test_task_update_assignee_readback_that_lost_another_assignee_exits_5(tmp_path):
    fake = Fake([MEMBERS, {"assignees": [M2]}, {}, {"id": OTHER, "assignees": [M1]}])
    code, _, err = run(["task", "update", OTHER, "--assign", "Ada"], fake, tmp_path)
    assert code == 5 and err.startswith("plane: write not confirmed")


def test_task_update_ambiguous_member_is_refused_without_emails_or_writes(tmp_path):
    fake = Fake([MEMBERS])
    code, _, err = run(["task", "update", OTHER, "--assign", "grace"], fake, tmp_path)
    assert code == 2 and "ambiguous" in err and "Grace" in err
    assert "example.test" not in err and member_calls(fake) == []


def test_task_update_unknown_member_is_refused_without_emails_or_writes(tmp_path):
    fake = Fake([MEMBERS])
    code, _, err = run(["task", "update", OTHER, "--assign", "Nobody"], fake, tmp_path)
    assert code == 2 and "Nobody" in err and "Ada" in err
    assert "example.test" not in err and member_calls(fake) == []


def test_task_update_me_outside_the_project_is_refused_before_any_write(tmp_path):
    fake = Fake([MEMBERS, {"id": "00000000-0000-0000-0000-0000000000b9"}])
    code, _, err = run(["task", "update", OTHER, "--assign", "me"], fake, tmp_path)
    assert code == 2 and "not a member" in err
    assert member_calls(fake) == []


@pytest.mark.parametrize(
    "extra",
    [
        ["--html", "x"],
        ["--section", "Scope", "--md", "- a"],
    ],
)
def test_task_update_assignee_change_refuses_other_changes_before_connecting(tmp_path, extra):
    fake = Fake()
    code, _, err = run(["task", "update", OTHER, "--assign", "Ada", *extra], fake, tmp_path)
    assert code == 2 and "cannot be combined" in err
    assert fake.entered == 0


def test_task_update_assign_and_unassign_of_an_empty_name_is_refused(tmp_path):
    fake = Fake()
    assert run(["task", "update", OTHER, "--assign", " "], fake, tmp_path)[0] == 2
    assert fake.entered == 0


@pytest.mark.parametrize(
    "extra",
    [
        ["--task", "PTC-7"],
        ["--page", PAGE],
        ["--baseline-only"],
        ["--repetitions", "0"],
        ["--context-tokens", "-1"],
        ["--cache-share", "1.5"],
        ["--cache-share", "-0.1"],
        ["--cache-price", "-1"],
        ["--pause", "9"],
    ],
)
def test_measure_write_rejects_invalid_options(tmp_path, extra):
    fake = Fake()
    code, _, err = run(["measure", "--project", PROJECT, "--write", *extra], fake, tmp_path)
    assert (code, fake.entered) == (2, 0)
    assert err.startswith("plane: ")


def test_measure_without_task_is_refused_outside_write_mode(tmp_path):
    fake = Fake()
    code, _, err = run(["measure", "--project", PROJECT], fake, tmp_path)
    assert (code, fake.entered) == (2, 0)
    assert "--task" in err


def test_measure_write_hands_its_options_to_the_benchmark(tmp_path, monkeypatch):
    from plane_toolchain import measure_live

    seen = {}

    async def benchmark(**options):
        seen.update(options)
        return "report text\n"

    monkeypatch.setattr(measure_live, "run_benchmark", benchmark)
    argv = ["measure", "--project", PROJECT, "--write", "--repetitions", "2", "--pause", "11"]
    code, out, _ = run(
        argv + ["--context-tokens", "5000", "--cache-share", "0.5", "--cache-price", "0.25"],
        Fake(),
        tmp_path,
    )
    assert (code, out) == (0, "report text\n\n")
    assert (seen["repetitions"], seen["pause"], seen["context_tokens"]) == (2, 11.0, 5000)
    assert (seen["cache_share"], seen["cache_price"]) == (0.5, 0.25)
    assert seen["project"] == PROJECT and seen["root"] == tmp_path


def test_measure_write_cleanup_ledger_prints_the_counts(tmp_path, monkeypatch):
    from plane_toolchain import measure_live

    async def cleanup(env, project, path):
        assert path == "ledger.json" and project == PROJECT
        return {"tasks deleted and verified": 2}

    monkeypatch.setattr(measure_live, "cleanup_ledger", cleanup)
    argv = ["measure", "--project", PROJECT, "--write", "--cleanup-ledger", "ledger.json"]
    code, out, _ = run(argv, Fake(), tmp_path)
    assert (code, out) == (0, "- tasks deleted and verified: 2\n")


def test_measure_write_from_runs_rebuilds_a_report(tmp_path, monkeypatch):
    from plane_toolchain import measure_live, measure_write

    monkeypatch.setattr(measure_write, "load_runs", lambda path: ([], {"x": 1}))

    async def build(runs, extra, **options):
        assert extra == {"x": 1} and options["root"] == tmp_path
        return "rebuilt\n"

    monkeypatch.setattr(measure_live, "build_report", build)
    argv = ["measure", "--project", PROJECT, "--write", "--from-runs", "r.json"]
    assert run(argv, Fake(), tmp_path)[:2] == (0, "rebuilt\n\n")


def test_lifecycle_finish_cli_line_keeps_the_previous_target_date(tmp_path, monkeypatch):
    from plane_toolchain import lifecycle

    monkeypatch.setattr(lifecycle, "today", lambda: "2026-12-05")
    item = {"id": PROJECT, "project": PROJECT, "state": "active", "target_date": "2027-01-01"}
    fake = Fake([item, {"target_date": "2026-12-05"}])
    code, out, err = run(["task", "finish", PROJECT], fake, tmp_path)
    assert (code, err) == (0, "")
    assert out == f"{PROJECT} finished, target_date 2026-12-05, previous target_date 2027-01-01\n"


DELETE = ["relation", "delete", W1, W2, "--destructive"]


def delete_call(is_dependency=True):
    return (
        "workitem_relation",
        {
            "action": "delete",
            "project_id": PROJECT,
            "workitem_id": W1,
            "related_workitem_id": W2,
            "is_dependency": is_dependency,
        },
    )


def test_relation_delete_removes_and_verifies(tmp_path):
    fake = Fake(
        [
            relations("blocked_by", W2),
            {"deleted": True, "confirmed": False},
            relations("blocked_by"),
        ]
    )
    code, out, _ = run(DELETE, fake, tmp_path)
    assert code == 0
    assert [c[1]["action"] for c in fake.calls] == ["list", "delete", "list"]
    assert fake.calls[1] == delete_call()
    result = json.loads(out)
    assert result["relations"] == [
        {"task": W1, "related": W2, "type": "blocked_by", "status": "deleted"}
    ]
    assert "no longer shows" in result["verified"]


def test_relation_delete_non_dependency_type_sends_false(tmp_path):
    fake = Fake([relations("start_before", W2), None, relations("start_before")])
    assert run([*DELETE, "--type", "start_before"], fake, tmp_path)[0] == 0
    assert fake.calls[1] == delete_call(False)


def test_relation_delete_already_absent_is_unchanged(tmp_path):
    fake = Fake([relations("blocked_by")])
    code, out, _ = run(DELETE, fake, tmp_path)
    assert code == 0
    assert [c[1]["action"] for c in fake.calls] == ["list"]
    assert json.loads(out)["relations"][0]["status"] == "already absent"


def test_relation_delete_without_destructive_makes_no_request(tmp_path):
    fake = Fake()
    code, _, err = run(DELETE[:-1], fake, tmp_path)
    assert code == 2
    assert "Destructive hosted action" in err
    assert fake.entered == 0 and fake.calls == []


def test_relation_delete_rejects_task_in_another_project(tmp_path):
    fake = Fake([{"project": OTHER, "id": W2}])
    code, _, err = run(["relation", "delete", W1, "PTC-2", "--destructive"], fake, tmp_path)
    assert code == 2
    assert "one project" in err
    assert [c[0] for c in fake.calls] == ["workitem"]


def test_relation_delete_still_listed_fails_verification(tmp_path):
    fake = Fake([relations("blocked_by", W2), None, relations("blocked_by", W2)])
    code, _, err = run(DELETE, fake, tmp_path)
    assert code == 5
    assert "readback" in err


C1 = "00000000-0000-0000-0000-0000000000c1"
COMMENT_DELETE = ["comment", "delete", OTHER, C1, "--destructive"]


def comments(*ids):
    return {"results": [{"id": i} for i in ids], "next_page_results": False}


def comment_delete_call():
    return (
        "workitem_comment",
        {
            "action": "delete",
            "project_id": PROJECT,
            "workitem_id": OTHER,
            "comment_id": C1,
        },
    )


def test_comment_delete_removes_and_verifies(tmp_path):
    fake = Fake([comments(C1, "x"), None, comments()])
    code, out, _ = run(COMMENT_DELETE, fake, tmp_path)
    assert code == 0
    assert [c[1]["action"] for c in fake.calls] == ["list", "delete", "list"]
    assert fake.calls[1] == comment_delete_call()
    result = json.loads(out)
    assert (result["task"], result["comment"], result["status"]) == (OTHER, C1, "deleted")
    assert "no longer shows" in result["verified"]


def test_comment_delete_already_absent_is_unchanged(tmp_path):
    fake = Fake([comments()])
    code, out, _ = run(COMMENT_DELETE, fake, tmp_path)
    assert code == 0
    assert [c[1]["action"] for c in fake.calls] == ["list"]
    assert json.loads(out)["status"] == "already absent"


def test_comment_delete_comment_not_in_the_task_list_sends_no_delete(tmp_path):
    fake = Fake([comments("x")])
    code, out, _ = run(COMMENT_DELETE, fake, tmp_path)
    assert code == 0
    assert [c[1]["action"] for c in fake.calls] == ["list"]
    assert json.loads(out)["status"] == "already absent"


def test_comment_delete_without_destructive_makes_no_request(tmp_path):
    fake = Fake()
    code, _, err = run(COMMENT_DELETE[:-1], fake, tmp_path)
    assert code == 2
    assert "Destructive hosted action" in err
    assert fake.entered == 0 and fake.calls == []


def test_comment_delete_still_listed_fails_verification(tmp_path):
    fake = Fake([comments(C1), None, comments(C1)])
    code, _, err = run(COMMENT_DELETE, fake, tmp_path)
    assert code == 5
    assert "readback" in err


def test_comment_delete_rejects_a_comment_id_that_is_not_a_uuid(tmp_path):
    fake = Fake()
    code, _, _ = run(["comment", "delete", OTHER, "nope", "--destructive"], fake, tmp_path)
    assert code == 2
    assert fake.entered == 0


PAGE_ARCHIVED = {**PLAN_PAGE, "archived_at": "2026-12-12T00:00:00Z"}


def page_call(action, **extra):
    return ("page", {"action": action, "project_id": PROJECT, **extra})


def test_page_archive_archives_and_rereads(tmp_path):
    fake = Fake([PLAN_PAGE, None, PAGE_ARCHIVED])
    code, out, _ = run(["page", "archive", PAGE, "--destructive"], fake, tmp_path)
    assert code == 0
    assert fake.calls == [
        page_call("retrieve", page_id=PAGE),
        page_call("archive", page_id=PAGE),
        page_call("retrieve", page_id=PAGE),
    ]
    result = json.loads(out)
    assert (result["page_id"], result["title"], result["status"]) == (PAGE, "Plan", "archived")
    assert "archived_at set" in result["verified"]


def test_page_delete_deletes_an_archived_page_and_rereads(tmp_path):
    fake = Fake([PAGE_ARCHIVED, None, None])
    code, out, _ = run(["page", "delete", PAGE, "--destructive"], fake, tmp_path)
    assert code == 0
    assert [c[1]["action"] for c in fake.calls] == ["retrieve", "delete", "retrieve"]
    assert json.loads(out)["status"] == "deleted"


def test_page_delete_exits_5_when_the_page_is_still_retrievable(tmp_path):
    fake = Fake([PAGE_ARCHIVED, None, PAGE_ARCHIVED])
    code, _, _ = run(["page", "delete", PAGE, "--destructive"], fake, tmp_path)
    assert code == 5


def test_page_unlink_detaches_by_link_id_and_rereads(tmp_path):
    fake = Fake([ATTACHED, None, []])
    code, out, _ = run(["page", "unlink", PAGE, "--task", OTHER, "--destructive"], fake, tmp_path)
    assert code == 0
    assert fake.calls[1] == (
        "page",
        {"action": "detach_from_workitem", **LINK_IDS, "workitem_page_id": "wp1"},
    )
    assert json.loads(out)["status"] == "unlinked"


@pytest.mark.parametrize("reply", [None, {"detail": "x"}])
def test_page_unlink_without_a_list_of_pages_sends_no_write(tmp_path, reply):
    fake = Fake([reply])
    code, out, err = run(["page", "unlink", PAGE, "--task", OTHER, "--destructive"], fake, tmp_path)
    assert (code, out) == (5, "") and "nothing is confirmed" in err
    assert len(fake.calls) == 1


def test_page_unlink_is_not_confirmed_by_a_null_reread(tmp_path):
    fake = Fake([ATTACHED, None, None])
    code, out, err = run(["page", "unlink", PAGE, "--task", OTHER, "--destructive"], fake, tmp_path)
    assert (code, out) == (5, "") and "nothing is confirmed" in err


@pytest.mark.parametrize(
    "argv",
    [
        ["page", "archive", PAGE],
        ["page", "delete", PAGE],
        ["page", "unlink", PAGE, "--task", OTHER],
    ],
)
def test_page_removals_without_destructive_make_no_request(tmp_path, argv):
    fake = Fake()
    code, _, err = run(argv, fake, tmp_path)
    assert code == 2
    assert "Destructive hosted action" in err
    assert fake.entered == 0 and fake.calls == []
