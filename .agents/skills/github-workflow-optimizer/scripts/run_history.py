#!/usr/bin/env python3
"""Summarise recent GitHub Actions runs: job timings, billed minutes, failures and caches.

    python3 run_history.py [--repo OWNER/REPO] [--workflow FILE ...] [--limit N]
                           [--branch NAME] [--event NAME]

Reads through the `gh` CLI (it must be authenticated) and prints one JSON object: per
workflow, the median and p90 wall time, per-job medians, billed minutes (each job rounded up
to a whole minute), sub-minute jobs, failing steps with their annotations, and the
repository's Actions cache usage, plus workflows that are disabled. Read-only: it only calls GET endpoints.

Exit 0 with the summary; exit 1 with {"error": ...} when gh is missing, not logged in, or
the repository cannot be read.
"""

import argparse
import json
import math
import statistics
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

# GitHub's per-minute multipliers for standard hosted runners at the time of writing. They are
# reported as assumed: check GitHub's billing docs before quoting cost.
MULTIPLIER = {"linux": 1, "windows": 2, "macos": 10, "self-hosted": 0, "third-party": 0}
# Hosted runner services bill through their own provider, not GitHub minutes; their rates and
# rounding differ, so jobs on them count 0 GitHub minutes and are reported as third-party.
THIRD_PARTY = (
    "ubicloud",
    "buildjet",
    "warp-",
    "blacksmith",
    "namespace-profile",
    "depot-",
    "runs-on=",
    "cirun",
)
MAX_JOBS, MAX_STEPS, MAX_ERRORS, MAX_MSG = 25, 3, 8, 240


class GhError(Exception):
    pass


def gh(path):
    """GET one REST path through gh and return the parsed JSON."""
    try:
        out = subprocess.run(  # noqa: S603 - fixed argv
            ["gh", "api", "-H", "Accept: application/vnd.github+json", path],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=60,
        )
    except FileNotFoundError as exc:
        raise GhError("gh CLI not found; install it or report figures as estimated") from exc
    except subprocess.TimeoutExpired as exc:
        raise GhError(f"gh api {path} timed out") from exc
    if out.returncode != 0:
        raise GhError(f"gh api {path}: {(out.stderr or out.stdout).strip()[:300]}")
    return json.loads(out.stdout or "null")


def seconds(start, end):
    if not start or not end:
        return None
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    s = (datetime.strptime(end, fmt) - datetime.strptime(start, fmt)).total_seconds()
    return s if s >= 0 else None


def runner_os(labels):
    text = " ".join(labels or []).lower()
    if any(p in text for p in THIRD_PARTY):
        return "third-party"
    if "self-hosted" in text:
        return "self-hosted"
    for name in ("windows", "macos"):
        if name in text:
            return name
    return "linux"


def p90(values):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(0.9 * len(ordered)) - 1)]


def summarise(runs, jobs_by_run, errors_by_job):
    """Pure aggregation of fetched data; kept separate from gh so it can be tested."""
    wall, events, conclusions = [], Counter(), Counter()
    per_job = defaultdict(
        lambda: {
            "secs": [],
            "os": "linux",
            "fail": 0,
            "skipped": 0,
            "failing_steps": Counter(),
            "step_secs": defaultdict(list),
        }
    )
    billed_per_run = []
    for run in runs:
        events[run.get("event")] += 1
        conclusions[run.get("conclusion")] += 1
        # Wall time is the span of the run's jobs: updated_at moves when a run is re-run or
        # annotated, days after it finished.
        ran = [
            j
            for j in jobs_by_run.get(run["id"], [])
            if j.get("started_at") and j.get("completed_at") and j.get("conclusion") != "skipped"
        ]
        if ran:
            w = seconds(min(j["started_at"] for j in ran), max(j["completed_at"] for j in ran))
        else:
            w = seconds(run.get("run_started_at"), run.get("updated_at"))
        if w is not None:
            wall.append(w)
        billed = defaultdict(int)
        for job in jobs_by_run.get(run["id"], []):
            j = per_job[job["name"]]
            j["os"] = runner_os(job.get("labels"))
            if job.get("conclusion") == "skipped":
                j["skipped"] += 1
                continue
            s = seconds(job.get("started_at"), job.get("completed_at"))
            if s is not None:
                j["secs"].append(s)
                billed[j["os"]] += math.ceil(s / 60) if s > 0 else 0
            if job.get("conclusion") == "failure":
                j["fail"] += 1
            for step in job.get("steps") or []:
                if step.get("conclusion") == "failure":
                    j["failing_steps"][step["name"]] += 1
                ss = seconds(step.get("started_at"), step.get("completed_at"))
                if ss is not None:
                    j["step_secs"][step["name"]].append(ss)
        if billed:
            billed_per_run.append(dict(billed))

    jobs = []
    for name, j in per_job.items():
        secs = j["secs"]
        med = statistics.median(secs) if secs else None
        jobs.append(
            {
                "name": name,
                "os": j["os"],
                "runs": len(secs),
                "skipped": j["skipped"],
                "fail": j["fail"],
                "median_s": round(med) if med is not None else None,
                "p90_s": round(p90(secs)) if secs else None,
                "billed_min_median": math.ceil(med / 60) if med else 0,
                "sub_minute": bool(med is not None and med < 60),
                "failing_steps": j["failing_steps"].most_common(MAX_STEPS),
                "slowest_steps": sorted(
                    ((k, round(statistics.median(v))) for k, v in j["step_secs"].items()),
                    key=lambda kv: -kv[1],
                )[:MAX_STEPS],
            }
        )
    jobs.sort(key=lambda x: -(x["billed_min_median"] * MULTIPLIER.get(x["os"], 1)))

    def weighted(b):
        return sum(m * MULTIPLIER.get(os_, 1) for os_, m in b.items())

    raw = [sum(b.values()) for b in billed_per_run]
    errors = [e for name in per_job for e in errors_by_job.get(name, [])][:MAX_ERRORS]
    return {
        "runs": len(runs),
        "events": dict(events),
        "conclusions": dict(conclusions),
        "wall_s": {"median": round(statistics.median(wall)), "p90": round(p90(wall))}
        if wall
        else None,
        "billed_min_per_run": {
            "median_raw": statistics.median(raw) if raw else 0,
            "median_weighted": statistics.median([weighted(b) for b in billed_per_run])
            if raw
            else 0,
        },
        "sub_minute_jobs": [j["name"] for j in jobs if j["sub_minute"]],
        "jobs": jobs[:MAX_JOBS],
        "jobs_truncated": max(0, len(jobs) - MAX_JOBS),
        "recent_errors": errors,
    }


