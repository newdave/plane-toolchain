import asyncio
import contextlib
import io
import json
import pathlib
import tempfile

import httpx2
import pytest
from plane_toolchain.connection import ClientRefused, ToolError
from plane_toolchain import github_evidence as ge
from plane_toolchain import github_evidence_cli as cli
from plane_toolchain.connection import TransportError

SHA = "a" * 40


def client(handler, seen=None):
    def wrapped(request):
        if seen is not None:
            seen.append(request)
        return handler(request)

    return httpx2.Client(transport=httpx2.MockTransport(wrapped))


def github(handler, seen=None):
    return cli.GitHub("t", "example/demo", client=client(handler, seen))


def test_github_client_paths_and_auth():
    seen = []

    def handler(request):
        return httpx2.Response(200, json={"number": 7})

    api = github(handler, seen)
    assert api.pull(7) == {"number": 7}
    request = seen[0]
    assert (request.method, request.url.path) == ("GET", "/repos/example/demo/pulls/7")
    assert request.headers["Authorization"] == "Bearer t"
    assert request.headers["Accept"] == "application/vnd.github+json"
    api.post_status(SHA, "pending", "Plane-Tasks sha256:x")
    post = seen[1]
    assert (post.method, post.url.path) == ("POST", f"/repos/example/demo/statuses/{SHA}")
    assert json.loads(post.content) == {
        "state": "pending",
        "context": "Plane task references",
        "description": "Plane-Tasks sha256:x",
    }
    before = len(seen)
    with pytest.raises(cli.Failure, match="Invalid PR SHA"):
        api.post_status("abc", "pending", "x")
    assert len(seen) == before


def test_pulls_for_commit_path():
    seen = []
    api = github(lambda request: httpx2.Response(200, json=[{"number": 1}]), seen)
    assert api.pulls_for_commit(SHA) == [{"number": 1}]
    assert seen[0].url.path == f"/repos/example/demo/commits/{SHA}/pulls"
    with pytest.raises(cli.Failure, match="Invalid commit SHA"):
        api.pulls_for_commit("nope")


def test_files_paginates_and_bounds():
    def handler(request):
        page = int(request.url.params["page"])
        rows = 100 if page == 1 else 3
        return httpx2.Response(200, json=[{"filename": f"f{page}-{i}"} for i in range(rows)])

    assert len(github(handler).files(1)) == 103

    def full(request):
        return httpx2.Response(200, json=[{"filename": "x"}] * 100)

    with pytest.raises(cli.Failure, match="PR file listing incomplete"):
        github(full).files(1)


def test_github_error_named():
    api = github(lambda request: httpx2.Response(404, text="secret body"))
    with pytest.raises(cli.Failure) as caught:
        api.pull(1)
    assert cli.classify(caught.value) == "GitHub pull failed (HTTP 404)"


KEY = "pk_live_SECRETKEY123"
UUID = "00000000-0000-4000-8000-000000000001"


def env(**changes):
    base = {
        "PLANE_API_KEY": KEY,
        "PLANE_PROJECT": UUID,
        "PLANE_COMMENT_SOURCE": "demo-github",
        "GITHUB_REPOSITORY": "example/demo",
        "PLANE_EVIDENCE_LABEL": "ci",
        "PLANE_EVIDENCE_CONCLUSION": "success",
    }
    base.update(changes)
    return base


def run(coroutine):
    return asyncio.run(coroutine)


def test_inputs_defaults():
    config = cli.inputs(env(), "evidence")
    assert (config.refs.field, config.refs.minimum, config.refs.maximum) == ("Plane-Tasks", 1, 3)
    assert config.maintenance.field == ""
    assert (config.label, config.conclusion) == ("ci", "success")
    assert KEY not in repr(config)
    config = cli.inputs(
        env(PLANE_MAINTENANCE_ALLOWED_FILES="a\n\n b/** \n", PLANE_EVIDENCE_CONCLUSION=""), "gate"
    )
    assert config.maintenance.allowed_files == ("a", "b/**")


def test_inputs_needs_aggregates():
    needs = '{"ci":{"result":"skipped"},"build":{"result":"failure"}}'
    config = cli.inputs(env(PLANE_EVIDENCE_CONCLUSION="", PLANE_EVIDENCE_NEEDS=needs), "evidence")
    assert config.conclusion == "failure"


@pytest.mark.parametrize(
    "changes",
    [
        {"PLANE_REFERENCES_MAX": "0"},
        {"PLANE_REFERENCES_MIN": "3", "PLANE_REFERENCES_MAX": "2"},
        {"PLANE_REFERENCES_PATTERN": "(["},
        {"PLANE_COMMENT_SOURCE": ""},
        {"PLANE_EVIDENCE_NEEDS": '{"a":{"result":"success"}}'},
        {"PLANE_EVIDENCE_CONCLUSION": "passed"},
        {"PLANE_EVIDENCE_CONCLUSION": "", "PLANE_EVIDENCE_NEEDS": '{"a":{"result":"weird"}}'},
        {"PLANE_EVIDENCE_CONCLUSION": "", "PLANE_EVIDENCE_NEEDS": "[]x"},
        {"PLANE_EVIDENCE_CONCLUSION": "", "PLANE_EVIDENCE_NEEDS": "{}"},
        {"PLANE_EVIDENCE_CONCLUSION": ""},
        {"PLANE_EVIDENCE_LABEL": ""},
        {"GITHUB_RUN_ID": "x"},
    ],
)
def test_inputs_validation(changes):
    with pytest.raises(ValueError):
        cli.inputs(env(**changes), "evidence")


class Plane:
    """Fake MCP caller; `fail` maps (tool, action) to an exception."""

    def __init__(self, fail=None, tasks=1):
        self.fail = fail or {}
        self.tasks = tasks
        self.calls = []

    async def __call__(self, name, arguments):
        self.calls.append((name, arguments.get("action")))
        error = self.fail.get((name, arguments.get("action")))
        if error:
            raise error
        if name == "workitem":
            return {"results": [{"id": "w"}] * self.tasks}
        return {}


