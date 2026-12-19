import asyncio
import json
import re
from pathlib import Path

import pytest

from plane_toolchain.cli_commands import UsageError
from plane_toolchain.connection import ToolError
from plane_toolchain.facade_help import HELP
from plane_toolchain.ids import COUNT_GROUPS
from plane_toolchain.lean_reads import MAX_SHOW_REFS, ReadSession
from plane_toolchain.markdown import to_markdown

PROJECT = "00000000-0000-0000-0000-000000000001"


class Hosted:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    async def __call__(self, name, arguments):
        self.calls.append((name, arguments))
        return self.responses.pop(0)


def test_show_identifier_reads_once_projects_fields_and_names():
    call = Hosted(
        {
            "project": PROJECT,
            "id": "private",
            "name": "Read",
            "state": {"id": "state-id", "name": "Todo"},
            "priority": "high",
            "description_html": "<p>extra</p>",
        }
    )
    result = asyncio.run(ReadSession(call).task_show(PROJECT, "PTC-12"))
    assert result == {"name": "Read", "state": "Todo", "priority": "high", "id": "private"}
    assert len(call.calls) == 1
    assert call.calls[0][1]["action"] == "retrieve_by_identifier"
    assert call.calls[0][1]["fields"] == "id,name,state,priority,project"


def test_show_default_fields_leave_out_external_ids():
    call = Hosted({"project": PROJECT, "id": "t", "name": "N"})
    asyncio.run(ReadSession(call).task_show(PROJECT, "PTC-12"))
    assert "external" not in call.calls[0][1]["fields"]


def test_show_refuses_fields_together_with_section():
    async def call(tool, arguments):
        raise AssertionError("no call expected")

    with pytest.raises(UsageError, match="--fields cannot be combined with --section"):
        asyncio.run(
            ReadSession(call).task_show(PROJECT, "PTC-12", fields="name", section="acceptance")
        )


def test_show_section_excludes_other_fields_and_sections():
    call = Hosted(
        {
            "description_html": "<h2>Context</h2><p>private</p>"
            "<h2>Acceptance</h2><ul><li>Works</li></ul><h3>Detail</h3><p>Yes</p>"
            "<h2>Notes</h2><p>other</p>"
        }
    )
    result = asyncio.run(ReadSession(call).task_show(PROJECT, "PTC-12", section="acceptance"))
    assert result == {"description": "## Acceptance\n\n* Works\n\n### Detail\n\nYes"}
    assert call.calls[0][1]["fields"] == "description_html,project"


def test_page_show_returns_one_markdown_body():
    call = Hosted(
        {
            "name": "Page",
            "description_html": "<p>Hello <strong>there</strong></p>",
            "description_binary": "x",
            "description_json": {},
            "description_stripped": "x",
        }
    )
    assert asyncio.run(ReadSession(call).page_show(PROJECT, PROJECT)) == {
        "name": "Page",
        "body": "Hello **there**",
    }


def test_comment_list_bounds_and_converts():
    call = Hosted(
        {
            "results": [{"id": "c", "comment_html": "<p>Hello</p>", "comment_stripped": "Hello"}],
            "next_page_results": True,
            "next_cursor": "next",
        }
    )
    result = asyncio.run(ReadSession(call).comment_list(PROJECT, PROJECT))
    assert result["results"] == [{"id": "c", "comment": "Hello"}]
    assert result["next_cursor"] == "next"
    assert call.calls[0][1]["per_page"] == 100


def test_all_pages_follow_explicit_signal_only():
    call = Hosted(
        {"results": [{"name": "One"}], "next_page_results": True, "next_cursor": "n"},
        {"results": [{"name": "Two"}], "next_page_results": False, "next_cursor": "stale"},
    )
    result = asyncio.run(ReadSession(call).task_list(PROJECT, complete=True))
    assert result == [{"name": "One"}, {"name": "Two"}]
    assert len(call.calls) == 2


