"""ids.py helpers."""

import pytest

from plane_toolchain import ids

UPPER = "0123ABCD-0123-4567-89AB-0123456789AB"
LOWER = UPPER.lower()


@pytest.mark.parametrize(
    "value",
    [
        UPPER,
        LOWER,
        "{" + LOWER + "}",
        "urn:uuid:" + LOWER,
        LOWER.replace("-", ""),
    ],
)
def test_uuid_forms_canonicalise(value):
    assert ids.is_uuid(value)
    assert ids.canonical(value) == LOWER


@pytest.mark.parametrize("value", ["", "PTC-12", "not-a-uuid", LOWER[:-1], LOWER + "0"])
def test_non_uuid_refused(value):
    assert not ids.is_uuid(value)
    with pytest.raises(ValueError):
        ids.canonical(value)


@pytest.mark.parametrize("value", ["PTC-12", "a1-9", "Ab2-100"])
def test_identifier_accepts(value):
    assert ids.IDENTIFIER.fullmatch(value)


@pytest.mark.parametrize("value", ["PTC", "12-PTC", "PTC-", "PTC-1x", "PTC-12 ", "-1", LOWER])
def test_identifier_rejects(value):
    assert not ids.IDENTIFIER.fullmatch(value)


def test_relation_types_are_distinct():
    assert len(set(ids.RELATION_TYPES)) == 6