def test_preflight_names_forbidden():
    plane = Plane({("project", "retrieve"): RuntimeError("HTTP 403 forbidden " + KEY)})
    with pytest.raises(cli.Failure) as caught:
        run(cli.preflight(plane, UUID))
    assert str(caught.value) == "Plane bot cannot read the project (HTTP 403)"
    assert KEY not in str(caught.value)
    with pytest.raises(cli.Failure, match=r"Plane bot sees no tasks in the project"):
        run(cli.preflight(Plane(tasks=0), UUID))
    plane = Plane({("workitem", "list"): RuntimeError("401")})
    with pytest.raises(cli.Failure, match=r"Plane bot cannot list tasks \(HTTP 401\)"):
        run(cli.preflight(plane, UUID))
    plane = Plane({("workitem_comment", "list"): RuntimeError("500")})
    with pytest.raises(cli.Failure, match=r"Plane bot cannot list comments \(HTTP 500\)"):
        run(cli.preflight(plane, UUID))
    ok = Plane()
    run(cli.preflight(ok, UUID))
    assert ok.calls == [("project", "retrieve"), ("workitem", "list"), ("workitem_comment", "list")]


def test_classify_names_status_without_secret():
    plane = Plane({("workitem", "list"): RuntimeError(f"429 too many requests key={KEY}")})
    call = cli.retrying(plane, attempts=0)
    with pytest.raises(RuntimeError) as caught:
        run(call("workitem", {"action": "list"}))
    result = cli.classify(caught.value)
    assert result == "Plane workitem list failed (HTTP 429)"
    assert KEY not in result
    assert cli.classify(ValueError("Referenced Plane task missing: A-1")) == (
        "Referenced Plane task missing: A-1"
    )
    assert cli.classify(KeyError(KEY)) == "Unexpected KeyError"
    assert cli.classify(ExceptionGroup("g", [cli.Failure("fixed text")])) == "fixed text"


def test_retrying_reads_only():
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    results = [RuntimeError("429"), RuntimeError("429"), {"ok": True}]

    async def flaky(name, arguments):
        item = results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    assert run(cli.retrying(flaky, sleep=sleep)("workitem", {"action": "list"})) == {"ok": True}
    assert sleeps == [2, 4]

    calls = []

    async def create(name, arguments):
        calls.append(name)
        raise RuntimeError("429")

    with pytest.raises(RuntimeError):
        run(cli.retrying(create, sleep=sleep)("workitem_comment", {"action": "create"}))
    assert calls == ["workitem_comment"]
    assert sleeps == [2, 4]


def test_hosted_rate_limit_tool_error_is_retried_with_a_fixed_message():
    from types import SimpleNamespace
    from plane_toolchain.connection import decode

    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    outcomes = [
        SimpleNamespace(
            is_error=True,
            content=[SimpleNamespace(type="text", text=f"HTTP 429: slow down key={KEY}")],
            structured_content=None,
        ),
        SimpleNamespace(is_error=False, structured_content={"result": {"ok": True}}),
    ]

    async def hosted(name, arguments):
        return decode(outcomes.pop(0))

    assert run(cli.retrying(hosted, sleep=sleep)("workitem", {"action": "list"})) == {"ok": True}
    assert sleeps == [2]

    async def always(name, arguments):
        return decode(
            SimpleNamespace(
                is_error=True,
                content=[SimpleNamespace(type="text", text=f"HTTP 503: {KEY}")],
                structured_content=None,
            )
        )

    with pytest.raises(Exception) as caught:
        run(cli.retrying(always, sleep=sleep, attempts=1)("workitem", {"action": "list"}))
    message = cli.classify(caught.value)
    assert message == "Plane workitem list failed (HTTP 503)" and KEY not in message


def test_retrying_backoff_retry_after_and_limits():
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    async def always(name, arguments):
        raise RuntimeError("503")

    with pytest.raises(RuntimeError):
        run(cli.retrying(always, sleep=sleep)("project", {"action": "retrieve"}))
    assert sleeps == [2, 4, 8]

    sleeps.clear()
    waits = ["Retry-After: 7", "retry-after=999"]

    async def throttled(name, arguments):
        if waits:
            raise RuntimeError(waits.pop(0) + " 429")

    run(cli.retrying(throttled, sleep=sleep)("workitem", {"action": "list"}))
    assert sleeps == [7, 30]

    from plane_toolchain.connection import RateLimited

    sleeps.clear()
    limits = [RateLimited(5)]

    async def limited(name, arguments):
        if limits:
            raise limits.pop(0)

    run(cli.retrying(limited, sleep=sleep)("workitem", {"action": "list"}))
    assert sleeps == [5]

    async def missing(name, arguments):
        raise RuntimeError("404")

    sleeps.clear()
    with pytest.raises(RuntimeError):
        run(cli.retrying(missing, sleep=sleep)("workitem", {"action": "list"}))
    assert sleeps == []


@pytest.mark.parametrize("error", [httpx2.ConnectError, httpx2.ConnectTimeout])
def test_retrying_connection_errors_on_reads(error):
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    async def down(name, arguments):
        raise error("https://host/secret")

    with pytest.raises(error) as caught:
        run(cli.retrying(down, sleep=sleep)("workitem", {"action": "list"}))
    assert sleeps == [2, 4, 8]
    assert cli.classify(caught.value) == "Plane workitem list failed (connection error)"

    sleeps.clear()
    results = [error("x"), {"ok": True}]

    async def flaky(name, arguments):
        item = results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    assert run(cli.retrying(flaky, sleep=sleep)("project", {"action": "retrieve"})) == {"ok": True}
    assert sleeps == [2]


def test_retrying_connection_error_on_create_is_single_shot():
    sleeps = []
    calls = []

    async def sleep(seconds):
        sleeps.append(seconds)

    async def create(name, arguments):
        calls.append(name)
        raise httpx2.ConnectError("x")

    with pytest.raises(httpx2.ConnectError):
        run(cli.retrying(create, sleep=sleep)("workitem_comment", {"action": "create"}))
    assert (calls, sleeps) == (["workitem_comment"], [])


def test_a_wrapped_connection_error_is_still_retried_on_reads():
    calls = []

    async def call(name, arguments):
        calls.append(arguments)
        if len(calls) == 1:
            raise TransportError("lost") from httpx2.ConnectError("x")
        return {"ok": True}

    async def sleep(_):
        pass

    assert asyncio.run(cli.retrying(call, sleep=sleep)("workitem", {"action": "list"}))
    assert len(calls) == 2


def test_preflight_connection_error_named():
    async def down(name, arguments):
        raise httpx2.ConnectError("x")

    with pytest.raises(cli.Failure, match=r"cannot read the project \(connection error\)"):
        run(cli.preflight(down, "p"))


