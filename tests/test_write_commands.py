import pytest
from test_cli import Fake, run, OTHER, PROJECT, W1
from plane_toolchain.markdown import to_html, structure

BODY = "## Context\n\nWhy.\n\n## Scope\n\n* Change\n\n## Acceptance\n\n* Works"


def test_create_missing_acceptance_refused_before_connection(tmp_path):
    fake = Fake()
    code, _, err = run(
        [
            "task",
            "create",
            "--name",
            "Task",
            "--priority",
            "high",
            "--md",
            "## Context\nWhy\n## Scope\n* Change",
        ],
        fake,
        tmp_path,
    )
    assert code == 2 and fake.entered == 0 and "Acceptance" in err


def test_create_none_priority_refused_before_connection(tmp_path):
    fake = Fake()
    code, _, _ = run(
        ["task", "create", "--name", "Task", "--priority", "none", "--md", BODY], fake, tmp_path
    )
    assert code == 2 and fake.entered == 0


def test_create_stores_layout_and_confirms_response(tmp_path):
    html = to_html(BODY)
    fake = Fake(
        [
            {
                "id": OTHER,
                "sequence_id": 7,
                "name": "Task",
                "priority": "high",
                "description_html": html,
            }
        ]
    )
    code, out, err = run(
        ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY], fake, tmp_path
    )
    assert code == 0, err
    assert len(fake.calls) == 1
    assert fake.calls[0][1]["description_html"] == html
    assert "<h2>Scope</h2>" in html and "<ul>" in html
    assert "sequence_id" in out


def test_create_reads_the_task_back_when_the_response_omits_the_body(tmp_path):
    """Hosted Plane answers a create with a summary that has no description."""
    summary = {"id": OTHER, "identifier": "PTC-7", "name": "Task", "priority": "high"}
    fake = Fake([summary, dict(summary, description_html=to_html(BODY))])
    code, out, err = run(
        ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY], fake, tmp_path
    )
    assert code == 0, err
    assert [a["action"] for _, a in fake.calls] == ["create", "retrieve"]
    assert "PTC-7" in out


def test_a_failed_create_readback_never_calls_the_sent_parent_unattempted(tmp_path):
    """The parent travels in the create itself, so only later steps were not attempted."""
    summary = {"id": OTHER, "name": "Other", "priority": "high"}
    fake = Fake([{"id": W1, "project": PROJECT, "parent": None}, summary, summary])
    argv = ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY]
    code, _, err = run([*argv, "--parent", W1], fake, tmp_path)
    assert code == 5 and OTHER in err and "parent" not in err


def test_section_update_reads_the_body_back_when_the_response_omits_it(tmp_path):
    old = to_html(BODY)
    new = old.replace("<li>Works</li>", "<li>Better</li>")
    fake = Fake(
        [
            {"description_html": old},
            {"description_html": old},
            {"id": OTHER},
            {"id": OTHER, "description_html": new},
        ]
    )
    code, _, err = run(
        ["task", "update", OTHER, "--section", "Acceptance", "--md", "* Better"], fake, tmp_path
    )
    assert code == 0, err
    assert [a["action"] for _, a in fake.calls] == ["retrieve", "retrieve", "update", "retrieve"]


def test_section_update_preserves_other_structure_and_only_converts_changed_section(tmp_path):
    old = to_html(BODY)
    new = old.replace("<li>Works</li>", "<li>Better</li>")
    fake = Fake(
        [
            {"description_html": old},
            {"description_html": old},
            {"id": OTHER, "description_html": new},
        ]
    )
    code, _, err = run(
        ["task", "update", OTHER, "--section", "Acceptance", "--md", "* Better"], fake, tmp_path
    )
    assert code == 0, err
    assert [a["action"] for _, a in fake.calls] == ["retrieve", "retrieve", "update"]
    assert structure(fake.calls[2][1]["description_html"]) == structure(new)


@pytest.mark.parametrize("heading", ["Other", "Scope"])
def test_unknown_duplicate_stored_heading_prevents_write(tmp_path, heading):
    fake = Fake([{"description_html": to_html(BODY) + "<h2>" + heading + "</h2>"}])
    code, _, err = run(
        ["task", "update", OTHER, "--section", "Acceptance", "--md", "* Better"], fake, tmp_path
    )
    assert code == 2 and heading in err
    assert len(fake.calls) == 1


def test_comment_markdown_uses_create_response(tmp_path):
    fake = Fake([{"id": "comment", "comment_html": "<p><strong>Hi</strong></p>"}])
    code, _, err = run(["comment", "add", OTHER, "--md", "**Hi**"], fake, tmp_path)
    assert code == 0, err
    assert len(fake.calls) == 1
    assert fake.calls[0][1]["comment_html"] == "<p><strong>Hi</strong></p>"


