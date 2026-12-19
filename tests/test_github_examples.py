"""Example automation must fail closed before remote writes."""

import asyncio
import hashlib
import json
import os
import re
import runpy
from pathlib import Path

import pytest
import yaml

module = runpy.run_path(str(Path(__file__).parents[1] / "examples/github/plane_event.py"))
inputs, publish = module["inputs"], module["publish"]
ENV = {
    "PLANE_EXAMPLE_ACTION": "complete",
    "PLANE_PROJECT": "00000000-0000-4000-8000-000000000001",
    "PLANE_WORKITEM_ID": "00000000-0000-4000-8000-000000000002",
    "PLANE_DONE_STATE_ID": "00000000-0000-4000-8000-000000000003",
    "PLANE_DEFAULT_BRANCH": "main",
    "PLANE_DEPLOYMENT_VERIFIED": "true",
    "GITHUB_EVENT_NAME": "push",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_REPOSITORY": "example/demo",
    "GITHUB_RUN_ID": "123",
}


@pytest.mark.parametrize(
    "change",
    [
        {"GITHUB_EVENT_NAME": "pull_request"},
        {"GITHUB_EVENT_NAME": "pull_request_target"},
        {"GITHUB_EVENT_NAME": "issue_comment"},
        {"GITHUB_EVENT_NAME": "workflow_run"},
        {"GITHUB_EVENT_NAME": "pull_request_review"},
        {"GITHUB_EVENT_NAME": "release"},
        {"GITHUB_EVENT_NAME": ""},
        {"GITHUB_REF": "refs/heads/feature"},
        {"PLANE_DEPLOYMENT_VERIFIED": "false"},
        {"PLANE_WORKITEM_ID": "task title"},
        {"GITHUB_RUN_ID": "$(attack)"},
    ],
)
def test_untrusted_or_unverified_write_rejected(change):
    with pytest.raises(ValueError):
        inputs(dict(ENV, **change))


@pytest.mark.parametrize("event", ["workflow_dispatch", "push", "schedule"])
def test_allow_listed_events_accepted(event):
    assert inputs(dict(ENV, GITHUB_EVENT_NAME=event))[0] == "complete"


def test_missing_event_rejected():
    env = {k: v for k, v in ENV.items() if k != "GITHUB_EVENT_NAME"}
    with pytest.raises(ValueError):
        inputs(env)


ALLOWED = ("workflow_dispatch", "push", "schedule")
WRITE_FILES = ["plane-complete.yml", "plane-comment.yml"]


def load(name):
    path = Path(__file__).parents[1] / "examples/github" / name
    return path.read_text(), yaml.load(path.read_text(), Loader=yaml.BaseLoader)  # noqa: S506 - BaseLoader builds strings only


@pytest.mark.parametrize("name", WRITE_FILES)
def test_workflow_allow_lists_events_and_gates_write_job(name):
    text, doc = load(name)
    pre = doc["jobs"]["preconditions"]
    assert "secrets." not in yaml.dump(pre)
    script = "\n".join(s.get("run", "") for s in pre["steps"])
    assert "::error::" in script
    for event in ALLOWED:
        assert event in script
    for bad in ("issue_comment", "workflow_run", "pull_request", "release"):
        assert bad not in script
    write = next(j for k, j in doc["jobs"].items() if k != "preconditions")
    assert write["needs"] == "preconditions"
    assert "uv sync --locked --no-dev" in text
    assert "uv sync --locked\n" not in text


def test_complete_preconditions_check_verification():
    _, doc = load("plane-complete.yml")
    steps = doc["jobs"]["preconditions"]["steps"]
    assert "DEPLOYMENT_VERIFIED" in yaml.dump(steps)


def test_readback_failure_prevents_state_update_and_write_is_not_retried():
    calls = []

    async def call(name, args):
        calls.append((name, args))
        if name == "state":
            return {"group": "completed"}
        if name == "workitem_comment" and args["action"] == "create":
            return {"id": "comment"}
        if args["action"] == "list":
            return {"results": []}
        return {}

    with pytest.raises(ValueError, match="readback"):
        asyncio.run(publish(call, inputs(ENV)))
    assert sum(a["action"] == "create" for _, a in calls) == 1
    assert not any(a["action"] == "update" for _, a in calls)


