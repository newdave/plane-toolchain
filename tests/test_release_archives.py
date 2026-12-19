"""Exercise the same ZIP builder used by the tag workflow, without publishing a release."""

# The subprocesses exercise the repository builder and installer with fixed local arguments.
# ruff: noqa: S603
import asyncio
import json
import posixpath
import re
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
release_files = load_installer()["release_files"]


def check_stdio_configuration(bundle):
    """The stdio archive registers only Plane and installs no contributor tools."""
    claude = json.loads((bundle / ".mcp.json").read_text())
    codex = tomllib.loads((bundle / ".codex/config.toml").read_text())
    source = tomllib.loads((ROOT / ".codex/config.toml").read_text())
    assert list(claude["mcpServers"]) == list(codex["mcp_servers"]) == ["plane"]
    assert codex["mcp_servers"]["plane"] == source["mcp_servers"]["plane"]
    packaged = tomllib.loads((bundle / "mise.toml").read_text())
    original = tomllib.loads((ROOT / "mise.toml").read_text())
    assert packaged["tools"] == {name: original["tools"][name] for name in ("python", "uv")}
    assert packaged["env"] == {**original["env"], "UV_NO_DEV": "1"}
    assert {"setup", "plane:cli", "plane:status", "plane:enable"} <= set(packaged["tasks"])
    assert not {"lint", "check", "git:land-pr"} & set(packaged["tasks"])
    for name, task in packaged["tasks"].items():
        assert task == original["tasks"][name]
        for path in re.findall(r"[\w./-]+/[\w./-]+\.(?:py|sh)", str(task["run"])):
            assert (bundle / path).is_file(), f"{name} runs {path}"


def broken_links(bundle):
    """Relative links in the Markdown files of an extracted archive that lead nowhere."""
    found = []
    for page in sorted(bundle.rglob("*.md")):
        for link in re.findall(r"\]\(([^)\s]+)\)", page.read_text()):
            path = link.split("#")[0]
            if path and not re.match(r"[a-z]+:", path) and not (page.parent / path).exists():
                found.append(f"{page.relative_to(bundle)} -> {posixpath.normpath(path)}")
    return found


def test_the_link_check_reports_a_missing_page(tmp_path):
    (tmp_path / "here.md").write_text(
        "[a](here.md#x) [b](gone.md) [c](https://example.com) [d](#x)"
    )
    assert broken_links(tmp_path) == ["here.md -> gone.md"]


async def list_packaged_tools(bundle):
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "plane_toolchain.facade"],
        cwd=bundle,
        env={"PYTHONPATH": str(bundle / "src"), "PLANE_ENABLED": "false"},
    )
    async with stdio_client(server) as streams, ClientSession(*streams) as session:
        await session.initialize()
        return {tool.name for tool in (await session.list_tools()).tools}