@pytest.mark.parametrize(
    ("section", "body"),
    [
        ("Acceptance", "# Break\n\n* x"),
        ("Scope", "paragraph"),
        ("Acceptance", "paragraph"),
        ("Nested", "* x"),
    ],
)
def test_section_edit_cannot_break_task_layout(tmp_path, section, body):
    fake = Fake([{"description_html": to_html(BODY) + "<h3>Nested</h3>"}])
    code, _, _ = run(["task", "update", OTHER, "--section", section, "--md", body], fake, tmp_path)
    assert code == 2
    assert not any(args["action"] == "update" for _, args in fake.calls)


def test_create_warns_for_large_description(tmp_path, capsys):
    body = BODY.replace("Why.", "é" * 800)
    html = to_html(body)
    fake = Fake(
        [
            {
                "id": OTHER,
                "sequence_id": 1,
                "name": "Task",
                "priority": "high",
                "description_html": html,
            }
        ]
    )
    code, _, _ = run(
        ["task", "create", "--name", "Task", "--priority", "high", "--md", body], fake, tmp_path
    )
    assert code == 0
    assert "1,500" in capsys.readouterr().err


@pytest.mark.parametrize(
    "changed", [{"name": "Other"}, {"priority": "low"}, {"description_html": "<p>Lost</p>"}]
)
def test_create_mismatched_response_reports_created_id(tmp_path, changed):
    result = {
        "id": OTHER,
        "name": "Task",
        "priority": "high",
        "description_html": to_html(BODY),
        **changed,
    }
    fake = Fake([result, result])
    code, _, err = run(
        ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY], fake, tmp_path
    )
    assert code == 5 and OTHER in err
    assert [a["action"] for _, a in fake.calls] == ["create", "retrieve"]


def test_create_missing_id_fails_verification(tmp_path):
    fake = Fake([{}])
    code, _, _ = run(
        ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY], fake, tmp_path
    )
    assert code == 5


def test_create_dependency_in_another_project_names_the_dependency(tmp_path):
    fake = Fake([{"project": OTHER, "id": W1}])
    code, _, err = run(
        ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY]
        + ["--blocked-by", "ABC-1"],
        fake,
        tmp_path,
    )
    assert code == 2 and "Dependency ABC-1 is not in the project" in err
    assert "--project" not in err


def test_create_adds_module_and_dependencies_without_retry(tmp_path):
    from test_cli import W2

    html = to_html(BODY)
    created = {
        "id": OTHER,
        "sequence_id": 1,
        "name": "Task",
        "priority": "high",
        "description_html": html,
    }
    fake = Fake(
        [
            {"project": PROJECT, "id": W1},
            {"id": W2},
            created,
            None,
            {"results": [{"id": OTHER}]},
            {},
            {"dependencies": {"blocked_by": [{"id": W1}]}},
        ]
    )
    code, _, err = run(
        [
            "task",
            "create",
            "--name",
            "Task",
            "--priority",
            "high",
            "--md",
            BODY,
            "--module",
            W2,
            "--blocked-by",
            "PTC-1",
        ],
        fake,
        tmp_path,
    )
    assert code == 0, err
    assert [a["action"] for _, a in fake.calls] == [
        "retrieve_by_identifier",
        "retrieve",
        "create",
        "manage_workitems",
        "list_workitems",
        "create",
        "list",
    ]
    assert fake.calls[3][1]["add_ids"] == OTHER
    assert fake.calls[5][1]["relation_type"] == "blocked_by"


def test_create_failed_followup_reports_task_id(tmp_path):
    from test_cli import W2

    created = {"id": OTHER, "name": "Task", "priority": "high", "description_html": to_html(BODY)}
    fake = Fake([{"id": W2}, created, None, {"results": []}])
    code, _, err = run(
        ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY, "--module", W2],
        fake,
        tmp_path,
    )
    assert code == 5 and OTHER in err and "retrying" in err
    assert len(fake.calls) == 4


@pytest.mark.parametrize("options", [["--module", "bad"], ["--blocked-by", "bad"], ["--name", " "]])
def test_create_invalid_options_before_connection(tmp_path, options):
    fake = Fake()
    code, _, _ = run(
        ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY, *options],
        fake,
        tmp_path,
    )
    assert code == 2 and fake.entered == 0


@pytest.mark.parametrize("options", [[], ["--md", "x", "--md-file", "x"]])
def test_create_requires_one_markdown_source(tmp_path, options):
    fake = Fake()
    code, _, _ = run(
        ["task", "create", "--name", "Task", "--priority", "high", *options], fake, tmp_path
    )
    assert code == 2 and fake.entered == 0


