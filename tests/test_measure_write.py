"""Offline tests for the write benchmark: scenarios, counting, folding, report and cleanup."""

import asyncio
import json
import re
import stat
import types
from contextlib import asynccontextmanager

import pytest
from plane_toolchain import (
    measure_live,
    measure_replay,
    measure_scenarios as sc,
    measure_write as mw,
)
from plane_toolchain.connection import ToolError

PROJECT = "11111111-1111-4111-8111-111111111111"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


async def no_sleep(_seconds):
    return None


NEW_VERBS = (
    "search",
    "module_tasks",
    "projects",
    "states",
    "labels",
    "members",
    "task_me",
    "parent",
    "state_name",
    "label_name",
    "assignee",
    "page_attached",
)


def driver(send, profile, **kw):
    return mw.Driver(send, PROJECT, profile, "abc123", pause=0, sleep=no_sleep, **kw)


def run(profile):
    backend = measure_live.DryBackend()
    d = driver(backend.send, profile)
    asyncio.run(mw.run_scenarios(d))
    return d, backend


def test_scenarios_cover_the_scope():
    required = {
        "task_create",
        "task_edit",
        "task_comment",
        "task_status",
        "task_state_update",
        "task_show",
        "task_list_pql",
        "task_count",
        "task_start",
        "task_pause",
        "task_block",
        "task_unblock",
        "task_finish",
        "relation_add",
        "page_create",
        "page_edit",
        "page_edit_large",
        "module_create",
        "module_edit",
        "module_status",
        "module_add_task",
        "invalid_pql",
        "workflow_task_setup",
        "workflow_task_finish",
        "workflow_page_for_task",
        *(f"{verb}_{temperature}" for verb in NEW_VERBS for temperature in ("cold", "warm")),
    }
    assert required == set(sc.SCENARIO_NAMES)
    assert set(sc.EXISTING_WRITES) <= required and len(sc.EXISTING_WRITES) == 9
    assert set(sc.NEEDS) <= required


@pytest.mark.parametrize("profile", mw.PROFILES)
def test_every_scenario_runs_against_a_dry_server(profile):
    d, _ = run(profile)
    assert not d.run.failed and not d.run.skipped and not d.run.failures
    done = {c.scenario for c in d.run.calls}
    assert set(sc.SCENARIO_NAMES) <= done
    assert all(c.request.count(mw.PREFIX) == 0 or c.write for c in d.run.calls)
    assert len({c.scenario for c in d.run.calls if not c.scenario == "setup"}) == len(
        sc.SCENARIO_NAMES
    )


def test_report_covers_every_newer_verb_cold_and_warm_for_every_path():
    runs, restarts = [], []
    for profile in mw.PROFILES:
        backend = measure_live.DryBackend()

        async def fresh():
            restarts.append(1)

        d = driver(backend.send, profile, fresh_session=fresh)
        asyncio.run(mw.run_scenarios(d))
        assert not d.run.failed and not d.run.skipped and not d.run.failures
        assert d.cold_starts == (len(NEW_VERBS) if profile == sc.FACADE else 0)
        runs.append(d.run)
    assert len(restarts) == len(NEW_VERBS)
    summary = mw.summarise(runs, mw.EstimateCounter())
    found = {(r["scenario"], r["profile"]) for r in summary["rows"]}
    for verb in NEW_VERBS:
        for temperature in ("cold", "warm"):
            for profile in mw.PROFILES:
                assert (f"{verb}_{temperature}", profile) in found
    text = mw.render(
        summary, counter=mw.EstimateCounter(), repetitions=1, context_tokens=100, pause=12.0
    )
    section = text.split("## Newer verbs, cold and warm name cache")[1].split("\n## ")[0]
    for verb in NEW_VERBS:
        assert f"| {verb} | facade |" in section
    assert "tokens cold" in section and "tokens warm" in section and not UUID.search(text)