def test_names_are_cached_for_subsequent_verbs():
    call = Hosted(
        {"state": "s", "labels": ["l"], "assignees": ["m"]},
        {"results": [{"id": "s", "name": "Todo"}]},
        {"results": [{"id": "l", "name": "Feature"}]},
        [{"id": "m", "display_name": "Alex"}],
        {"state": "s", "labels": ["l"], "assignees": ["m"]},
    )

    async def run():
        reader = ReadSession(call)
        first = await reader.task_show(PROJECT, PROJECT, fields="state,labels,assignees")
        second = await reader.task_show(PROJECT, PROJECT, fields="state,labels,assignees")
        assert first == second == {"state": "Todo", "labels": ["Feature"], "assignees": ["Alex"]}

    asyncio.run(run())
    assert len(call.calls) == 5


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ("<h1>Title</h1><h2>Section</h2>", "# Title\n\n## Section"),
        (
            "<ol><li>One<ul><li>Nested</li></ul></li><li>Two</li></ol>",
            "1. One\n   * Nested\n2. Two",
        ),
        (
            '<p><code>x</code> <strong>bold</strong> <a href="https://example.com">link</a></p>',
            "`x` **bold** [link](https://example.com)",
        ),
        ("<pre><code>x &lt; y\n</code></pre>", "```\nx < y\n```"),
        (
            "<table><thead><tr><th>A</th></tr></thead><tbody><tr><td>B</td></tr></tbody></table>",
            "| A |\n| --- |\n| B |",
        ),
    ],
)
def test_supported_constructs(html, expected):
    assert to_markdown(html) == expected


def test_unknown_element_and_descendants_are_preserved():
    mention = '<mention-component data-id="m"><strong>Alex</strong></mention-component>'
    output = to_markdown("<p>Hi " + mention + "</p>")
    assert mention in output
    assert "HTML preserved" in output


def test_count_sends_filter_and_grouping_once():
    call = Hosted({"count": 7})
    assert asyncio.run(
        ReadSession(call).task_count(PROJECT, pql='priority = "high"', group_by="state")
    ) == {"count": 7}
    assert call.calls == [
        (
            "workitem",
            {
                "action": "count",
                "project_id": PROJECT,
                "pql": 'priority = "high"',
                "group_by": "state_id",
            },
        )
    ]


def test_count_accepts_every_hosted_grouping_value():
    described = json.loads(
        (Path(__file__).parent / "fixtures/hosted_descriptions.json").read_text()
    )
    text = re.search(r"sub_group_by accept: ([^.]+)\.", json.dumps(described))[1]
    assert set(COUNT_GROUPS) == set(text.split(", "))


def test_count_refuses_an_unknown_grouping_before_any_call():
    call = Hosted()
    with pytest.raises(UsageError, match="group_by 'colour'.*state_id.*priority"):
        asyncio.run(ReadSession(call).task_count(PROJECT, group_by="colour"))
    assert call.calls == []


def test_count_help_and_documentation_list_the_grouping_values():
    usage = (Path(__file__).parents[1] / "docs/usage.md").read_text()
    for value in COUNT_GROUPS:
        assert value in HELP[("task", "count")]
        assert f"`{value}`" in usage


@pytest.mark.parametrize("html", ["<h2>Other</h2>", "<h2>Scope</h2><h2>Scope</h2>"])
def test_section_refuses_missing_or_duplicate_heading(html):
    with pytest.raises(ValueError, match="exactly one"):
        to_markdown(html, "Scope")


def test_show_validates_reference_before_call():
    from plane_toolchain.cli_commands import UsageError

    call = Hosted()
    with pytest.raises(UsageError, match="Task must"):
        asyncio.run(ReadSession(call).task_show(PROJECT, "invalid"))
    assert not call.calls


def test_explicit_project_refuses_incomplete_response():
    from plane_toolchain.cli_commands import UsageError

    call = Hosted({"name": "Task", "project": None})
    with pytest.raises(UsageError, match="--project"):
        asyncio.run(ReadSession(call).task_show(PROJECT, "PTC-12", explicit=PROJECT))


def test_page_section_error_is_usage_error():
    from plane_toolchain.cli_commands import UsageError

    call = Hosted({"description_html": "<p>None</p>"})
    with pytest.raises(UsageError, match="exactly one"):
        asyncio.run(ReadSession(call).page_show(PROJECT, PROJECT, section="Scope"))


def test_task_section_error_is_usage_error():
    from plane_toolchain.cli_commands import UsageError

    call = Hosted({"description_html": "<p>None</p>"})
    with pytest.raises(UsageError, match="exactly one"):
        asyncio.run(ReadSession(call).task_show(PROJECT, PROJECT, section="Scope"))


@pytest.mark.parametrize("options", [{"per_page": 0}, {"complete": True, "cursor": "c"}])
def test_invalid_list_options_do_not_call_host(options):
    from plane_toolchain.cli_commands import UsageError

    call = Hosted()
    with pytest.raises(UsageError):
        asyncio.run(ReadSession(call).task_list(PROJECT, **options))
    assert not call.calls


