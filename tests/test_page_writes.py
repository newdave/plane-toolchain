"""Page section writes preserve sibling structure and verify the one stored response."""

import asyncio
import io
import json
from contextlib import asynccontextmanager

import pytest
from test_cli import Fake, run, PAGE, PROJECT, OTHER
from plane_toolchain.markdown import structure
from mcp.types import CallToolResult, TextContent
from plane_toolchain.connection import ToolError, decode

OLD = '<div><h2>Risks</h2><p>Old</p><h3>Detail</h3><p>Nested</p><h2>Keep</h2><ul><li><b>Unchanged</b></li></ul><page-embed-component entity_identifier="child"></page-embed-component></div>'
NEW = '<h2 class="editor-heading-block">Risks</h2><p data-id="new">New <strong>risk</strong>.</p><h2>Keep</h2><ul><li><p><strong>Unchanged</strong></p></li></ul><page-embed-component entity_identifier="child"></page-embed-component>'
MD = "New **risk**."


def patch_args(*extra):
    return ["page", "patch", PAGE, "--section", "Risks", "--md", MD, *extra]


def test_patch_replaces_nested_section_and_verifies_response_after_one_precheck(tmp_path):
    fake = Fake(
        [
            {"id": PAGE, "description_html": OLD},
            {"id": PAGE, "description_html": OLD},
            {"id": PAGE, "description_html": NEW},
        ]
    )
    code, out, err = run(patch_args(), fake, tmp_path)
    assert (code, err) == (0, "")
    assert [a["action"] for _, a in fake.calls] == ["retrieve", "retrieve", "update"]
    assert fake.calls[0] == ("page", {"action": "retrieve", "project_id": PROJECT, "page_id": PAGE})
    assert fake.calls[1] == fake.calls[0]
    tool, sent = fake.calls[2]
    assert tool == "page" and sent["action"] == "update"
    assert set(sent) == {"action", "project_id", "page_id", "description_html"}
    assert structure(sent["description_html"]) == structure(NEW)
    assert out == f"Page {PAGE} patched: {len(OLD.encode())} -> {len(NEW.encode())} bytes\n"


def test_patch_append_preserves_existing_sections(tmp_path):
    old = "<h2>First</h2><p>Keep</p>"
    new = old + "<h2>A &amp; B</h2><p>New</p>\n"
    fake = Fake(
        [
            {"description_html": old},
            {"description_html": old},
            {"id": PAGE, "description_html": new},
        ]
    )
    code, _, _ = run(
        ["page", "patch", PAGE, "--append-section", "A & B", "--md", "New"], fake, tmp_path
    )
    assert code == 0
    assert structure(fake.calls[2][1]["description_html"]) == structure(new)


@pytest.mark.parametrize(
    "old, append",
    [
        ("<h2>Other</h2><p>Body</p>", False),
        ("<h2>Risks</h2><p>A</p><h3>risks</h3><p>B</p>", False),
        ("<h2>Risks</h2><p>Already here</p>", True),
    ],
)
def test_missing_duplicate_or_existing_append_heading_has_no_write(tmp_path, old, append):
    fake = Fake([{"description_html": old}])
    args = [
        "page",
        "patch",
        PAGE,
        "--append-section" if append else "--section",
        "Risks",
        "--md",
        MD,
    ]
    code, _, err = run(args, fake, tmp_path)
    assert code == 2 and "Risks" in err
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    "flags, reason", [({"is_locked": True}, "locked"), ({"archived_at": "2026-12-05"}, "archived")]
)
def test_locked_or_archived_page_has_no_write(tmp_path, flags, reason):
    fake = Fake([{"description_html": OLD, **flags}])
    code, _, err = run(patch_args(), fake, tmp_path)
    assert code == 2 and reason in err
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    "returned",
    [
        NEW.replace("Unchanged", "Changed"),
        NEW.replace("<strong>Unchanged</strong>", "Unchanged"),
        NEW.replace('entity_identifier="child"', 'entity_identifier="other"'),
        NEW.replace("New", "Wrong"),
    ],
)
def test_patch_detects_changed_sibling_elements_text_or_identity(tmp_path, returned):
    fake = Fake(
        [
            {"description_html": OLD},
            {"description_html": OLD},
            {"id": PAGE, "description_html": returned},
            {"id": PAGE, "description_html": returned},
        ]
    )
    code, _, _ = run(patch_args(), fake, tmp_path)
    assert code == 5 and len(fake.calls) == 4