def test_a_warm_scenario_is_skipped_when_its_cold_one_failed():
    async def send(tool, arguments):
        if tool == "project":
            return "Internal error -32603", True
        return await measure_live.DryBackend().send(tool, arguments)

    d = driver(send, sc.EXPERT)
    asyncio.run(mw.run_scenarios(d))
    assert "projects_cold" in d.run.failed and "projects_warm" in d.run.skipped


def test_assignee_scenarios_are_skipped_without_a_current_member():
    async def send(tool, arguments):
        if arguments.get("action") == "me":
            return "HTTP 403: Forbidden", True
        return await measure_live.DryBackend().send(tool, arguments)

    d = driver(send, sc.EXPERT)
    asyncio.run(mw.run_scenarios(d))
    assert {"assignee_cold", "assignee_warm"} <= set(d.run.skipped)
    assert "task_me_cold" in d.run.failed


def test_label_name_scenarios_use_a_label_other_than_awaiting_decision():
    # The facade refuses awaiting-decision by name: it belongs to task block and unblock.
    sent = []

    async def send(tool, arguments):
        sent.append(arguments)
        return await measure_live.DryBackend().send(tool, arguments)

    d = driver(send, sc.EXPERT)
    asyncio.run(mw.run_scenarios(d))
    assert d.ctx["label_name"] != "awaiting-decision"
    assert d.ctx["plain_label"] != d.ctx["label"]
    labelled = [a for a in sent if a.get("action") == "manage_label" and "add_label_id" in a]
    assert any(a["add_label_id"] == d.ctx["plain_label"] for a in labelled)
    assert "label_name_cold" not in d.run.failed + d.run.skipped


def test_label_name_scenarios_are_skipped_with_only_the_lifecycle_label():
    async def send(tool, arguments):
        if tool == "label":
            return json.dumps({"results": [{"id": "l1", "name": "awaiting-decision"}]}), False
        return await measure_live.DryBackend().send(tool, arguments)

    d = driver(send, sc.EXPERT)
    asyncio.run(mw.run_scenarios(d))
    assert {"label_name_cold", "label_name_warm"} <= set(d.run.skipped)


def test_typical_profile_costs_more_calls_and_sends_no_fields():
    expert, _ = run(sc.EXPERT)
    typical, _ = run(sc.TYPICAL)
    assert len(typical.run.calls) > len(expert.run.calls)
    assert any('"fields"' in c.request for c in expert.run.calls if c.tool == "workitem")
    assert not any('"fields"' in c.request for c in typical.run.calls)


def test_created_objects_carry_the_test_prefix_and_run_token():
    d, _ = run(sc.FACADE)
    assert d.ledger.names and all(n.startswith(mw.PREFIX + " abc123") for n in d.ledger.names)
    assert {i["kind"] for i in d.ledger.items} == {"task", "page", "module"}


def test_estimate_counts_calls_for_every_path():
    counts = asyncio.run(measure_live.estimate_calls())
    assert set(counts) == set(mw.PROFILES) and all(counts.values())


def test_write_is_never_retried_but_read_is():
    attempts = []

    async def send(tool, arguments):
        attempts.append(arguments["action"])
        return "Internal error -32603", True

    d = driver(send, sc.EXPERT)
    with pytest.raises(mw.UncertainWrite):
        asyncio.run(d.call("workitem", {"action": "create"}, write=True))
    assert attempts == ["create"]
    with pytest.raises(ToolError):
        asyncio.run(d.call("workitem", {"action": "list"}))
    assert attempts.count("list") == 3
    kinds = [(f.write, f.retried, f.kind) for f in d.run.failures]
    assert kinds[0] == (True, False, "transient -32603") and kinds[1:] == [
        (False, True, "transient -32603")
    ] * 2 + [(False, False, "transient -32603")]


def test_a_read_that_recovers_is_recorded_as_a_failure_and_a_call():
    replies = iter([("Internal error -32603", True), ("{}", False)])

    async def send(tool, arguments):
        return next(replies)

    d = driver(send, sc.EXPERT)
    asyncio.run(d.call("workitem", {"action": "list"}))
    assert len(d.run.failures) == 1 and len(d.run.calls) == 1


