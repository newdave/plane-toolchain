"""Argument names that agents guess: accepted when unambiguous, explained when not."""

import pytest

from plane_toolchain.errors import UsageError
from plane_toolchain.task_writes import validate_create_setup
from plane_toolchain.verbs import ARGUMENTS, validate_arguments


@pytest.mark.parametrize(
    ("group", "action", "guessed", "real"),
    [
        ("task", "create", "description", "markdown"),
        ("task", "create", "body", "markdown"),
        ("task", "create", "title", "name"),
        ("task", "update", "body", "markdown"),
        ("task", "update", "description", "markdown"),
        ("task", "show", "id", "ref"),
        ("task", "show", "identifier", "ref"),
        ("task", "show", "task", "ref"),
        ("task", "list", "limit", "per_page"),
        ("comment", "add", "markdown", "body"),
        ("comment", "add", "comment", "body"),
        ("comment", "add", "task", "ref"),
        ("comment", "update", "markdown", "body"),
        ("comment", "list", "task", "ref"),
        ("comment", "list", "identifier", "ref"),
        ("page", "create", "markdown", "body"),
        ("page", "patch", "markdown", "body"),
        ("page", "show", "page", "page_id"),
        ("page", "show", "ref", "page_id"),
        ("page", "show", "id", "page_id"),
    ],
)
def test_an_unambiguous_guess_is_taken_as_the_real_argument(group, action, guessed, real):
    value = 5 if real == "per_page" else "value"
    arguments = {guessed: value}
    validate_arguments(group, action, arguments)
    assert arguments == {real: value}


def test_task_show_takes_refs_as_the_list_form_of_ref():
    arguments = {"refs": ["PTC-1", "PTC-2"]}
    validate_arguments("task", "show", arguments)
    assert arguments == {"ref": ["PTC-1", "PTC-2"]}


def test_validating_twice_changes_nothing():
    """The core validates before connecting and again at the execution boundary."""
    arguments = {"title": "T", "description": "D"}
    validate_arguments("task", "create", arguments)
    first = dict(arguments)
    validate_arguments("task", "create", arguments)
    assert arguments == first


@pytest.mark.parametrize(
    "arguments", [{"body": "a", "markdown": "b"}, {"description": "a", "body": "b"}]
)
def test_two_values_for_one_argument_are_refused(arguments):
    with pytest.raises(UsageError, match="markdown"):
        validate_arguments("task", "create", arguments)


def test_an_alias_of_one_verb_is_not_an_alias_elsewhere():
    """description is a real argument of the state verbs and must stay one."""
    arguments = {"name": "n", "description": "d"}
    validate_arguments("task", "state_create", arguments)
    assert arguments == {"name": "n", "description": "d"}


def test_a_refusal_names_the_rejected_and_the_allowed_arguments():
    with pytest.raises(UsageError) as refused:
        validate_arguments("task", "search", {"query": "x", "colour": 1, "shape": 2})
    message = str(refused.value)
    assert message.startswith("Unsupported verb arguments for task search: colour, shape")
    assert "Allowed: query" in message


def test_a_long_or_unbounded_rejected_name_is_cut():
    with pytest.raises(UsageError) as refused:
        validate_arguments("task", "search", {"x" * 500: 1, **{f"k{i}": 1 for i in range(40)}})
    assert len(str(refused.value)) < 600


@pytest.mark.parametrize(
    ("group", "action", "name", "advice"),
    [
        ("task", "list", "state", "stateGroup"),
        ("task", "list", "query", "task search"),
        ("task", "update", "labels", "add_label"),
        ("task", "update", "add_labels", "add_label"),
        ("task", "show", "comments", "comment list"),
        ("task", "block", "comment", "question"),
    ],
)
def test_a_guess_with_no_safe_meaning_gets_advice(group, action, name, advice):
    assert name not in ARGUMENTS[(group, action)]
    with pytest.raises(UsageError, match=advice):
        validate_arguments(group, action, {name: "x"})


@pytest.mark.parametrize(
    "state_of_task",
    [
        lambda: validate_create_setup(None, ["awaiting-decision"], [], False),
        lambda: validate_update("add_label"),
        lambda: validate_update("remove_label"),
    ],
)
def test_the_awaiting_decision_refusal_says_what_to_call(state_of_task):
    with pytest.raises(UsageError) as refused:
        state_of_task()
    message = str(refused.value)
    assert "belongs to task block and task unblock" in message
    assert "question" in message or "call task unblock" in message


def validate_update(option):
    import argparse

    from plane_toolchain.task_writes import validate_update as validate_task_update

    fields = ("name", "state", "priority", "assign", "unassign", "parent", "section", "markdown")
    values = dict.fromkeys((*fields, "md", "md_file", "add_label", "remove_label"))
    validate_task_update(argparse.Namespace(**values | {option: "awaiting-decision"}))