class Refused(Fake):
    @asynccontextmanager
    async def connect(self, env=None):
        self.entered += 1

        async def call(name, args):
            self.calls.append((name, args))
            if args["action"] == "retrieve":
                return {"description_html": OLD}
            refusal = "the page is locked, Bearer abc.def.ghi"
            decode(CallToolResult(content=[TextContent(type="text", text=refusal)], is_error=True))

        yield call


def test_refused_patch_preserves_pending_markdown_and_says_why_without_retry(tmp_path):
    fake = Refused()
    code, out, err = run(patch_args(), fake, tmp_path)
    assert code == 4 and out == "" and len(fake.calls) == 3
    assert "Pending Markdown:\n" + MD in err
    assert "remote outcome" in err and "the page is locked" in err and "abc.def" not in err


def test_patch_reads_markdown_file_and_stdin(tmp_path, monkeypatch):
    path = tmp_path / "section.md"
    path.write_text(MD)
    for args in (["--md-file", str(path)], ["--md-file", "-"]):
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(MD.encode())))
        fake = Fake(
            [
                {"description_html": OLD},
                {"description_html": OLD},
                {"id": PAGE, "description_html": NEW},
            ]
        )
        assert run(["page", "patch", PAGE, "--section", "Risks", *args], fake, tmp_path)[0] == 0


@pytest.mark.parametrize(
    "args",
    [
        ["page", "patch", "bad", "--section", "Risks", "--md", MD],
        ["page", "patch", PAGE, "--section", "", "--md", MD],
        ["page", "patch", PAGE, "--section", "Risks", "--md", ""],
        ["page", "create", "--name", "Plan", "--md", "Body", "--parent", "bad"],
    ],
)
def test_page_arguments_rejected_before_connection(tmp_path, args):
    fake = Fake()
    assert run(args, fake, tmp_path)[0] == 2 and fake.entered == 0


def test_create_markdown_with_parent_confirms_stored_response_once(tmp_path):
    created = {
        "id": PAGE,
        "name": "Plan",
        "access": 1,
        "parent_id": OTHER,
        "description_html": "<p>Body</p>",
    }
    fake = Fake([created])
    code, out, err = run(
        ["page", "create", "--name", "Plan", "--md", "Body", "--parent", OTHER], fake, tmp_path
    )
    assert (code, err) == (0, "") and len(fake.calls) == 1
    assert fake.calls[0][1] == {
        "action": "create",
        "project_id": PROJECT,
        "name": "Plan",
        "description_html": "<p>Body</p>",
        "access": 1,
        "parent_id": OTHER,
    }
    assert json.loads(out) == {"id": PAGE, "name": "Plan", "access": 1, "parent_id": OTHER}


def test_create_parent_mismatch_fails_without_retry(tmp_path):
    fake = Fake(
        [
            {
                "id": PAGE,
                "name": "Plan",
                "access": 1,
                "parent_id": PROJECT,
                "description_html": "<p>Body</p>",
            }
        ]
    )
    fake.results.append(dict(fake.results[0]))
    code, _, _ = run(
        ["page", "create", "--name", "Plan", "--md", "Body", "--parent", OTHER], fake, tmp_path
    )
    assert code == 5 and len(fake.calls) == 2


def test_create_accepts_editor_transformed_body(tmp_path):
    fake = Fake(
        [
            {
                "id": PAGE,
                "name": "Plan",
                "access": 1,
                "description_html": '<ul class="x"><li><p>One</p></li></ul>',
            }
        ]
    )
    code, _, err = run(["page", "create", "--name", "Plan", "--md", "- One"], fake, tmp_path)
    assert (code, err) == (0, "") and len(fake.calls) == 1


def test_create_different_nonempty_body_fails_without_retry(tmp_path):
    fake = Fake(
        [{"id": PAGE, "name": "Plan", "access": 1, "description_html": "<p>Something else</p>"}]
    )
    fake.results.append(dict(fake.results[0]))
    code, _, _ = run(["page", "create", "--name", "Plan", "--md", "Body"], fake, tmp_path)
    assert code == 5 and len(fake.calls) == 2