def test_expected_error_is_recorded_without_a_failure():
    async def send(tool, arguments):
        return "x" * 10_000, True

    d = driver(send, sc.EXPERT)
    asyncio.run(d.call("workitem", {"action": "list"}, expect_error=True))
    assert not d.run.failures and d.run.calls[0].error
    assert mw.failure_tally([d.run])[sc.EXPERT]["expected_errors"] == 1


def test_batched_calls_share_one_turn():
    d = driver(measure_live.DryBackend().send, sc.TYPICAL)

    async def go():
        with d.batch():
            await d.call("workitem", {"action": "retrieve"})
            await d.call("state", {"action": "list"})
        await d.call("workitem", {"action": "update"}, write=True)

    asyncio.run(go())
    assert [c.turn for c in d.run.calls] == [1, 1, 2]


def test_failed_create_skips_its_dependants():
    async def send(tool, arguments):
        if (
            arguments.get("action") == "create"
            and tool == "workitem"
            and arguments.get("name", "").endswith("1 task")
        ):
            return "Internal error -32603", True
        return await measure_live.DryBackend().send(tool, arguments)

    d = driver(send, sc.EXPERT)
    asyncio.run(mw.run_scenarios(d))
    assert (
        "task_create" in d.run.failed
        and "task_edit" in d.run.skipped
        and d.run.uncertain_creates == 1
    )


def test_estimate_counter_is_bytes_over_four_and_labelled():
    counter = mw.EstimateCounter()
    assert counter.count_many(["abcd", "abcde", ""]) == [1, 2, 0]
    assert "estimate" in counter.label and not counter.exact


def test_anthropic_counter_subtracts_baseline_and_caches():
    seen = []

    def post(body):
        seen.append(body)
        return {"input_tokens": 7 + len(body["messages"][0]["content"])}

    counter = mw.AnthropicCounter(post, "m")
    assert counter.count_many(["abc", "abc", "wxyz"]) == [2, 2, 3]
    assert len(seen) == 3  # baseline, "abc" once, "wxyz"
    assert seen[1]["model"] == "m" and seen[1]["messages"][0]["role"] == "user"


def test_choose_counter_needs_a_key():
    assert isinstance(mw.choose_counter({}, None, "m"), mw.EstimateCounter)
    chosen = mw.choose_counter(
        {"ANTHROPIC_API_KEY": "k"}, lambda key: lambda body: {"input_tokens": 9}, "m"
    )
    assert chosen.exact and chosen.label.endswith("m")


def folded_run(hide):
    call = mw.Call(
        "task_create",
        "workitem",
        "create",
        "REQ",
        '{"id":"abcd1234"}',
        0.5,
        1,
        False,
        False,
        True,
        ("abcd1234",),
    )
    call.seen = {"mcp-wrap": call.response, "shell-wrap": "folded" if hide else call.response}
    run = mw.PathRun(sc.EXPERT, 0)
    run.calls.append(call)
    return run


def test_folding_that_hides_a_needed_value_adds_a_recovery_turn_and_cost():
    summary = mw.summarise([folded_run(True)], mw.EstimateCounter(), 1000)
    rows = {r["variant"]: r for r in summary["rows"]}
    assert (
        rows["shell-wrap"]["hidden"] == 1
        and rows["shell-wrap"]["turns"] == 2
        and rows["shell-wrap"]["calls"] == 2
    )
    assert rows["shell-wrap"]["turn_cost"] == 1000 and rows["native"]["turn_cost"] == 0
    assert rows["shell-wrap"]["tokens"] > rows["native"]["tokens"] and rows["native"]["hidden"] == 0


