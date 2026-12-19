"""Write benchmark core: the call driver, token counting, aggregation and the report.

Nothing here talks to Plane. A ``Driver`` runs the scenario scripts against any ``send``
coroutine, records every call, and the functions below turn the records into figures. The live
sessions, replay and cleanup are in ``measure_live``. The report prints only fixed scenario
names and numbers, never identifiers or names read from Plane.
"""

import asyncio
import dataclasses
import hashlib
import json
import math
import os
import re
import statistics
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from plane_toolchain.connection import ToolError
from plane_toolchain.measure_scenarios import (
    COMBINED,
    EXPERT,
    FACADE,
    NEEDS,
    SCENARIO_NAMES,
    SCENARIOS,
    TYPICAL,
    VERB_NAMES,
    WARM_AFTER,
    setup,
)

PREFIX = "[PTC-264 test]"
PROFILES = (FACADE, EXPERT, TYPICAL)
VARIANTS = ("native", "mcp-wrap", "shell-wrap")
RECOVERY_COMMAND = "tokenade expand-ref 0123456789ab --raw"
DEFAULT_CONTEXT_TOKENS = 20_000
# In practice most of the re-sent conversation is read from the prompt cache, at a fraction of the
# input price. These defaults match the published cache-read ratio of one tenth.
DEFAULT_CACHE_SHARE = 0.9
DEFAULT_CACHE_PRICE = 0.1
REFUSED_ARGUMENTS = re.compile(r"unsupported|unknown|unexpected|not accepted", re.IGNORECASE)
DEFAULT_PAUSE = 12.0
MINIMUM_PAUSE = 10.0


class UncertainWrite(ToolError):
    """A write failed and its outcome is unknown; it is never retried."""


@dataclass
class Call:
    scenario: str
    tool: str
    action: str
    request: str
    response: str
    seconds: float
    turn: int
    error: bool
    expected_error: bool
    write: bool
    need: tuple
    seen: dict = field(default_factory=dict)


@dataclass
class Failure:
    scenario: str
    tool: str
    action: str
    write: bool
    retried: bool
    kind: str


@dataclass
class PathRun:
    profile: str
    rep: int
    calls: list = field(default_factory=list)
    failures: list = field(default_factory=list)
    failed: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    uncertain_creates: int = 0
    features: dict = field(default_factory=dict)


def failure_kind(text: str) -> str:
    lowered = text.lower()
    if "-32603" in text or "internal error" in lowered:
        return "transient -32603"
    if "429" in text or "rate" in lowered:
        return "rate limited"
    return "other"


