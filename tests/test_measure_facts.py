"""Run facts in the write benchmark's run file and report (PTC-380)."""

import asyncio
import io
import json
import re
import subprocess
from datetime import UTC, datetime

from plane_toolchain import measure_live
from plane_toolchain import measure_scenarios as sc
from plane_toolchain import measure_write as mw
from plane_toolchain.cli import run_cli

PROJECT = "11111111-1111-4111-8111-111111111111"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
NOW = datetime(2026, 12, 12, 8, 30, tzinfo=UTC)
# Non-default values, so a rebuild that ignored the stored options would differ.
OPTIONS = {
    "repetitions": 1,
    "pause": 11.0,
    "context_tokens": 5000,
    "cache_share": 0.5,
    "cache_price": 0.25,
    "count_model": "claude-test-model",
}
EXTRA = {
    "listings": {"facade": {"tools": []}},
    "instructions": {"facade": ""},
    "cleanup": {},
    "pages": 1,
    "ledger": "l",
    "run_id": "r",
}


async def no_sleep(seconds):
    return None


def recorded_runs():
    backend = measure_live.DryBackend()
    driver = mw.Driver(
        backend.send, PROJECT, sc.EXPERT, "abc123", pause=0, sleep=no_sleep, clock=lambda: 0.0
    )
    asyncio.run(mw.run_scenarios(driver))
    return [driver.run]


def facts(tmp_path, env=None, options=OPTIONS):
    return measure_live.run_facts(tmp_path, options, env or {}, now=NOW)


def report(runs, extra, tmp_path, options=OPTIONS, **more):
    return asyncio.run(
        measure_live.build_report(runs, extra, env={}, root=tmp_path, **options, **more)
    )


def test_run_facts_record_version_command_date_and_options(tmp_path, monkeypatch):
    monkeypatch.setattr(measure_live, "tokenade_path", lambda: None)
    found = facts(tmp_path)
    assert found["toolchain_version"] == measure_live.toolchain_version(tmp_path)
    assert found["toolchain_version"]
    assert found["git_commit"] is None, "tmp_path is not a Git checkout"
    assert found["run_date"] == "2026-12-12T08:30:00+00:00"
    assert found["options"] == OPTIONS
    assert found["tokenade_version"] is None and found["exact_counts"] is False
    assert found["command"] == (
        "mise run plane:measure -- --project PROJECT_UUID --write --repetitions 1 "
        "--pause 11 --context-tokens 5000 --cache-share 0.5 --cache-price 0.25 "
        "--count-model claude-test-model"
    )


def test_run_facts_mark_exact_counts_without_storing_the_key(tmp_path, monkeypatch):
    monkeypatch.setattr(measure_live, "tokenade_path", lambda: None)
    found = facts(tmp_path, env={"ANTHROPIC_API_KEY": "sk-secret"})
    assert found["exact_counts"] is True
    assert "sk-secret" not in json.dumps(found)