def test_workflows_parse_and_do_not_activate_examples():
    root = Path(__file__).parents[1]
    for path in [*root.glob("examples/github/*.yml"), *root.glob(".github/workflows/*.yml")]:
        assert yaml.load(path.read_text(), Loader=yaml.BaseLoader)["on"]  # noqa: S506 - BaseLoader builds only str/list/dict
    assert not list(root.glob(".github/workflows/plane-*.yml"))


ALL_FILES = ["plane-check.yml", "plane-commits.yml", *WRITE_FILES]


@pytest.mark.parametrize("name", ALL_FILES)
def test_secret_holding_jobs_skip_dev_dependencies(name):
    text, _ = load(name)
    assert "uv sync --locked --no-dev" in text
    assert "uv run --locked --no-dev" in text
    assert "uv sync --locked\n" not in text
    assert "uv run --locked python" not in text


@pytest.mark.parametrize("name", WRITE_FILES)
def test_case_pattern_and_python_allow_list_match(name):
    text, doc = load(name)
    script = "\n".join(s.get("run", "") for s in doc["jobs"]["preconditions"]["steps"])
    pattern = re.search(r"^\s*(\S+\|\S+)\)\s*;;", script, re.M).group(1)
    assert set(pattern.split("|")) == set(ALLOWED) == module["TRUSTED_EVENTS"]


@pytest.mark.parametrize("name", ALL_FILES)
def test_no_status_override_and_secrets_scoped(name):
    _, doc = load(name)
    for job_name, job in doc["jobs"].items():
        assert not re.search(r"always\(|cancelled\(|failure\(", str(job.get("if", "")))
        if job_name == "preconditions":
            assert "secrets." not in yaml.dump(job)
    assert "secrets." in yaml.dump(doc["jobs"])


installer = runpy.run_path(str(Path(__file__).parents[1] / "scripts/github_examples.py"))
install = installer["install"]
EXAMPLES = Path(__file__).parents[1] / "examples/github"


def test_install_apply_then_revert_round_trip(tmp_path, capsys):
    install("apply", tmp_path)
    assert sorted(p.name for p in (tmp_path / ".github/workflows").iterdir()) == sorted(
        p.name for p in EXAMPLES.glob("*.yml")
    )
    install("apply", tmp_path)
    assert "already installed" in capsys.readouterr().out
    install("revert", tmp_path)
    assert not (tmp_path / ".github").exists()
    assert not (tmp_path / ".agent-state").exists()


@pytest.mark.parametrize("parent", [".github", ".agent-state"])
def test_symlinked_parent_is_refused_and_nothing_is_written(tmp_path, parent):
    outside = tmp_path / "outside"
    outside.mkdir()
    target = tmp_path / "target"
    target.mkdir()
    (target / parent).symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        install("apply", target)
    assert not list(outside.iterdir())


def test_outdated_install_is_detected(tmp_path):
    install("apply", tmp_path)
    receipt = tmp_path / ".agent-state/plane-toolchain/workflows.json"
    saved = json.loads(receipt.read_text())
    name = sorted(saved)[0]
    stale = b"name: older example\n"
    (tmp_path / ".github/workflows" / name).write_bytes(stale)
    saved[name] = hashlib.sha256(stale).hexdigest()
    receipt.write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="outdated"):
        install("apply", tmp_path)
    install("revert", tmp_path)
    install("apply", tmp_path)


def test_interrupted_apply_is_completed_and_can_be_reverted(tmp_path):
    install("apply", tmp_path)
    workflows = tmp_path / ".github/workflows"
    victim = sorted(workflows.iterdir())[0]
    victim.unlink()
    install("apply", tmp_path)
    assert victim.is_file()
    victim.unlink()
    install("revert", tmp_path)
    assert not workflows.exists()


def test_retried_completion_does_not_repeat_comment_or_state_update():
    state = {"state": "other"}
    comments = []
    calls = []

    async def call(name, args):
        calls.append((name, args["action"]))
        if name == "state":
            return {"group": "completed"}
        if name == "workitem_comment":
            if args["action"] == "create":
                comments.append({"id": "c1", "comment_html": args["comment_html"]})
                return {"id": "c1"}
            if args["action"] == "list":
                return {"results": list(comments)}
            return comments[0]
        if args["action"] == "update":
            state["state"] = args["state"]
            return {}
        return dict(state)

    values = inputs(ENV)
    asyncio.run(publish(call, values))
    asyncio.run(publish(call, values))
    assert len(comments) == 1
    assert calls.count(("workitem", "update")) == 1


