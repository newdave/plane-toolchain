"""Contract: every private plane-sdk method ce_tools.py calls exists on the pinned real SDK."""

import ast
import tomllib
from pathlib import Path

import pytest
from plane import PlaneClient
from plane_toolchain import ce_tools, mcp_deploy

ROOT = Path(__file__).resolve().parent.parent
# Helpers take the SDK resource itself as a parameter; map each to the client attribute it is.
PARAMETER_RESOURCES = {"intake": "client.intake"}


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return dotted(node.value) + "." + node.attr
    raise AssertionError(f"Unsupported sdk_private resource expression at line {node.lineno}")


def private_calls(source=None):
    """(client attribute path, method name) for each sdk_private(...) call in the source."""
    tree = ast.parse(source or Path(ce_tools.__file__).read_text())
    pairs = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "sdk_private"
        ):
            resource, name = node.args
            assert isinstance(name, ast.Constant), f"Dynamic method name at line {node.lineno}"
            path = dotted(resource)
            pairs.add((PARAMETER_RESOURCES.get(path, path), name.value))
    return pairs


def test_scan_finds_the_known_calls():
    assert {
        ("client.intake", "_get"),
        ("client.intake", "_patch"),
        ("client.pages", "_get"),
        ("client.pages", "_post"),
        ("client.pages", "_patch"),
        ("client.work_items.relations", "_get"),
    } <= private_calls()


def sdk_has(path, name):
    resource = PlaneClient(base_url="https://plane.invalid", api_key="unused")
    for part in path.split(".")[1:]:
        resource = getattr(resource, part)
    return callable(getattr(resource, name, None))


@pytest.mark.parametrize(("path", "name"), sorted(private_calls()))
def test_sdk_has_private_method(path, name):
    assert sdk_has(path, name)


def test_scan_reports_a_missing_method():
    pairs = private_calls('sdk_private(client.work_items, "_bogus")')
    assert pairs == {("client.work_items", "_bogus")}
    assert [pair for pair in pairs if not sdk_has(*pair)] == [("client.work_items", "_bogus")]


def test_locked_sdk_matches_tested_version():
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    locked = {p["name"]: p["version"] for p in lock["package"]}
    assert locked["plane-sdk"] == mcp_deploy.TESTED_VERSIONS["plane-sdk"]
