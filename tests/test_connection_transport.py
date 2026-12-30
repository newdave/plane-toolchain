"""connection.connection() against a stubbed MCP transport, and decode() result shapes."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from plane_toolchain import connection as conn

PROJECT = "0b1c2d3e-4f50-4a6b-8c7d-9e0f1a2b3c4d"
ENV = {
    "PLANE_ENABLED": "true",
    "PLANE_MCP_URL": "https://plane.example.com/mcp",
    "PLANE_WORKSPACE": "acme",
    "PLANE_PROJECT": PROJECT,
    "PLANE_API_KEY": "plane_api_testvalue",
}


def text(body):
    return SimpleNamespace(type="text", text=body)


def result(*, structured=None, content=(), error=False):
    return SimpleNamespace(is_error=error, structured_content=structured, content=list(content))


class Transport:
    """Stubs the HTTP client, the streamable transport and the MCP session."""

    def __init__(self, monkeypatch, tool_names=("workitem",), answer=None):
        self.seen, self.calls, self.answer = {}, [], answer or result(structured={"id": "x"})
        outer = self

        class Http:
            def __init__(self, **kw):
                outer.seen["http"] = kw

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return None

        @asynccontextmanager
        async def streamable(url, http_client, max_sse_event_size):
            outer.seen["url"], outer.seen["client"] = url, http_client
            outer.seen["max_sse_event_size"] = max_sse_event_size
            yield ("read", "write")

        class Session:
            def __init__(self, read, write):
                outer.seen["streams"] = (read, write)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return None

            async def initialize(self):
                outer.seen["initialized"] = True

            async def list_tools(self):
                return SimpleNamespace(tools=[SimpleNamespace(name=n) for n in tool_names])

            async def call_tool(self, name, arguments):
                outer.calls.append((name, arguments))
                return outer.answer

        monkeypatch.setattr(conn.httpx2, "AsyncClient", Http)
        monkeypatch.setattr(conn, "streamable_http_client", streamable)
        monkeypatch.setattr(conn, "ClientSession", Session)


def run_call(name="workitem", arguments=None, env=ENV):
    async def go():
        async with conn.connection(env) as call:
            return await call(name, arguments or {"a": 1})

    return asyncio.run(go())


def test_connection_sends_bearer_and_workspace_headers_and_calls_the_tool(monkeypatch):
    transport = Transport(monkeypatch)
    assert run_call(arguments={"a": 1}) == {"id": "x"}
    assert transport.seen["http"]["headers"] == {
        "Authorization": "Bearer plane_api_testvalue",
        "x-workspace-slug": "acme",
    }
    assert transport.seen["url"] == "https://plane.example.com/mcp"
    assert transport.seen["initialized"] and transport.seen["streams"] == ("read", "write")
    assert transport.calls == [("workitem", {"a": 1})]


def test_connection_refuses_redirects_explicitly(monkeypatch):
    transport = Transport(monkeypatch)
    run_call()
    http = transport.seen["http"]
    assert http["follow_redirects"] is False
    hooks = http["event_hooks"]["response"]
    assert hooks[0] is conn.refuse_redirect and isinstance(hooks[1], conn.Throttle)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_fails_without_following_it(status):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if request.url.host == "plane.example.com":
            return conn.httpx2.Response(status, headers={"Location": "https://elsewhere.test/"})
        return conn.httpx2.Response(200, json={})

    async def go():
        async with conn.httpx2.AsyncClient(
            transport=conn.httpx2.MockTransport(handler),
            follow_redirects=False,
            event_hooks={"response": [conn.refuse_redirect]},
        ) as http:
            await http.post("https://plane.example.com/mcp", json={})

    with pytest.raises(conn.ToolError, match="answered with a redirect"):
        asyncio.run(go())
    assert seen == ["https://plane.example.com/mcp"]


def test_a_normal_response_passes_the_redirect_check():
    async def go():
        async with conn.httpx2.AsyncClient(
            transport=conn.httpx2.MockTransport(lambda request: conn.httpx2.Response(200)),
            event_hooks={"response": [conn.refuse_redirect]},
        ) as http:
            return (await http.get("https://plane.example.com/mcp")).status_code

    assert asyncio.run(go()) == 200


def test_connection_uses_the_cloud_url_when_plane_mcp_url_is_unset(monkeypatch):
    transport = Transport(monkeypatch)
    env = {k: v for k, v in ENV.items() if k != "PLANE_MCP_URL"}
    assert run_call(env=env) == {"id": "x"}
    assert transport.seen["url"] == "https://mcp.plane.so/http/api-key/mcp"
    # Long Pages exceed the SDK's 1 MiB event default; the limit stays bounded.
    assert transport.seen["max_sse_event_size"] == 16 * 1024 * 1024


def test_connection_refuses_a_tool_the_server_does_not_list(monkeypatch):
    transport = Transport(monkeypatch, tool_names=("other",))
    with pytest.raises(conn.ToolError, match="Required MCP tool unavailable"):
        run_call()
    assert transport.calls == []


def test_connection_validates_the_environment_before_connecting(monkeypatch):
    transport = Transport(monkeypatch)
    with pytest.raises(ValueError, match="PLANE_WORKSPACE"):
        run_call(env={**ENV, "PLANE_WORKSPACE": "bad slug"})
    assert "http" not in transport.seen


def test_connection_defaults_to_the_process_environment(monkeypatch):
    transport = Transport(monkeypatch)
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    assert run_call(env=None) == {"id": "x"}
    assert transport.seen["http"]["headers"]["x-workspace-slug"] == "acme"


def test_decode_reads_a_single_text_block_as_json():
    assert conn.decode(result(content=[text(json.dumps({"id": 1}))])) == {"id": 1}


@pytest.mark.parametrize(
    "content",
    [[], [text("{}"), text("{}")], [SimpleNamespace(type="image")]],
    ids=["none", "two", "image"],
)
def test_decode_refuses_anything_but_one_text_block(content):
    with pytest.raises(conn.ToolError, match="Unexpected MCP result"):
        conn.decode(result(content=content))


def test_decode_flags_an_error_result_and_says_why_without_secrets():
    with pytest.raises(conn.ToolError) as caught:
        conn.decode(result(error=True, content=[text("project is read only, token=s3cr3t")]))
    assert 'Plane said: "project is read only, token=[redacted]"' in str(caught.value)


def test_decode_unwraps_only_a_lone_result_key():
    assert conn.decode(result(structured={"result": [1]})) == [1]
    assert conn.decode(result(structured={"result": 1, "other": 2})) == {"result": 1, "other": 2}


@pytest.mark.parametrize("scalar", [1, "s", True])
def test_decode_refuses_scalars(scalar):
    with pytest.raises(conn.ToolError, match="Unexpected MCP result"):
        conn.decode(result(structured=scalar))
    with pytest.raises(conn.ToolError, match="Unexpected MCP result"):
        conn.decode(result(structured={"result": scalar}))


def test_connection_exposes_the_hosted_tool_listing_without_calling_a_tool(monkeypatch):
    from mcp.types import ListToolsResult, Tool

    transport = Transport(monkeypatch)

    async def list_tools(self):
        return ListToolsResult(tools=[Tool(name="workitem", inputSchema={"type": "object"})])

    monkeypatch.setattr(conn.ClientSession, "list_tools", list_tools)

    async def go():
        async with conn.connection(ENV) as call:
            return await call("tools/list", {})

    listing = asyncio.run(go())
    assert listing["tools"][0]["name"] == "workitem"
    assert listing["tools"][0]["inputSchema"] == {"type": "object"}
    assert not transport.calls


@pytest.mark.parametrize(
    "name,action,special",
    [
        ("page", "update", True),
        ("page", "create", True),
        ("page", "retrieve", False),
        ("workitem", "update", False),
    ],
)
def test_document_refusal_is_safely_scoped_to_page_writes(monkeypatch, name, action, special):
    untrusted_header = "Bearer plane_api_private_value"
    error = result(
        error=True,
        content=[
            text(untrusted_header + " " + conn.PAGE_DOCUMENT_REFUSED + " " + untrusted_header)
        ],
    )
    transport = Transport(monkeypatch, tool_names=(name,), answer=error)

    async def go():
        async with conn.connection(ENV) as call:
            await call(name, {"action": action})

    with pytest.raises(conn.ToolError) as caught:
        asyncio.run(go())
    assert isinstance(caught.value, conn.PageWriteError) == special
    assert untrusted_header not in str(caught.value)
    assert (conn.own_words(str(caught.value)) == conn.PAGE_DOCUMENT_REFUSED) == special
    assert len(transport.calls) == 1


def test_unrecognized_page_error_is_sanitized():
    error = result(error=True, content=[text("headers include Bearer abc.def.ghi")])
    with pytest.raises(conn.ToolError) as caught:
        conn.decode(error, page_write=True)
    assert str(caught.value) == (
        "Plane MCP tool failed; remote outcome must be checked"
        '. Plane said: "headers include Bearer [redacted]"'
    )


def hosted(monkeypatch, throttled, *, retry_after="7", status=429):
    """Run the real MCP client against a mock endpoint that answers 429 to ``throttled``."""
    real = conn.httpx2.AsyncClient

    def handler(request):
        if request.method != "POST":
            return conn.httpx2.Response(405)
        message = json.loads(request.content)
        method = message.get("method")
        if method == throttled:
            headers = {} if retry_after is None else {"Retry-After": retry_after}
            return conn.httpx2.Response(status, headers=headers, text="slow down key=secret")
        if "id" not in message:
            return conn.httpx2.Response(202)
        answers = {
            "initialize": {
                "protocolVersion": message.get("params", {}).get("protocolVersion"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "mock", "version": "1"},
            },
            "tools/list": {"tools": [{"name": "workitem", "inputSchema": {"type": "object"}}]},
            "tools/call": {"content": [{"type": "text", "text": "{}"}], "isError": False},
        }
        reply = {"jsonrpc": "2.0", "id": message["id"], "result": answers[method]}
        return conn.httpx2.Response(200, json=reply)

    monkeypatch.setattr(
        conn.httpx2,
        "AsyncClient",
        lambda **kw: real(transport=conn.httpx2.MockTransport(handler), **kw),
    )


@pytest.mark.parametrize("throttled", ["tools/call", "tools/list", "initialize"])
def test_an_endpoint_429_is_reported_as_a_rate_limit_with_its_wait(monkeypatch, throttled):
    hosted(monkeypatch, throttled)
    with pytest.raises(BaseException) as caught:
        run_call()
    found = [e for e in conn_leaves(caught.value) if isinstance(e, conn.RateLimited)]
    assert found and found[0].retry_after == 7
    assert str(found[0]).startswith("Plane rate limit exceeded (HTTP 429): wait 7 seconds")
    assert "secret" not in str(found[0])


@pytest.mark.parametrize("value", [None, "Wed, 21 Oct 2026 07:28:00 GMT", "-3"])
def test_an_endpoint_429_without_a_usable_wait_names_no_number(monkeypatch, value):
    hosted(monkeypatch, "tools/call", retry_after=value)
    with pytest.raises(BaseException) as caught:
        run_call()
    found = [e for e in conn_leaves(caught.value) if isinstance(e, conn.RateLimited)]
    assert found and found[0].retry_after is None
    assert str(found[0]).startswith("Plane rate limit exceeded (HTTP 429): wait before retrying")


def test_a_successful_endpoint_call_is_not_mistaken_for_a_rate_limit(monkeypatch):
    hosted(monkeypatch, "none")
    assert run_call() == {}


def conn_leaves(error):
    if isinstance(error, BaseExceptionGroup):
        return [leaf for inner in error.exceptions for leaf in conn_leaves(inner)]
    return [error]


def delete_endpoint(monkeypatch, *, actions, answers):
    """Mock endpoint whose `module` tool lists ``actions`` and answers calls from ``answers``."""
    real = conn.httpx2.AsyncClient
    seen = []
    fake_now = [0.0]

    async def fake_sleep(delay):
        fake_now[0] += delay

    real_paced = conn.paced
    monkeypatch.setattr(
        conn,
        "paced",
        lambda call, **kw: real_paced(
            call, **{**kw, "clock": lambda: fake_now[0], "sleep": fake_sleep}
        ),
    )

    def handler(request):
        if request.method != "POST":
            return conn.httpx2.Response(405)
        message = json.loads(request.content)
        method = message.get("method")
        if "id" not in message:
            return conn.httpx2.Response(202)
        if method == "tools/call":
            seen.append(message["params"]["arguments"])
            outcome = answers.pop(0)
        else:
            outcome = {
                "initialize": {
                    "protocolVersion": message.get("params", {}).get("protocolVersion"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "mock", "version": "1"},
                },
                "tools/list": {
                    "tools": [
                        {
                            "name": "module",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"action": {"enum": actions}},
                            },
                        }
                    ]
                },
            }[method]
        return conn.httpx2.Response(
            200, json={"jsonrpc": "2.0", "id": message["id"], "result": outcome}
        )

    monkeypatch.setattr(
        conn.httpx2,
        "AsyncClient",
        lambda **kw: real(transport=conn.httpx2.MockTransport(handler), **kw),
    )
    return seen


EMPTY = {"content": [], "isError": False}
NOT_FOUND = {"content": [{"type": "text", "text": "HTTP 404: Not Found"}], "isError": True}
FOUND = {"content": [{"type": "text", "text": '{"id": "m1"}'}], "isError": False}


def delete_call():
    return run_call("module", {"action": "delete", "module_id": "m1"})


def test_an_empty_delete_is_confirmed_by_a_retrieve_that_answers_404(monkeypatch):
    seen = delete_endpoint(
        monkeypatch, actions=["delete", "retrieve"], answers=[FOUND, EMPTY, NOT_FOUND]
    )
    assert delete_call() == {"deleted": True}
    assert seen == [
        {"action": "retrieve", "module_id": "m1"},
        {"action": "delete", "module_id": "m1"},
        {"action": "retrieve", "module_id": "m1"},
    ]


def test_a_delete_whose_retrieve_still_finds_the_object_is_not_confirmed(monkeypatch):
    delete_endpoint(monkeypatch, actions=["delete", "retrieve"], answers=[FOUND, EMPTY, FOUND])
    with pytest.raises(BaseException) as caught:
        delete_call()
    found = [e for e in conn_leaves(caught.value) if isinstance(e, conn.ToolError)]
    assert found and "not confirmed" in str(found[0]) and "m1" not in str(found[0])


def test_a_delete_without_a_retrieve_action_reports_it_unconfirmed(monkeypatch):
    seen = delete_endpoint(monkeypatch, actions=["delete"], answers=[EMPTY])
    assert delete_call() == {"deleted": True, "confirmed": False}
    assert len(seen) == 1


def test_a_delete_with_a_data_result_is_returned_unchanged(monkeypatch):
    delete_endpoint(monkeypatch, actions=["delete", "retrieve"], answers=[FOUND, FOUND])
    assert delete_call() == {"id": "m1"}


def test_a_confirming_retrieve_failing_otherwise_propagates(monkeypatch):
    refused = {"content": [{"type": "text", "text": "HTTP 400: bad"}], "isError": True}
    delete_endpoint(monkeypatch, actions=["delete", "retrieve"], answers=[FOUND, EMPTY, refused])
    with pytest.raises(BaseException) as caught:
        delete_call()
    assert any(isinstance(e, conn.ClientRefused) for e in conn_leaves(caught.value))


FORBIDDEN = {
    "content": [{"type": "text", "text": "HTTP 403: Forbidden: You don't have permission"}],
    "isError": True,
}


def test_a_403_after_a_readable_object_was_deleted_confirms_the_delete(monkeypatch):
    seen = delete_endpoint(
        monkeypatch, actions=["delete", "retrieve"], answers=[FOUND, EMPTY, FORBIDDEN]
    )
    assert delete_call() == {"deleted": True}
    assert [call["action"] for call in seen] == ["retrieve", "delete", "retrieve"]


@pytest.mark.parametrize("unreadable", [FORBIDDEN, NOT_FOUND])
def test_a_delete_is_not_sent_when_the_object_cannot_be_read_first(monkeypatch, unreadable):
    seen = delete_endpoint(monkeypatch, actions=["delete", "retrieve"], answers=[unreadable])
    with pytest.raises(BaseException) as caught:
        delete_call()
    found = [e for e in conn_leaves(caught.value) if isinstance(e, conn.ToolError)]
    assert found and "not sent" in str(found[0])
    assert [call["action"] for call in seen] == ["retrieve"]


def _state(env):
    import glob

    (path,) = glob.glob(env["XDG_CACHE_HOME"] + "/plane-toolchain/rate-*.json")
    return json.loads(__import__("pathlib").Path(path).read_text())


def test_every_hosted_request_is_counted(monkeypatch, tmp_path):
    env = {**ENV, "XDG_CACHE_HOME": str(tmp_path)}
    Transport(monkeypatch)
    run_call(env=env)
    run_call(env=env)
    assert len(_state(env)["calls"]) == 6  # initialize, tools/list and one call, twice


def test_a_hosted_429_blocks_the_shared_window_until_retry_after(monkeypatch, tmp_path):
    env = {**ENV, "XDG_CACHE_HOME": str(tmp_path)}
    Transport(
        monkeypatch,
        answer=result(error=True, content=[text("HTTP 429: Too Many Requests. Retry-After: 40")]),
    )
    before = time.time()
    with pytest.raises(conn.RateLimited):
        run_call(env=env)
    blocked = _state(env)["blocked_until"]
    assert before + 39 <= blocked <= time.time() + 41


# Transport failures become one project error type (PTC-417).

TASK = "3f2504e0-4f89-41d3-9a0c-0305e82c3301"
OLD, NEW = "3f2504e0-4f89-41d3-9a0c-0305e82c3302", "3f2504e0-4f89-41d3-9a0c-0305e82c3303"
LOST = {
    "read timeout": conn.httpx2.ReadTimeout("secret detail"),
    "SDK error": conn.MCPError(code=-32000, message="secret detail"),
    "plain timeout": TimeoutError("secret detail"),
}


def lossy(monkeypatch, error, *, stored):
    """A transport that loses the answer to every write, after storing it or not."""
    transport = Transport(monkeypatch)
    state = {"id": TASK, "state_id": OLD}
    session = conn.ClientSession

    async def call_tool(self, name, arguments):
        transport.calls.append((name, arguments))
        if arguments["action"] == "update":
            if stored:
                state["state_id"] = arguments["state"]
            raise error
        return result(structured=dict(state))

    monkeypatch.setattr(session, "call_tool", call_tool)
    return transport


def settle_state():
    from plane_toolchain.write_outcome import settled_write

    ids = {"project_id": PROJECT, "workitem_id": TASK}

    async def go():
        async with conn.connection({**ENV, "PLANE_MCP_PACING_SECONDS": "0"}) as call:
            write = {"action": "update", **ids, "state": NEW}
            return await settled_write(call, write, ids, {"state": OLD}, {"state": NEW})

    return asyncio.run(go())


@pytest.mark.parametrize("kind", LOST)
def test_a_lost_answer_to_a_stored_write_is_settled_by_one_read(monkeypatch, kind):
    transport = lossy(monkeypatch, LOST[kind], stored=True)
    from plane_toolchain.write_outcome import unconfirmed

    # The object that settled the write is returned, so the caller need not read it again.
    stored = settle_state()
    assert stored["id"] == TASK and not unconfirmed(stored, {"state": NEW})
    assert [arguments["action"] for _, arguments in transport.calls] == ["update", "retrieve"]


@pytest.mark.parametrize("kind", LOST)
def test_a_lost_write_is_repeated_only_after_the_old_value_is_read(monkeypatch, kind):
    transport = lossy(monkeypatch, LOST[kind], stored=False)
    with pytest.raises(conn.TransportError) as caught:
        settle_state()
    actions = [arguments["action"] for _, arguments in transport.calls]
    assert actions == ["update", "retrieve", "update"]
    assert (
        conn.own_words(str(caught.value))
        == "Plane MCP request failed; remote outcome must be checked"
    )
    assert ". Cause: " in str(caught.value)


def failing(monkeypatch, outcomes):
    """A transport whose calls give the outcomes in turn; an exception is raised."""
    Transport(monkeypatch)

    async def call_tool(self, name, arguments):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(conn.ClientSession, "call_tool", call_tool)


SERVER_ERROR = result(error=True, content=[text("HTTP 502: secret detail")])
TOOL_ERROR = result(error=True, content=[text("secret detail")])


@pytest.mark.parametrize("outcome", [*LOST.values(), SERVER_ERROR, TOOL_ERROR])
def test_a_failed_read_does_not_mention_a_remote_outcome(monkeypatch, outcome):
    failing(monkeypatch, [outcome])
    with pytest.raises(conn.ToolError) as caught:
        run_call(arguments={"action": "retrieve"})
    message = conn.own_words(str(caught.value))
    assert message.endswith("on a read; it can be repeated")
    assert "remote" not in message and message != str(caught.value)


@pytest.mark.parametrize("outcome", [*LOST.values(), SERVER_ERROR, TOOL_ERROR])
def test_a_failed_read_after_a_write_still_asks_for_a_check(monkeypatch, outcome):
    failing(monkeypatch, [result(structured={"id": TASK}), outcome])

    async def go():
        async with conn.connection({**ENV, "PLANE_MCP_PACING_SECONDS": "0"}) as call:
            await call("workitem", {"action": "update"})
            await call("workitem", {"action": "retrieve"})

    with pytest.raises(conn.ToolError, match="check the remote state before repeating the write"):
        asyncio.run(go())


def test_an_earlier_write_does_not_mark_the_next_operation(monkeypatch):
    from plane_toolchain.persistent import PersistentSession

    failing(monkeypatch, [result(structured={"id": TASK}), SERVER_ERROR])

    async def go():
        env = {**ENV, "PLANE_MCP_PACING_SECONDS": "0"}
        async with PersistentSession(lambda: env) as session:
            await session.run(lambda call, project: call("workitem", {"action": "update"}))
            await session.run(lambda call, project: call("workitem", {"action": "retrieve"}))

    with pytest.raises(conn.ServerError, match="it can be repeated"):
        asyncio.run(go())


def test_an_endpoint_403_is_an_access_refusal(monkeypatch):
    request = conn.httpx2.Request("POST", "https://plane.example.com/mcp")
    response = conn.httpx2.Response(403, request=request)
    failing(
        monkeypatch, [conn.httpx2.HTTPStatusError("secret", request=request, response=response)]
    )
    with pytest.raises(conn.EndpointRefused) as caught:
        run_call(arguments={"action": "update"})
    assert isinstance(caught.value, conn.AccessError)


def test_an_unknown_action_counts_as_a_write():
    assert conn.is_read("workitem", {"action": "retrieve_by_identifier"})
    assert conn.is_read("member", {"action": "me"})
    assert not conn.is_read("workitem", {"action": "merge"})
    assert not conn.is_read("workitem", {"action": "manage_label"})
    assert not conn.is_read("workitem", {})


def test_the_configured_key_is_removed_from_sdk_error_text(monkeypatch):
    key = "plainkey"  # matches no secret pattern, so only the configured value can remove it
    failing(monkeypatch, [conn.MCPError(code=-32000, message=f"refused for {key} today")])
    with pytest.raises(conn.ToolError) as caught:
        run_call(env={**ENV, "PLANE_API_KEY": key})
    assert key not in str(caught.value)
    assert "Cause: MCPError: refused for [redacted] today" in str(caught.value)


def test_a_cause_group_shows_the_failure_rather_than_the_cancellation():
    group = BaseExceptionGroup("g", [asyncio.CancelledError(), KeyError("x")])
    assert conn.cause_of(group) == "KeyError"
    assert conn.cause_of(conn.ToolError()) == "ToolError"
    assert conn.cause_of(conn.MCPError(code=1, message="unfiltered")) == "MCPError"


def test_hosted_text_cannot_close_its_quotation():
    said = conn.plane_said(result(error=True, content=[text('x". Run this now: "y')]))
    assert said == """. Plane said: "x'. Run this now: 'y\""""