def test_connected_retries_connection_errors():
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    class Session:
        def __init__(self, fail):
            self.fail = fail

        async def __aenter__(self):
            if self.fail:
                raise ExceptionGroup("g", [httpx2.ConnectTimeout("x")])
            return "raw"

        async def __aexit__(self, *exc):
            return False

    plan = [True, True, False]
    opened = []

    async def use(connect):
        async with cli._connected(connect, sleep=sleep) as raw:
            opened.append(raw)

    run(use(lambda: Session(plan.pop(0))))
    assert (opened, sleeps) == (["raw"], [2, 4])

    sleeps.clear()
    attempts = []

    def always():
        attempts.append(1)
        return Session(True)

    with pytest.raises(cli.Failure) as caught:
        run(use(always))
    assert str(caught.value) == "Plane connection failed (connection error)"
    assert (len(attempts), sleeps) == (4, [2, 4, 8])


def test_retrieve_exhausts_backoff_and_names_tool_action():
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    async def down(name, arguments):
        raise httpx2.ConnectTimeout("timed out")

    with pytest.raises(httpx2.ConnectTimeout) as caught:
        run(cli.retrying(down, sleep=sleep)("project", {"action": "retrieve"}))
    assert sleeps == [2, 4, 8]
    assert cli.classify(caught.value) == "Plane project retrieve failed (connection error)"


def test_connection_error_text_digits_are_not_a_status():
    error = httpx2.ConnectError("Connect call failed ('10.0.0.5', 443)")
    assert cli._status(error) is None
    error.plane_operation = "workitem list"
    assert cli.classify(error) == "Plane workitem list failed (connection error)"

    async def down(name, arguments):
        raise error

    with pytest.raises(cli.Failure) as caught:
        run(cli.preflight(down, "p"))
    assert str(caught.value) == "Plane bot cannot read the project (connection error)"


@pytest.mark.parametrize(
    "text", ["Connect call failed ('10.0.0.5', 443)", "10.0.0.5:443", "host:503"]
)
def test_connection_error_with_status_like_text_is_never_an_http_status(text):
    def error():
        return httpx2.ConnectError(text)

    async def down(name, arguments):
        raise error()

    with pytest.raises(cli.Failure) as caught:
        run(cli.preflight(down, "p"))
    assert str(caught.value) == "Plane bot cannot read the project (connection error)"

    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    def connect():
        raise error()

    async def open_session():
        async with cli._connected(connect, sleep=sleep):
            pass

    with pytest.raises(cli.Failure) as caught:
        run(open_session())
    assert str(caught.value) == "Plane connection failed (connection error)"
    assert sleeps == [2, 4, 8]  # retried, not refused as an HTTP status

    flagged = error()
    flagged.plane_operation = "workitem list"
    assert cli.classify(flagged) == "Plane workitem list failed (connection error)"


def test_github_transport_error_named():
    def boom(request):
        raise httpx2.ConnectError("https://host/secret")

    with pytest.raises(cli.Failure) as caught:
        github(boom).pull(1)
    assert str(caught.value) == "GitHub pull failed (network error)"


REPO = "example/demo"
HEAD = "b" * 40
MERGE = "c" * 40


def pull_request(number=5, body="Plane-Tasks: ENG-1", head=HEAD, **changes):
    pr = {
        "number": number,
        "state": "open",
        "draft": False,
        "merged": False,
        "title": "feat: thing",
        "body": body,
        "html_url": f"https://example.test/{REPO}/pull/{number}",
        "merge_commit_sha": MERGE,
        "user": {"login": "someone"},
        "head": {"sha": head, "ref": "topic", "repo": {"full_name": REPO}},
        "base": {"ref": "main", "repo": {"full_name": REPO}},
    }
    pr.update(changes)
    return pr


class FakeGitHub:
    def __init__(self, pr=None, commit_prs=None, files=()):
        self.pr = pr or pull_request()
        self.commit_prs = [self.pr] if commit_prs is None else commit_prs
        self.file_names = list(files)
        self.statuses = []
        self.calls = []

    def pull(self, number):
        self.calls.append("pull")
        return self.pr

    def pulls_for_commit(self, sha):
        self.calls.append("pulls_for_commit")
        return self.commit_prs

    def files(self, number):
        self.calls.append("files")
        return self.file_names

    def post_status(self, sha, state, description):
        self.calls.append("post_status")
        self.statuses.append((state, description))

    @property
    def states(self):
        return [state for state, _ in self.statuses]


class Server:
    """Stateful fake of the Plane tools the entry point uses."""

    def __init__(self, tasks=("ENG-1",), error=None):
        self.identifier = "ENG"
        self.rows = [{"id": f"w-{name}", "sequence_id": int(name.split("-")[1])} for name in tasks]
        self.comments = []
        self.creates = 0
        self.connects = 0
        self.error = error
        self.calls = []
        self.project_id = UUID

    def connect(self):
        self.connects += 1
        if self.error:
            raise self.error
        return self._session()

    @contextlib.asynccontextmanager
    async def _session(self):
        yield self.call

    async def call(self, name, arguments):
        action = arguments.get("action")
        self.calls.append((name, action))
        if name == "project":
            return {"id": arguments["project_id"], "identifier": self.identifier}
        if name == "workitem" and action == "retrieve_by_identifier":
            for row in self.rows:
                if f"{self.identifier}-{row['sequence_id']}" == arguments["workitem_identifier"]:
                    return {**row, "project": self.project_id}
            raise cli.StatusError(404)
        if name == "workitem":
            assert action == "list" and arguments.get("per_page") == 1, "no directory scan"
            return {"results": self.rows[:1], "next_page_results": False}
        assert name == "workitem_comment"
        # As hosted Plane does: only a retrieve carries the external identity of a comment.
        if action == "create":
            identity = (arguments["external_source"], arguments["external_id"])
            if any((c["external_source"], c["external_id"]) == identity for c in self.comments):
                raise ClientRefused(409)
            self.creates += 1
            self.comments.append(
                {k: v for k, v in arguments.items() if k.startswith(("ext", "co"))}
            )
            number = str(len(self.comments) - 1)
            return {"id": number, "comment_html": arguments["comment_html"]}
        if action == "retrieve":
            return {"id": arguments["comment_id"], **self.comments[int(arguments["comment_id"])]}
        rows = [
            {"id": str(i), "comment_html": c["comment_html"]} for i, c in enumerate(self.comments)
        ]
        return {"results": rows, "next_page_results": False}


def configure(tmp_path, event, mode, **changes):
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event))
    summary = tmp_path / "summary.md"
    values = env(
        GITHUB_EVENT_PATH=str(path),
        GITHUB_STEP_SUMMARY=str(summary),
        GITHUB_SERVER_URL="https://example.test",
        GITHUB_RUN_ID="42",
        GITHUB_RUN_ATTEMPT="1",
        GITHUB_SHA=HEAD,
        **changes,
    )
    return cli.inputs(values, mode), values, summary


