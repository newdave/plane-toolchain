"""Every kind of write ends as confirmed, refused or uncertain by the same rules (PTC-441)."""

from copy import deepcopy

import pytest
import test_task_create_setup as creating
import test_task_update_combined as updating
from test_cli import OTHER
from test_write_readback import RawHost, UPDATE, raw

from plane_toolchain.connection import AccessError, ClientRefused, RateLimited, ServerError
from plane_toolchain.write_outcome import Outcome, failed, same, settles, unconfirmed

WRITES = {"create", "update", "manage_label", "manage_assignee"}
REFUSED, LOST = ClientRefused(400), ServerError(502)


def spoil(host, how):
    """Change how a fake host answers its first write; the first read after it may contradict it."""
    real, seen = host.call, []

    async def call(tool, args):
        if args.get("action") not in WRITES or seen:
            stored = await real(tool, args)
            if how == "contradicted" and seen and args.get("action") == "retrieve":
                return {**stored, "name": "Someone else's", "state": creating.DOING[:-1] + "9"}
            return stored
        seen.append(args["action"])
        if how == "refused":
            host.calls.append((tool, deepcopy(args)))
            raise REFUSED
        answer = await real(tool, args)
        if how == "lost":
            raise LOST
        if how == "echo":
            return deepcopy(host.task)
        if how == "contradicted" and args["action"] == "create":
            return {**answer, "name": "Someone else's"}
        return answer if args["action"] == "create" else {}

    host.call = call
    return host


def update(*argv):
    def go(how, tmp_path):
        host = spoil(updating.Host(), how)
        code, _, err = updating.run(host, tmp_path, *argv)
        return code, err, host.calls

    return go


def create(how, tmp_path):
    host = spoil(creating.Host(), how)
    code, _, err = creating.run(host, tmp_path)
    return code, err, host.calls


def raw_update(how, tmp_path):
    host = RawHost(respond="object" if how == "echo" else "nothing", store=how != "contradicted")

    async def call(tool, args):
        if args["action"] == "update" and how in ("refused", "lost"):
            host.calls.append((tool, args))
            raise REFUSED if how == "refused" else LOST
        return await host(tool, args)

    try:
        raw(call, "workitem", "update", UPDATE)
    except Exception as error:
        from plane_toolchain.cli import classify

        code, message = classify(error)
        return code, message, host.calls
    return 0, "", host.calls


# Kind, then for each answer to the write: the exit code, words in the error, and the actions
# sent to Plane. "lost" means that the write was stored but its answer never arrived.
NAME = update("--name", "New")
STATE = update("--state", "Doing")
BOTH = update("--name", "New", "--add-label", "beta")
TABLE = [
    (NAME, "echo", 0, "", "update"),
    (NAME, "empty", 0, "", "update retrieve"),
    (NAME, "contradicted", 5, "not confirmed", "update retrieve"),
    (NAME, "refused", 4, "400", "update"),
    (NAME, "lost", 4, "remote outcome must be checked", "update"),
    (STATE, "echo", 0, "", "list retrieve update"),
    (STATE, "empty", 0, "", "list retrieve update retrieve"),
    (STATE, "contradicted", 5, "not confirmed", "list retrieve update retrieve"),
    (STATE, "refused", 4, "400", "list retrieve update"),
    (STATE, "lost", 0, "", "list retrieve update retrieve"),
    (BOTH, "empty", 0, "", "list retrieve update manage_label retrieve"),
    (BOTH, "contradicted", 5, "name", "list retrieve update manage_label retrieve"),
    (BOTH, "refused", 5, "name refused, not applied", "list retrieve update"),
    (BOTH, "lost", 5, "name outcome unknown", "list retrieve update"),
    (create, "empty", 0, "", "create retrieve"),
    (create, "contradicted", 5, "Task created with id", "create retrieve"),
    (create, "refused", 4, "400", "create"),
    (create, "lost", 4, "remote outcome must be checked", "create"),
    (raw_update, "echo", 0, "", "update"),
    (raw_update, "empty", 0, "", "update retrieve"),
    (raw_update, "contradicted", 5, "start_date not confirmed", "update retrieve"),
    (raw_update, "refused", 4, "400", "update"),
    (raw_update, "lost", 4, "remote outcome must be checked", "update"),
]


@pytest.mark.parametrize(("write", "how", "code", "words", "actions"), TABLE)
def test_each_kind_of_write_reports_each_outcome(tmp_path, write, how, code, words, actions):
    found, message, calls = write(how, tmp_path)
    assert (found, " ".join(args["action"] for _, args in calls)) == (code, actions), message
    assert words in message


@pytest.mark.parametrize(
    ("error", "outcome", "settled"),
    [
        (ClientRefused(404), Outcome.REFUSED, False),
        (AccessError("no"), Outcome.REFUSED, False),
        (ServerError(502), Outcome.UNCERTAIN, True),
        (RateLimited(5), Outcome.UNCERTAIN, True),
        (RateLimited(61), Outcome.UNCERTAIN, False),
        (ValueError("local"), Outcome.UNCERTAIN, False),
    ],
)
def test_a_failure_is_refused_or_uncertain(error, outcome, settled):
    assert failed(error) is outcome and settles(error) is settled


def test_loose_text_is_compared_by_its_words_and_blocks_by_their_structure():
    assert same("description_html", "<p>a <strong>b</strong></p>", "a <b>b</b>")
    assert same("description_html", "<p>a</p><ul><li><p>b</p></li></ul>", "a<ul><li>b</li></ul>")
    assert not same("description_html", "<p>c</p>", "a")
    assert not same("description_html", "<p>a</p>", "<h2>a</h2>")


def test_an_object_with_another_id_confirms_nothing():
    stored = {"id": creating.ADA, "name": "New"}
    assert unconfirmed(stored, {"name": "New"}) == []
    assert unconfirmed(stored, {"name": "New"}, OTHER) == ["id", "name"]
    assert unconfirmed(None, {"name": "New"}) == ["name"]
