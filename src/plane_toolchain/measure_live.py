"""Live side of the write benchmark: sessions, tokenade replay, dry counting and cleanup."""

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

import httpx2
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

from plane_toolchain.connection import MAX_SSE_EVENT_SIZE, ToolError, refuse_redirect
from plane_toolchain.measure_scenarios import EXPERT, FACADE, TYPICAL
from plane_toolchain.measure_write import (
    DEFAULT_CACHE_PRICE,
    DEFAULT_CACHE_SHARE,
    DEFAULT_CONTEXT_TOKENS,
    DEFAULT_PAUSE,
    MINIMUM_PAUSE,
    Driver,
    Ledger,
    save_runs as mw_save_runs,
    choose_counter,
    fixed_costs,
    render,
    run_scenarios,
    runs_path,
    summarise,
)
from plane_toolchain.rate_budget import RateBudget, budget_size, state_path
from plane_toolchain.settings import Settings

SKILL = Path("skills/plane-tasks/SKILL.md")
COUNT_URL = "https://api.anthropic.com/v1/messages/count_tokens"
DEFAULT_COUNT_MODEL = "claude-sonnet-5-5"
FACADE_USED = {"task", "comment", "page", "module", "relation", "raw"}
HOSTED_USED = {
    "workitem",
    "workitem_comment",
    "workitem_relation",
    "state",
    "label",
    "member",
    "project",
    "page",
    "module",
}
# The options that change a computed figure, in command-line order, with their flags.
FACT_OPTIONS = {
    "repetitions": "--repetitions",
    "pause": "--pause",
    "context_tokens": "--context-tokens",
    "cache_share": "--cache-share",
    "cache_price": "--cache-price",
    "count_model": "--count-model",
}
FACT_NAMES = {
    "toolchain_version": "toolchain version",
    "git_commit": "Git commit",
    "command": "command line",
    "run_date": "run date",
    "tokenade_version": "tokenade version",
    "exact_counts": "counter",
    "options": "options",
}


# ----- run facts -----


def toolchain_version(root):
    """The installed package version, or the checkout's pyproject version when not installed."""
    try:
        return metadata.version("plane-toolchain")
    except metadata.PackageNotFoundError:
        try:
            with (Path(root) / "pyproject.toml").open("rb") as handle:
                return tomllib.load(handle)["project"]["version"]
        except (OSError, KeyError, tomllib.TOMLDecodeError):
            return None