def test_comment_for_a_longer_run_id_does_not_count_as_this_run():
    values = inputs(dict(ENV, GITHUB_RUN_ID="12"))
    other = '<a href="https://github.com/example/demo/actions/runs/123">x</a>'
    created = []

    async def call(name, args):
        if name == "state":
            return {"group": "completed"}
        if name == "workitem_comment" and args["action"] == "list":
            return {"results": [{"comment_html": other}]}
        if name == "workitem_comment" and args["action"] == "create":
            created.append(args)
            return {"id": "c"}
        if name == "workitem_comment":
            return {"comment_html": values[4]}
        return {"state": values[3]}

    asyncio.run(publish(call, values))
    assert len(created) == 1


def test_planted_temp_symlink_does_not_escape_the_target(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    target = tmp_path / "target"
    (target / ".github/workflows").mkdir(parents=True)
    name = sorted(p.name for p in EXAMPLES.glob("*.yml"))[0]
    (target / ".github/workflows" / f".{name}.tmp").symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        install("apply", target)
    assert outside.read_text() == "keep"


def test_planted_receipt_temp_symlink_does_not_escape_the_target(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    target = tmp_path / "target"
    (target / ".agent-state/plane-toolchain").mkdir(parents=True)
    (target / ".agent-state/plane-toolchain/.workflows.json.tmp").symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        install("apply", target)
    assert outside.read_text() == "keep"


def test_stale_regular_temp_file_is_replaced(tmp_path):
    (tmp_path / ".github/workflows").mkdir(parents=True)
    name = sorted(p.name for p in EXAMPLES.glob("*.yml"))[0]
    (tmp_path / ".github/workflows" / f".{name}.tmp").write_text("stale")
    install("apply", tmp_path)
    assert not list((tmp_path / ".github/workflows").glob(".*.tmp"))


def test_place_refuses_to_overwrite_and_reports_missing_hard_links(tmp_path, monkeypatch):
    place = installer["place"]
    (tmp_path / "a.yml").write_text("mine")
    with pytest.raises(ValueError, match="already exists"):
        place(tmp_path, "a.yml", b"new")
    assert (tmp_path / "a.yml").read_text() == "mine"

    def no_links(*args):
        raise OSError("unsupported")

    monkeypatch.setitem(place.__globals__["os"].__dict__, "link", no_links)
    with pytest.raises(ValueError, match="hard links"):
        place(tmp_path, "b.yml", b"new")
    assert not list(tmp_path.glob(".*.tmp"))


def test_place_with_force_overwrites_and_refuses_a_symlink(tmp_path):
    place = installer["place"]
    (tmp_path / "a.yml").write_text("mine")
    place(tmp_path, "a.yml", b"new", force=True)
    assert (tmp_path / "a.yml").read_bytes() == b"new"
    assert not list(tmp_path.glob(".*.tmp"))

    (tmp_path / "b.yml").symlink_to(tmp_path / "a.yml")
    with pytest.raises(ValueError, match="symlink"):
        place(tmp_path, "b.yml", b"new", force=True)
    assert (tmp_path / "b.yml").is_symlink()


def test_install_without_force_refuses_an_unrelated_existing_file(tmp_path):
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/plane-check.yml").write_text("mine: true\n")
    with pytest.raises(ValueError, match="already exists"):
        install("apply", tmp_path)
    assert (tmp_path / ".github/workflows/plane-check.yml").read_text() == "mine: true\n"
    assert not (tmp_path / ".agent-state").exists()


def test_install_with_force_overwrites_an_unrelated_existing_file(tmp_path):
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/plane-check.yml").write_text("mine: true\n")
    install("apply", tmp_path, force=True)
    assert (tmp_path / ".github/workflows/plane-check.yml").read_text() != "mine: true\n"
    assert sorted(p.name for p in (tmp_path / ".github/workflows").iterdir()) == sorted(
        p.name for p in EXAMPLES.glob("*.yml")
    )
    install("revert", tmp_path)
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert files == [tmp_path / ".github/workflows/plane-check.yml"]
    assert files[0].read_text() == "mine: true\n"
    assert not (tmp_path / ".agent-state").exists()


def test_an_interrupted_revert_still_restores_an_overwritten_workflow(tmp_path, monkeypatch):
    workflow = tmp_path / ".github/workflows/plane-check.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_bytes(b"mine: \xff\n")
    install("apply", tmp_path, force=True)
    receipt = tmp_path / ".agent-state/plane-toolchain/workflows.json"
    saved = receipt.read_bytes()
    unlink = Path.unlink

    def fail(path, missing_ok=False):
        if path == receipt:
            raise OSError("disk")
        unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail)
        with pytest.raises(OSError, match="disk"):
            install("revert", tmp_path)
    assert receipt.read_bytes() == saved
    install("revert", tmp_path)
    assert workflow.read_bytes() == b"mine: \xff\n"
    assert not (tmp_path / ".agent-state").exists()


def test_a_leftover_copy_from_an_earlier_install_is_never_restored(tmp_path):
    stale = tmp_path / ".agent-state/plane-toolchain/replaced/plane-check.yml"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale\n")
    install("apply", tmp_path)
    install("revert", tmp_path)
    assert not (tmp_path / ".github").exists()
    assert not stale.exists()


def test_revert_leaves_a_still_occupied_parent_directory_in_place(tmp_path):
    install("apply", tmp_path)
    (tmp_path / ".github/other.yml").write_text("unrelated\n")
    (tmp_path / ".agent-state/other.json").write_text("{}\n")
    install("revert", tmp_path)
    assert not (tmp_path / ".github/workflows").exists()
    assert (tmp_path / ".github/other.yml").read_text() == "unrelated\n"
    assert not (tmp_path / ".agent-state/plane-toolchain").exists()
    assert (tmp_path / ".agent-state/other.json").read_text() == "{}\n"


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        ("if a < b and c > d then stop", "<p>if a &lt; b and c &gt; d then stop</p>"),
        ("a &amp; b", "<p>a &amp;  b</p>\n"),
        ("<p>one</p><p>two</p>", "<p>one</p>\n<p>two</p>"),
        ("<p>x <strong>y</strong></p>", "<p>x <b>y</b></p>"),
        ("plain text", "<p>plain text</p>"),
    ],
)
def test_body_text_matches_what_plane_stores(sent, stored):
    from plane_toolchain.command_support import body_text

    assert body_text(sent) == body_text(stored)


