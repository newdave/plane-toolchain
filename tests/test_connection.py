"""Contracts for hosted MCP's union wrapper and pacing."""

import asyncio
from types import SimpleNamespace

import pytest
from plane_toolchain.connection import (
    ACCESS_REFUSED,
    AccessError,
    PageWriteError,
    RateLimited,
    ServerError,
    ToolError,
    decode,
    PACING_VARIABLE,
    pacing_interval,
    paced,
)


def test_pacing_serialises_calls_and_does_not_retry_uncertain_writes():
    now = [0.0]
    starts = []

    async def sleep(delay):
        now[0] += delay

    async def call(name, args):
        starts.append(now[0])
        if args.get("fail"):
            raise ValueError("uncertain")
        return name

    async def run():
        wrapped = paced(call, clock=lambda: now[0], sleep=sleep)
        assert await asyncio.gather(wrapped("one", {}), wrapped("two", {})) == ["one", "two"]
        with pytest.raises(ValueError, match="uncertain"):
            await wrapped("write", {"fail": True})

    asyncio.run(run())
    assert starts == [0, 1, 2]


@pytest.mark.parametrize("data", [{"id": "project"}, [{"id": "task"}], None])
def test_union_wrapper(data):
    assert decode(SimpleNamespace(is_error=False, structured_content={"result": data})) == data


def test_error_result_is_never_treated_as_data():
    with pytest.raises(ValueError):
        decode(SimpleNamespace(is_error=True, structured_content={"result": "error"}))
    with pytest.raises(ValueError):
        decode(SimpleNamespace(is_error=False, structured_content={"result": "API error"}))


def _error(text):
    return SimpleNamespace(
        is_error=True, content=[SimpleNamespace(type="text", text=text)], structured_content=None
    )


def test_forbidden_maps_to_the_access_message_and_says_why():
    with pytest.raises(AccessError) as caught:
        decode(_error("HTTP 403: Forbidden: guests cannot edit, token=s3cr3t"))
    assert str(caught.value) == (
        ACCESS_REFUSED + '. Plane said: "HTTP 403: Forbidden: guests cannot edit, token=[redacted]"'
    )


def test_unrecognised_error_keeps_generic_message():
    with pytest.raises(ToolError, match="remote outcome must be checked") as caught:
        decode(_error("HTTP 500: boom"))
    assert not isinstance(caught.value, AccessError)


def test_hosted_5xx_text_is_classified_and_says_why():
    with pytest.raises(ServerError) as caught:
        decode(_error("HTTP 503: upstream secret detail"))
    assert caught.value.status == 503
    assert str(caught.value) == (
        "Plane MCP tool failed (HTTP 503); remote outcome must be checked"
        '. Plane said: "HTTP 503: upstream secret detail"'
    )


@pytest.mark.parametrize(
    "text,wait",
    [
        ("HTTP 429: Too Many Requests: key=secret", None),
        ("HTTP 429: Retry-After: 12 key=secret", 12),
        ("HTTP 429: Request was throttled. Expected available in 30 seconds.", 30),
        ("HTTP 429: retry-after=99999 secret", 3600),
        ("HTTP 429 rate_limited: Rate limit exceeded. Retry after 3 seconds.", 3),
    ],
)
def test_hosted_rate_limit_names_the_limit_and_only_a_parsed_wait(text, wait):
    with pytest.raises(RateLimited) as caught:
        decode(_error(text))
    assert caught.value.status == 429 and caught.value.retry_after == wait
    shown = "wait" if wait is None else f"wait {wait} seconds"
    assert str(caught.value) == (
        f"Plane rate limit exceeded (HTTP 429): {shown} before retrying; "
        "a read can be repeated, but check the remote state before repeating a write"
    )
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("text", ["HTTP 408: Timeout", "failed with HTTP 500 later", "boom"])
def test_other_tool_errors_stay_generic(text):
    with pytest.raises(ToolError) as caught:
        decode(_error(text))
    assert type(caught.value) is ToolError


def test_production_pacing_is_one_second_and_only_a_test_can_shorten_it():
    assert pacing_interval({}) == 1.0
    assert pacing_interval({PACING_VARIABLE: "0"}) == 0.0
    assert pacing_interval({PACING_VARIABLE: "0.25"}) == 0.25
    for refused in ("2", "-1", "fast", "nan", ""):
        assert pacing_interval({PACING_VARIABLE: refused}) == 1.0


def test_paced_spaces_starts_by_the_interval():
    async def go(interval):
        now, waits = [0.0], []

        async def sleep(seconds):
            waits.append(seconds)
            now[0] += seconds

        async def call(name, arguments):
            return name

        wrapped = paced(call, clock=lambda: now[0], sleep=sleep, interval=interval)
        await wrapped("a", {})
        await wrapped("b", {})
        return waits

    assert asyncio.run(go(1.0)) == [1.0]
    assert asyncio.run(go(0.5)) == [0.5]


def test_definite_4xx_refusal_is_classified_and_says_why():
    from plane_toolchain.connection import ClientRefused

    text = "Error calling tool 'module': HTTP 400: Bad Request: Intake name is invalid"
    with pytest.raises(ClientRefused) as caught:
        decode(_error(text))
    assert caught.value.status == 400
    assert str(caught.value) == (
        "Plane refused the request (HTTP 400); nothing was changed on the remote"
        '. Plane said: "HTTP 400: Bad Request: Intake name is invalid"'
    )


@pytest.mark.parametrize("status", [408, 425])
def test_ambiguous_4xx_stays_unclassified(status):
    from plane_toolchain.connection import ClientRefused

    with pytest.raises(ToolError) as caught:
        decode(_error(f"HTTP {status}: slow"))
    assert not isinstance(caught.value, ClientRefused)


def test_empty_delete_result_is_success_but_other_empty_results_are_not():
    empty = SimpleNamespace(is_error=False, content=[], structured_content=None)
    assert decode(empty, delete=True) is None
    with pytest.raises(ToolError, match="Unexpected MCP result"):
        decode(empty)


def test_a_disabled_project_feature_gets_a_known_message():
    from plane_toolchain.connection import ClientRefused

    text = (
        "Error calling tool 'intake': HTTP 400: Bad Request: Intake IS NOT ENABLED for this project"
    )
    with pytest.raises(ClientRefused) as caught:
        decode(_error(text))
    assert str(caught.value) == (
        "Plane refused the request (HTTP 400): this feature is not enabled for the project; "
        "nothing was changed on the remote"
        '. Plane said: "HTTP 400: Bad Request: Intake IS NOT ENABLED for this project"'
    )


# Hosted Plane's wording since late December 2026: a code follows the status, with no colon.
CODED_403 = (
    "Error calling tool 'workitem': HTTP 403 forbidden: You do not have access to this resource, "
    "or there is no such id. Check the ids you passed."
)


def test_the_coded_403_wording_is_an_access_refusal():
    with pytest.raises(AccessError) as caught:
        decode(_error(CODED_403))
    assert str(caught.value).startswith(ACCESS_REFUSED)


def test_the_coded_403_wording_of_the_page_document_refusal_is_recognised():
    with pytest.raises(PageWriteError):
        decode(
            _error("HTTP 403 forbidden: Failed to update page document"),
            page_write=True,
        )