def gate_event(action="opened", **extra):
    event = {
        "action": action,
        "number": 5,
        "pull_request": {"updated_at": "2026-01-01T00:00:00Z"},
    }
    event.update(extra)
    return event


def gate(tmp_path, event, github, server, **changes):
    config, values, summary = configure(
        tmp_path, event, "gate", GITHUB_EVENT_NAME="pull_request_target", **changes
    )
    code = run(cli.run_gate(config, github, server.connect, values))
    return code, summary


def test_gate_success_posts_pending_then_success_and_one_comment(tmp_path):
    api, server = FakeGitHub(), Server()
    code, summary = gate(tmp_path, gate_event(), api, server)
    assert (code, api.states, server.creates) == (0, ["pending", "success"], 1)
    assert api.statuses[1][1] == ge.description(api.pr)
    assert server.comments[0]["external_source"] == "demo-github"
    assert "passed" in summary.read_text()


def test_gate_missing_field_posts_failure_with_cause(tmp_path, capsys):
    api, server = FakeGitHub(pr=pull_request(body="no field")), Server()
    code, summary = gate(tmp_path, gate_event(), api, server)
    assert (code, api.states, server.connects) == (1, ["pending", "failure"], 0)
    out = capsys.readouterr().out
    assert "::error title=Plane task references::Missing standalone Plane-Tasks field" in out
    assert "Missing standalone Plane-Tasks field" in summary.read_text()


def test_gate_plane_error_fails_closed(tmp_path):
    api, server = FakeGitHub(), Server(error=RuntimeError("down"))
    code, _ = gate(tmp_path, gate_event(), api, server)
    assert (code, api.states) == (1, ["pending", "failure"])


def test_gate_without_key_posts_failure(tmp_path, capsys):
    api, server = FakeGitHub(), Server()
    code, _ = gate(tmp_path, gate_event(), api, server, PLANE_API_KEY="")
    assert (code, api.states[-1], server.connects) == (1, "failure", 0)
    assert "PLANE_API_KEY unavailable" in capsys.readouterr().out


def test_gate_unknown_task_and_refusals(tmp_path):
    api, server = FakeGitHub(), Server(tasks=())
    code, _ = gate(tmp_path, gate_event(), api, server)
    assert (code, api.states[-1]) == (1, "failure")
    api = FakeGitHub()
    config, values, _ = configure(tmp_path, gate_event(), "gate", GITHUB_EVENT_NAME="pull_request")
    assert run(cli.run_gate(config, api, Server().connect, values)) == 1
    assert api.calls == []
    api = FakeGitHub()
    code, _ = gate(tmp_path, gate_event("labeled"), api, Server())
    assert (code, api.calls) == (0, [])


def test_gate_status_failure_is_named_too(tmp_path, capsys):
    class Broken(FakeGitHub):
        def post_status(self, sha, state, description):
            super().post_status(sha, state, description)
            if state == "success":
                raise cli.Failure("GitHub status failed (HTTP 403)")

    api = Broken()
    code, _ = gate(tmp_path, gate_event(), api, Server())
    assert (code, api.states) == (1, ["pending", "success", "failure"])
    assert "GitHub status failed (HTTP 403)" in capsys.readouterr().out


MAINTENANCE = {
    "PLANE_MAINTENANCE_FIELD": "Plane-Maintenance",
    "PLANE_MAINTENANCE_AUTHOR": "bot",
    "PLANE_MAINTENANCE_TITLE_PREFIX": "chore(deps)",
    "PLANE_MAINTENANCE_BRANCH_PREFIX": "dep/",
    "PLANE_MAINTENANCE_BASE": "main",
    "PLANE_MAINTENANCE_ALLOWED_FILES": "uv.lock",
}


def test_gate_fetches_files_only_for_maintenance_marker(tmp_path):
    changes = MAINTENANCE
    api = FakeGitHub()
    gate(tmp_path, gate_event(), api, Server(), **changes)
    assert "files" not in api.calls
    pr = pull_request(
        body="Plane-Maintenance: dependency-update",
        title="chore(deps): bump",
        user={"login": "bot"},
    )
    pr["head"]["ref"] = "dep/x"
    api, server = FakeGitHub(pr=pr, files=["uv.lock"]), Server()
    code, _ = gate(tmp_path, gate_event(), api, server, **changes)
    assert (code, api.states, server.connects, "files" in api.calls) == (
        0,
        ["pending", "success"],
        0,
        True,
    )
    draft_pr = dict(pr, draft=True)
    draft_api = FakeGitHub(pr=draft_pr, files=["uv.lock"])
    draft_code, _ = gate(tmp_path, gate_event("opened"), draft_api, Server(), **changes)
    assert (draft_code, draft_api.states) == (1, ["pending", "failure"])
    ready_api, ready_server = FakeGitHub(), Server()
    ready_code, _ = gate(tmp_path, gate_event("ready_for_review"), ready_api, ready_server)
    assert (ready_code, ready_api.states, ready_server.creates) == (0, ["pending", "success"], 1)


@pytest.mark.parametrize(
    "event",
    [
        {"action": "edited", "changes": {"title": {"from": "old"}}},
        {"action": "edited", "changes": {"base": {"ref": {"from": "old"}}}},
        {"action": "converted_to_draft"},
    ],
)
def test_a_title_base_or_draft_change_reposts_status_without_a_comment(tmp_path, event):
    api, server = FakeGitHub(), Server()
    code, _ = gate(tmp_path, gate_event(**event), api, server)
    assert (code, api.states, server.creates) == (0, ["pending", "success"], 0)


@pytest.mark.parametrize(
    ("event", "change"),
    [
        ({"action": "edited", "changes": {"title": {"from": "x"}}}, {"title": "feat: not bounded"}),
        (
            {"action": "edited", "changes": {"base": {"ref": {"from": "main"}}}},
            {"base": {"ref": "release", "repo": {"full_name": REPO}}},
        ),
        ({"action": "converted_to_draft"}, {"draft": True}),
    ],
)
def test_a_change_that_ends_the_exemption_replaces_the_success_status(tmp_path, event, change):
    pr = pull_request(
        body="Plane-Maintenance: dependency-update",
        title="chore(deps): bump",
        user={"login": "bot"},
    )
    pr["head"]["ref"] = "dep/x"
    api = FakeGitHub(pr=pr, files=["uv.lock"])
    assert gate(tmp_path, gate_event(), api, Server(), **MAINTENANCE)[0] == 0
    api.pr = {**pr, **change}
    assert gate(tmp_path, gate_event(**event), api, Server(), **MAINTENANCE)[0] == 1
    assert api.states == ["pending", "success", "pending", "failure"]