def fetch_workflow(repo, wf, args, pool):
    query = f"per_page={args.limit}&status=completed"
    if args.branch:
        query += f"&branch={args.branch}"
    if args.event:
        query += f"&event={args.event}"
    runs = gh(f"repos/{repo}/actions/workflows/{wf['id']}/runs?{query}")["workflow_runs"]
    job_lists = pool.map(
        lambda r: gh(f"repos/{repo}/actions/runs/{r['id']}/jobs?per_page=100")["jobs"], runs
    )
    jobs_by_run = {r["id"]: jl for r, jl in zip(runs, job_lists)}
    failed = [j for r in runs for j in jobs_by_run[r["id"]] if j.get("conclusion") == "failure"][
        :MAX_ERRORS
    ]
    errors_by_job = defaultdict(list)
    for job, notes in zip(
        failed, pool.map(lambda j: gh(f"repos/{repo}/check-runs/{j['id']}/annotations"), failed)
    ):
        for n in notes or []:
            if n.get("annotation_level") == "failure":
                errors_by_job[job["name"]].append(
                    {
                        "job": job["name"],
                        "run": job.get("run_id"),
                        "message": (n.get("message") or "")[:MAX_MSG],
                    }
                )
    return {
        "workflow": wf["path"],
        "name": wf["name"],
        **summarise(runs, jobs_by_run, errors_by_job),
    }


def caches(repo):
    usage = gh(f"repos/{repo}/actions/cache/usage")
    listing = gh(f"repos/{repo}/actions/caches?per_page=100&sort=size_in_bytes&direction=desc")[
        "actions_caches"
    ]
    refs = Counter(
        "pull" if (c.get("ref") or "").startswith("refs/pull/") else "branch" for c in listing
    )
    return {
        "count": usage.get("active_caches_count"),
        "size_mb": round((usage.get("active_caches_size_in_bytes") or 0) / 2**20),
        "by_ref": dict(refs),
        "largest": [
            {"key": c["key"][:80], "mb": round(c["size_in_bytes"] / 2**20), "ref": c.get("ref")}
            for c in listing[:5]
        ],
    }


def select_workflows(listing, present, wanted):
    """Split the workflows API listing into active files to measure and inactive ones to report.

    The API keeps entries for files deleted from the default branch, so only paths still present
    count. A disabled workflow has no runs to measure, but the file is still in the repository,
    so it is reported: it may be stale, and editing it changes nothing until it is re-enabled.
    """
    names = {w.rsplit("/", 1)[-1] for w in wanted} if wanted else None
    files = [
        w
        for w in listing
        if w["path"] in present and (names is None or w["path"].rsplit("/", 1)[-1] in names)
    ]
    active = [w for w in files if w["state"] == "active"]
    inactive = [
        {"workflow": w["path"], "state": w["state"]} for w in files if w["state"] != "active"
    ]
    return active, inactive


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--repo", help="OWNER/REPO (default: the current directory's GitHub remote)")
    ap.add_argument(
        "--workflow", action="append", help="workflow file name, e.g. ci.yml (repeatable)"
    )
    ap.add_argument(
        "--limit", type=int, default=15, help="completed runs per workflow (default 15)"
    )
    ap.add_argument("--branch")
    ap.add_argument("--event", help="e.g. pull_request or push")
    args = ap.parse_args(argv)
    try:
        repo = (
            args.repo
            or subprocess.run(  # noqa: S603 - fixed argv
                ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],  # noqa: S607
                capture_output=True,
                text=True,
                check=True,
                timeout=60,
            ).stdout.strip()
        )
        info = gh(f"repos/{repo}")
        listing = gh(f"repos/{repo}/actions/workflows?per_page=100")["workflows"]
        present = {f["path"] for f in gh(f"repos/{repo}/contents/.github/workflows")}
        wfs, inactive = select_workflows(listing, present, args.workflow)
        with ThreadPoolExecutor(max_workers=8) as pool:
            result = {
                "repo": repo,
                "private": info.get("private"),
                "multipliers_assumed": MULTIPLIER,
                "workflows": [fetch_workflow(repo, w, args, pool) for w in wfs],
                "inactive_workflows": inactive,
                "caches": caches(repo),
            }
    except (GhError, subprocess.CalledProcessError, FileNotFoundError, KeyError) as exc:
        detail = getattr(exc, "stderr", None) or str(exc)
        print(json.dumps({"error": f"run history unavailable: {detail.strip()[:300]}"}))
        return 1
    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