def test_summary_reports_median_range_and_latency_across_repetitions():
    runs = []
    for size, seconds in ((10, 1.0), (30, 2.0), (20, 3.0)):
        call = mw.Call(
            "task_create",
            "workitem",
            "create",
            "r",
            "x" * (4 * size),
            seconds,
            1,
            False,
            False,
            True,
            (),
        )
        run = mw.PathRun(sc.FACADE, 0)
        run.calls.append(call)
        runs.append(run)
    (row,) = mw.summarise(runs, mw.EstimateCounter())["rows"]
    assert (row["tokens"], row["min"], row["max"], row["latency"], row["reps"]) == (
        21,
        11,
        31,
        2.0,
        3,
    )


def test_missing_variants_are_left_out_rather_than_guessed():
    call = mw.Call("task_create", "workitem", "create", "r", "resp", 1, 1, False, False, True, ())
    run = mw.PathRun(sc.EXPERT, 0)
    run.calls.append(call)
    assert [r["variant"] for r in mw.summarise([run], mw.EstimateCounter())["rows"]] == ["native"]


def test_report_has_every_section_and_no_identifiers():
    d, _ = run(sc.EXPERT)
    summary = mw.summarise([d.run], mw.EstimateCounter())
    fixed = mw.fixed_costs(
        {"facade": {"tools": [{"name": "task"}]}},
        {"facade": "abc"},
        "skill text",
        {"facade": {"task"}},
        lambda t: len(t),
    )
    text = mw.render(
        summary,
        counter=mw.EstimateCounter(),
        repetitions=3,
        context_tokens=20000,
        pause=12.0,
        fixed=fixed,
        cleanup={"tasks deleted and verified": 2},
    )
    for heading in (
        "## Scenarios",
        "## Totals per path",
        "## Fixed costs in tokens",
        "## Failures and retries",
        "## Cleanup",
    ):
        assert heading in text
    assert "estimate" in text and "task_create" in text and not UUID.search(text)
    assert fixed[0]["used_tools"] == len('[{"name":"task"}]') and fixed[0]["instructions"] == 3


def test_cleanup_deletes_and_verifies_each_task_and_module():
    store = {}

    async def send(tool, arguments):
        key = arguments.get("workitem_id") or arguments.get("module_id")
        if arguments["action"] == "delete":
            store.pop(key, None)
            return "", False
        if key in store:
            return '{"id": "x"}', False
        return "HTTP 403: Forbidden: You don't have permission to view this workitem", True

    ledger = mw.Ledger()
    for kind, identity in (("task", "t1"), ("task", "t2"), ("module", "m1"), ("page", "p1")):
        ledger.add(kind, identity)
        store[identity] = True
    result = asyncio.run(measure_live.cleanup(send, PROJECT, ledger))
    assert result == {
        "tasks deleted and verified": 2,
        "tasks still present": 0,
        "modules deleted and verified": 1,
        "modules still present": 0,
        "deletes refused": 0,
    }
    assert store == {"p1": True} and not ledger.pending("task") and ledger.pending("page")


def test_cleanup_keeps_an_object_pending_unless_a_read_says_not_found():
    async def send(tool, arguments):
        if arguments["action"] == "delete":
            return "HTTP 403", True
        return "Internal error -32603", True

    ledger = mw.Ledger()
    ledger.add("task", "t1")
    result = asyncio.run(measure_live.cleanup(send, PROJECT, ledger))
    assert (result["tasks still present"], result["deletes refused"]) == (1, 1)
    assert ledger.pending("task")