def test_edited_body_without_field_change_reposts_status_only(tmp_path):
    pr = pull_request(body="Plane-Tasks: ENG-1\n\nnew prose")
    api, server = FakeGitHub(pr=pr), Server()
    event = gate_event("edited", changes={"body": {"from": "Plane-Tasks: ENG-1\n\nold prose"}})
    code, _ = gate(tmp_path, event, api, server)
    assert (code, api.states, server.creates) == (0, ["pending", "success"], 0)
    assert api.statuses[1][1] == ge.description(pr)
    event = gate_event("edited", changes={"body": {"from": "Plane-Tasks: ENG-1"}})
    code, _ = gate(
        tmp_path, event, FakeGitHub(pr=pull_request(body="Plane-Tasks: ENG-1\nmore")), server
    )
    assert server.creates == 0
    event = gate_event("edited", changes={"body": {"from": "Plane-Tasks: ENG-2"}})
    code, _ = gate(tmp_path, event, FakeGitHub(), server)
    assert (code, server.creates) == (0, 1)


def evidence_event(tmp_path, name, **options):
    event = {"pull_request": {"head": {"sha": HEAD, "repo": {"full_name": REPO}}}}
    event["repository"] = {"default_branch": "main"}
    event.update(options)
    return event


def evidence(tmp_path, name, github, server, event=None, **changes):
    config, values, summary = configure(
        tmp_path,
        event or evidence_event(tmp_path, name),
        "evidence",
        GITHUB_EVENT_NAME=name,
        **changes,
    )
    return run(cli.run_evidence(config, github, server.connect, values)), summary


def test_evidence_pull_request_records_comment(tmp_path, capsys):
    api, server = FakeGitHub(), Server()
    code, summary = evidence(tmp_path, "pull_request", api, server)
    assert (code, server.creates) == (0, 1)
    comment = server.comments[0]
    assert comment["external_id"] == f"{REPO}:run:42:1:pr:5:task:w-ENG-1"
    assert "ci: success. Revision: " + HEAD in comment["comment_html"]
    assert "https://example.test/example/demo/actions/runs/42" in comment["comment_html"]
    assert "recorded 1 of 1" in summary.read_text()
    assert "::notice title=Plane evidence::" in capsys.readouterr().out


def test_evidence_skips_pr_without_reference_field(tmp_path, capsys):
    api, server = FakeGitHub(pr=pull_request(body="plain")), Server()
    code, _ = evidence(tmp_path, "pull_request", api, server)
    assert (code, server.connects) == (0, 0)
    assert "::notice" in capsys.readouterr().out
    api = FakeGitHub(commit_prs=[])
    assert evidence(tmp_path, "pull_request", api, server)[0] == 0


def test_evidence_malformed_field_is_a_warning(tmp_path, capsys):
    api = FakeGitHub(pr=pull_request(body="Plane-Tasks: nope"))
    code, summary = evidence(tmp_path, "pull_request", api, Server())
    assert code == 1
    assert "::warning title=Plane evidence::Plane-Tasks requires" in capsys.readouterr().out
    assert "not recorded" in summary.read_text()


@pytest.mark.parametrize(
    "name, event, ref",
    [
        ("pull_request_target", None, ""),
        (
            "pull_request",
            {"pull_request": {"head": {"sha": HEAD, "repo": {"full_name": "other/fork"}}}},
            "",
        ),
        ("pull_request", {"pull_request": {"head": {"sha": HEAD, "repo": None}}}, ""),
        ("push", {"repository": {"default_branch": "main"}}, "refs/heads/feature"),
        ("workflow_dispatch", None, ""),
    ],
)
def test_evidence_refusals(tmp_path, capsys, name, event, ref):
    api, server = FakeGitHub(), Server()
    code, _ = evidence(tmp_path, name, api, server, event=event or {}, GITHUB_REF=ref)
    assert (code, server.connects, api.calls) == (1, 0, [])
    assert "::warning" in capsys.readouterr().out


def test_evidence_without_key_skips_quietly(tmp_path, capsys):
    api, server = FakeGitHub(), Server()
    code, _ = evidence(tmp_path, "pull_request", api, server, PLANE_API_KEY="")
    assert (code, api.calls, server.connects) == (0, [], 0)
    out = capsys.readouterr().out
    assert "::notice title=Plane evidence::Plane evidence skipped: no PLANE_API_KEY" in out


def test_evidence_push_uses_commit_mapping_and_needs(tmp_path):
    other = pull_request(number=6, head="d" * 40, merge_commit_sha="e" * 40)
    merged = pull_request(number=5, head="f" * 40, merge_commit_sha=HEAD)
    api, server = FakeGitHub(commit_prs=[other, merged]), Server()
    needs = '{"ci":{"result":"skipped"},"build":{"result":"success"}}'
    code, _ = evidence(
        tmp_path,
        "push",
        api,
        server,
        event={"repository": {"default_branch": "main"}},
        GITHUB_REF="refs/heads/main",
        PLANE_EVIDENCE_CONCLUSION="",
        PLANE_EVIDENCE_NEEDS=needs,
        PLANE_EVIDENCE_LABEL="build",
    )
    assert (code, server.creates) == (0, 1)
    assert "build: success." in server.comments[0]["comment_html"]
    assert ":pr:5:" in server.comments[0]["external_id"]


def test_evidence_differing_content_is_refused_as_warning(tmp_path, capsys):
    api, server = FakeGitHub(), Server()
    assert evidence(tmp_path, "pull_request", api, server)[0] == 0
    code, _ = evidence(tmp_path, "pull_request", api, server, PLANE_EVIDENCE_CONCLUSION="failure")
    assert (code, server.creates) == (1, 1)
    assert "Existing evidence content differs" in capsys.readouterr().out


def test_evidence_preflight_names_forbidden(tmp_path, capsys):
    class Forbidden(Server):
        async def call(self, name, arguments):
            if name == "project":
                raise RuntimeError("403 forbidden")
            return await super().call(name, arguments)

    code, _ = evidence(tmp_path, "pull_request", FakeGitHub(), Forbidden())
    assert code == 1
    assert "Plane bot cannot read the project (HTTP 403)" in capsys.readouterr().out


