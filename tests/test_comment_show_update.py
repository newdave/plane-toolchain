"""Tests for the comment show and comment update verbs."""

import json

from plane_toolchain.connection import ClientRefused
from test_cli import OTHER, PROJECT, Fake, run

C1 = "00000000-0000-0000-0000-0000000000c1"
STORED = {
    "id": C1,
    "comment_html": "<p>Checked <strong>twice</strong></p>",
    "created_at": "2026-12-01T10:00:00Z",
}


def comment_call(action, **extra):
    arguments = {
        "action": action,
        "project_id": PROJECT,
        "workitem_id": OTHER,
        "comment_id": C1,
        **extra,
    }
    return "workitem_comment", arguments


def test_show_returns_the_lean_row_as_markdown(tmp_path):
    fake = Fake([STORED])
    code, out, _ = run(["comment", "show", OTHER, C1], fake, tmp_path)
    assert code == 0
    assert fake.calls == [comment_call("retrieve")]
    assert json.loads(out) == {
        "id": C1,
        "comment": "Checked **twice**",
        "created_at": "2026-12-01T10:00:00Z",
    }
    assert "<p>" not in out


def test_show_reports_a_404_as_not_found_on_this_task(tmp_path):
    fake = Fake([ClientRefused(404)])
    code, _, err = run(["comment", "show", OTHER, C1], fake, tmp_path)
    assert code != 0
    assert "not found on this task" in err
    assert "does not exist" not in err


def test_show_refuses_a_comment_that_is_not_a_uuid(tmp_path):
    fake = Fake()
    code, _, err = run(["comment", "show", OTHER, "nope"], fake, tmp_path)
    assert code != 0 and fake.calls == [] and "UUID" in err


def test_update_converts_markdown_and_verifies_from_the_response(tmp_path):
    stored = {"id": C1, "comment_html": "<p>New <em>text</em></p>", "updated_at": "now"}
    fake = Fake([stored])
    code, out, _ = run(["comment", "update", OTHER, C1, "--md", "New *text*"], fake, tmp_path)
    assert code == 0
    assert fake.calls == [comment_call("update", comment_html="<p>New <em>text</em></p>")]
    assert json.loads(out) == {"id": C1, "updated_at": "now"}


def test_update_refuses_an_html_body_before_any_call(tmp_path):
    fake = Fake()
    code, _, err = run(["comment", "update", OTHER, C1, "--md", "<p>HTML</p>"], fake, tmp_path)
    assert code != 0 and fake.calls == [] and "Markdown" in err


def test_update_requires_a_markdown_body(tmp_path):
    fake = Fake()
    code, _, _ = run(["comment", "update", OTHER, C1], fake, tmp_path)
    assert code != 0 and fake.calls == []


def test_update_mismatch_between_sent_and_stored_body_is_a_readback_error(tmp_path):
    other = {"id": C1, "comment_html": "<p>Something else</p>"}
    fake = Fake([other, other])
    code, _, err = run(["comment", "update", OTHER, C1, "--md", "New"], fake, tmp_path)
    assert code == 5 and "readback" in err
    assert [c[1]["action"] for c in fake.calls] == ["update", "retrieve"]


def test_update_settles_a_response_without_a_body_with_one_retrieve(tmp_path):
    fake = Fake([{"id": C1}, {"id": C1, "comment_html": "<p>New</p>"}])
    code, out, _ = run(["comment", "update", OTHER, C1, "--md", "New"], fake, tmp_path)
    assert code == 0 and json.loads(out) == {"id": C1}
    assert [c[1]["action"] for c in fake.calls] == ["update", "retrieve"]


def test_update_reports_a_404_as_not_found_on_this_task(tmp_path):
    fake = Fake([ClientRefused(404)])
    code, _, err = run(["comment", "update", OTHER, C1, "--md", "New"], fake, tmp_path)
    assert code != 0 and "not found on this task" in err