def test_shared_write_session_has_page_methods_without_namespace():
    from plane_toolchain.write_commands import WriteSession

    calls = []

    async def call(name, arguments):
        calls.append((name, arguments))
        if arguments["action"] == "retrieve":
            return {"description_html": OLD}
        return {"id": PAGE, "description_html": NEW}

    value = asyncio.run(WriteSession(call).page_patch(PROJECT, PAGE, MD, section="Risks"))
    assert isinstance(value, str) and len(calls) == 3


def test_known_document_refusal_keeps_safe_reason_and_pending_markdown(tmp_path):
    from plane_toolchain.connection import PageWriteError, PAGE_DOCUMENT_REFUSED

    class DocumentRefused(Fake):
        @asynccontextmanager
        async def connect(self, env=None):
            async def call(name, args):
                self.calls.append((name, args))
                if args["action"] == "retrieve":
                    return {"description_html": OLD}
                raise PageWriteError(PAGE_DOCUMENT_REFUSED)

            yield call

    fake = DocumentRefused()
    code, _, err = run(patch_args(), fake, tmp_path)
    assert code == 4 and len(fake.calls) == 3
    assert PAGE_DOCUMENT_REFUSED in err and "Pending Markdown:\n" + MD in err


@pytest.mark.parametrize(
    "response", [None, {"id": PAGE, "description_html": []}, {"id": OTHER, "description_html": NEW}]
)
def test_patch_refuses_unverifiable_response_without_retry(tmp_path, response):
    fake = Fake([{"description_html": OLD}, {"description_html": OLD}, response, response])
    code, _, _ = run(patch_args(), fake, tmp_path)
    assert code == 5 and len(fake.calls) == 4


def test_empty_patch_body_rejected_by_shared_core_without_calls():
    from plane_toolchain.write_commands import WriteSession
    from plane_toolchain.errors import UsageError

    async def call(*args):
        pytest.fail("unexpected hosted call")

    with pytest.raises(UsageError, match="must not be empty"):
        asyncio.run(WriteSession(call).page_patch(PROJECT, PAGE, " ", section="Risks"))


def test_interrupted_patch_reports_unknown_outcome_without_retry(tmp_path):
    fake = Fake(error=KeyboardInterrupt())
    code, _, err = run(patch_args(), fake, tmp_path)
    assert code == 130 and "remote outcome must be checked" in err and len(fake.calls) == 1


def test_pending_markdown_travels_in_its_own_error_type_not_a_tool_error():
    from plane_toolchain.connection import PendingWriteError

    error = PendingWriteError("Page update failed", MD)
    assert not isinstance(error, ToolError)
    assert error.reason == "Page update failed" and error.pending == MD
    assert "Pending Markdown:\n" + MD in str(error)


@pytest.mark.parametrize("change", ["body", "updated_at"])
def test_patch_refuses_a_page_changed_between_the_read_and_the_write(tmp_path, change):
    first = {"id": PAGE, "description_html": OLD, "updated_at": "t1"}
    latest = dict(first)
    if change == "body":
        latest["description_html"] = OLD.replace("Old", "Edited elsewhere")
    else:
        latest["updated_at"] = "t2"
    fake = Fake([first, latest])
    code, _, err = run(patch_args(), fake, tmp_path)
    assert code == 6 and "Page changed since it was read" in err
    assert [a["action"] for _, a in fake.calls] == ["retrieve", "retrieve"]


TABLE_OLD = "<h2>Risks</h2><p>Old</p><h2>Keep</h2><p>Same</p>"


def stored_table(cell_attrs):
    return (
        f"<h2>Risks</h2><table><tbody><tr><th{cell_attrs}><p>A</p></th></tr>"
        f"<tr><td{cell_attrs}><p>b</p></td></tr></tbody></table><h2>Keep</h2><p>Same</p>"
    )