def test_git_commit_is_recorded_only_at_the_top_of_a_checkout(tmp_path):
    def git(*args):
        return subprocess.run(  # noqa: S603 - fixed argv in a temporary repository
            ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@e", *args],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "x")
    head = git("rev-parse", "HEAD")
    assert measure_live.git_commit(tmp_path) == head
    inner = tmp_path / "archive"
    inner.mkdir()
    assert measure_live.git_commit(inner) is None, "an archive inside another checkout"


def test_tokenade_version_is_read_from_the_binary(tmp_path):
    binary = tmp_path / "tokenade"
    binary.write_text("#!/bin/sh\necho 'tokenade 9.9.9'\n")
    binary.chmod(0o755)
    assert measure_live.tokenade_version(str(binary)) == "tokenade 9.9.9"
    assert measure_live.tokenade_version(None) is None


def test_report_starts_with_the_stored_facts(tmp_path, monkeypatch):
    monkeypatch.setattr(measure_live, "tokenade_path", lambda: None)
    stored = facts(tmp_path)
    text = report(recorded_runs(), {**EXTRA, "facts": stored}, tmp_path, facts=stored)
    head = text.split("Token counting:")[0]
    assert stored["toolchain_version"] in head and "2026-12-12T08:30:00+00:00" in head
    assert stored["command"] in head and "Git commit: not recorded" in head
    assert "tokenade: not found" in head


def test_new_fields_and_report_hold_no_identity_key_or_path(tmp_path, monkeypatch):
    monkeypatch.setattr(measure_live, "tokenade_path", lambda: None)
    env = {"ANTHROPIC_API_KEY": "sk-secret", "PLANE_PROJECT": PROJECT}
    stored = facts(tmp_path, env=env)
    text = report(recorded_runs(), {**EXTRA, "facts": stored}, tmp_path, facts=stored)
    for written in (json.dumps(stored), text):
        assert not UUID.search(written) and "sk-secret" not in written
        assert str(tmp_path) not in written and "plane.so" not in written


def run_measure(argv, tmp_path, env=None):
    out, err = io.StringIO(), io.StringIO()
    base = {
        "PLANE_ENABLED": "true",
        "PLANE_MCP_URL": "https://plane.example.com/mcp",
        "PLANE_WORKSPACE": "example-workspace",
        "PLANE_PROJECT": PROJECT,
        "PLANE_API_KEY": "plane-key",
    }
    code = run_cli(
        ["measure", "--project", PROJECT, "--write", *argv],
        env={**base, **(env or {})},
        root=tmp_path,
        connect=lambda settings: None,
        out=out,
        err=err,
    )
    return code, out.getvalue(), err.getvalue()


def saved_run(tmp_path, monkeypatch):
    """A run file as a real run writes it, and the report that run printed."""
    monkeypatch.setattr(measure_live, "tokenade_path", lambda: None)
    stored = facts(tmp_path)
    extra = {**EXTRA, "facts": stored}
    path = tmp_path / "run.runs.json"
    mw.save_runs(recorded_runs(), path, extra)
    original = report(mw.load_runs(path)[0], extra, tmp_path, facts=stored)
    return path, original


def stub_session(monkeypatch):
    from plane_toolchain import cli

    async def run(namespace, merged, project, connect):
        from plane_toolchain import measure_verbs

        return await measure_verbs.measure_run(None, project, namespace)

    monkeypatch.setattr(cli, "run", run)


def test_rebuild_with_no_options_matches_the_original_report(tmp_path, monkeypatch):
    path, original = saved_run(tmp_path, monkeypatch)
    stub_session(monkeypatch)
    code, out, err = run_measure(["--from-runs", str(path)], tmp_path)
    assert (code, err) == (0, "")
    assert out == original + "\n"


def test_rebuild_with_a_conflicting_option_uses_it_and_names_both(tmp_path, monkeypatch):
    path, original = saved_run(tmp_path, monkeypatch)
    stub_session(monkeypatch)
    code, out, _ = run_measure(["--from-runs", str(path), "--context-tokens", "7000"], tmp_path)
    assert code == 0 and out != original + "\n"
    assert "`--context-tokens 7000` was given on the command line" in out
    assert "the run used 5000" in out and "re-sent per extra turn: 7000 tokens" in out


def test_rebuild_with_an_option_equal_to_the_stored_value_adds_no_note(tmp_path, monkeypatch):
    path, original = saved_run(tmp_path, monkeypatch)
    stub_session(monkeypatch)
    code, out, _ = run_measure(["--from-runs", str(path), "--pause", "11"], tmp_path)
    assert (code, out) == (0, original + "\n")


def test_rebuild_names_a_changed_counter_and_tokenade(tmp_path, monkeypatch):
    path, _ = saved_run(tmp_path, monkeypatch)
    stub_session(monkeypatch)
    monkeypatch.setattr(measure_live, "tokenade_version", lambda path: "tokenade 9.9.9")
    monkeypatch.setattr(measure_live, "tokenade_path", lambda: None)
    monkeypatch.setattr(measure_live, "add_variants", lambda *a: asyncio.sleep(0))
    monkeypatch.setattr(
        measure_live, "anthropic_post", lambda key: lambda body: {"input_tokens": 1}
    )
    code, out, _ = run_measure(
        ["--from-runs", str(path)], tmp_path, env={"ANTHROPIC_API_KEY": "sk-x"}
    )
    assert code == 0
    assert "The run counted tokens with the estimate" in out
    assert "The run used tokenade: not found; this rebuild uses tokenade 9.9.9" in out


def test_rebuild_of_an_old_run_file_says_which_facts_are_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(measure_live, "tokenade_path", lambda: None)
    path = tmp_path / "old.runs.json"
    mw.save_runs(recorded_runs(), path, EXTRA)
    stub_session(monkeypatch)
    code, out, _ = run_measure(["--from-runs", str(path)], tmp_path)
    assert code == 0
    assert "This run file was written before run facts were recorded" in out
    for missing in ("toolchain version", "Git commit", "command line", "run date", "options"):
        assert missing in out
    assert "Context re-sent per extra turn: 20000 tokens" in out, "defaults still apply"


def test_a_run_stores_its_facts_in_the_run_file(tmp_path, monkeypatch):
    seen = {}

    async def benchmark(**options):
        seen.update(options)
        return "report\n"

    monkeypatch.setattr(measure_live, "run_benchmark", benchmark)
    monkeypatch.setattr(measure_live, "tokenade_path", lambda: None)
    stub_session(monkeypatch)
    argv = ["--repetitions", "2", "--pause", "11", "--cache-share", "0.5"]
    assert run_measure(argv, tmp_path)[0] == 0
    stored = seen["facts"]
    assert stored["options"] == {
        "repetitions": 2,
        "pause": 11.0,
        "context_tokens": 20000,
        "cache_share": 0.5,
        "cache_price": 0.1,
        "count_model": measure_live.DEFAULT_COUNT_MODEL,
    }
    assert (seen["pause"], seen["context_tokens"], seen["count_model"]) == (
        11.0,
        20000,
        measure_live.DEFAULT_COUNT_MODEL,
    )