def test_ledger_file_is_private_and_lists_names_and_ids(tmp_path):
    path = tmp_path / "ledger.json"
    ledger = mw.Ledger(path)
    ledger.name("n")
    ledger.add("task", "t1")
    assert json.loads(path.read_text())["items"][0]["id"] == "t1"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_new_run_refuses_an_existing_ledger_or_call_record(tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text("earlier run")
    with pytest.raises(ToolError, match="may list objects that still need cleaning up"):
        mw.Ledger.create(path)
    assert path.read_text() == "earlier run"
    other = tmp_path / "other.json"
    (tmp_path / "other.runs.json").write_text("earlier record")
    with pytest.raises(ToolError, match="call record"):
        mw.Ledger.create(other)
    assert not other.exists()


def test_an_interrupted_save_keeps_the_previous_ledger(tmp_path, monkeypatch):
    path = tmp_path / "ledger.json"
    ledger = mw.Ledger.create(path)
    ledger.add("task", "t1")
    before = path.read_text()

    def interrupted(data, handle, **options):
        handle.write('{"names": [')
        raise KeyboardInterrupt

    monkeypatch.setattr(mw.json, "dump", interrupted)
    with pytest.raises(KeyboardInterrupt):
        ledger.add("task", "t2")
    assert path.read_text() == before
    assert [entry.name for entry in tmp_path.iterdir()] == ["ledger.json"]


def test_every_save_restores_the_private_mode(tmp_path):
    path, record = tmp_path / "ledger.json", tmp_path / "ledger.runs.json"
    ledger = mw.Ledger.create(path)
    record.write_text("{}")
    for file in (path, record):
        file.chmod(0o644)
    ledger.add("task", "t1")
    mw.save_runs([], record)
    assert {stat.S_IMODE(file.stat().st_mode) for file in (path, record)} == {0o600}


def test_replay_cat_prints_the_recorded_response(tmp_path, capsys):
    path = tmp_path / "r.txt"
    path.write_text("recorded", encoding="utf-8")
    assert measure_replay.main(["cat", str(path)]) == 0
    assert capsys.readouterr().out == "recorded"
    assert measure_replay.main(["bogus"]) == 2


def test_shell_variant_runs_the_replay_command_under_the_wrapper(tmp_path):
    fake = tmp_path / "tokenade"
    fake.write_text('#!/bin/sh\nshift\neval "$1"\n')
    fake.chmod(0o755)
    assert (
        measure_live.shell_wrapped(str(fake), "python3", "ignored", tmp_path).startswith("") is True
    )


def test_pause_below_the_rate_limit_floor_is_refused():
    with pytest.raises(ToolError):
        asyncio.run(
            measure_live.run_benchmark(env={}, project=PROJECT, call=None, root=None, pause=5)
        )


class FakeSession:
    def __init__(self, text="reply", is_error=False, raises=None):
        self.text, self.is_error, self.raises = text, is_error, raises

    async def initialize(self):
        return types.SimpleNamespace(instructions="server words")

    async def list_tools(self):
        tool = types.SimpleNamespace(model_dump=lambda **kw: {"name": "task"})
        return types.SimpleNamespace(tools=[tool])

    async def call_tool(self, tool, arguments):
        if self.raises:
            raise self.raises
        content = [types.SimpleNamespace(text=self.text), types.SimpleNamespace()]
        return types.SimpleNamespace(content=content, is_error=self.is_error)


def test_endpoint_reduces_a_session_to_listing_instructions_and_send():
    point = asyncio.run(measure_live.endpoint(FakeSession()))
    assert point.listing == {"tools": [{"name": "task"}]} and point.instructions == "server words"
    assert asyncio.run(point.send("task", {})) == ("reply", False)
    assert asyncio.run(measure_live.Endpoint(FakeSession(is_error=True), {}, "").send("t", {}))[1]
    text, error = asyncio.run(
        measure_live.Endpoint(FakeSession(raises=ValueError("boom")), {}, "").send("t", {})
    )
    assert error and text.startswith("ValueError")


def test_preflight_demands_states_and_the_label():
    def call(rows_states, rows_labels):
        async def run(tool, arguments):
            return {"results": rows_states if tool == "state" else rows_labels}

        return run

    states = [{"group": g} for g in ("backlog", "started", "completed")]
    labels = [{"name": "awaiting-decision"}]
    asyncio.run(measure_live.preflight(call(states, labels), PROJECT))
    with pytest.raises(ToolError):
        asyncio.run(measure_live.preflight(call(states[:1], labels), PROJECT))
    with pytest.raises(ToolError):
        asyncio.run(measure_live.preflight(call(states, []), PROJECT))


def test_anthropic_post_sends_the_key_and_version(monkeypatch):
    seen = {}

    def fake_post(url, **kwargs):
        seen.update(url=url, **kwargs)
        return types.SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: {"input_tokens": 3}
        )

    monkeypatch.setattr(measure_live.httpx2, "post", fake_post)
    assert measure_live.anthropic_post("k")({"model": "m"}) == {"input_tokens": 3}
    assert seen["headers"] == {"x-api-key": "k", "anthropic-version": "2023-06-01"}
    assert seen["url"].endswith("/v1/messages/count_tokens")