@pytest.mark.parametrize(
    "attrs, expected",
    [
        ("", 0),
        (' colspan="1" rowspan="1"', 0),
        (' colspan="2"', 5),
        (' rowspan="2"', 5),
    ],
)
def test_patch_readback_requires_meaningful_table_spans(tmp_path, attrs, expected):
    fake = Fake(
        [
            {"description_html": TABLE_OLD},
            {"description_html": TABLE_OLD},
            {"id": PAGE, "description_html": stored_table(attrs)},
            {"id": PAGE, "description_html": stored_table(attrs)},
        ]
    )
    args = ["page", "patch", PAGE, "--section", "Risks", "--md", "| A |\n| --- |\n| b |\n"]
    code, _, _ = run(args, fake, tmp_path)
    assert code == expected and len(fake.calls) == (3 if expected == 0 else 4)


CREATE_ARGV = ["page", "create", "--name", "Plan", "--html", "<p>x</p>"]
CREATED = {"id": PAGE, "name": "Plan", "access": 1, "description_html": "<p>x</p>"}
TASK_IDS = {"project_id": PROJECT, "workitem_id": OTHER}
ATTACHED_ROW = [{"id": "wp1", "page": {"id": PAGE, "name": "Plan"}}]


def test_page_create_with_task_creates_then_attaches_and_reports_it(tmp_path):
    fake = Fake([CREATED, [], {}, ATTACHED_ROW])
    code, out, err = run([*CREATE_ARGV, "--task", OTHER], fake, tmp_path)
    assert (code, err) == (0, "")
    assert [a["action"] for _, a in fake.calls] == [
        "create",
        "list_workitem_pages",
        "attach_to_workitem",
        "list_workitem_pages",
    ]
    assert fake.calls[2][1] == {"action": "attach_to_workitem", **TASK_IDS, "page_id": PAGE}
    result = json.loads(out)
    assert result["id"] == PAGE and result["attached"] is True and result["task_id"] == OTHER


def test_page_create_with_identifier_resolves_the_task_first(tmp_path):
    found = {"id": OTHER, "project": PROJECT}
    fake = Fake([found, CREATED, [], {}, ATTACHED_ROW])
    code, out, _ = run([*CREATE_ARGV, "--task", "ptc-12"], fake, tmp_path)
    assert code == 0
    assert fake.calls[0] == (
        "workitem",
        {"action": "retrieve_by_identifier", "workitem_identifier": "PTC-12"},
    )
    assert fake.calls[1][1]["action"] == "create"
    assert json.loads(out)["attached"] is True


def test_page_create_with_unknown_task_creates_nothing(tmp_path):
    fake = Fake(error=ToolError("not found"))
    code, _, _ = run([*CREATE_ARGV, "--task", "PTC-99999"], fake, tmp_path)
    assert code != 0
    assert [a["action"] for _, a in fake.calls] == ["retrieve_by_identifier"]


def test_page_create_with_a_malformed_task_does_not_connect(tmp_path):
    fake = Fake([])
    code, _, _ = run([*CREATE_ARGV, "--task", "x"], fake, tmp_path)
    assert code == 2 and fake.calls == []


def test_page_create_reports_the_page_when_the_attachment_fails(tmp_path):
    fake = Fake([CREATED, [], ToolError("denied")])

    @asynccontextmanager
    async def connect(env=None):
        async def call(name, args):
            fake.calls.append((name, args))
            result = fake.results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        yield call

    fake.connect = connect
    code, out, _ = run([*CREATE_ARGV, "--task", OTHER], fake, tmp_path)
    assert code == 0
    result = json.loads(out)
    assert result["id"] == PAGE and result["attached"] is False
    assert "was not attached" in result["note"] and "denied" in result["attachment_error"]


def test_page_create_reports_the_page_when_the_attachment_is_not_reread(tmp_path):
    fake = Fake([CREATED, [], {}, []])
    code, out, _ = run([*CREATE_ARGV, "--task", OTHER], fake, tmp_path)
    assert code == 0
    assert json.loads(out)["attached"] is False and json.loads(out)["id"] == PAGE


def test_page_create_without_task_is_unchanged(tmp_path):
    fake = Fake([CREATED])
    code, out, _ = run(CREATE_ARGV, fake, tmp_path)
    assert code == 0 and "attached" not in json.loads(out) and len(fake.calls) == 1