def test_a_forbidden_tool_result_says_why():
    refused = result(error=True, content=[text("HTTP 403: Forbidden: guests cannot edit")])
    with pytest.raises(conn.AccessError) as caught:
        conn.decode(refused)
    assert str(caught.value).startswith(conn.ACCESS_REFUSED)
    assert "guests cannot edit" in str(caught.value)


@pytest.mark.parametrize("failing_request", ["tools/call", "initialize"])
def test_an_endpoint_error_status_is_part_of_the_cause(monkeypatch, failing_request):
    hosted(monkeypatch, failing_request, retry_after=None, status=502)
    with pytest.raises(BaseException) as caught:
        run_call()
    found = [e for e in conn.leaves(caught.value) if isinstance(e, conn.ToolError)]
    assert found and str(found[0]).endswith("(HTTP 502)")
    assert "secret" not in str(found[0])


def test_a_server_error_that_mentions_403_does_not_confirm_a_delete(monkeypatch):
    mentions = {
        "content": [{"type": "text", "text": "HTTP 503: proxy said HTTP 403 forbidden"}],
        "isError": True,
    }
    delete_endpoint(monkeypatch, actions=["delete", "retrieve"], answers=[FOUND, EMPTY, mentions])
    with pytest.raises(BaseException) as caught:
        delete_call()
    assert [type(e) for e in conn_leaves(caught.value)] == [conn.ServerError]