def test_partial_expansion_does_not_hide_uncached_names():
    call = Hosted(
        {"state": {"id": "s1", "name": "Todo"}},
        {"state": "s2"},
        {"results": [{"id": "s1", "name": "Todo"}, {"id": "s2", "name": "Done"}]},
        {"state": "s1"},
    )

    async def run():
        reader = ReadSession(call)
        assert await reader.task_show(PROJECT, PROJECT, fields="state") == {"state": "Todo"}
        assert await reader.task_show(PROJECT, PROJECT, fields="state") == {"state": "Done"}
        assert await reader.task_show(PROJECT, PROJECT, fields="state") == {"state": "Todo"}

    asyncio.run(run())
    assert len(call.calls) == 4


def test_name_lookup_member_envelope_and_unknown_id():
    call = Hosted(
        {"assignees": ["m"]},
        {"results": [{"id": "m", "first_name": "Alex"}]},
        {"assignees": ["missing"]},
        {"results": [{"id": "m", "first_name": "Alex"}]},
    )

    async def run():
        reader = ReadSession(call)
        assert await reader.task_show(PROJECT, PROJECT, fields="assignees") == {
            "assignees": ["Alex"]
        }
        assert await reader.task_show(PROJECT, PROJECT, fields="assignees") == {
            "assignees": ["missing"]
        }

    asyncio.run(run())
    # The unknown id forces one refetch, and a repeated miss does not fetch again.
    assert len(call.calls) == 4


def test_task_count_is_available_through_cli(tmp_path):
    from test_cli import Fake, run

    fake = Fake([{"count": 2}])
    code, output, _ = run(["task", "count", "--pql", 'priority = "high"'], fake, tmp_path)
    assert code == 0
    assert "2" in output
    assert fake.calls == [
        ("workitem", {"action": "count", "project_id": PROJECT, "pql": 'priority = "high"'})
    ]


def test_uuid_show_with_explicit_project_does_not_require_redundant_response_field():
    call = Hosted({"name": "Task", "project": None})
    assert asyncio.run(ReadSession(call).task_show(PROJECT, PROJECT, explicit=PROJECT)) == {
        "name": "Task"
    }


def test_count_zero_probes_project_access_and_surfaces_error():
    class Denied(Hosted):
        async def __call__(self, name, arguments):
            self.calls.append((name, arguments))
            if arguments["action"] == "list":
                raise ValueError("Plane refused access")
            return {"total_count": 0}

    call = Denied()
    with pytest.raises(ValueError, match="refused access"):
        asyncio.run(ReadSession(call).task_count(PROJECT))
    assert [args["action"] for _, args in call.calls] == ["count", "list"]
    assert call.calls[1][1]["per_page"] == 1


def test_count_zero_for_accessible_project_is_kept():
    call = Hosted({"total_count": 0}, {"results": []})
    assert asyncio.run(ReadSession(call).task_count(PROJECT)) == {"total_count": 0}


def test_empty_list_items_are_hidden_with_a_notice():
    html = "<h2>Scope</h2><p>\n</p><ul><li><p>\n</p></li><li><p>A</p></li><li><p>\n</p></li></ul>"
    assert to_markdown(html) == (
        "## Scope\n\n* A\n\n[2 empty list items hidden; `task repair` removes them]"
    )


def test_items_with_only_a_mention_are_kept():
    from plane_toolchain.markdown import clean

    html = '<ul><li><p><mention-component id="x"></mention-component></p></li></ul>'
    assert "mention-component" in clean(html)


class Mixed:
    """Answers each identifier from a table and refuses the ones it does not know."""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def __call__(self, name, arguments):
        self.calls.append((name, arguments))
        row = self.rows.get(arguments["workitem_identifier"])
        if row is None:
            raise ToolError("Work item not found")
        return row


def test_show_list_returns_one_entry_per_reference_and_isolates_failures():
    call = Mixed(
        {
            "PTC-1": {"project": PROJECT, "id": "a", "name": "One", "priority": "high"},
            "PTC-3": {"project": PROJECT, "id": "c", "name": "Three", "priority": "low"},
        }
    )
    refs = ["PTC-1", "PTC-2", "bad ref!", "PTC-3"]
    result = asyncio.run(ReadSession(call).task_show(PROJECT, refs))
    assert [entry["ref"] for entry in result["tasks"]] == refs
    assert result["tasks"][0]["name"] == "One"
    assert result["tasks"][1] == {"ref": "PTC-2", "error": "Work item not found"}
    assert "error" in result["tasks"][2] and "name" not in result["tasks"][2]
    assert result["tasks"][3]["name"] == "Three"
    assert len(call.calls) == 3


