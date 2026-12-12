"""State and label writes: owner-gated, refused when ambiguous, and read back."""

import asyncio
import json

import pytest
from test_cli import ENV, PROJECT, Fake, run

from plane_toolchain import owner_gate
from plane_toolchain.cli import ReadbackError, UsageError
from plane_toolchain.config_writes import ConfigSession
from plane_toolchain.names import NameResolver
from plane_toolchain.verbs import ARGUMENTS, COVERED, VerbSession

BACKLOG = "00000000-0000-4000-8000-0000000000a1"
STARTED = "00000000-0000-4000-8000-0000000000a2"
DONE = "00000000-0000-4000-8000-0000000000a3"
AWAITING = "00000000-0000-4000-8000-0000000000b1"
PARENT = "00000000-0000-4000-8000-0000000000b2"
VERBS = ("state_create", "state_update", "label_create", "label_update")
ARGV = {
    "state_create": ["--name", "Review", "--color", "#112233", "--group", "started"],
    "state_update": ["Done", "--color", "#112233"],
    "label_create": ["--name", "bug"],
    "label_update": ["bug", "--color", "#112233"],
}


class Hosted:
    """A stateful stand-in for the hosted state and label tools."""

    def __init__(self, drop_write=False, held=0, count=None):
        self.calls = []
        self.drop_write = drop_write
        self.held = held
        self.count = {"count": held} if count is None else count
        self.state = [
            {"id": BACKLOG, "name": "Backlog", "group": "backlog", "color": "#111111"},
            {"id": STARTED, "name": "In Progress", "group": "started", "color": "#222222"},
            {"id": DONE, "name": "Done", "group": "completed", "color": "#333333"},
        ]
        self.label = [
            {"id": AWAITING, "name": "awaiting-decision", "color": "#444444"},
            {"id": PARENT, "name": "area", "color": "#555555", "parent": None},
        ]

    async def __call__(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        if name == "workitem":
            return self.count
        rows = getattr(self, name)
        fields = {k: v for k, v in arguments.items() if k not in {"action", "project_id"}}
        action = arguments["action"]
        if action == "list":
            return {"results": [dict(row) for row in rows], "next_page_results": False}
        if action == "create":
            rows.append({"id": f"00000000-0000-4000-8000-{len(rows):012d}", **fields})
            return dict(rows[-1])
        wanted = fields.pop(f"{name}_id")
        row = next(row for row in rows if row["id"] == wanted)
        if action == "delete":
            if not self.drop_write:
                rows.remove(row)
            return {"deleted": True}
        if action == "update" and not self.drop_write:
            row.update(fields)
        return dict(row)

    def writes(self):
        return [call for call in self.calls if call[1]["action"] in {"create", "update", "delete"}]


def session(hosted, tmp_path, on=True):
    if on:
        (tmp_path / "config").mkdir(exist_ok=True)
        (tmp_path / "config/local.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
    return ConfigSession(hosted, NameResolver(hosted), root=tmp_path)


def go(coroutine):
    return asyncio.run(coroutine)


def test_the_four_verbs_are_gated_and_declared():
    for verb in VERBS:
        assert ("task", verb) in owner_gate.GATED
        assert ("task", verb) in ARGUMENTS
    assert COVERED["state"] == {
        "retrieve": "task state_show",
        "create": "task state_create",
        "update": "task state_update",
        "delete": "task state_delete",
    }
    assert COVERED["label"] == {
        "retrieve": "task label_show",
        "create": "task label_create",
        "update": "task label_update",
        "delete": "task label_delete",
    }
    for verb in ("state_delete", "label_delete"):
        assert ("task", verb) in owner_gate.GATED
        assert ARGUMENTS[("task", verb)] == {verb.split("_")[0], "destructive"}


@pytest.mark.parametrize("verb", VERBS)
def test_cli_refuses_each_write_before_any_hosted_call_with_the_switch_off(tmp_path, verb):
    fake = Fake([])
    env = ENV | {"PLANE_AGENT_CONFIG_WRITES": "true"}
    code, _, err = run(["task", verb, *ARGV[verb]], fake, tmp_path, env=env)
    assert code == 2 and "PLANE_AGENT_CONFIG_WRITES" in err
    assert fake.entered == 0 and fake.calls == []


@pytest.mark.parametrize("verb", VERBS)
def test_session_refuses_each_write_with_the_switch_off_before_any_call(tmp_path, verb):
    hosted = Hosted()
    config = session(hosted, tmp_path, on=False)
    calls = {
        "state_create": lambda: config.state_create(PROJECT, "Review", "#112233", "started"),
        "state_update": lambda: config.state_update(PROJECT, "Done", color="#112233"),
        "label_create": lambda: config.label_create(PROJECT, "bug"),
        "label_update": lambda: config.label_update(PROJECT, "area", color="#112233"),
    }
    with pytest.raises(UsageError, match="PLANE_AGENT_CONFIG_WRITES"):
        go(calls[verb]())
    assert hosted.calls == []


@pytest.mark.parametrize("verb", VERBS)
def test_facade_refuses_each_write_and_no_argument_can_enable_it(tmp_path, verb):
    from test_facade import unit_core

    async def attempt():
        core, host, opened = unit_core(tmp_path)
        async with core:
            for extra in ({}, {"enabled": True}, {"PLANE_AGENT_CONFIG_WRITES": "true"}):
                arguments = {"name": "x", "color": "#112233", "group": "started", "state": "x"}
                arguments |= {"label": "x"} | extra
                with pytest.raises(Exception, match="PLANE_AGENT_CONFIG_WRITES|Unsupported"):
                    await core.execute("task", verb, arguments)
        assert opened == [] and host.calls == []

    go(attempt())


def test_raw_cannot_create_or_update_states_or_labels(tmp_path):
    hosted = Hosted()
    verbs = VerbSession(hosted, tmp_path)
    for tool in ("state", "label"):
        for action in ("create", "update"):
            with pytest.raises(UsageError, match=f"Use task {tool}_{action}"):
                go(verbs.raw(tool, action, {"name": "x"}, configured=PROJECT))
    assert hosted.calls == []


def test_state_create_is_verified_by_its_response_and_drops_the_name_cache(tmp_path):
    hosted = Hosted()
    config = session(hosted, tmp_path)
    go(config.names.rows(PROJECT, "state"))
    result = go(config.state_create(PROJECT, " Review ", "#AABBCC", "started", "Look at it"))
    assert result["name"] == "Review" and result["group"] == "started"
    assert result["description"] == "Look at it" and "warnings" not in result
    sent = hosted.writes()[0][1]
    assert sent == {
        "action": "create",
        "project_id": PROJECT,
        "name": "Review",
        "color": "#AABBCC",
        "group": "started",
        "description": "Look at it",
    }
    assert [c[1]["action"] for c in hosted.calls].count("retrieve") == 0
    assert (PROJECT, "state") not in config.names.cache
    assert go(config.names.state_id(PROJECT, "review", fresh=False)) == result["id"]


@pytest.mark.parametrize(
    ("name", "group", "text"),
    [
        ("done", "completed", "already exists"),
        ("Done", "started", "already exists"),
        ("In progress", "unstarted", "already exists"),
        ("BACKLOG", "cancelled", "already exists"),
    ],
)
def test_state_create_refuses_names_that_make_lifecycle_resolution_ambiguous(
    tmp_path, name, group, text
):
    hosted = Hosted()
    with pytest.raises(UsageError, match=text):
        go(session(hosted, tmp_path).state_create(PROJECT, name, "#112233", group))
    assert hosted.writes() == []


def test_a_second_state_in_a_group_that_resolves_by_fallback_is_refused(tmp_path):
    hosted = Hosted()
    hosted.state[1]["name"] = "Doing"
    with pytest.raises(UsageError, match="unable to resolve In Progress"):
        go(session(hosted, tmp_path).state_create(PROJECT, "Review", "#112233", "started"))
    assert hosted.writes() == []


def test_a_lifecycle_name_cannot_be_created_in_the_wrong_group(tmp_path):
    hosted = Hosted()
    hosted.state = [row for row in hosted.state if row["name"] != "Done"]
    with pytest.raises(UsageError, match="Done must be in the completed group"):
        go(session(hosted, tmp_path).state_create(PROJECT, "done", "#112233", "cancelled"))
    assert hosted.writes() == []


def test_a_state_in_a_group_the_lifecycle_does_not_use_is_allowed(tmp_path):
    hosted = Hosted()
    result = go(session(hosted, tmp_path).state_create(PROJECT, "Parked", "#112233", "unstarted"))
    assert result["group"] == "unstarted"


@pytest.mark.parametrize(
    ("kwargs", "text"),
    [
        ({"name": "x", "color": "red", "group": "started"}, "color must be a hex code"),
        ({"name": "x", "color": "#112233", "group": "triage"}, "group must be one of"),
        ({"name": " ", "color": "#112233", "group": "started"}, "name must not be empty"),
    ],
)
def test_state_create_refuses_bad_values_before_any_call(tmp_path, kwargs, text):
    hosted = Hosted()
    with pytest.raises(UsageError, match=text):
        go(session(hosted, tmp_path).state_create(PROJECT, **kwargs))
    assert hosted.calls == []


def test_state_update_reads_back_every_field_and_warns_about_a_lifecycle_state(tmp_path):
    hosted = Hosted()
    config = session(hosted, tmp_path)
    result = go(config.state_update(PROJECT, "in progress", color="#ABCDEF", description="Now"))
    assert result["color"] == "#ABCDEF" and result["description"] == "Now"
    assert "In Progress is the started state that task start" in result["warnings"][0]
    assert hosted.writes()[0][1] == {
        "action": "update",
        "project_id": PROJECT,
        "state_id": STARTED,
        "color": "#ABCDEF",
        "description": "Now",
    }


def test_state_update_is_refused_when_it_breaks_lifecycle_resolution(tmp_path):
    hosted = Hosted()
    config = session(hosted, tmp_path)
    for kwargs in ({"group": "started"}, {"name": "Backlog"}):
        with pytest.raises(UsageError):
            go(config.state_update(PROJECT, "Done", **kwargs))
    with pytest.raises(UsageError, match="Done must be in the completed group"):
        go(config.state_update(PROJECT, "Done", group="cancelled"))
    assert hosted.writes() == []


def test_renaming_the_only_state_of_a_group_still_resolves_and_warns(tmp_path):
    result = go(session(Hosted(), tmp_path).state_update(PROJECT, "In Progress", name="Doing"))
    assert result["name"] == "Doing" and result["warnings"]


def test_state_update_needs_a_field_and_a_known_state(tmp_path):
    config = session(Hosted(), tmp_path)
    with pytest.raises(UsageError, match="at least one"):
        go(config.state_update(PROJECT, "Done"))
    with pytest.raises(UsageError, match="Unknown state"):
        go(config.state_update(PROJECT, "Nowhere", color="#112233"))


def test_a_write_the_host_drops_is_a_readback_error(tmp_path):
    hosted = Hosted(drop_write=True)
    config = session(hosted, tmp_path)
    with pytest.raises(ReadbackError):
        go(config.state_update(PROJECT, "Done", color="#ABCDEF"))
    with pytest.raises(ReadbackError):
        go(config.label_update(PROJECT, "area", description="Areas"))


def test_a_create_without_an_id_is_a_readback_error(tmp_path):
    async def silent(name, arguments):
        return {} if arguments["action"] == "create" else {"results": []}

    config = ConfigSession(silent, NameResolver(silent), root=session(Hosted(), tmp_path).root)
    with pytest.raises(ReadbackError):
        go(config.label_create(PROJECT, "bug"))


@pytest.mark.parametrize("name", ["Awaiting-Decision", "AWAITING-DECISION"])
def test_label_create_refuses_a_case_variant_of_awaiting_decision(tmp_path, name):
    hosted = Hosted()
    with pytest.raises(UsageError, match="already exists"):
        go(session(hosted, tmp_path).label_create(PROJECT, name))
    assert hosted.writes() == []


def test_label_rename_to_a_case_variant_is_refused_even_after_the_original_moves(tmp_path):
    hosted = Hosted()
    hosted.label = [row for row in hosted.label if row["name"] != "awaiting-decision"]
    with pytest.raises(UsageError, match="differs by case"):
        go(session(hosted, tmp_path).label_create(PROJECT, "Awaiting-decision"))


def test_label_create_resolves_a_parent_by_name_and_reads_it_back(tmp_path):
    hosted = Hosted()
    result = go(session(hosted, tmp_path).label_create(PROJECT, "bug", "#FF0000", "Broken", "area"))
    assert result["parent"] == PARENT and result["color"] == "#FF0000"
    assert hosted.writes()[0][1]["parent"] == PARENT


def test_label_parent_must_exist_and_cannot_form_a_cycle(tmp_path):
    hosted = Hosted()
    config = session(hosted, tmp_path)
    with pytest.raises(UsageError, match="not exactly one label"):
        go(config.label_create(PROJECT, "bug", parent="nothing"))
    go(config.label_create(PROJECT, "child", parent="area"))
    with pytest.raises(UsageError, match="its own ancestor"):
        go(config.label_update(PROJECT, "area", parent="child"))
    with pytest.raises(UsageError, match="its own ancestor"):
        go(config.label_update(PROJECT, "area", parent=PARENT))
    assert len(hosted.writes()) == 1


def test_label_update_warns_when_awaiting_decision_is_renamed(tmp_path):
    result = go(
        session(Hosted(), tmp_path).label_update(PROJECT, "awaiting-decision", name="blocked")
    )
    assert result["name"] == "blocked" and "task block" in result["warnings"][0]


def test_label_update_needs_a_field_and_a_known_label(tmp_path):
    config = session(Hosted(), tmp_path)
    with pytest.raises(UsageError, match="at least one"):
        go(config.label_update(PROJECT, "area"))
    with pytest.raises(UsageError, match="not exactly one label"):
        go(config.label_update(PROJECT, "missing", color="#112233"))
    assert go(config.label_update(PROJECT, PARENT.upper(), color="#112233"))["id"] == PARENT


def test_cli_writes_run_with_the_switch_on(tmp_path):
    hosted = Hosted()
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def connect(env=None):
        yield hosted

    import io

    from plane_toolchain.cli import main

    for argv, key in (
        (["task", "state_create", *ARGV["state_create"]], "name"),
        (["task", "label_create", "--name", "bug", "--parent", "area"], "parent"),
        (["task", "state_update", "Review", "--name", "Reviewing"], "name"),
        (["task", "label_update", "bug", "--color", "#010203"], "color"),
    ):
        out, err = io.StringIO(), io.StringIO()
        code = main(argv, env=ENV, root=tmp_path, connect=connect, out=out, err=err)
        assert code == 0, err.getvalue()
        assert key in json.loads(out.getvalue())


def test_facade_writes_run_with_the_switch_on(tmp_path):
    from test_facade import unit_core

    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")

    async def attempt():
        core, host, _ = unit_core(tmp_path)
        async with core:
            made = await core.execute(
                "task",
                "state_create",
                {"name": "Review", "color": "#112233", "group": "started"},
            )
            assert made["name"] == "Review"
            changed = await core.execute(
                "task", "label_update", {"label": "awaiting-decision", "color": "#010203"}
            )
            assert changed["color"] == "#010203"

    go(attempt())


EXTRA = "00000000-0000-4000-8000-0000000000c1"
SPARE = "00000000-0000-4000-8000-0000000000c2"


def spare(hosted):
    hosted.state.append({"id": EXTRA, "name": "Review", "group": "started", "color": "#666666"})
    hosted.label.append({"id": SPARE, "name": "bug", "color": "#777777"})
    return hosted


def deletes(hosted):
    return [call for call in hosted.calls if call[1]["action"] == "delete"]


@pytest.mark.parametrize("ref", ["Review", "review", EXTRA])
def test_state_delete_removes_and_reads_the_catalogue_again(tmp_path, ref):
    hosted = spare(Hosted())
    result = go(session(hosted, tmp_path).state_delete(PROJECT, ref, True))
    assert result["status"] == "deleted"
    assert result["id"] == EXTRA and result["name"] == "Review"
    assert "no longer lists it" in result["verified"]
    assert deletes(hosted) == [
        ("state", {"action": "delete", "project_id": PROJECT, "state_id": EXTRA})
    ]
    assert hosted.calls[-1][1]["action"] == "list"
    assert all(row["id"] != EXTRA for row in hosted.state)


@pytest.mark.parametrize("ref", ["bug", SPARE])
def test_label_delete_removes_and_reads_the_catalogue_again(tmp_path, ref):
    hosted = spare(Hosted())
    result = go(session(hosted, tmp_path).label_delete(PROJECT, ref, True))
    assert result["status"] == "deleted"
    assert result["id"] == SPARE and result["name"] == "bug"
    assert "no longer lists it" in result["verified"]
    assert deletes(hosted) == [
        ("label", {"action": "delete", "project_id": PROJECT, "label_id": SPARE})
    ]
    assert hosted.calls[-1][1]["action"] == "list"


@pytest.mark.parametrize(("verb", "ref"), [("state_delete", "Gone"), ("label_delete", "gone")])
def test_deleting_something_already_absent_sends_no_delete(tmp_path, verb, ref):
    hosted = Hosted()
    result = go(getattr(session(hosted, tmp_path), verb)(PROJECT, ref, True))
    assert result["status"] == "already absent" and result["name"] == ref
    assert "Nothing was sent" in result["verified"]
    assert deletes(hosted) == []


@pytest.mark.parametrize("verb", ["state_delete", "label_delete"])
@pytest.mark.parametrize("flag", [False, None, "true", 1])
def test_delete_without_the_destructive_flag_makes_no_request(tmp_path, verb, flag):
    hosted = spare(Hosted())
    with pytest.raises(UsageError, match="Destructive hosted action"):
        go(getattr(session(hosted, tmp_path), verb)(PROJECT, "Review", flag))
    assert hosted.calls == []


@pytest.mark.parametrize("verb", ["state_delete", "label_delete"])
def test_delete_with_the_gate_closed_makes_no_request(tmp_path, verb):
    hosted = spare(Hosted())
    with pytest.raises(UsageError, match="PLANE_AGENT_CONFIG_WRITES"):
        go(getattr(session(hosted, tmp_path, on=False), verb)(PROJECT, "Review", True))
    assert hosted.calls == []


@pytest.mark.parametrize("ref", ["In Progress", "in progress", "Backlog", "Done", STARTED, DONE])
def test_state_delete_refuses_each_state_the_lifecycle_resolves(tmp_path, ref):
    hosted = Hosted()
    with pytest.raises(UsageError, match="cannot be deleted"):
        go(session(hosted, tmp_path).state_delete(PROJECT, ref, True))
    assert deletes(hosted) == []


def test_state_delete_refuses_the_sole_state_of_a_lifecycle_group(tmp_path):
    hosted = Hosted()
    hosted.state[1]["name"] = "Doing"
    with pytest.raises(UsageError, match="cannot be deleted"):
        go(session(hosted, tmp_path).state_delete(PROJECT, "Doing", True))
    assert deletes(hosted) == []


@pytest.mark.parametrize("ref", ["awaiting-decision", "Awaiting-Decision", AWAITING])
def test_label_delete_refuses_awaiting_decision(tmp_path, ref):
    hosted = Hosted()
    with pytest.raises(UsageError, match="cannot be deleted"):
        go(session(hosted, tmp_path).label_delete(PROJECT, ref, True))
    assert deletes(hosted) == []


def test_state_delete_refuses_a_state_that_holds_work_items(tmp_path):
    hosted = spare(Hosted(held=3))
    with pytest.raises(UsageError, match="holds 3 work item"):
        go(session(hosted, tmp_path).state_delete(PROJECT, "Review", True))
    assert deletes(hosted) == []
    count = next(call for call in hosted.calls if call[0] == "workitem")
    assert count[1]["pql"] == f'state = "{EXTRA}"'


def test_state_delete_refuses_when_the_count_cannot_be_read(tmp_path):
    hosted = spare(Hosted(count={"hint": "rejected"}))
    with pytest.raises(UsageError, match="could not be read"):
        go(session(hosted, tmp_path).state_delete(PROJECT, "Review", True))
    assert deletes(hosted) == []


@pytest.mark.parametrize("verb", ["state_delete", "label_delete"])
def test_a_delete_that_the_catalogue_still_lists_is_a_readback_error(tmp_path, verb):
    hosted = spare(Hosted(drop_write=True))
    ref = "Review" if verb == "state_delete" else "bug"
    with pytest.raises(ReadbackError):
        go(getattr(session(hosted, tmp_path), verb)(PROJECT, ref, True))
    assert len(deletes(hosted)) == 1


@pytest.mark.parametrize("verb", ["state_delete", "label_delete"])
def test_cli_refuses_a_delete_without_destructive_before_any_hosted_call(tmp_path, verb):
    fake = Fake([])
    env = ENV | {"PLANE_AGENT_CONFIG_WRITES": "true"}
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
    code, _, err = run(["task", verb, "Review"], fake, tmp_path, env=env)
    assert code == 2 and "Destructive hosted action" in err
    assert fake.calls == []


@pytest.mark.parametrize("verb", ["state_delete", "label_delete"])
def test_cli_refuses_a_delete_with_the_switch_off(tmp_path, verb):
    fake = Fake([])
    code, _, err = run(["task", verb, "Review", "--destructive"], fake, tmp_path, env=ENV)
    assert code == 2 and "PLANE_AGENT_CONFIG_WRITES" in err
    assert fake.entered == 0 and fake.calls == []


def test_cli_and_facade_delete_run_with_the_switch_on(tmp_path):
    import io
    from contextlib import asynccontextmanager

    from test_facade import unit_core

    from plane_toolchain.cli import main

    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
    hosted = spare(Hosted())

    @asynccontextmanager
    async def connect(env=None):
        yield hosted

    for argv in (
        ["task", "state_delete", "Review", "--destructive"],
        ["task", "label_delete", "bug", "--destructive"],
    ):
        out, err = io.StringIO(), io.StringIO()
        code = main(argv, env=ENV, root=tmp_path, connect=connect, out=out, err=err)
        assert code == 0, err.getvalue()
        assert json.loads(out.getvalue())["status"] == "deleted"

    async def attempt():
        core, host, _ = unit_core(tmp_path)
        async with core:
            made = await core.execute("task", "label_create", {"name": "temp"})
            with pytest.raises(Exception, match="Destructive hosted action"):
                await core.execute("task", "label_delete", {"label": made["id"]})
            gone = await core.execute(
                "task", "label_delete", {"label": made["id"], "destructive": True}
            )
            assert gone["status"] == "deleted" and gone["id"] == made["id"]

    go(attempt())


def test_facade_shows_one_state_or_label_without_the_switch_and_raw_names_the_verbs(tmp_path):
    hosted = Hosted()
    verbs = VerbSession(hosted, tmp_path)
    state = go(verbs.execute("task", "state_show", {"state": "in progress"}, PROJECT))
    assert state == {"id": STARTED, "name": "In Progress", "group": "started", "color": "#222222"}
    label = go(verbs.execute("task", "label_show", {"label": AWAITING}, PROJECT))
    assert label == {"id": AWAITING, "name": "awaiting-decision", "color": "#444444"}
    with pytest.raises(UsageError, match="Unknown state"):
        go(verbs.execute("task", "state_show", {"state": "nope"}, PROJECT))
    for tool, verb in (("state", "state_show"), ("label", "label_show")):
        with pytest.raises(UsageError, match=f"Use task {verb}"):
            go(verbs.raw(tool, "retrieve", {"state_id": "x"}, configured=PROJECT))