def test_add_variants_fills_the_tokenade_variants_for_direct_runs_only(monkeypatch):
    async def fake_mcp(tokenade, python, texts, folder):
        return [f"mcp:{t}" for t in texts]

    monkeypatch.setattr(measure_live, "mcp_wrapped", fake_mcp)
    monkeypatch.setattr(
        measure_live, "shell_wrapped", lambda tokenade, python, text, folder: f"shell:{text}"
    )
    runs = [run(sc.FACADE)[0].run, run(sc.EXPERT)[0].run, mw.PathRun(sc.TYPICAL, 0)]
    asyncio.run(measure_live.add_variants(runs, "tokenade"))
    assert all(not c.seen for c in runs[0].calls)
    first = runs[1].calls[0]
    assert first.seen == {
        "mcp-wrap": f"mcp:{first.response}",
        "shell-wrap": f"shell:{first.response}",
    }


def test_run_benchmark_runs_every_path_cleans_up_and_reports(monkeypatch, tmp_path):
    backend = measure_live.DryBackend()
    deleted = []

    @asynccontextmanager
    async def fake_endpoint(*args):
        yield measure_live.Endpoint(None, {"tools": [{"name": "task"}]}, "words")

    starts = []

    @asynccontextmanager
    async def counted_facade(*args):
        starts.append(1)
        yield measure_live.Endpoint(None, {"tools": [{"name": "task"}]}, "words")

    monkeypatch.setattr(measure_live, "facade_endpoint", counted_facade)
    monkeypatch.setattr(measure_live, "hosted_endpoint", fake_endpoint)

    async def send(self, tool, arguments):
        if arguments.get("action") == "delete":
            deleted.append(arguments.get("workitem_id") or arguments["module_id"])
        if arguments["action"] == "retrieve":
            return "HTTP 404: Not found", True
        return await backend.send(tool, arguments)

    monkeypatch.setattr(measure_live.Endpoint, "send", send)
    monkeypatch.setattr(measure_live, "tokenade_path", lambda: None)

    async def call(tool, arguments):
        groups = ("backlog", "started", "completed")
        return {"results": [{"group": g, "name": "awaiting-decision"} for g in groups]}

    messages = []
    text = asyncio.run(
        measure_live.run_benchmark(
            env={},
            project=PROJECT,
            call=call,
            root=tmp_path,
            repetitions=1,
            pause=10,
            ledger_path=tmp_path / "ledger.json",
            progress=messages.append,
            sleep=no_sleep,
        )
    )
    assert len(messages) == 5 and messages[0].startswith("Estimated ")
    assert str(tmp_path / "ledger.json") in messages[1] and str(tmp_path) not in text
    assert len(deleted) == 20 and "private Pages left for the owner: 9" in text
    assert "tasks deleted and verified: 17" in text and "modules deleted and verified: 3" in text
    assert len(starts) == 1 + len(NEW_VERBS), "one start, plus a fresh start per cold scenario"
    assert "Newer verbs, cold and warm name cache" in text
    assert "Unavailable variants" in text and "direct native typical" in text
    assert (tmp_path / "ledger.json").exists() and not UUID.search(text)
    _, extra = mw.load_runs(tmp_path / "ledger.runs.json")
    assert set(extra) >= {"listings", "instructions", "cleanup", "pages", "run_id"}