def test_show_list_applies_fields_and_section_to_every_task():
    call = Mixed({f"PTC-{n}": {"project": PROJECT, "name": f"T{n}"} for n in (1, 2)})
    asyncio.run(ReadSession(call).task_show(PROJECT, ["PTC-1", "PTC-2"], fields="name"))
    assert [c[1]["fields"] for c in call.calls] == ["name,project"] * 2
    html = "<h2>Acceptance</h2><ul><li>Works</li></ul><h2>Notes</h2><p>x</p>"
    call = Mixed({f"PTC-{n}": {"project": PROJECT, "description_html": html} for n in (1, 2)})
    result = asyncio.run(
        ReadSession(call).task_show(PROJECT, ["PTC-1", "PTC-2"], section="Acceptance")
    )
    assert [c[1]["fields"] for c in call.calls] == ["description_html,project"] * 2
    assert [t["description"] for t in result["tasks"]] == ["## Acceptance\n\n* Works"] * 2


def test_show_list_length_limit_and_empty_list():
    async def call(tool, arguments):
        raise AssertionError("no call expected")

    refs = [f"PTC-{n}" for n in range(1, MAX_SHOW_REFS + 2)]
    with pytest.raises(UsageError, match="at most 10"):
        asyncio.run(ReadSession(call).task_show(PROJECT, refs))
    with pytest.raises(UsageError, match="at least one"):
        asyncio.run(ReadSession(call).task_show(PROJECT, []))
    with pytest.raises(UsageError, match="cannot be combined"):
        asyncio.run(ReadSession(call).task_show(PROJECT, ["PTC-1"], fields="id", section="X"))


def test_show_list_at_the_limit_is_accepted():
    call = Mixed({f"PTC-{n}": {"project": PROJECT, "name": "x"} for n in range(1, 11)})
    refs = [f"PTC-{n}" for n in range(1, MAX_SHOW_REFS + 1)]
    result = asyncio.run(ReadSession(call).task_show(PROJECT, refs))
    assert len(result["tasks"]) == 10


def hosted_comments():
    path = Path(__file__).parent / "fixtures" / "hosted_comments.json"
    return json.loads(path.read_text())


def test_comment_list_rows_hold_only_id_comment_created_at_and_author():
    fixture = hosted_comments()
    call = Hosted(fixture["comments"], fixture["members"])
    result = asyncio.run(ReadSession(call).comment_list(PROJECT, PROJECT))
    assert [set(row) for row in result["results"]] == [
        {"id", "comment", "created_at", "author"}
    ] * 3
    first = result["results"][0]
    assert first["id"] == "0b9d3f6a-1c24-4e8b-9a70-35f1d2c8e601"
    assert first["created_at"] == "2026-11-03T09:14:22.512000Z"
    assert first["comment"] == "Started on the **parser** change; the first draft is on the branch."
    assert [row["author"] for row in result["results"]] == ["ada", "grace", "ada"]


def test_comment_list_resolves_authors_with_one_member_read():
    fixture = hosted_comments()
    call = Hosted(fixture["comments"], fixture["members"])
    asyncio.run(ReadSession(call).comment_list(PROJECT, PROJECT))
    assert [name for name, _ in call.calls] == ["workitem_comment", "member"]


def test_comment_list_result_is_at_least_forty_percent_smaller():
    fixture = hosted_comments()
    old_rows = []
    for row in fixture["comments"]["results"]:
        item = dict(row)
        item["comment"] = to_markdown(item.pop("comment_html"))
        item.pop("comment_stripped")
        old_rows.append(item)
    before = len(json.dumps({**fixture["comments"], "results": old_rows}))
    call = Hosted(fixture["comments"], fixture["members"])
    result = asyncio.run(ReadSession(call).comment_list(PROJECT, PROJECT))
    assert len(json.dumps(result)) <= before * 0.6


ENVELOPE = {
    "grouped_by": None,
    "sub_grouped_by": None,
    "total_count": 5,
    "next_cursor": "100:1:0",
    "prev_cursor": "100:-1:1",
    "next_page_results": False,
    "prev_page_results": False,
    "count": 5,
    "total_pages": 1,
    "total_results": 5,
    "extra_stats": None,
}


def page(rows, more=False, cursor="100:1:0"):
    return {**ENVELOPE, "results": rows, "next_page_results": more, "next_cursor": cursor}