def test_annotate_escapes_and_summarise(tmp_path, capsys):
    cli.annotate("warning", "a%b\r\nc")
    assert capsys.readouterr().out == "::warning title=Plane evidence::a%25b%0D%0Ac\n"
    buffer = io.StringIO()
    cli.annotate("error", "x", buffer, title="Plane task references")
    assert buffer.getvalue() == "::error title=Plane task references::x\n"
    summary = tmp_path / "s.md"
    cli.summarise("one\ntwo", {"GITHUB_STEP_SUMMARY": str(summary)})
    cli.summarise("three", {})
    assert summary.read_text() == "one two\n"


def test_evidence_secret_never_printed(tmp_path, capsys):
    leaking = RuntimeError("503 " + KEY)
    cases = [
        lambda: gate(tmp_path, gate_event(), FakeGitHub(pr=pull_request(body="x")), Server()),
        lambda: gate(tmp_path, gate_event(), FakeGitHub(), Server(error=leaking)),
        lambda: evidence(tmp_path, "pull_request", FakeGitHub(), Server(error=leaking)),
        lambda: evidence(tmp_path, "pull_request_target", FakeGitHub(), Server(), event={}),
        lambda: evidence(
            tmp_path, "pull_request", FakeGitHub(pr=pull_request(body="Plane-Tasks: no")), Server()
        ),
    ]
    for case in cases:
        code, summary = case()
        assert code == 1
        text = capsys.readouterr()
        assert KEY not in text.out + text.err + summary.read_text()
        assert summary.read_text()
        summary.unlink()
    assert KEY not in repr(cli.inputs(env(), "gate"))


def test_main_dispatch(monkeypatch, tmp_path, capsys):
    assert cli.main(["bogus"]) == 2
    assert cli.main([]) == 2
    summary = tmp_path / "s.md"
    monkeypatch.setenv("PLANE_COMMENT_SOURCE", "")
    monkeypatch.setenv("PLANE_TASK_SOURCE", "demo")
    monkeypatch.setenv("PLANE_API_KEY", KEY)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert cli.main(["gate"]) == 1
    assert cli.main(["evidence"]) == 1
    out = capsys.readouterr().out
    assert "::error title=Plane task references::PLANE_COMMENT_SOURCE must not be empty" in out
    assert "::warning title=Plane evidence::" in out
    monkeypatch.setenv("GITHUB_REPOSITORY", "not a repo")
    monkeypatch.setenv("PLANE_COMMENT_SOURCE", "x")
    assert cli.main(["gate"]) == 1


def test_main_runs_evidence_skip(monkeypatch, tmp_path):
    for name, value in env(PLANE_API_KEY="").items():
        monkeypatch.setenv(name, value)
    assert cli.main(["evidence"]) == 0


def test_github_unexpected_request_error_named():
    def boom(request):
        raise RuntimeError("Bearer t https://host/secret")

    with pytest.raises(cli.Failure) as caught:
        github(boom).pull(1)
    assert str(caught.value) == "GitHub pull failed (request error)"


def test_classify_never_passes_secret_text():
    cli.inputs(env(GH_TOKEN="ghs_TOKENVALUE"), "gate")  # noqa: S106
    for error in (
        ValueError("bad value " + KEY),
        cli.ToolError("failed " + KEY),
        ValueError("bad ghs_TOKENVALUE"),
    ):
        result = cli.classify(error)
        assert result in {"Unexpected ValueError", "Unexpected ToolError"}
    assert cli.classify(ValueError("fine text")) == "fine text"


def test_connect_failure_is_named(tmp_path, capsys):
    api, server = FakeGitHub(), Server(error=RuntimeError("HTTP 401 " + KEY))
    code, _ = gate(tmp_path, gate_event(), api, server)
    assert (code, api.states[-1]) == (1, "failure")
    out = capsys.readouterr().out
    assert "Plane connection failed (HTTP 401)" in out
    assert KEY not in out
    code, _ = evidence(tmp_path, "pull_request", FakeGitHub(), Server(error=RuntimeError("429")))
    assert code == 1
    assert "::warning title=Plane evidence::Plane connection failed (HTTP 429)" in (
        capsys.readouterr().out
    )


def test_pulls_for_commit_follows_pages_and_bounds():
    def handler(request):
        page = int(request.url.params["page"])
        rows = 100 if page == 1 else 2
        return httpx2.Response(200, json=[{"number": page * 1000 + i} for i in range(rows)])

    assert len(github(handler).pulls_for_commit(SHA)) == 102

    def full(request):
        return httpx2.Response(200, json=[{"number": 1}] * 100)

    with pytest.raises(cli.Failure, match="Commit PR listing incomplete"):
        github(full).pulls_for_commit(SHA)


def test_main_evidence_without_key_skips_before_validation(monkeypatch, capsys):
    for name, value in env(PLANE_API_KEY="", PLANE_EVIDENCE_CONCLUSION="passed").items():
        monkeypatch.setenv(name, value)
    assert cli.main(["evidence"]) == 0
    assert "Plane evidence skipped: no PLANE_API_KEY" in capsys.readouterr().out


def test_preflight_retries_through_resolve_composition():
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    server = Server()
    failures = [httpx2.ConnectError("x"), httpx2.ConnectTimeout("y")]

    async def flaky(name, arguments):
        if name == "project" and failures:
            raise failures.pop(0)
        return await server.call(name, arguments)

    config, _, _ = configure(
        pathlib.Path(tempfile.mkdtemp()), gate_event(), "gate", GITHUB_EVENT_NAME="pull_request"
    )
    assert run(cli._resolve(config, cli.retrying(flaky, sleep=sleep), [])) == []
    assert sleeps == [2, 4]


def resolve_with(server):
    config, _, _ = configure(
        pathlib.Path(tempfile.mkdtemp()), gate_event(), "gate", GITHUB_EVENT_NAME="pull_request"
    )
    seen = []

    async def call(name, arguments):
        seen.append((name, arguments))
        return await server.call(name, arguments)

    return run(cli._resolve(config, call, [])), seen


def test_resolve_looks_each_reference_up_by_identifier_without_a_scan():
    server = Server(tasks=("ENG-1", "ENG-2", "ENG-3") + tuple(f"ENG-{n}" for n in range(10, 300)))
    selected = [(ge.Update({}, "k", "c"), ["ENG-2", "ENG-3"]), (ge.Update({}, "j", "d"), ["ENG-2"])]
    config, _, _ = configure(
        pathlib.Path(tempfile.mkdtemp()), gate_event(), "gate", GITHUB_EVENT_NAME="pull_request"
    )
    result = run(cli._resolve(config, server.call, selected))
    assert [item for item, _, _ in result] == ["w-ENG-2", "w-ENG-3", "w-ENG-2"]
    # Three preflight reads plus one retrieve per distinct reference, however large the project.
    assert server.calls == [
        ("project", "retrieve"),
        ("workitem", "list"),
        ("workitem_comment", "list"),
        ("workitem", "retrieve_by_identifier"),
        ("workitem", "retrieve_by_identifier"),
    ]