def git_commit(root):
    """HEAD when root is itself the top of a Git checkout; None for an archive or no Git."""
    try:
        done = subprocess.run(  # noqa: S603 - fixed git arguments; root is the toolchain's own
            ["git", "-C", str(root), "rev-parse", "--show-toplevel", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    lines = done.stdout.split()
    if done.returncode or len(lines) != 2:
        return None
    return lines[1] if Path(lines[0]).resolve() == Path(root).resolve() else None


def tokenade_version(path):
    if not path:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - the tokenade found on PATH, fixed argument
            [path, "--version"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return (done.stdout.strip().splitlines() or [None])[0] if done.returncode == 0 else None


def option_text(value):
    return number_text(value) if isinstance(value, float) else str(value)


def number_text(value):
    return str(int(value)) if float(value).is_integer() else str(value)


def command_line(options):
    """The measure command for these options, with the project as a placeholder and no paths."""
    words = ["mise run plane:measure -- --project PROJECT_UUID --write"]
    words += [f"{FACT_OPTIONS[name]} {option_text(options[name])}" for name in FACT_OPTIONS]
    return " ".join(words)


def run_facts(root, options, env, now=None):
    """What a reader needs to repeat a run. Holds no key, project, workspace, endpoint or path."""
    return {
        "toolchain_version": toolchain_version(root),
        "git_commit": git_commit(root),
        "command": command_line(options),
        "run_date": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
        "tokenade_version": tokenade_version(tokenade_path()),
        "exact_counts": bool(env.get("ANTHROPIC_API_KEY")),
        "options": {name: options[name] for name in FACT_OPTIONS},
    }


def counter_text(exact):
    return "the Anthropic token counting API" if exact else "the estimate"


def facts_lines(facts):
    """The report's opening lines: the stored facts, or which of them the run file lacks."""
    facts = facts or {}
    missing = [label for key, label in FACT_NAMES.items() if key not in facts]
    lines = []
    if "toolchain_version" in facts:
        commit = facts.get("git_commit") or "not recorded (not run from a Git checkout)"
        tokenade = facts.get("tokenade_version") or "not found"
        lines.append(
            f"Toolchain version: {facts['toolchain_version'] or 'unknown'}. Git commit: {commit}. "
            f"Run date: {facts.get('run_date', 'not recorded')}. tokenade: {tokenade}."
        )
    if "command" in facts:
        lines.append(f"Command: `{facts['command']}`")
    if missing:
        lines.append(
            "This run file was written before run facts were recorded, so it does not hold the "
            + ", ".join(missing)
            + ". The figures below use the options given on the command line or their defaults."
        )
    return lines


def rebuild_options(given, facts, runs, env, root):
    """Options for a rebuild: stored values, overridden by any given, with a note per change."""
    stored = (facts or {}).get("options") or {}
    defaults = {
        "pause": DEFAULT_PAUSE,
        "context_tokens": DEFAULT_CONTEXT_TOKENS,
        "cache_share": DEFAULT_CACHE_SHARE,
        "cache_price": DEFAULT_CACHE_PRICE,
        "count_model": env.get("ANTHROPIC_COUNT_MODEL") or DEFAULT_COUNT_MODEL,
    }
    options, notes = {"repetitions": len({run.rep for run in runs})}, []
    if "repetitions" in given and given["repetitions"] != options["repetitions"]:
        notes.append(
            f"`--repetitions {given['repetitions']}` was given on the command line, but a rebuild "
            f"takes the repetitions from the run file, which holds {options['repetitions']}."
        )
    for name, default in defaults.items():
        options[name] = given.get(name, stored.get(name, default))
        if name in given and name in stored and given[name] != stored[name]:
            flag = FACT_OPTIONS[name]
            notes.append(
                f"`{flag} {option_text(given[name])}` was given on the command line; the run "
                f"used {option_text(stored[name])}. This report uses {option_text(given[name])}."
            )
    if (
        facts
        and "exact_counts" in facts
        and facts["exact_counts"] != bool(env.get("ANTHROPIC_API_KEY"))
    ):
        notes.append(
            f"The run counted tokens with {counter_text(facts['exact_counts'])}; this rebuild "
            f"uses {counter_text(not facts['exact_counts'])}, so the token columns differ."
        )
    if facts and "tokenade_version" in facts:
        now = tokenade_version(tokenade_path())
        if now != facts["tokenade_version"]:
            notes.append(
                f"The run used tokenade: {facts['tokenade_version'] or 'not found'}; this rebuild "
                f"uses {now or 'tokenade: not found'}, so the tokenade variants may differ."
            )
    if facts and facts.get("toolchain_version"):
        now = toolchain_version(root)
        if now and now != facts["toolchain_version"]:
            notes.append(
                f"The run used toolchain version {facts['toolchain_version']}; this rebuild uses "
                f"{now}, so the scenarios and the report may differ."
            )
    return options, notes


class Endpoint:
    """One MCP session reduced to what the benchmark needs."""

    def __init__(self, session, listing, instructions, budget=None):
        self.session, self.listing, self.instructions = session, listing, instructions
        self.budget = budget

    async def send(self, tool, arguments):
        if self.budget is not None:
            await self.budget.acquire()
        try:
            result = await self.session.call_tool(tool, arguments)
        except Exception as error:  # noqa: BLE001 - the text is only classified, never printed
            return f"{type(error).__name__} {getattr(error, 'code', '')} {error}", True
        text = "".join(c.text for c in result.content if getattr(c, "text", None) is not None)
        if self.budget is not None and result.is_error and "HTTP 429" in text:
            self.budget.exhaust(None)
        return text, bool(result.is_error)


async def endpoint(session) -> Endpoint:
    init = await session.initialize()
    listing = await session.list_tools()
    tools = [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in listing.tools]
    return Endpoint(session, {"tools": tools}, init.instructions or "")


@asynccontextmanager
async def facade_endpoint(env, launcher: Path, root: Path):
    params = StdioServerParameters(
        command="bash", args=[str(launcher), "mcp"], env=dict(env), cwd=root
    )
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
        yield await endpoint(session)


@asynccontextmanager
async def hosted_endpoint(env):
    settings = Settings.from_env(env)
    headers = {"Authorization": "Bearer " + settings.key, "x-workspace-slug": settings.workspace}
    async with (
        httpx2.AsyncClient(
            headers=headers,
            timeout=60,
            follow_redirects=False,
            event_hooks={"response": [refuse_redirect]},
        ) as http,
        streamable_http_client(
            settings.url, http_client=http, max_sse_event_size=MAX_SSE_EVENT_SIZE
        ) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        point = await endpoint(session)
        point.budget = RateBudget(state_path(env, settings.workspace), budget_size(env))
        yield point


class FacadeSlot:
    """The facade session, which can be started afresh to measure a cold name cache."""

    def __init__(self, env, launcher: Path, root: Path):
        self.env, self.launcher, self.root = env, launcher, root
        self.stack: AsyncExitStack | None = None
        self.endpoint: Endpoint | None = None

    async def start(self) -> None:
        self.stack = AsyncExitStack()
        self.endpoint = await self.stack.enter_async_context(
            facade_endpoint(self.env, self.launcher, self.root)
        )

    async def stop(self) -> None:
        stack, self.stack = self.stack, None
        if stack is not None:
            await stack.aclose()

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    async def send(self, tool, arguments):
        return await self.endpoint.send(tool, arguments)


# ----- tokenade replay -----


def tokenade_path():
    return shutil.which("tokenade")


def replay_command(python, mode, path):
    return [python, "-I", "-m", "plane_toolchain.measure_replay", mode, str(path)]


def shell_wrapped(tokenade, python, text, folder):
    """What `tokenade wrap` prints for a command whose output is this recorded response."""
    path = Path(folder) / f"{uuid.uuid4().hex}.txt"
    path.write_text(text, encoding="utf-8")
    command = " ".join(replay_command(python, "cat", path))
    env = dict(os.environ, TOKENADE_SESSION=uuid.uuid4().hex)
    done = subprocess.run(  # noqa: S603 - tokenade and python come from this process, not from input
        [tokenade, "wrap", command],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )
    return done.stdout


async def mcp_wrapped(tokenade, python, texts, folder):
    """What a client receives when `tokenade mcp-wrap` proxies a server returning these texts."""
    path = Path(folder) / f"{uuid.uuid4().hex}.json"
    path.write_text(json.dumps(texts), encoding="utf-8")
    params = StdioServerParameters(
        command=tokenade,
        args=["mcp-wrap", "--", *replay_command(python, "serve", path)],
        env=dict(os.environ, TOKENADE_SESSION=uuid.uuid4().hex),
    )
    seen = []
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
        await session.initialize()
        for index in range(len(texts)):
            result = await session.call_tool("replay", {"index": index})
            seen.append(
                "".join(c.text for c in result.content if getattr(c, "text", None) is not None)
            )
    return seen


async def add_variants(runs, tokenade, python=sys.executable):
    """Fill each direct call's tokenade variants by replaying its recorded response."""
    with tempfile.TemporaryDirectory() as folder:
        for run in (r for r in runs if r.profile != FACADE):
            responses = [c.response for c in run.calls]
            if not responses:
                continue
            wrapped = await mcp_wrapped(tokenade, python, responses, folder)
            for call, mcp in zip(run.calls, wrapped, strict=True):
                call.seen["mcp-wrap"] = mcp
                call.seen["shell-wrap"] = await asyncio.to_thread(
                    shell_wrapped, tokenade, python, call.response, folder
                )


# ----- dry run, to count calls -----


class DryBackend:
    """A stand-in server that answers every call with plausible JSON; used offline and to estimate."""

    def __init__(self):
        self.calls = 0

    async def send(self, tool, arguments):
        self.calls += 1
        item = lambda n, **kw: {"id": str(uuid.uuid4()), "name": n, **kw}  # noqa: E731
        rows = [item(g, group=g) for g in ("backlog", "unstarted", "started", "completed")]
        rows.append(item("awaiting-decision"))
        body = {
            "id": str(uuid.uuid4()),
            "results": rows,
            "description_html": "<p>Create a task through one access path.</p><h2>Findings</h2>",
        }
        return json.dumps(body), False


async def estimate_calls(project="p", rounds=1):
    """Calls one repetition of each path makes, by running the scripts against the dry backend."""
    counts = {}
    for profile in (FACADE, EXPERT, TYPICAL):
        backend = DryBackend()
        driver = Driver(backend.send, project, profile, "dry", pause=0, sleep=_no_sleep)
        await run_scenarios(driver)
        counts[profile] = backend.calls
    return counts


async def _no_sleep(_seconds):
    return None


# ----- cleanup -----


# Plane answers a read of a deleted work item with 403 "permission to view", not 404.
ABSENT = re.compile(
    r"\b404\b|not found|does not exist|there is no such id"
    r"|403: Forbidden: You don't have permission to view",
    re.IGNORECASE,
)


async def cleanup(send, project, ledger: Ledger) -> dict:
    """Delete the tasks and modules created so far and verify each deletion by a read.

    ``send`` is a hosted endpoint's ``send``, which returns ``(text, is_error)``. An object counts
    as deleted only when a read afterwards says it is not found; any other answer leaves it
    pending, so a later cleanup tries again.
    """
    result = {
        "tasks deleted and verified": 0,
        "tasks still present": 0,
        "modules deleted and verified": 0,
        "modules still present": 0,
        "deletes refused": 0,
    }
    for kind, tool, key in (("task", "workitem", "workitem_id"), ("module", "module", "module_id")):
        for item in ledger.pending(kind):
            ids = {"project_id": project, key: item["id"]}
            _, refused = await send(tool, {"action": "delete", **ids})
            result["deletes refused"] += refused
            sparse = {"fields": "id"} if tool == "workitem" else {}
            text, error = await send(tool, {"action": "retrieve", **ids, **sparse})
            if error and ABSENT.search(text):
                result[f"{kind}s deleted and verified"] += 1
                ledger.done(item)
            else:
                result[f"{kind}s still present"] += 1
    return result


async def cleanup_ledger(env, project, path, sleep=asyncio.sleep, pause=MINIMUM_PAUSE) -> dict:
    """Clean up after an interrupted run from its ledger file."""
    ledger = Ledger.load(Path(path))
    async with hosted_endpoint(env) as hosted:
        return await cleanup(paced_send(hosted.send, pause, sleep), project, ledger)


def paced_send(send, pause, sleep):
    async def paced(tool, arguments):
        await sleep(pause)
        return await send(tool, arguments)

    return paced


def add_counts(total: dict, part: dict) -> None:
    for key, value in part.items():
        total[key] = total.get(key, 0) + value


# ----- orchestration -----


def anthropic_post(key):
    def post(body):
        response = httpx2.post(
            COUNT_URL,
            json=body,
            timeout=60,
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        )
        response.raise_for_status()
        return response.json()

    return post


async def preflight(call, project):
    states = await call("state", {"action": "list", "project_id": project})
    labels = await call("label", {"action": "list", "project_id": project})
    rows = lambda r: r["results"] if isinstance(r, dict) and "results" in r else r  # noqa: E731
    groups = {row.get("group") for row in rows(states)}
    if not {"backlog", "started", "completed"} <= groups:
        raise ToolError("Benchmark needs backlog, started and completed states")
    if not any(row.get("name") == "awaiting-decision" for row in rows(labels)):
        raise ToolError("Benchmark needs the awaiting-decision label")


async def run_benchmark(
    *,
    env,
    project,
    call,
    root,
    repetitions=3,
    pause=DEFAULT_PAUSE,
    context_tokens=DEFAULT_CONTEXT_TOKENS,
    cache_share=DEFAULT_CACHE_SHARE,
    cache_price=DEFAULT_CACHE_PRICE,
    launcher=None,
    ledger_path=None,
    count_model=DEFAULT_COUNT_MODEL,
    progress=lambda message: None,
    sleep=asyncio.sleep,
    facts=None,
):
    """Run every path for each repetition against Plane, then clean up and render the report."""
    if pause < MINIMUM_PAUSE:
        raise ToolError(f"--pause must be at least {int(MINIMUM_PAUSE)} seconds")
    for attempt in range(3):
        try:
            await preflight(call, project)
            break
        except ToolError:
            if attempt == 2:
                raise
            await sleep(20)
    counts = await estimate_calls()
    each = sum(counts.values()) * repetitions
    progress(f"Estimated {each} hosted-bound calls, about {int(each * (pause + 1) / 60)} minutes.")
    run_id = uuid.uuid4().hex[:6]
    ledger = Ledger.create(
        Path(ledger_path or Path(tempfile.gettempdir()) / f"plane-measure-{run_id}.json")
    )
    # The path can hold a user name, so it goes to the terminal and never into the report.
    progress(f"Ledger of created objects (private, kept local): {ledger.path}")
    launcher = Path(launcher or root / "templates/project/plane.sh")
    runs, cleaned, finished = [], {}, False
    try:
        async with AsyncExitStack() as stack:
            # The facade is opened last, so restarting it closes the innermost session only.
            hosted = await stack.enter_async_context(hosted_endpoint(env))
            slot = FacadeSlot(env, launcher, root)
            await slot.start()
            stack.push_async_callback(slot.stop)
            facade = slot.endpoint
            clean = paced_send(hosted.send, pause, sleep)
            senders = {FACADE: slot.send, EXPERT: hosted.send, TYPICAL: hosted.send}
            try:
                for rep in range(repetitions):
                    for profile in (FACADE, EXPERT, TYPICAL):
                        driver = Driver(
                            senders[profile],
                            project,
                            profile,
                            run_id,
                            ledger=ledger,
                            pause=pause,
                            rep=rep,
                            sleep=sleep,
                            fresh_session=slot.restart if profile == FACADE else None,
                        )
                        runs.append(await run_scenarios(driver))
                        progress(f"Repetition {rep + 1} of {repetitions}, {profile} done.")
                        add_counts(cleaned, await cleanup(clean, project, ledger))
            finally:
                add_counts(cleaned, await cleanup(clean, project, ledger))
            finished = True
    except Exception:
        # Closing the sessions can fail after every call has been made; the figures are complete.
        if not finished:
            raise
    extra = {
        "listings": {"facade": facade.listing, "direct": hosted.listing},
        "instructions": {"facade": facade.instructions, "direct": hosted.instructions},
        "cleanup": cleaned,
        "pages": sum(1 for item in ledger.items if item["kind"] == "page"),
        "run_id": run_id,
    }
    if facts is not None:
        extra["facts"] = facts
    mw_save_runs(runs, runs_path(ledger.path), extra)
    return await build_report(
        runs,
        extra,
        env=env,
        root=root,
        repetitions=repetitions,
        pause=pause,
        context_tokens=context_tokens,
        cache_share=cache_share,
        cache_price=cache_price,
        count_model=count_model,
        facts=facts,
    )


async def build_report(
    runs,
    extra,
    *,
    env,
    root,
    repetitions,
    pause,
    context_tokens,
    count_model,
    cache_share=DEFAULT_CACHE_SHARE,
    cache_price=DEFAULT_CACHE_PRICE,
    facts=None,
    notes=(),
):
    """Replay through tokenade, count tokens and render; needs no connection to Plane."""
    skill = (root / SKILL).read_text(encoding="utf-8") if (root / SKILL).exists() else ""
    tokenade, unavailable = tokenade_path(), []
    if tokenade:
        await add_variants(runs, tokenade)
    else:
        unavailable = ["mcp-wrap", "shell-wrap (tokenade not found)"]
    counter = choose_counter(env, anthropic_post, count_model)
    summary = summarise(runs, counter, context_tokens, cache_share, cache_price)
    count = lambda text: counter.count_many([text])[0]  # noqa: E731
    fixed = fixed_costs(
        extra["listings"],
        extra["instructions"],
        skill,
        {"facade": FACADE_USED, "direct": HOSTED_USED},
        count,
    )
    cleaned = dict(extra["cleanup"])
    cleaned.update(
        {
            "private Pages left for the owner": extra["pages"],
            "run token in every object name": extra["run_id"],
        }
    )
    return render(
        summary,
        counter=counter,
        repetitions=repetitions,
        context_tokens=context_tokens,
        cache_share=cache_share,
        cache_price=cache_price,
        pause=pause,
        fixed=fixed,
        cleanup=cleaned,
        unavailable=unavailable,
        facts=[*facts_lines(facts), *notes],
    )