def parse(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def save_private(path: Path, data, **options) -> None:
    """Replace a private JSON file in one step, so an interrupted save keeps the previous file.

    mkstemp creates the temporary file with mode 0600, whatever mode an older file had."""
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=".plane-measure-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, **options)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def runs_path(ledger_path: Path) -> Path:
    """Return the call record that belongs to a ledger."""
    return ledger_path.with_suffix(".runs.json")


class Ledger:
    """Names and identifiers of everything created, written to a private file as they appear."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.names: list[str] = []
        self.items: list[dict] = []

    def _save(self) -> None:
        if self.path is None:
            return
        save_private(self.path, {"names": self.names, "items": self.items}, indent=1)

    @classmethod
    def create(cls, path: Path) -> "Ledger":
        """Start the ledger of a new run, refusing a path that an earlier run has used."""
        if runs_path(path).exists():
            raise ToolError(f"The call record {runs_path(path)} exists; choose another --ledger")
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            raise ToolError(
                f"The ledger {path} exists and may list objects that still need cleaning up; "
                "choose another --ledger, or clean it up with --cleanup-ledger"
            ) from None
        ledger = cls(path)
        ledger._save()
        return ledger

    @classmethod
    def load(cls, path: Path) -> "Ledger":
        ledger = cls(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        ledger.names, ledger.items = data["names"], data["items"]
        return ledger

    def name(self, value: str) -> None:
        self.names.append(value)
        self._save()

    def add(self, kind: str, identity: str) -> None:
        self.items.append({"kind": kind, "id": identity, "cleaned": False})
        self._save()

    def pending(self, kind: str) -> list[dict]:
        return [item for item in self.items if item["kind"] == kind and not item["cleaned"]]

    def done(self, item: dict) -> None:
        item["cleaned"] = True
        self._save()


class Driver:
    """Runs scenario scripts against ``send(tool, arguments) -> (text, is_error)``."""

    def __init__(
        self,
        send,
        project,
        profile,
        run_id,
        *,
        ledger=None,
        pause=DEFAULT_PAUSE,
        sleep=asyncio.sleep,
        clock=time.monotonic,
        rep=0,
        fresh_session=None,
    ):
        self.fresh_session, self.cold_starts = fresh_session, 0
        self.send, self.project, self.profile, self.run_id = send, project, profile, run_id
        self.ledger = ledger or Ledger()
        self.pause, self.sleep, self.clock, self.rep = pause, sleep, clock, rep
        self.run = PathRun(profile, rep)
        self.ctx: dict = {}
        self.scenario_name = "setup"
        self.turn = 0
        self.batching = False
        self.batch_open = False
        self.first = True

    @property
    def facade(self) -> bool:
        return self.profile == FACADE

    def name(self, kind: str) -> str:
        value = f"{PREFIX} {self.run_id} {self.profile} {self.rep + 1} {kind}"
        self.ledger.name(value)
        return value

    def created(self, kind: str, identity: str) -> None:
        self.ledger.add(kind, identity)

    def hosted_args(self, tool: str, action: str, **arguments) -> dict:
        """Hosted arguments; the typical profile never sends sparse fields."""
        if self.profile == TYPICAL:
            arguments.pop("fields", None)
        return {"action": action, "project_id": self.project, **arguments}

    def verb(self, action: str, **arguments) -> dict:
        return {"action": action, "arguments": arguments}

    @contextmanager
    def scenario(self, name: str):
        self.scenario_name, self.turn = name, 0
        yield

    async def cold(self) -> None:
        """Start the facade's session afresh, so its name cache is empty for the next call.

        Direct calls keep no cache between calls, so for them this changes nothing."""
        if self.facade and self.fresh_session is not None:
            await self.fresh_session()
            self.cold_starts += 1

    @contextmanager
    def prepare(self):
        """Calls inside are recorded as unmeasured setup; the running scenario carries on after."""
        name, turn = self.scenario_name, self.turn
        self.scenario_name = "setup"
        try:
            yield
        finally:
            self.scenario_name, self.turn = name, turn

    @contextmanager
    def batch(self):
        """Calls inside share one turn, as an agent issues independent calls together."""
        self.batching, self.batch_open = True, False
        try:
            yield
        finally:
            self.batching = False

    async def attempt(self, feature, tool, arguments, **kw):
        """Try a combined call; None when the server refuses its arguments before acting.

        The refusal is neither recorded nor counted, and the answer is remembered for the run, so
        the caller falls back to separate calls and the report can say which form was measured."""
        if self.run.features.get(feature) is False:
            return None
        before, turn = len(self.run.calls), self.turn
        result = await self.call(tool, arguments, expect_error=True, **kw)
        if not self.run.calls[-1].error:
            self.run.features[feature] = True
            return result
        if not REFUSED_ARGUMENTS.search(str(result)):
            raise UncertainWrite("Benchmark call failed")
        del self.run.calls[before:]
        self.turn = turn
        self.run.features[feature] = False
        return None

    async def call(self, tool, arguments, *, write=False, expect_error=False, need=()):
        action = arguments.get("action", "")
        attempts = 1 if write else 3
        for attempt in range(attempts):
            if not self.first:
                await self.sleep(self.pause * (1 + attempt))
            self.first = False
            started = self.clock()
            text, error = await self.send(tool, arguments)
            seconds = self.clock() - started
            if not error or expect_error:
                break
            retried = attempt + 1 < attempts
            self.run.failures.append(
                Failure(self.scenario_name, tool, action, write, retried, failure_kind(text))
            )
        if error and not expect_error:
            raise (UncertainWrite if write else ToolError)("Benchmark call failed")
        parsed = parse(text)
        if callable(need):
            need = () if error else need(parsed)
        if not (self.batching and self.batch_open):
            self.turn += 1
        self.batch_open = self.batching
        request = json.dumps({"name": tool, "arguments": arguments}, separators=(",", ":"))
        self.run.calls.append(
            Call(
                self.scenario_name,
                tool,
                action,
                request,
                text,
                seconds,
                self.turn,
                error,
                expect_error,
                write,
                tuple(need),
            )
        )
        return parsed


async def run_scenarios(d: Driver, names=SCENARIO_NAMES) -> PathRun:
    """One repetition for one path: unmeasured setup, then each scenario in order."""
    try:
        with d.scenario("setup"):
            await setup(d)
    except (ToolError, KeyError, StopIteration, TypeError, IndexError):
        d.run.failed.append("setup")
        return d.run
    others = [row for row in d.ctx.get("states", {}) if row in {"unstarted", "backlog"}]
    d.ctx["alternate_group"] = "unstarted" if "unstarted" in others else "backlog"
    for name, script in SCENARIOS:
        if name not in names:
            continue
        needs = NEEDS.get(name, ())
        needs = (needs,) if isinstance(needs, str) else needs
        if (
            any(key not in d.ctx for key in needs)
            or WARM_AFTER.get(name) in d.run.failed + d.run.skipped
        ):
            d.run.skipped.append(name)
            continue
        try:
            with d.scenario(name):
                await script(d)
        except UncertainWrite:
            d.run.failed.append(name)
            d.run.uncertain_creates += name.endswith("_create")
        except (ToolError, KeyError, StopIteration, TypeError, IndexError):
            d.run.failed.append(name)
    return d.run


def save_runs(runs, path: Path, extra=None) -> None:
    """Keep the recorded calls (private, mode 0600) so a report can be rebuilt without Plane."""
    save_private(path, {"runs": [dataclasses.asdict(r) for r in runs], "extra": extra or {}})


def load_runs(path: Path):
    runs = []
    saved = json.loads(Path(path).read_text(encoding="utf-8"))
    for data in saved["runs"]:
        run = PathRun(data["profile"], data["rep"])
        run.calls = [Call(**{**c, "need": tuple(c["need"])}) for c in data["calls"]]
        run.failures = [Failure(**f) for f in data["failures"]]
        run.failed, run.skipped = data["failed"], data["skipped"]
        run.uncertain_creates = data["uncertain_creates"]
        run.features = data.get("features", {})
        runs.append(run)
    return runs, saved["extra"]


# ----- token counting -----


class EstimateCounter:
    label = "estimate (bytes divided by four, no ANTHROPIC_API_KEY)"
    exact = False

    def count_many(self, texts):
        return [math.ceil(len(text.encode()) / 4) for text in texts]


class AnthropicCounter:
    """Counts with the Anthropic token counting endpoint through an injected ``post``."""

    exact = True

    def __init__(self, post, model):
        self.post, self.model = post, model
        self.cache: dict[str, int] = {}
        self.label = f"Anthropic token counting API, model {model}"
        self.baseline = self._ask(".")

    def _ask(self, text: str) -> int:
        body = {"model": self.model, "messages": [{"role": "user", "content": text}]}
        return int(self.post(body)["input_tokens"])

    def count_many(self, texts):
        counts = []
        for text in texts:
            key = hashlib.sha256(text.encode()).hexdigest()
            if key not in self.cache:
                self.cache[key] = max(self._ask(text) - self.baseline, 0)
            counts.append(self.cache[key])
        return counts


def choose_counter(env, post_factory, model):
    """The API counter when a key is in the environment, otherwise the labelled estimate."""
    key = env.get("ANTHROPIC_API_KEY")
    if not key:
        return EstimateCounter()
    return AnthropicCounter(post_factory(key), model)


# ----- aggregation -----


def seen_text(call: Call, variant: str):
    return call.response if variant == "native" else call.seen.get(variant)


def rep_figures(calls, variant, count):
    """Tokens, calls, turns and folding for one scenario in one repetition and variant."""
    tokens = hidden = 0
    for call in calls:
        seen = seen_text(call, variant)
        if seen is None:
            return None
        tokens += count(call.request) + count(seen)
        for value in call.need:
            if value and value not in seen:
                hidden += 1
                tokens += count(RECOVERY_COMMAND) + count(call.response)
    turns = max(call.turn for call in calls) + hidden
    return {"tokens": tokens, "calls": len(calls) + hidden, "turns": turns, "hidden": hidden}


def path_label(profile: str, variant: str) -> str:
    return "facade" if profile == FACADE else f"direct {variant} {profile}"


def cached_turn_tokens(context_tokens, cache_share, cache_price):
    """Input-token equivalent of re-sending the context once, when part of it is a cache read."""
    return context_tokens * ((1 - cache_share) + cache_share * cache_price)


def summarise(
    runs,
    counter,
    context_tokens=DEFAULT_CONTEXT_TOKENS,
    cache_share=DEFAULT_CACHE_SHARE,
    cache_price=DEFAULT_CACHE_PRICE,
):
    """Per-scenario rows (median, range, latency), totals and failure tallies."""
    texts = {t for r in runs for c in r.calls for t in (c.request, c.response, *c.seen.values())}
    texts |= {RECOVERY_COMMAND}
    ordered = sorted(texts)
    table = dict(zip(ordered, counter.count_many(ordered), strict=True))
    count = lambda text: table[text]  # noqa: E731
    cached = cached_turn_tokens(context_tokens, cache_share, cache_price)
    cells: dict = {}
    for run in runs:
        failed = set(run.failed)
        for name in ("setup", *SCENARIO_NAMES):
            calls = [c for c in run.calls if c.scenario == name]
            if not calls or (name in failed):
                continue
            for variant in ("native",) if run.profile == FACADE else VARIANTS:
                figures = rep_figures(calls, variant, count)
                if figures is not None:
                    figures["latency"] = [c.seconds for c in calls]
                    cells.setdefault((name, run.profile, variant), []).append(figures)
    rows = []
    for (name, profile, variant), reps in cells.items():
        tokens = [r["tokens"] for r in reps]
        turns = statistics.median(r["turns"] for r in reps)
        rows.append(
            {
                "scenario": name,
                "path": path_label(profile, variant),
                "profile": profile,
                "variant": variant,
                "calls": statistics.median(r["calls"] for r in reps),
                "turns": turns,
                "tokens": statistics.median(tokens),
                "min": min(tokens),
                "max": max(tokens),
                "turn_cost": max(turns - 1, 0) * context_tokens,
                "turn_cost_cached": max(turns - 1, 0) * cached,
                "latency": statistics.median(s for r in reps for s in r["latency"]),
                "hidden": statistics.median(r["hidden"] for r in reps),
                "reps": len(reps),
            }
        )
    order = {name: n for n, name in enumerate(("setup", *SCENARIO_NAMES))}
    paths = [path_label(p, v) for p in PROFILES for v in (("native",) if p == FACADE else VARIANTS)]
    rows.sort(key=lambda r: (order[r["scenario"]], paths.index(r["path"])))
    return {
        "rows": rows,
        "totals": totals(rows, paths),
        "failures": failure_tally(runs),
        "combined": combined_forms(runs),
    }


def combined_forms(runs) -> dict:
    """For each combined facade call, whether the runs used it, fell back, or a mixture."""
    found: dict = {}
    for run in runs:
        for feature, used in run.features.items():
            found.setdefault(feature, set()).add(used)
    names = {frozenset({True}): "combined call", frozenset({False}): "separate calls"}
    return {feature: names.get(frozenset(forms), "mixed") for feature, forms in found.items()}


def totals(rows, paths):
    result = []
    for path in paths:
        mine = [r for r in rows if r["path"] == path and r["scenario"] != "setup"]
        if mine:
            result.append(
                {
                    "path": path,
                    "scenarios": len(mine),
                    "calls": sum(r["calls"] for r in mine),
                    "turns": sum(r["turns"] for r in mine),
                    "tokens": sum(r["tokens"] for r in mine),
                    "turn_cost": sum(r["turn_cost"] for r in mine),
                    "turn_cost_cached": sum(r["turn_cost_cached"] for r in mine),
                    "hidden": sum(r["hidden"] for r in mine),
                }
            )
    return result


def failure_tally(runs):
    tally: dict = {}
    for run in runs:
        row = tally.setdefault(
            run.profile,
            dict.fromkeys(
                (
                    "runs",
                    "failed_calls",
                    "retried_reads",
                    "uncertain_writes",
                    "transient",
                    "failed_scenarios",
                    "skipped_scenarios",
                    "expected_errors",
                ),
                0,
            ),
        )
        row["runs"] += 1
        row["failed_calls"] += len(run.failures)
        row["retried_reads"] += sum(f.retried for f in run.failures)
        row["uncertain_writes"] += sum(f.write for f in run.failures)
        row["transient"] += sum(f.kind == "transient -32603" for f in run.failures)
        row["failed_scenarios"] += len(run.failed)
        row["skipped_scenarios"] += len(run.skipped)
        row["expected_errors"] += sum(c.expected_error and c.error for c in run.calls)
    return tally


# ----- report -----


def fixed_costs(listings, instructions, skill, used, count):
    """Token cost of the tool list, the tools used, the server instructions and the skill file."""
    result = []
    for path, listing in listings.items():
        tools = listing.get("tools", [])
        dump = lambda items: json.dumps(items, separators=(",", ":"), ensure_ascii=False)  # noqa: E731
        result.append(
            {
                "path": path,
                "tools": len(tools),
                "all_tools": count(dump(tools)),
                "used_tools": count(dump([t for t in tools if t.get("name") in used[path]])),
                "instructions": count(instructions.get(path) or ""),
                "skill": count(skill),
            }
        )
    return result


def table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def number(value) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


def temperature_section(rows) -> list[str]:
    """Cold and warm figures side by side for each newer verb and path; only fixed names appear."""
    found = {(r["scenario"], r["path"]): r for r in rows}
    table_rows = []
    for verb in VERB_NAMES:
        for path in dict.fromkeys(r["path"] for r in rows if r["scenario"] == f"{verb}_cold"):
            cold, warm = found.get((f"{verb}_cold", path)), found.get((f"{verb}_warm", path))
            if cold is None and warm is None:
                continue
            cell = lambda row, key: number(row[key]) if row else "n/a"  # noqa: E731
            table_rows.append(
                [
                    verb,
                    path,
                    cell(cold, "tokens"),
                    cell(warm, "tokens"),
                    cell(cold, "calls"),
                    cell(warm, "calls"),
                    f"{cold['latency']:.2f}" if cold else "n/a",
                    f"{warm['latency']:.2f}" if warm else "n/a",
                ]
            )
    if not table_rows:
        return []
    return [
        "",
        "## Newer verbs, cold and warm name cache",
        "",
        "Cold means the facade was started afresh just before the scenario, so its name cache was "
        "empty. Warm means the same scenario straight afterwards in the same session. Direct "
        "paths keep no cache, so their two figures differ only by chance.",
        "",
        table(
            [
                "verb",
                "path",
                "tokens cold",
                "tokens warm",
                "calls cold",
                "calls warm",
                "latency p50 s cold",
                "latency p50 s warm",
            ],
            table_rows,
        ),
    ]


def combined_section(forms) -> list[str]:
    if not forms:
        return []
    lines = [
        "",
        "## Facade workflow forms",
        "",
        "The facade workflow scenarios try the combined verb first and fall back to separate calls "
        "when the running facade refuses its arguments. This run measured:",
        "",
    ]
    lines += [
        f"- {COMBINED.get(feature, feature)}: {form}" for feature, form in sorted(forms.items())
    ]
    return lines


def render(
    summary,
    *,
    counter,
    repetitions,
    context_tokens,
    pause,
    fixed=(),
    cleanup=None,
    unavailable=(),
    cache_share=DEFAULT_CACHE_SHARE,
    cache_price=DEFAULT_CACHE_PRICE,
    facts=(),
):
    out = ["# Plane write benchmark", ""]
    for line in facts:
        out += [line, ""]
    out.append(
        f"Token counting: {counter.label}. Repetitions: {repetitions}. "
        f"Pause between calls: {number(pause)} s. Context re-sent per extra turn: {context_tokens} tokens."
    )
    out.append(
        "Tokens are request plus response per call (the figure the agent pays for). "
        "Facade latency includes the facade's own pacing between hosted requests."
    )
    out.append(
        f"Turn cost is shown twice. Without caching, every extra turn re-sends {context_tokens} "
        f"tokens at the full input price. With caching, {number(cache_share * 100)} percent of "
        f"that context is billed as a prompt-cache read at {number(cache_price * 100)} percent of "
        f"the input price and the rest at the full price, so one extra turn costs "
        f"{number(cached_turn_tokens(context_tokens, cache_share, cache_price))} "
        "full-price input tokens. Both figures are assumptions, not measurements."
    )
    if unavailable:
        out.append("Unavailable variants: " + ", ".join(unavailable) + ".")
    out += [
        "",
        "## Scenarios",
        "",
        table(
            [
                "scenario",
                "path",
                "calls",
                "turns",
                "tokens median",
                "min",
                "max",
                "extra-turn cost",
                "extra-turn cost cached",
                "latency p50 s",
                "folding hid values",
                "reps",
            ],
            [
                [
                    r["scenario"],
                    r["path"],
                    number(r["calls"]),
                    number(r["turns"]),
                    number(r["tokens"]),
                    number(r["min"]),
                    number(r["max"]),
                    number(r["turn_cost"]),
                    number(r["turn_cost_cached"]),
                    f"{r['latency']:.2f}",
                    number(r["hidden"]),
                    r["reps"],
                ]
                for r in summary["rows"]
            ],
        ),
    ]
    out += temperature_section(summary["rows"])
    out += combined_section(summary.get("combined"))
    out += [
        "",
        "## Totals per path (sum of scenario medians, setup excluded)",
        "",
        table(
            [
                "path",
                "scenarios",
                "calls",
                "turns",
                "tokens",
                "extra-turn cost",
                "extra-turn cost cached",
                "total with turns",
                "total with cached turns",
                "folding hid values",
            ],
            [
                [
                    t["path"],
                    t["scenarios"],
                    number(t["calls"]),
                    number(t["turns"]),
                    number(t["tokens"]),
                    number(t["turn_cost"]),
                    number(t["turn_cost_cached"]),
                    number(t["tokens"] + t["turn_cost"]),
                    number(t["tokens"] + t["turn_cost_cached"]),
                    number(t["hidden"]),
                ]
                for t in summary["totals"]
            ],
        ),
    ]
    if fixed:
        out += [
            "",
            "## Fixed costs in tokens",
            "",
            table(
                [
                    "path",
                    "tools",
                    "whole tool list",
                    "tools used",
                    "server instructions",
                    "skill file",
                ],
                [
                    [
                        f["path"],
                        f["tools"],
                        f["all_tools"],
                        f["used_tools"],
                        f["instructions"],
                        f["skill"],
                    ]
                    for f in fixed
                ],
            ),
        ]
    out += [
        "",
        "## Failures and retries (reported apart from the token figures)",
        "",
        table(
            [
                "profile",
                "runs",
                "failed calls",
                "retried reads",
                "uncertain writes",
                "transient -32603",
                "failed scenarios",
                "skipped scenarios",
                "expected errors",
            ],
            [
                [
                    p,
                    *(
                        f[k]
                        for k in (
                            "runs",
                            "failed_calls",
                            "retried_reads",
                            "uncertain_writes",
                            "transient",
                            "failed_scenarios",
                            "skipped_scenarios",
                            "expected_errors",
                        )
                    ),
                ]
                for p, f in summary["failures"].items()
            ],
        ),
    ]
    if cleanup:
        out += [
            "",
            "## Cleanup",
            "",
            "\n".join(f"- {key}: {value}" for key, value in cleanup.items()),
        ]
    return "\n".join(out) + "\n"