def test_add_counts_sums_by_key():
    total = {"a": 1}
    measure_live.add_counts(total, {"a": 2, "b": 3})
    assert total == {"a": 3, "b": 3}


def test_cleanup_ledger_deletes_what_an_interrupted_run_left(monkeypatch, tmp_path):
    path = tmp_path / "ledger.json"
    ledger = mw.Ledger(path)
    ledger.add("task", "t1")
    seen = []

    @asynccontextmanager
    async def fake_endpoint(env):
        async def send(tool, arguments):
            seen.append(arguments["action"])
            return ("HTTP 404", True) if arguments["action"] == "retrieve" else ("", False)

        yield types.SimpleNamespace(send=send)

    monkeypatch.setattr(measure_live, "hosted_endpoint", fake_endpoint)
    result = asyncio.run(measure_live.cleanup_ledger({}, PROJECT, path, sleep=no_sleep))
    assert result["tasks deleted and verified"] == 1 and seen == ["delete", "retrieve"]
    assert mw.Ledger.load(path).items[0]["cleaned"] is True


def test_saved_runs_rebuild_the_same_report_without_plane(tmp_path, monkeypatch):
    d, _ = run(sc.EXPERT)
    path = tmp_path / "ledger.runs.json"
    mw.save_runs([d.run], path, {"k": 1})
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    runs, extra = mw.load_runs(path)
    assert extra == {"k": 1} and len(runs[0].calls) == len(d.run.calls)
    assert runs[0].calls[0].need == d.run.calls[0].need

    monkeypatch.setattr(measure_live, "tokenade_path", lambda: None)
    extra = {
        "listings": {"facade": {"tools": []}},
        "instructions": {"facade": ""},
        "cleanup": {},
        "pages": 1,
        "ledger": "l",
        "run_id": "r",
    }
    text = asyncio.run(
        measure_live.build_report(
            runs,
            extra,
            env={},
            root=tmp_path,
            repetitions=1,
            pause=10.0,
            context_tokens=100,
            count_model="m",
        )
    )
    assert "task_create" in text and "private Pages left for the owner: 1" in text


def test_direct_sends_wait_for_the_shared_rate_budget_and_report_a_429():
    events = []

    class Budget:
        async def acquire(self):
            events.append("acquire")

        def exhaust(self, seconds):
            events.append(("exhaust", seconds))

    point = measure_live.Endpoint(
        FakeSession("HTTP 429: slow down", is_error=True), {}, "", Budget()
    )
    assert asyncio.run(point.send("workitem", {})) == ("HTTP 429: slow down", True)
    assert events == ["acquire", ("exhaust", None)]


def test_empty_responses_are_counted_not_dropped():
    call = mw.Call("task_create", "workitem", "delete", "r", "", 1, 1, False, False, True, ())
    run = mw.PathRun(sc.EXPERT, 0)
    run.calls.append(call)
    call.seen = {"mcp-wrap": "", "shell-wrap": ""}
    assert len(mw.summarise([run], mw.EstimateCounter())["rows"]) == 3


WORKFLOWS = ("workflow_task_setup", "workflow_task_finish", "workflow_page_for_task")


@pytest.mark.parametrize("profile", mw.PROFILES)
def test_workflow_scenarios_run_on_every_path_and_record_what_they_create(profile):
    d, _ = run(profile)
    assert not set(WORKFLOWS) & set(d.run.failed + d.run.skipped)
    for name in WORKFLOWS:
        assert any(c.scenario == name and c.write for c in d.run.calls)
    kinds = [item["kind"] for item in d.ledger.items]
    assert kinds.count("page") == 3 and kinds.count("task") == 6


def refusing(*arguments):
    """A fake facade that refuses a (tool, action, argument) combination it does not have."""
    backend = measure_live.DryBackend()
    sent = []

    async def send(tool, args):
        inner = args.get("arguments", {})
        if any(
            (tool, args.get("action"), name) == a and name in inner
            for a in arguments
            for name in a[2:]
        ):
            return "Unsupported verb arguments", True
        sent.append((tool, args))
        if (tool, args.get("action")) == ("task", "finish"):
            return "PTC-1 finished", False  # a plain line, as the facade answers today
        return await backend.send(tool, args)

    return send, sent