def test_release_archives_install_or_launch_from_extracted_files(tmp_path, monkeypatch):
    for key in ("PLANE_ENABLED", "PLANE_TOOLCHAIN", "PLANE_CONFIG_ROOT"):
        monkeypatch.delenv(key, raising=False)
    output = tmp_path / "assets"
    subprocess.run(
        ["/bin/bash", "scripts/build-release-archives.sh", str(output)], cwd=ROOT, check=True
    )
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    modes = ("cloud", "selfhosted", "stdio")
    assert sorted(p.name for p in output.iterdir()) == sorted(
        f"plane-mcp-{mode}-v{version}.zip" for mode in modes
    )
    for mode in modes:
        name = f"plane-mcp-{mode}-v{version}"
        with zipfile.ZipFile(output / f"{name}.zip") as archive:
            assert archive.testzip() is None
            assert all(path.startswith(name + "/") for path in archive.namelist())
            archive.extractall(tmp_path)
            archive_names = archive.namelist()
        bundle = tmp_path / name
        assert (bundle / "INSTALL.md").is_file()
        assert broken_links(bundle) == []
        assert set(p.name for p in (bundle / "config").iterdir()) == {"defaults.env"}
        if mode == "stdio":
            assert (bundle / "src/plane_toolchain/facade.py").is_file()
            for config in (
                json.loads((bundle / ".mcp.json").read_text())["mcpServers"]["plane"],
                tomllib.loads((bundle / ".codex/config.toml").read_text())["mcp_servers"]["plane"],
            ):
                assert config["command"]
                # The registration starts the shipped launcher, which then starts the facade.
                assert "templates/project/plane.sh" in " ".join(config.get("args", []))
            assert (bundle / "templates/project/plane.sh").is_file()
            check_stdio_configuration(bundle)
            assert asyncio.run(asyncio.wait_for(list_packaged_tools(bundle), timeout=30)) == {
                "task",
                "page",
                "comment",
                "relation",
                "project",
                "module",
                "intake",
                "raw",
            }
            continue
        target = tmp_path / f"consumer-{mode}"
        target.mkdir()
        if mode == "selfhosted":
            url = "https://plane.example.org/mcp"
            (target / ".mcp.json").write_text(json.dumps({"mcpServers": {"plane": {"url": url}}}))
            (target / ".codex").mkdir()
            (target / ".codex/config.toml").write_text(f'[mcp_servers.plane]\nurl = "{url}"\n')
        # The installer deploys the files that scripts/release-files.txt lists, and the archive
        # is built from the same list, so the archive holds exactly those plus its own scripts.
        listed = {n.removeprefix(name + "/") for n in archive_names if not n.endswith("/")}
        assert listed - {"INSTALL.md", "apply.sh", "update.sh"} == set(release_files(ROOT))
        # The entry script imports the plane_install package, so every module must ship.
        packaged = {p.name for p in (bundle / "scripts/plane_install").glob("*.py")}
        assert packaged == {p.name for p in (ROOT / "scripts/plane_install").glob("*.py")}
        installer = [sys.executable, str(bundle / "scripts/install_project.py")]
        subprocess.run(["/bin/sh", bundle / "apply.sh", target.name], cwd=tmp_path, check=True)
        skill = "plane-tasks-selfhosted" if mode == "selfhosted" else "plane-tasks"
        for client in (".agents", ".claude"):
            assert (target / client / "skills" / skill / "SKILL.md").is_file()
        status = subprocess.check_output(
            ["/bin/bash", target / ".plane/plane.sh", "status"], cwd=target, text=True
        )
        assert status.strip() == "disabled"
        subprocess.run([*installer, "revert", target], check=True)
        assert not (target / ".plane/install.json").exists()


def test_release_attaches_each_built_archive_after_the_tag_gates():
    import yaml

    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["publish"]["steps"]
    names = [step.get("name") for step in steps]
    build = names.index("Build MCP integration archives")
    publish = names.index("Publish release")
    assert names.index("Require a successful CI check on the tagged commit") < build < publish
    assert 'scripts/build-release-archives.sh "$RUNNER_TEMP/mcp-archives"' in steps[build]["run"]
    command = steps[publish]["run"]
    # The draft release gets its assets before it is published.
    assert command.index("releases/$ID/assets?name=$name") < command.index("-F draft=false")
    assert 'name="plane-mcp-$mode-$TAG.zip"' in command
    assert "for mode in cloud selfhosted stdio" in command
    assert '--input "$assets/$name"' in command


def test_release_archives_never_list_secret_bearing_paths(tmp_path):
    output = tmp_path / "assets"
    subprocess.run(
        ["/bin/bash", "scripts/build-release-archives.sh", str(output)], cwd=ROOT, check=True
    )
    pattern = re.compile(r"(^|/)(local\.env|\.env|enable-backup\.json|[^/]*\.enc\.env)$")
    archives = sorted(output.glob("*.zip"))
    assert archives
    for path in archives:
        with zipfile.ZipFile(path) as archive:
            assert [n for n in archive.namelist() if pattern.search(n)] == []
