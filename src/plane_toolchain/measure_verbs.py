"""Run the benchmark harness from the `measure` verb."""

import argparse
import os
import sys
from typing import Any
from plane_toolchain.write_outcome import Call
from plane_toolchain.errors import UsageError


MEASURE_DEFAULTS = {
    "repetitions": 3,
    "pause": 12.0,
    "context_tokens": 20000,
    "cache_share": 0.9,
    "cache_price": 0.1,
}


def validate_measure_write(namespace: argparse.Namespace) -> None:
    if namespace.task or namespace.page or namespace.child_page or namespace.baseline_only:
        raise UsageError(
            "--write cannot be combined with --task, --page, --child-page or --baseline-only"
        )
    # Remember which options were given, so a rebuild can tell them from the stored ones.
    names = (*MEASURE_DEFAULTS, "count_model")
    namespace.given = {n: getattr(namespace, n) for n in names if getattr(namespace, n) is not None}
    for name, default in MEASURE_DEFAULTS.items():
        if getattr(namespace, name) is None:
            setattr(namespace, name, default)
    if namespace.repetitions < 1:
        raise UsageError("--repetitions must be at least 1")
    if namespace.context_tokens < 0:
        raise UsageError("--context-tokens must not be negative")
    if not 0 <= namespace.cache_share <= 1:
        raise UsageError("--cache-share must be between 0 and 1")
    if namespace.cache_price < 0:
        raise UsageError("--cache-price must not be negative")
    if namespace.pause < 10:
        raise UsageError("--pause must be at least 10 seconds")


async def measure_run(call: Call, project: str, namespace: argparse.Namespace) -> Any:
    from plane_toolchain import measure

    if namespace.write:
        from plane_toolchain import measure_live, measure_write

        if namespace.from_runs:
            runs, extra = measure_write.load_runs(namespace.from_runs)
            facts = extra.get("facts")
            options, notes = measure_live.rebuild_options(
                getattr(namespace, "given", {}), facts, runs, namespace.environment, namespace.root
            )
            return await measure_live.build_report(
                runs,
                extra,
                env=namespace.environment,
                root=namespace.root,
                facts=facts,
                notes=notes,
                **options,
            )
        if namespace.cleanup_ledger:
            done = await measure_live.cleanup_ledger(
                namespace.environment, project, namespace.cleanup_ledger
            )
            return "\n".join(f"- {key}: {value}" for key, value in done.items())
        options = {name: getattr(namespace, name) for name in MEASURE_DEFAULTS}
        options["count_model"] = (
            namespace.count_model
            or namespace.environment.get("ANTHROPIC_COUNT_MODEL")
            or os.environ.get("ANTHROPIC_COUNT_MODEL")
            or measure_live.DEFAULT_COUNT_MODEL
        )
        return await measure_live.run_benchmark(
            env=namespace.environment,
            facts=measure_live.run_facts(namespace.root, options, namespace.environment),
            project=project,
            call=call,
            root=namespace.root,
            repetitions=namespace.repetitions,
            pause=namespace.pause,
            context_tokens=namespace.context_tokens,
            cache_share=namespace.cache_share,
            cache_price=namespace.cache_price,
            launcher=namespace.launcher,
            ledger_path=namespace.ledger,
            count_model=options["count_model"],
            progress=lambda message: print(message, file=sys.stderr, flush=True),
        )

    return await measure.measure(
        call,
        project,
        namespace.task,
        namespace.page,
        namespace.child_page,
        baseline_only=namespace.baseline_only,
    )