def test_markdown_file_and_stdin_sources(tmp_path, monkeypatch):
    import io

    path = tmp_path / "body.md"
    path.write_text(BODY)
    created = {"id": OTHER, "name": "Task", "priority": "high", "description_html": to_html(BODY)}
    fake = Fake([created])
    assert (
        run(
            ["task", "create", "--name", "Task", "--priority", "high", "--md-file", str(path)],
            fake,
            tmp_path,
        )[0]
        == 0
    )
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(BODY.encode())))
    assert (
        run(
            ["task", "create", "--name", "Task", "--priority", "high", "--md-file", "-"],
            Fake([created]),
            tmp_path,
        )[0]
        == 0
    )


def test_update_detects_changed_untouched_structure(tmp_path):
    old = to_html(BODY)
    updated = old.replace("<li>Works</li>", "<li>Better</li>").replace(
        "<p>Why.</p>", "<blockquote>Why.</blockquote>"
    )
    changed = {"description_html": updated}
    fake = Fake([{"description_html": old}, {"description_html": old}, changed, changed])
    assert (
        run(
            ["task", "update", OTHER, "--section", "Acceptance", "--md", "* Better"], fake, tmp_path
        )[0]
        == 5
    )


@pytest.mark.parametrize(
    "options",
    [
        ["--section", "Acceptance"],
        ["--md", "* Better"],
        ["--section", "Acceptance", "--md", "* Better", "--name", "x"],
    ],
)
def test_update_requires_section_and_markdown_without_other_fields(tmp_path, options):
    fake = Fake()
    assert run(["task", "update", OTHER, *options], fake, tmp_path)[0] == 2
    assert not fake.calls


def test_script_payload_escaped_in_task_create(tmp_path):
    body = BODY.replace("Why.", "<script>alert(1)</script>")
    fake = Fake(
        [{"id": OTHER, "name": "Task", "priority": "high", "description_html": to_html(body)}]
    )
    assert (
        run(
            ["task", "create", "--name", "Task", "--priority", "high", "--md", body], fake, tmp_path
        )[0]
        == 0
    )
    assert "<script>" not in fake.calls[0][1]["description_html"]
    assert "&lt;script&gt;" in fake.calls[0][1]["description_html"]


def test_section_refuses_missing_heading_without_write(tmp_path):
    fake = Fake([{"description_html": to_html("## Context\nWhy")}])
    assert (
        run(["task", "update", OTHER, "--section", "Notes", "--md", "extra"], fake, tmp_path)[0]
        == 2
    )
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    "options", [{"name": " "}, {"priority": "none"}, {"module": "bad"}, {"dependencies": ["bad"]}]
)
def test_core_validates_before_hosted_calls(options):
    import asyncio
    from plane_toolchain.write_commands import WriteSession
    from plane_toolchain.errors import UsageError

    async def call(*args):
        pytest.fail("validation must precede hosted calls")

    kwargs = {"project": PROJECT, "name": "Task", "priority": "high", "markdown": BODY, **options}
    with pytest.raises(UsageError):
        asyncio.run(WriteSession(call).task_create(**kwargs))


def test_missing_module_prevents_create(tmp_path):
    from test_cli import W2

    fake = Fake([{}])
    code, _, err = run(
        ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY, "--module", W2],
        fake,
        tmp_path,
    )
    assert code == 2 and "Module" in err
    assert len(fake.calls) == 1


def test_markdown_refusal_before_connection(tmp_path):
    fake = Fake()
    code, _, err = run(
        [
            "task",
            "create",
            "--name",
            "Task",
            "--priority",
            "high",
            "--md",
            BODY.replace("Why.", "> quote"),
        ],
        fake,
        tmp_path,
    )
    assert code == 2 and "blockquote" in err and fake.entered == 0


def test_edit_refuses_layout_name_at_wrong_heading_level(tmp_path):
    old = to_html(BODY).replace("<h2>Scope</h2>", "<h3>Scope</h3>")
    fake = Fake([{"description_html": old}])
    code, _, err = run(
        ["task", "update", OTHER, "--section", "Scope", "--md", "* x"], fake, tmp_path
    )
    assert code == 2 and "level-2" in err and len(fake.calls) == 1


@pytest.mark.parametrize(
    "argv",
    [
        ["task", "create", "--name", "Task", "--priority", "high", "--md", BODY],
        ["task", "update", OTHER],
    ],
)
@pytest.mark.parametrize("option", ["--external-id", "--external-source"])
def test_task_writes_have_no_external_id_options(tmp_path, argv, option):
    fake = Fake([])
    code, _, _ = run(argv + [option, "g1"], fake, tmp_path)
    assert code == 2 and not fake.calls


