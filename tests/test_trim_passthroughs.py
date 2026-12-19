"""Large hosted passthrough results are trimmed unless the caller asks for the full result."""

import asyncio
import base64
import hashlib
import json

from plane_toolchain.module_verbs import lean_module
from plane_toolchain.relation_verbs import lean_relations
from plane_toolchain.lean_reads import trim_pql_error
from plane_toolchain.lean_reads import ReadSession
from plane_toolchain.verbs import VerbSession
from test_facade import PROJECT, schema

PAGE_ID = "00000000-0000-0000-0000-0000000000a1"
HTML = "<h2>Scope</h2><p>" + "Body text. " * 40 + "</p>"
DOCUMENT = {"type": "doc", "content": [{"type": "paragraph", "text": "Body text. " * 40}]}
PAGE_RESULT = {
    "id": PAGE_ID,
    "name": "Plan",
    "description_stripped": "Scope Body text. " * 40,
    "description_html": HTML,
    "description_binary": base64.b64encode(HTML.encode() * 3).decode(),
    "description": DOCUMENT,
    "description_json": DOCUMENT,
    "created_at": "2026-12-12T00:00:00Z",
    "updated_at": "2026-12-12T00:01:00Z",
    "owned_by": "owner",
    "anchor": "anchor",
    "workspace": "w",
    "projects": [PROJECT],
    "access": 1,
    "is_locked": False,
    "archived_at": None,
    "parent_id": None,
    "collection_id": None,
    "page_collection_id": None,
}
PQL_ERROR = {
    "error": "Unknown field flavour",
    "failed_pql": "flavour = 1",
    "pql_reference": "Reference line.\n" * 600,
    "hint": "See the reference below.",
    "results": [],
}


async def session(result):
    listing = await schema()

    async def call(name, arguments):
        return listing if name == "tools/list" else result

    return VerbSession(call)


def size(value):
    return len(json.dumps(value, separators=(",", ":")))


def test_raw_page_update_keeps_identity_and_a_body_check():
    async def go():
        verbs = await session(PAGE_RESULT)
        arguments = {"project_id": PROJECT, "page_id": PAGE_ID, "name": "Plan"}
        return await verbs.raw("page", "update", arguments)

    result = asyncio.run(go())
    assert result == {
        "id": PAGE_ID,
        "name": "Plan",
        "access": 1,
        "updated_at": "2026-12-12T00:01:00Z",
        "body_length": len(HTML),
        "body_sha256": hashlib.sha256(HTML.encode()).hexdigest()[:16],
    }
    assert size(result) < size(PAGE_RESULT) / 10


def test_raw_full_converts_the_html_and_keeps_the_other_fields():
    async def go():
        verbs = await session(PAGE_RESULT)
        arguments = {"project_id": PROJECT, "page_id": PAGE_ID, "name": "Plan"}
        return await verbs.raw("page", "update", arguments, full=True)

    expected = {k: v for k, v in PAGE_RESULT.items() if k != "description_html"}
    expected["description"] = "## Scope\n\n" + "Body text. " * 40
    result = asyncio.run(go())
    assert "description_html" not in result
    assert result["description"].startswith("## Scope")
    assert {k: v for k, v in result.items() if k != "description"} == {
        k: v for k, v in expected.items() if k != "description"
    }


def test_raw_other_results_are_not_trimmed():
    async def go():
        verbs = await session({"id": PROJECT, "name": "P", "description_html": HTML})
        return await verbs.raw("project", "retrieve", {"project_id": PROJECT})

    result = asyncio.run(go())
    assert "description_html" not in result and result["description"].startswith("## Scope")


def test_pql_error_drops_the_reference_and_points_at_it():
    result = trim_pql_error(PQL_ERROR)
    assert "pql_reference" not in result and "results" not in result
    assert result["error"] == PQL_ERROR["error"] and result["failed_pql"] == "flavour = 1"
    assert "task pql" in result["hint"]
    assert size(result) < size(PQL_ERROR) / 10
    assert trim_pql_error({"results": [1]}) == {"results": [1]}
    assert trim_pql_error([1]) == [1]


def test_task_list_and_count_return_the_trimmed_pql_error():
    for method in ("task_list", "task_count"):

        async def call(name, arguments):
            return dict(PQL_ERROR)

        result = asyncio.run(getattr(ReadSession(call), method)(PROJECT, pql="flavour = 1"))
        assert "pql_reference" not in result and "task pql" in result["hint"]


def test_raw_workitem_list_trims_the_pql_error_unless_full():
    async def go(full):
        verbs = await session(dict(PQL_ERROR))
        arguments = {"project_id": PROJECT, "fields": "id", "pql": "flavour = 1"}
        return await verbs.raw("workitem", "search", arguments, full=full)

    assert "pql_reference" not in asyncio.run(go(False))
    assert "pql_reference" in asyncio.run(go(True))


def test_relation_rows_are_grouped_without_empty_groups():
    listing = {
        "dependencies": {
            "blocked_by": [
                {
                    "id": "1",
                    "project_id": PROJECT,
                    "sequence_id": 7,
                    "project_identifier": "PTC",
                    "name": "Blocker",
                    "state": {"id": "s", "name": "Todo"},
                }
            ],
            "blocking": [],
        },
        "custom": {"duplicate_of": [{"id": "2", "identifier": "PTC-9", "name": "Twin"}]},
    }
    assert lean_relations(listing) == {
        "blocked_by": [{"id": "1", "identifier": "PTC-7", "name": "Blocker"}],
        "duplicate_of": [{"id": "2", "identifier": "PTC-9", "name": "Twin"}],
    }
    assert lean_relations({"dependencies": {}, "custom": {}}) == {}


def test_module_drops_null_fields():
    module = {"id": "m", "name": "Facade", "description": None, "status": "planned", "lead": None}
    assert lean_module(module) == {"id": "m", "name": "Facade", "status": "planned"}