def list_calls(verb):
    """Each facade list verb that passes the hosted envelope, with the hosted rows it reads."""
    session = ReadSession

    async def tasks(call, **options):
        return await session(call).task_list(PROJECT, **options)

    async def comments(call, **options):
        return await session(call).comment_list(PROJECT, PROJECT, **options)

    async def module(call, **options):
        return await session(call).module_tasks(PROJECT, PROJECT, **options)

    return {"task": tasks, "comment": comments, "module": module}[verb]


@pytest.mark.parametrize("verb", ["task", "comment", "module"])
def test_list_result_holds_only_results_and_total_count_on_the_last_page(verb):
    rows = [{"id": "1", "name": "One", "comment_html": "<p>One</p>"}]
    result = asyncio.run(list_calls(verb)(Hosted(page(rows))))
    assert set(result) == {"results", "total_count"}
    assert result["total_count"] == 5


@pytest.mark.parametrize("verb", ["task", "comment", "module"])
def test_list_result_adds_next_cursor_only_when_another_page_exists(verb):
    rows = [{"id": "1", "name": "One", "comment_html": "<p>One</p>"}]
    more = asyncio.run(list_calls(verb)(Hosted(page(rows, more=True, cursor="n1"))))
    assert set(more) == {"results", "total_count", "next_cursor"}
    assert more["next_cursor"] == "n1"
    last = asyncio.run(list_calls(verb)(Hosted(page(rows, more=False, cursor="stale"))))
    assert "next_cursor" not in last


def test_following_next_cursor_reads_every_page():
    pages = {
        None: page([{"id": "1"}], more=True, cursor="a"),
        "a": page([{"id": "2"}], more=True, cursor="b"),
        "b": page([{"id": "3"}], more=False, cursor="stale"),
    }

    async def call(name, arguments):
        return pages[arguments.get("cursor")]

    async def go():
        seen, cursor = [], None
        while True:
            result = await ReadSession(call).task_list(PROJECT, fields="id", cursor=cursor)
            seen += [row["id"] for row in result["results"]]
            cursor = result.get("next_cursor")
            if not cursor:
                return seen

    assert asyncio.run(go()) == ["1", "2", "3"]


def test_total_count_falls_back_to_the_other_hosted_totals_then_the_row_count():
    for hosted, expected in (
        ({"results": [{"id": "1"}], "total_results": 9}, 9),
        ({"results": [{"id": "1"}], "count": 7}, 7),
        ({"results": [{"id": "1"}, {"id": "2"}]}, 2),
    ):
        result = asyncio.run(ReadSession(Hosted(hosted)).task_list(PROJECT, fields="id"))
        assert result == {"results": result["results"], "total_count": expected}


def test_complete_list_is_still_a_plain_list_of_rows():
    call = Hosted(page([{"id": "1"}], more=True, cursor="a"), page([{"id": "2"}]))
    result = asyncio.run(ReadSession(call).task_list(PROJECT, fields="id", complete=True))
    assert result == [{"id": "1"}, {"id": "2"}]


def membership(identity, person, **member):
    """One row of the hosted member list, with the person nested under the membership."""
    return {
        "id": identity,
        "member_id": person,
        "role": "admin",
        "member": {"id": person, "email": "private@example.com", **member},
    }


NESTED = {
    "results": [
        membership("row-1", "p-1", display_name="Alex", first_name="Alexandra"),
        membership("row-2", "p-2", display_name="sam@example.com", first_name="Sam"),
        membership("row-3", "p-3", display_name="lee@example.com", first_name=""),
    ]
}


def test_members_reads_nested_and_flat_rows():
    expected = [
        {"id": "p-1", "name": "Alex", "role": "admin"},
        {"id": "p-2", "name": "Sam", "role": "admin"},
        {"id": "p-3", "role": "admin"},
    ]
    assert asyncio.run(ReadSession(Hosted(NESTED)).members(PROJECT)) == expected
    flat = [{"id": "p-1", "display_name": "Alex", "role": 20, "email": "private@example.com"}]
    assert asyncio.run(ReadSession(Hosted(flat)).members(PROJECT)) == [
        {"id": "p-1", "name": "Alex", "role": 20}
    ]


def test_a_nested_member_resolves_by_person_in_both_directions():
    async def run():
        names = ReadSession(Hosted(NESTED, NESTED, NESTED, NESTED)).resolver
        assert await names.display(PROJECT, "assignees", "p-2") == "Sam"
        assert await names.member_id(PROJECT, "alex") == "p-1"
        with pytest.raises(UsageError) as caught:
            await names.member_id(PROJECT, "Nobody")
        assert "@" not in str(caught.value) and "Alex, Sam, p-3" in str(caught.value)

    asyncio.run(run())