def test_section_update_refuses_a_body_changed_between_the_read_and_the_write(tmp_path):
    old = to_html(BODY)
    changed = old.replace("<li>Works</li>", "<li>Edited elsewhere</li>")
    fake = Fake([{"description_html": old}, {"description_html": changed}])
    code, _, err = run(
        ["task", "update", OTHER, "--section", "Acceptance", "--md", "* Better"], fake, tmp_path
    )
    assert code == 6 and "Task description changed since it was read" in err
    assert [a["action"] for _, a in fake.calls] == ["retrieve", "retrieve"]


# Plane's editor turns each whitespace text node between blocks into an empty paragraph,
# or an empty bullet inside a list, and saves that back when the task is opened.
DAMAGED = (
    "<h2>Context</h2><p>\n</p><p>Why.</p><h2>Scope</h2>"
    "<ul><li><p>\n</p></li><li><p>Change</p></li><li><p>\n</p></li></ul>"
    "<h2>Acceptance</h2><ul><li><p>Works</p></li></ul>"
)


def test_markdown_writes_send_no_whitespace_between_blocks():
    html = to_html(BODY.replace("* Change", "* Change\n* `code` (more)\n\n```\na\n\n b\n```"))
    assert ">\n<" not in html.replace("<pre><code>a\n\n b\n</code></pre>", "")
    assert "<pre><code>a\n\n b\n</code></pre>" in html
    assert to_html("Line `a`\n`b`") == "<p>Line <code>a</code>\n<code>b</code></p>"


def test_html_input_is_compacted(tmp_path):
    fake = Fake([None, {"description_html": "<ul><li>A</li></ul>"}])
    code, _, err = run(
        ["task", "update", OTHER, "--html", "<ul>\n<li>A</li>\n</ul>\n"], fake, tmp_path
    )
    assert code == 0, err
    assert fake.calls[0][1]["description_html"] == "<ul><li>A</li></ul>"


def test_repair_removes_empty_items_and_verifies(tmp_path):
    repaired = to_html(BODY)
    fake = Fake(
        [
            {"description_html": DAMAGED},
            {"description_html": DAMAGED},
            {"id": OTHER, "description_html": repaired},
        ]
    )
    code, out, err = run(["task", "repair", OTHER], fake, tmp_path)
    assert code == 0, err
    assert [a["action"] for _, a in fake.calls] == ["retrieve", "retrieve", "update"]
    assert structure(fake.calls[2][1]["description_html"]) == structure(repaired)
    assert '"empty_list_items_removed": 2' in out


def test_repair_of_a_clean_task_writes_nothing(tmp_path):
    fake = Fake([{"description_html": to_html(BODY)}])
    code, out, err = run(["task", "repair", OTHER], fake, tmp_path)
    assert code == 0, err
    assert [a["action"] for _, a in fake.calls] == ["retrieve"]
    assert '"repaired": false' in out


def test_section_update_also_repairs_other_sections(tmp_path):
    new = to_html(BODY.replace("* Works", "* Better"))
    fake = Fake(
        [
            {"description_html": DAMAGED},
            {"description_html": DAMAGED},
            {"id": OTHER, "description_html": new},
        ]
    )
    code, _, err = run(
        ["task", "update", OTHER, "--section", "Acceptance", "--md", "* Better"], fake, tmp_path
    )
    assert code == 0, err
    assert structure(fake.calls[2][1]["description_html"]) == structure(new)


# A body Plane stored with newlines between blocks shows no empty bullets until someone opens it
# in the editor, which then adds them. structure() cannot see this damage; repair must.
SPACED = (
    "<h2>Context</h2>\n<p>Why.</p>\n<h2>Scope</h2>\n<ul>\n<li><p>Change</p></li>\n</ul>\n"
    "<h2>Acceptance</h2>\n<ul>\n<li><p>Works</p></li>\n</ul>"
)


def test_repair_compacts_a_body_whose_only_damage_is_whitespace(tmp_path):
    from plane_toolchain.markdown import clean

    fake = Fake(
        [
            {"description_html": SPACED},
            {"description_html": SPACED},
            {"id": OTHER, "description_html": clean(SPACED)},
        ]
    )
    code, out, err = run(["task", "repair", OTHER], fake, tmp_path)
    assert code == 0, err
    assert [a["action"] for _, a in fake.calls] == ["retrieve", "retrieve", "update"]
    sent = fake.calls[2][1]["description_html"]
    assert ">\n<" not in sent and structure(sent) == structure(SPACED)
    assert '"repaired": true' in out and '"whitespace_compacted": true' in out


