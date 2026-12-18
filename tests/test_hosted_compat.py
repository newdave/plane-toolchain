"""Contracts for the translation between the hosted server's shapes and the facade's shapes."""

import pytest
from plane_toolchain.connection import (
    ToolError,
    hosted_arguments,
    hosted_field_names,
    legacy_envelope,
    legacy_result,
)

OFFSET_PAGE = {
    "data": [{"id": "a"}, {"id": "b"}],
    "pagination": {"style": "offset"},
    "next": 2,
    "previous": None,
    "total_count": 5,
}
CURSOR_PAGE = {
    "data": [{"id": "a"}],
    "has_more": True,
    "next_cursor": "opaque",
    "pagination": {"style": "cursor"},
}


def test_an_offset_page_becomes_a_results_page_whose_cursor_names_the_offset():
    page = legacy_envelope(OFFSET_PAGE)

    assert page == {
        "results": [{"id": "a"}, {"id": "b"}],
        "total_count": 5,
        "next_page_results": True,
        "next_cursor": "offset:2",
    }


def test_the_last_offset_page_reports_no_further_page():
    last = legacy_envelope({**OFFSET_PAGE, "next": None})

    assert last["next_page_results"] is False
    assert last["next_cursor"] is None


def test_a_cursor_page_keeps_its_own_cursor():
    page = legacy_envelope(CURSOR_PAGE)

    assert page == {"results": [{"id": "a"}], "next_page_results": True, "next_cursor": "opaque"}


@pytest.mark.parametrize(
    "answer",
    [
        {"results": [{"id": 1}], "next_page_results": False},
        {"data": [1, 2]},
        {"id": "x", "data": "text", "pagination": {}},
        [{"id": 1}],
        None,
    ],
)
def test_any_other_answer_passes_through_unchanged(answer):
    assert legacy_envelope(answer) is answer


def test_requested_fields_use_the_hosted_names():
    assert hosted_field_names("id, name,state,labels,assignees,project,priority") == (
        "id,name,state_id,label_ids,assignee_ids,project_id,priority"
    )


def test_an_empty_cursor_is_left_out_and_the_fields_are_renamed():
    sent = hosted_arguments({"action": "list", "cursor": "", "per_page": 100, "fields": "state"})

    assert sent == {"action": "list", "per_page": 100, "fields": "state_id"}


def test_an_offset_cursor_is_sent_as_the_offset():
    sent = hosted_arguments({"action": "list", "cursor": "offset:200"})

    assert sent == {"action": "list", "offset": 200}


def test_an_opaque_cursor_is_sent_unchanged():
    assert hosted_arguments({"cursor": "opaque"}) == {"cursor": "opaque"}


def test_a_malformed_offset_cursor_is_refused_before_any_request():
    with pytest.raises(ToolError, match="Invalid MCP pagination"):
        hosted_arguments({"cursor": "offset:abc"})


def test_the_arguments_of_the_caller_are_not_changed():
    arguments = {"cursor": "", "fields": "state"}

    hosted_arguments(arguments)

    assert arguments == {"cursor": "", "fields": "state"}


def test_work_item_rows_also_carry_the_project_under_its_old_name():
    page = legacy_result("workitem", {**OFFSET_PAGE, "data": [{"id": "a", "project_id": "p"}]})
    single = legacy_result("workitem", {"id": "a", "project_id": "p"})

    assert page["results"] == [{"id": "a", "project_id": "p", "project": "p"}]
    assert single == {"id": "a", "project_id": "p", "project": "p"}


def test_rows_of_other_tools_are_not_given_a_project_key():
    page = legacy_result("state", {**OFFSET_PAGE, "data": [{"id": "s", "project_id": "p"}]})

    assert page["results"] == [{"id": "s", "project_id": "p"}]


def test_an_existing_project_key_is_never_overwritten():
    row = {"id": "a", "project_id": "p", "project": {"id": "p"}}

    assert legacy_result("workitem", row) == row


def test_a_work_item_row_also_carries_state_labels_and_assignees_under_their_old_names():
    row = {"id": "a", "state_id": "s", "label_ids": ["l"], "assignee_ids": ["u"]}

    assert legacy_result("workitem", row) == {
        **row,
        "state": "s",
        "labels": ["l"],
        "assignees": ["u"],
    }


def test_an_expanded_state_is_kept_beside_the_state_id():
    row = {"id": "a", "state_id": "s", "state": {"id": "s", "name": "Done"}}

    assert legacy_result("workitem", row) == row