def test_body_text_distinguishes_different_text():
    from plane_toolchain.command_support import body_text

    assert body_text("a < b") != body_text("a b")


def test_install_message_counts_the_installed_files(tmp_path, capsys):
    install("apply", tmp_path)
    count = len(list(EXAMPLES.glob("*.yml")))
    assert f"Installed {count} workflow examples" in capsys.readouterr().out


def test_unknown_action_rejected_and_check_needs_only_the_project():
    with pytest.raises(ValueError, match="Unknown example action"):
        inputs(dict(ENV, PLANE_EXAMPLE_ACTION="delete"))
    env = {"PLANE_EXAMPLE_ACTION": "check", "PLANE_PROJECT": ENV["PLANE_PROJECT"]}
    assert inputs(env) == ("check", ENV["PLANE_PROJECT"], "", "", "")


def test_check_action_only_retrieves_the_project():
    calls = []

    async def call(name, args):
        calls.append((name, args["action"]))
        return {}

    asyncio.run(publish(call, inputs({**ENV, "PLANE_EXAMPLE_ACTION": "check"})))
    assert calls == [("project", "retrieve")]


def test_state_outside_the_completed_group_blocks_every_write():
    calls = []

    async def call(name, args):
        calls.append((name, args["action"]))
        return {"group": "started"}

    with pytest.raises(ValueError, match="completed group"):
        asyncio.run(publish(call, inputs(ENV)))
    assert not any(action in ("create", "update") for _, action in calls)


def fake_plane(*, saved_state):
    """A call() double: comment writes verify and the task state readback is saved_state."""
    calls = []

    async def call(name, args):
        calls.append((name, args["action"]))
        if name == "state":
            return {"group": "completed"}
        if name == "workitem_comment":
            if args["action"] == "create":
                return {"id": "c"}
            if args["action"] == "retrieve":
                return {"comment_html": inputs(ENV)[4]}
            return {"results": []}
        return {"state": saved_state}

    return call, calls