def test_repair_refuses_a_stored_body_that_still_has_whitespace(tmp_path):
    fake = Fake([{"id": OTHER, "description_html": SPACED}] * 3)
    code, _, _ = run(["task", "repair", OTHER], fake, tmp_path)
    assert code != 0
    assert [a["action"] for _, a in fake.calls] == ["retrieve", "retrieve", "update"]


@pytest.mark.parametrize(
    "argv",
    [
        ["task", "repair"],
        ["task", "repair", OTHER, "--all"],
        ["task", "repair", OTHER, "--apply"],
        ["task", "repair", OTHER, "--every-project"],
    ],
)
def test_repair_needs_one_task_or_a_bulk_scope(argv, tmp_path):
    fake = Fake([])
    code, _, err = run(argv, fake, tmp_path)
    assert code == 2 and "--all or --every-project" in err
    assert not fake.calls


class Scripted:
    """Answer hosted calls from a handler, recording each call."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    async def __call__(self, name, args):
        self.calls.append((name, dict(args)))
        result = self.handler(name, args, len(self.calls))
        if isinstance(result, BaseException):
            raise result
        return result


def bulk_id(project_id, number):
    """A task UUID that carries its project number, as hosted task ids are UUIDs."""
    return f"0000000{project_id[1]}-0000-4000-8000-00000000000{number}"


def bulk_tasks(project_id):
    return {
        "results": [
            {"id": bulk_id(project_id, 1), "sequence_id": 1, "description_html": SPACED},
            {"id": bulk_id(project_id, 2), "sequence_id": 2, "description_html": to_html(BODY)},
            {"id": bulk_id(project_id, 3), "sequence_id": 3, "description_html": DAMAGED},
        ],
        "next_page_results": False,
    }


def test_bulk_repair_dry_run_writes_nothing_and_names_the_tasks():
    import asyncio
    from plane_toolchain.verbs import VerbSession

    def handler(name, args, _):
        if name == "project":
            return {"id": PROJECT, "identifier": "PTC"}
        return bulk_tasks(args["project_id"])

    call = Scripted(handler)
    result = asyncio.run(VerbSession(call).execute("task", "repair", {"all": True}, PROJECT))
    assert result == {
        "scope": "project",
        "applied": False,
        "projects": 1,
        "checked": 3,
        "affected": ["PTC-1", "PTC-3"],
        "repaired": 0,
        "failed": [],
    }
    assert all(args["action"] in {"retrieve", "list"} for _, args in call.calls)


def test_bulk_repair_applies_across_the_workspace_and_reports_failures():
    import asyncio
    from plane_toolchain.connection import RateLimited
    from plane_toolchain.markdown import clean
    from plane_toolchain.write_commands import WriteSession

    stored = {}
    limited = []

    def handler(name, args, count):
        if name == "project":
            return {
                "results": [{"id": "p1", "identifier": "AA"}, {"id": "p2", "identifier": "BB"}],
                "next_page_results": False,
            }
        if args["action"] == "list":
            return bulk_tasks(args["project_id"])
        task = args["workitem_id"]
        if args["action"] == "update":
            if task == bulk_id("p1", 1) and not limited:
                limited.append(count)
                return RateLimited(retry_after=7)
            stored[task] = args["description_html"]
            return {"id": task, "description_html": args["description_html"]}
        if task == bulk_id("p2", 3):
            # Another client edits p2-3 between repair's read and its pre-write reread.
            reads = [a for _, a in call.calls if a.get("workitem_id") == task]
            return {"description_html": DAMAGED if len(reads) == 1 else SPACED}
        source = bulk_tasks(f"p{task[7]}")["results"]
        return {"description_html": next(r for r in source if r["id"] == task)["description_html"]}

    call = Scripted(handler)
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    result = asyncio.run(
        WriteSession(call, sleep=sleep).task_repair_bulk(PROJECT, every_project=True, apply=True)
    )
    assert result["scope"] == "workspace" and result["applied"] is True
    assert result["projects"] == 2 and result["checked"] == 6
    assert result["affected"] == ["AA-1", "AA-3", "BB-1", "BB-3"]
    assert result["repaired"] == 3
    assert [f["task"] for f in result["failed"]] == ["BB-3"]
    assert "changed since it was read" in result["failed"][0]["error"]
    assert waits == [7]
    assert stored[bulk_id("p1", 1)] == clean(SPACED) and ">\n<" not in stored[bulk_id("p1", 1)]
