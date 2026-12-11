"""Self-hosted installs preserve owner-managed connections and reversible skill selection."""

import json
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
installer = load_installer()
apply, revert = installer["apply"], installer["revert"]
URL = "https://plane-mcp.example.test/http/mcp"
PATHS = installer["SELFHOSTED_SKILL_PATHS"]


def snapshot(path):
    return {p.relative_to(path): p.read_bytes() for p in path.rglob("*") if p.is_file()}


def connections(path, url=URL):
    (path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"plane": {"type": "http", "url": url}}})
    )
    (path / ".codex").mkdir(exist_ok=True)
    (path / ".codex/config.toml").write_text("[mcp_servers.plane]\nurl = " + json.dumps(url) + "\n")


def test_selfhosted_install_and_clean_revert(tmp_path):
    connections(tmp_path)
    original = snapshot(tmp_path)
    apply(tmp_path, platform="selfhosted")
    before = snapshot(tmp_path)
    apply(tmp_path)
    assert snapshot(tmp_path) == before
    for rel in PATHS:
        assert (tmp_path / rel).read_text() == installer["SELFHOSTED_SKILL"]
    assert not any((tmp_path / rel).exists() for rel in installer["SKILL_PATHS"])
    receipt = json.loads((tmp_path / ".plane/install.json").read_text())
    assert receipt["platform"] == "selfhosted"
    assert URL not in json.dumps(receipt)
    assert ".mcp.json" not in receipt["entries"]
    assert ".codex/config.toml" not in receipt["entries"]
    (tmp_path / "config/local.env").unlink()
    revert(tmp_path)
    assert snapshot(tmp_path) == original


@pytest.mark.parametrize(
    "url",
    [
        "http://plane.example.test/mcp",
        "https://user:password@plane.example.test/mcp",
        "https://plane.example.test/mcp?token=private",
        "https://plane.example.test/mcp#private",
        "https://mcp.plane.so/http/mcp",
        "https://plane.example.test:0/mcp",
        "https://plane.example.test:65536/mcp",
        "https://plane.example.test:bad/mcp",
        'https://plane.example.test/mcp"',
        "https://plane.example.test/mcp\n",
    ],
)
def test_invalid_endpoint_never_writes(tmp_path, url):
    connections(tmp_path, url)
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="credential-free HTTPS"):
        apply(tmp_path, platform="selfhosted")
    assert snapshot(tmp_path) == before


def test_missing_and_mismatched_connections_never_write(tmp_path):
    with pytest.raises(ValueError, match="matching owner-managed"):
        apply(tmp_path, platform="selfhosted")
    assert not list(tmp_path.iterdir())
    connections(tmp_path)
    (tmp_path / ".codex/config.toml").write_text(
        '[mcp_servers.plane]\nurl="https://other.example.test/mcp"\n'
    )
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="matching owner-managed"):
        apply(tmp_path, platform="selfhosted")
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "platform, alternate",
    [
        ("selfhosted", installer["SKILL_PATHS"]),
        ("cloud", PATHS),
    ],
)
def test_opposite_platform_skill_blocks_apply(tmp_path, platform, alternate):
    skill = tmp_path / alternate[0]
    skill.parent.mkdir(parents=True)
    skill.write_text("owner skill\n")
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="another Plane platform"):
        apply(tmp_path, platform=platform)
    assert snapshot(tmp_path) == before


def test_switching_platform_requires_revert(tmp_path):
    connections(tmp_path)
    apply(tmp_path, platform="selfhosted")
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="Platform changed"):
        apply(tmp_path, platform="cloud")
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("rel", PATHS)
def test_selfhosted_edited_skill_refuses_revert(tmp_path, rel):
    connections(tmp_path)
    apply(tmp_path, platform="selfhosted")
    path = tmp_path / rel
    path.write_text(path.read_text() + "owner edit\n")
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="changed since installation"):
        revert(tmp_path)
    assert snapshot(tmp_path) == before


def test_selfhosted_interrupted_install_resumes_recorded_platform(tmp_path, monkeypatch):
    connections(tmp_path)
    original = snapshot(tmp_path)
    actual = apply.__globals__["write"]
    failed = False

    def interrupt(path, text, mode=None):
        nonlocal failed
        if path.name == "SKILL.md" and not failed:
            failed = True
            raise OSError("simulated interrupted write")
        actual(path, text, mode)

    monkeypatch.setitem(apply.__globals__, "write", interrupt)
    with pytest.raises(OSError, match="simulated"):
        apply(tmp_path, platform="selfhosted")
    apply(tmp_path)
    assert all((tmp_path / rel).read_text() == installer["SELFHOSTED_SKILL"] for rel in PATHS)
    (tmp_path / "config/local.env").unlink()
    revert(tmp_path)
    assert snapshot(tmp_path) == original


def test_selfhosted_label_setup_never_uses_the_cloud_client(tmp_path):
    connections(tmp_path)
    apply(tmp_path, platform="selfhosted")
    with pytest.raises(ValueError, match="configured self-hosted MCP"):
        installer["label"](tmp_path, client=lambda *args: pytest.fail("unexpected REST call"))


EARLIER_SELFHOSTED_SKILL = ROOT / "tests/fixtures/plane-tasks-selfhosted-SKILL.md.v0"


def earlier_forms():
    text = EARLIER_SELFHOSTED_SKILL.read_text()
    return text, text.replace("\n", "\r\n")


@pytest.mark.parametrize("crlf", [False, True])
def test_earlier_selfhosted_skill_is_reported_outdated_and_reverts(tmp_path, capsys, crlf):
    connections(tmp_path)
    apply(tmp_path, platform="selfhosted")
    for rel in PATHS:
        (tmp_path / rel).write_bytes(earlier_forms()[crlf].encode())
    capsys.readouterr()
    apply(tmp_path)
    assert "skill is not the current version" in capsys.readouterr().out
    revert(tmp_path)
    assert not any((tmp_path / rel).exists() for rel in PATHS)


@pytest.mark.parametrize("crlf", [False, True])
def test_update_refreshes_an_earlier_selfhosted_skill(tmp_path, crlf):
    connections(tmp_path)
    apply(tmp_path, platform="selfhosted")
    for rel in PATHS:
        (tmp_path / rel).write_bytes(earlier_forms()[crlf].encode())
    installer["update"](tmp_path)
    current = installer["SELFHOSTED_SKILL"]
    expected = current.replace("\n", "\r\n") if crlf else current
    for rel in PATHS:
        assert (tmp_path / rel).read_bytes().decode() == expected


def test_edited_earlier_selfhosted_skill_is_still_refused(tmp_path):
    connections(tmp_path)
    apply(tmp_path, platform="selfhosted")
    (tmp_path / PATHS[0]).write_text(earlier_forms()[0] + "\nLocal rule.\n")
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="changed since installation"):
        revert(tmp_path)
    assert snapshot(tmp_path) == before