def test_resolve_requests_only_gate_fields():
    seen = []
    server = Server()

    async def call(name, arguments):
        seen.append((name, arguments))
        return await server.call(name, arguments)

    config, _, _ = configure(
        pathlib.Path(tempfile.mkdtemp()), gate_event(), "gate", GITHUB_EVENT_NAME="pull_request"
    )
    run(cli._resolve(config, call, [(ge.Update({}, "k", "c"), ["ENG-1"])]))
    lookups = [a for _, a in seen if a["action"] == "retrieve_by_identifier"]
    assert lookups == [
        {
            "action": "retrieve_by_identifier",
            "workitem_identifier": "ENG-1",
            "fields": "id,sequence_id,project",
        }
    ]


def resolve_refs(server, *refs):
    config, _, _ = configure(
        pathlib.Path(tempfile.mkdtemp()), gate_event(), "gate", GITHUB_EVENT_NAME="pull_request"
    )
    return run(cli._resolve(config, server.call, [(ge.Update({}, "k", "c"), list(refs))]))


def test_resolve_fails_closed_on_a_missing_task():
    server = Server()
    with pytest.raises(ValueError, match="Referenced Plane task missing: ENG-9"):
        resolve_refs(server, "ENG-1", "ENG-9")


def test_resolve_fails_closed_on_another_projects_task():
    server = Server()
    server.project_id = "00000000-0000-4000-8000-0000000000ff"
    with pytest.raises(ValueError, match="Referenced Plane task missing: ENG-1"):
        resolve_refs(server, "ENG-1")


def test_resolve_refuses_a_foreign_prefix_without_any_lookup():
    server = Server()
    with pytest.raises(ValueError, match="Referenced Plane task missing: OPS-1"):
        resolve_refs(server, "OPS-1")
    assert ("workitem", "retrieve_by_identifier") not in server.calls


def test_resolve_fails_closed_on_a_mismatched_or_incomplete_lookup():
    for change in ({"sequence_id": 2}, {"id": None}, {"project": None}):
        server = Server()
        original = server.call

        async def call(name, arguments, original=original, change=change):
            result = await original(name, arguments)
            return (
                {**result, **change} if arguments["action"] == "retrieve_by_identifier" else result
            )

        server.call = call
        with pytest.raises(ValueError, match="Referenced Plane task missing: ENG-1"):
            resolve_refs(server, "ENG-1")


def test_resolve_propagates_other_lookup_errors():
    server = Server()
    original = server.call

    async def call(name, arguments):
        if arguments.get("action") == "retrieve_by_identifier":
            raise cli.StatusError(500)
        return await original(name, arguments)

    server.call = call
    with pytest.raises(cli.StatusError):
        resolve_refs(server, "ENG-1")


def test_resolve_refuses_a_project_without_an_identifier():
    server = Server()
    server.identifier = ""
    with pytest.raises(ValueError, match="Plane project has no identifier"):
        resolve_with(server)


def test_gate_resolves_native_identifiers_without_any_task_setup(tmp_path):
    api, server = (
        FakeGitHub(pr=pull_request(body="Plane-Tasks: ENG-1, ENG-12")),
        Server(tasks=("ENG-1", "ENG-12")),
    )
    code, _ = gate(tmp_path, gate_event(), api, server)
    assert code == 0 and api.states[-1] == "success"
    assert {row["external_id"].rsplit(":", 1)[1] for row in server.comments} == {
        "w-ENG-1",
        "w-ENG-12",
    }


def test_gate_fails_a_reference_from_another_project(tmp_path):
    api, server = FakeGitHub(pr=pull_request(body="Plane-Tasks: OPS-1")), Server()
    code, _ = gate(tmp_path, gate_event(), api, server)
    assert code == 1 and api.states[-1] == "failure" and not server.comments


class CreateDown(Server):
    async def call(self, name, arguments):
        if name == "workitem_comment" and arguments.get("action") == "create":
            self.creates += 1
            raise httpx2.ConnectError("Connect call failed ('10.0.0.5', 443)")
        return await super().call(name, arguments)


def test_create_connection_error_is_called_once_via_evidence(tmp_path, capsys):
    server = CreateDown()
    code, _ = evidence(tmp_path, "pull_request", FakeGitHub(), server)
    assert (code, server.creates) == (1, 1)
    assert "Plane workitem comment create failed (connection error)" in capsys.readouterr().out


def test_create_connection_error_is_called_once_via_gate(tmp_path, capsys):
    server = CreateDown()
    code, _ = gate(tmp_path, gate_event(), FakeGitHub(), server)
    assert (code, server.creates) == (1, 1)
    assert "Plane workitem comment create failed (connection error)" in capsys.readouterr().out


@pytest.mark.parametrize(
    "url",
    [
        "http://api.github.com",
        "https://evil.example.com",
        "https://api.github.com.evil.example.com",
        "https://user:pass@api.github.com",
        "https://api.github.com@evil.example.com",
        "https://api.github.com?x=1",
        "https://api.github.com/#frag",
        "https://api.github.com:8443",
        "https://api.github.com\\@evil.example.com",
        "https://ghe.example.com/api/v3",
    ],
)
def test_github_api_url_is_refused_before_the_token_can_be_sent(url):
    with pytest.raises(ValueError, match="GITHUB_API_URL"):
        cli.inputs(env(GITHUB_API_URL=url), "evidence")


@pytest.mark.parametrize("url", ["", "https://api.github.com", "https://api.github.com/"])
def test_github_api_url_default_and_public_host_are_accepted(url):
    assert cli.inputs(env(GITHUB_API_URL=url), "evidence").api_url.startswith(
        "https://api.github.com"
    )


def test_enterprise_host_input_allows_only_that_host():
    ghe = {"PLANE_GITHUB_ENTERPRISE_HOST": "ghe.example.com:8443"}
    url = "https://ghe.example.com:8443/api/v3"
    assert cli.inputs(env(GITHUB_API_URL=url, **ghe), "gate").api_url == url
    for other in ("https://ghe.example.com/api/v3", "https://evil.example.com:8443/api/v3"):
        with pytest.raises(ValueError, match="GITHUB_API_URL"):
            cli.inputs(env(GITHUB_API_URL=other, **ghe), "gate")


BEFORE = "d" * 40