def test_state_readback_mismatch_is_reported():
    call, calls = fake_plane(saved_state="other")
    with pytest.raises(ValueError, match="state readback"):
        asyncio.run(publish(call, inputs(ENV)))
    assert ("workitem", "update") in calls


def test_comment_search_follows_pages_and_accepts_a_bare_list():
    evidence = inputs(ENV)[4]
    pages = [
        {"results": [{"comment_html": "x"}, "junk"], "next_page_results": True, "next_cursor": "2"},
        [{"comment_html": evidence}],
    ]
    requests = []

    async def call(name, args):
        requests.append(args.get("cursor"))
        return pages[len(requests) - 1]

    assert asyncio.run(module["has_comment"](call, {}, evidence)) is True
    assert requests == [None, "2"]


@pytest.mark.parametrize("listing", [{"results": [], "next_page_results": False}, []])
def test_a_complete_comment_search_without_a_match_is_false(listing):
    async def call(name, args):
        return listing

    assert asyncio.run(module["has_comment"](call, {}, "https://example/runs/1")) is False


def more(cursor):
    return {"results": [], "next_page_results": True, "next_cursor": cursor}


@pytest.mark.parametrize(
    "listing,reads",
    [
        (lambda n: more(None), 1),
        (lambda n: more("again"), 2),
        (lambda n: more(str(n)), 3),
        (lambda n: {"next_page_results": False}, 1),
        (lambda n: None, 1),
    ],
    ids=["missing cursor", "repeated cursor", "page limit", "no results", "null"],
)
def test_an_incomplete_comment_search_stops_before_any_write(monkeypatch, listing, reads):
    call, _ = fake_plane(saved_state=None)
    searches, writes = [], []

    async def incomplete(name, args):
        if name == "workitem_comment" and args["action"] == "list":
            searches.append(args)
            return listing(len(searches))
        if args["action"] in ("create", "update"):
            writes.append(args)
        return await call(name, args)

    monkeypatch.setitem(module["has_comment"].__globals__, "MAX_PAGES", 3)
    with pytest.raises(module["IncompleteSearch"], match="no comment was created"):
        asyncio.run(module["publish"](incomplete, inputs(ENV)))
    assert len(searches) == reads and writes == []


def test_main_publishes_through_the_connection(monkeypatch, capsys):
    call, calls = fake_plane(saved_state=ENV["PLANE_DONE_STATE_ID"])

    class Connection:
        async def __aenter__(self):
            return call

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(os, "environ", dict(ENV))
    monkeypatch.setitem(module["main"].__globals__, "connection", Connection)
    asyncio.run(module["main"]())
    assert "remote results verified" in capsys.readouterr().out
    assert ("workitem_comment", "create") in calls


def test_script_failure_exits_without_leaking_the_error(monkeypatch):
    monkeypatch.setattr(os, "environ", {"PLANE_EXAMPLE_ACTION": "secret-token"})
    path = str(Path(__file__).parents[1] / "examples/github/plane_event.py")
    with pytest.raises(SystemExit) as info:
        runpy.run_path(path, run_name="__main__")
    assert str(info.value) == "Plane example failed; inspect remote state before retrying a write."


def test_commits_workflow_is_push_only_read_only_and_never_blocks_the_merge():
    text, doc = load("plane-commits.yml")
    assert list(doc["on"]) == ["push"]
    assert doc["permissions"] == {"contents": "read"}
    job = doc["jobs"]["commits"]
    assert job["if"] == "vars.PLANE_ENABLED == 'true'"
    step = next(s for s in job["steps"] if "github_evidence_cli commits" in s.get("run", ""))
    assert step["continue-on-error"] == "true"
    assert "github.token" in step["env"]["GH_TOKEN"]
    # A shared group would drop a queued run, and with it the commits that push added.
    assert doc["concurrency"]["group"].endswith("${{ github.sha }}")
    assert "actions/checkout" in text
    assert "ref: ${{ vars.PLANE_TOOLCHAIN_REF }}" in text
    assert "github.event.head_commit" not in text