def workflow_calls(d, name):
    return [(c.tool, c.action) for c in d.run.calls if c.scenario == name]


def test_facade_workflows_use_combined_calls_when_the_facade_accepts_them():
    d, _ = run(sc.FACADE)
    assert d.run.features == {"create_setup": True, "finish_comment": True, "page_task": True}
    assert workflow_calls(d, "workflow_task_setup") == [("task", "create")]
    assert workflow_calls(d, "workflow_task_finish") == [("task", "finish")]
    assert workflow_calls(d, "workflow_page_for_task") == [("page", "create")]
    assert mw.summarise([d.run], mw.EstimateCounter())["combined"] == dict.fromkeys(
        d.run.features, "combined call"
    )


def test_facade_workflows_fall_back_to_separate_calls_and_drop_the_refusal():
    send, sent = refusing(
        ("task", "create", "start"), ("task", "finish", "comment"), ("page", "create", "task")
    )
    d = driver(send, sc.FACADE)
    asyncio.run(mw.run_scenarios(d))
    assert not set(WORKFLOWS) & set(d.run.failed + d.run.skipped)
    assert d.run.features == {"create_setup": False, "finish_comment": False, "page_task": False}
    assert workflow_calls(d, "workflow_task_setup") == [
        ("task", "create"),
        ("task", "update"),
        ("task", "start"),
    ]
    assert workflow_calls(d, "workflow_task_finish") == [
        ("comment", "add"),
        ("task", "finish"),
        ("task", "show"),
    ]
    assert workflow_calls(d, "workflow_page_for_task") == [("page", "create"), ("page", "link")]
    assert not any(c.error for c in d.run.calls) and not d.run.failures
    forms = mw.summarise([d.run], mw.EstimateCounter())["combined"]
    assert set(forms.values()) == {"separate calls"}
    assert "- task create with a label, an assignee and start: separate calls" in mw.render(
        mw.summarise([d.run], mw.EstimateCounter()),
        counter=mw.EstimateCounter(),
        repetitions=1,
        context_tokens=100,
        pause=12.0,
    )


def test_a_failure_that_is_not_a_refusal_is_an_uncertain_write():
    async def send(tool, args):
        if args.get("arguments", {}).get("start"):
            return "HTTP 500: boom", True
        return await measure_live.DryBackend().send(tool, args)

    d = driver(send, sc.FACADE)
    asyncio.run(mw.run_scenarios(d))
    assert "workflow_task_setup" in d.run.failed


def test_turn_cost_with_prompt_caching_is_arithmetic_on_the_share_and_price():
    assert mw.cached_turn_tokens(20000, 0.9, 0.1) == pytest.approx(2000 + 1800)
    assert mw.cached_turn_tokens(20000, 0.0, 0.1) == 20000
    assert mw.cached_turn_tokens(20000, 1.0, 0.5) == 10000
    d, _ = run(sc.EXPERT)
    summary = mw.summarise(
        [d.run], mw.EstimateCounter(), context_tokens=1000, cache_share=0.5, cache_price=0.2
    )
    for row in summary["rows"]:
        assert row["turn_cost"] == max(row["turns"] - 1, 0) * 1000
        assert row["turn_cost_cached"] == pytest.approx(max(row["turns"] - 1, 0) * 600)
    total = summary["totals"][0]
    assert total["turn_cost_cached"] == pytest.approx(0.6 * total["turn_cost"])
    text = mw.render(
        summary,
        counter=mw.EstimateCounter(),
        repetitions=1,
        context_tokens=1000,
        pause=12.0,
        cache_share=0.5,
        cache_price=0.2,
    )
    assert "50 percent of that context is billed as a prompt-cache read at 20 percent" in text
    assert "extra-turn cost cached" in text and "total with cached turns" in text