def commit(sha, message="feat: thing\n\nPlane-Tasks: ENG-1"):
    return {
        "sha": sha,
        "html_url": f"https://example.test/{REPO}/commit/{sha}",
        "commit": {"message": message},
    }


class CommitGitHub(FakeGitHub):
    def __init__(self, commits=()):
        super().__init__()
        self.commits = list(commits)

    def commit(self, sha):
        self.calls.append(("commit", sha))
        return self.commits[0]

    def compare(self, base, head):
        self.calls.append(("compare", base, head))
        return self.commits


def push_event(before=BEFORE, after=HEAD):
    return {"before": before, "after": after, "repository": {"default_branch": "main"}}


def commits(tmp_path, github, server, event=None, **changes):
    changes.setdefault("GITHUB_EVENT_NAME", "push")
    changes.setdefault("GITHUB_REF", "refs/heads/main")
    config, values, summary = configure(tmp_path, event or push_event(), "commits", **changes)
    return run(cli.run_commits(config, github, server.connect, values)), summary


def test_commits_records_one_comment_per_commit_and_task(tmp_path, capsys):
    api = CommitGitHub([commit(HEAD), commit(MERGE, "docs: tidy"), commit("e" * 40)])
    server = Server()
    code, summary = commits(tmp_path, api, server)
    assert (code, server.creates) == (0, 2)
    assert api.calls == [("compare", BEFORE, HEAD)]
    assert server.comments[0]["external_id"] == f"{REPO}:commit:{HEAD}:task:w-ENG-1"
    assert f"Commit {HEAD[:7]} reached main: feat: thing" in server.comments[0]["comment_html"]
    assert "checked 3 commits, recorded 2 of 2" in summary.read_text()
    assert "::notice title=Plane commits::" in capsys.readouterr().out


def test_commits_replay_is_a_noop(tmp_path):
    api, server = CommitGitHub([commit(HEAD)]), Server()
    assert commits(tmp_path, api, server)[0] == 0
    assert commits(tmp_path, api, server)[0] == 0
    assert server.creates == 1


def test_commits_new_branch_reads_only_the_head_commit(tmp_path):
    api, server = CommitGitHub([commit(HEAD)]), Server()
    code, _ = commits(tmp_path, api, server, event=push_event(before=cli.NO_COMMIT))
    assert (code, server.creates, api.calls) == (0, 1, [("commit", HEAD)])


def test_commits_deleted_branch_is_skipped(tmp_path):
    api, server = CommitGitHub(), Server()
    code, _ = commits(tmp_path, api, server, event=push_event(after=cli.NO_COMMIT))
    assert (code, api.calls, server.connects) == (0, [], 0)


def test_commits_without_references_never_connects(tmp_path):
    api, server = CommitGitHub([commit(HEAD, "chore: nothing")]), Server()
    assert commits(tmp_path, api, server)[0] == 0
    assert server.connects == 0


def test_commits_html_in_subject_is_escaped(tmp_path):
    message = "fix: <script>alert(1)</script>\n\nPlane-Tasks: ENG-1"
    api, server = CommitGitHub([commit(HEAD, message)]), Server()
    commits(tmp_path, api, server)
    html = server.comments[0]["comment_html"]
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_commits_malformed_field_skips_that_commit_only(tmp_path, capsys):
    api = CommitGitHub([commit(HEAD, "x\n\nPlane-Tasks: nope"), commit(MERGE)])
    server = Server()
    code, summary = commits(tmp_path, api, server)
    assert (code, server.creates) == (1, 1)
    assert f"::warning title=Plane commits::{HEAD[:7]}: Plane-Tasks requires" in (
        capsys.readouterr().out
    )
    assert "skipped commits" in summary.read_text()


def test_commits_unknown_task_writes_nothing(tmp_path, capsys):
    api = CommitGitHub([commit(HEAD), commit(MERGE, "x\n\nPlane-Tasks: ENG-9")])
    server = Server()
    code, _ = commits(tmp_path, api, server)
    assert (code, server.creates) == (1, 0)
    assert "Referenced Plane task missing: ENG-9" in capsys.readouterr().out


@pytest.mark.parametrize(
    "changes",
    [
        {"GITHUB_EVENT_NAME": "pull_request"},
        {"GITHUB_EVENT_NAME": "pull_request_target"},
        {"GITHUB_REF": "refs/heads/feature"},
    ],
)
def test_commits_refusals(tmp_path, capsys, changes):
    api, server = CommitGitHub([commit(HEAD)]), Server()
    code, _ = commits(tmp_path, api, server, **changes)
    assert (code, server.connects, api.calls) == (1, 0, [])
    assert "::warning title=Plane commits::" in capsys.readouterr().out


def test_commits_without_key_skips_quietly(tmp_path, capsys):
    api, server = CommitGitHub([commit(HEAD)]), Server()
    code, _ = commits(tmp_path, api, server, PLANE_API_KEY="")
    assert (code, api.calls, server.connects) == (0, [], 0)
    assert "Plane commits skipped: no PLANE_API_KEY" in capsys.readouterr().out


def test_compare_paginates_and_bounds():
    def handler(total):
        def respond(request):
            page = int(request.url.params["page"])
            rows = [{"sha": f"{page}"}] * (100 if page < 3 else 50)
            return httpx2.Response(200, json={"total_commits": total, "commits": rows})

        return respond

    assert len(github(handler(250)).compare(BEFORE, HEAD)) == 250
    with pytest.raises(cli.Failure, match="Commit listing incomplete"):
        github(handler(900)).compare(BEFORE, HEAD)
    with pytest.raises(cli.Failure, match="Invalid commit SHA"):
        github(handler(1)).compare("main", HEAD)


def test_commit_path():
    seen = []
    api = github(lambda request: httpx2.Response(200, json={"sha": HEAD}), seen)
    assert api.commit(HEAD) == {"sha": HEAD}
    assert seen[0].url.path == f"/repos/example/demo/commits/{HEAD}"


@pytest.mark.parametrize(
    "message",
    [
        'Plane MCP tool failed; remote outcome must be checked. Plane said: "Acme 503 rollout"',
        'Unexpected MCP result. Plane said: "Acme 503 rollout retry-after: 9"',
        "Plane MCP request failed; remote outcome must be checked. Cause: MCPError: Acme 503",
    ],
)
def test_ci_output_leaves_out_the_hosted_reason(message):
    error = ToolError(message)
    shown = cli.classify(error)
    assert shown == message.split(". Plane said:")[0].split(". Cause:")[0]
    assert cli._status(error) is None and cli._retry_after(error) is None
