"""Migration CLI: python -m plane_toolchain.migrate <command>."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from plane_toolchain.migrate.archived import ArchivedError, import_archived
from plane_toolchain.migrate.backfill import PHASES, Backfill, BackfillError
from plane_toolchain.migrate.config import ConfigError, _https, _slug, load_config
from plane_toolchain.migrate.csv_export import CsvError, export_all
from plane_toolchain.migrate.export import ExportError, Exporter
from plane_toolchain.migrate.http import ApiError, ReadClient, WriteClient
from plane_toolchain.migrate.inventory import build_inventory, render_table, write_inventory
from plane_toolchain.migrate.rewrite import RewriteContext, app_url_for
from plane_toolchain.migrate.setup import Setup, SetupError
from plane_toolchain.migrate.snapshot import Snapshot
from plane_toolchain.migrate.state import State, ensure_data_dir
from plane_toolchain.migrate.verify import Verify, VerifyError, write_report

COMMANDS = (
    "export",
    "import-archived",
    "inventory",
    "setup",
    "csv",
    "backfill",
    "import",
    "verify",
    "status",
)
CE_RPM = 400  # target; the limiter halves on each 429 and recovers gradually
CLOUD_RPM = 600  # Cloud measured about 1000 per minute per key; stay under


def _status() -> int:
    cfg = load_config(need_ce=False, need_cloud=False)
    counts = State(cfg.data_dir / "state.json").counts()
    if not counts:
        print("no state recorded")
    for kind, n in counts.items():
        print(f"{kind}: {n}")
    return 0


def _export(project: str | None, stage: str | None = None) -> int:
    cfg = load_config(need_cloud=False)
    ensure_data_dir(cfg.data_dir)
    client = ReadClient(cfg.ce_url, cfg.ce_workspace, [cfg.ce_key], CE_RPM)
    try:
        result = Exporter(client, Snapshot(cfg.data_dir)).run(project, stage)
    except (ApiError, ExportError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"export complete: {len(result['projects'])} project(s), snapshot in {cfg.data_dir / 'snapshot'}"
    )
    for key, reason in result["unavailable"].items():
        print(f"unavailable: {key}: {reason}")
    for key, reasons in result["partial_unavailable"].items():
        for reason in reasons:
            print(f"partially unavailable: {key}: {reason}")
    return 0


def _import_archived(zip_path: str) -> int:
    cfg = load_config(need_ce=False, need_cloud=False)
    try:
        with open(zip_path, "rb") as fh:
            data = fh.read()
        res = import_archived(Snapshot(cfg.data_dir), data)
    except (OSError, ArchivedError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else exc
        print(f"error: {reason}", file=sys.stderr)
        return 1
    for ident, n in res.imported.items():
        skipped = res.skipped_active.get(ident, 0)
        print(f"{ident}: {n} archived work item(s) stored; {skipped} already in the API snapshot")
    if res.unmatched_people:
        print(f"unmatched people (dropped from rows): {', '.join(res.unmatched_people)}")
    for n in res.notes:
        print(f"note: {n}")
    return 0


def _inventory() -> int:
    cfg = load_config(need_ce=False, need_cloud=False)
    snap = Snapshot(cfg.data_dir)
    if not snap.manifest["projects"]:
        print("error: no snapshot found; run export first", file=sys.stderr)
        return 1
    inv = build_inventory(snap)
    write_inventory(cfg.data_dir, inv)
    print(render_table(inv))
    return 0


def _setup(project: str | None) -> int:
    cfg = load_config(need_ce=False)
    ensure_data_dir(cfg.data_dir)
    client = WriteClient(cfg.cloud_url, cfg.cloud_workspace, list(cfg.cloud_keys), CLOUD_RPM)
    setup = Setup(client, Snapshot(cfg.data_dir), State(cfg.data_dir / "state.json"))
    try:
        res = setup.run(project)
    except (ApiError, SetupError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for kind in sorted(set(res.created) | set(res.matched)):
        print(f"{kind}: {res.created.get(kind, 0)} created, {res.matched.get(kind, 0)} matched")
    if res.unmatched_members:
        print(f"unmatched members (not invited): {', '.join(res.unmatched_members)}")
    if res.cloud_only_states:
        print(f"Cloud-only states (kept): {'; '.join(res.cloud_only_states)}")
    for w in res.warnings:
        print(f"warning: {w}")
    print("setup complete")
    return 0


def _csv(project: str | None) -> int:
    cfg = load_config(need_ce=False, need_cloud=False)
    try:
        results = export_all(Snapshot(cfg.data_dir), State(cfg.data_dir / "state.json"), project)
    except CsvError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for r in results:
        print(f"{r.project}: {r.rows} row(s) -> {r.path}")
        if r.dropped_people:
            print(f"  dropped people (no Cloud match): {', '.join(r.dropped_people)}")
        for kind, names in r.comma_names.items():
            quoted = ", ".join(f"{kind} {n!r}" for n in names)
            print(f"  names containing a comma (rename before import): {quoted}")
        for n in r.notes:
            print(f"  note: {n}")
    return 0


def _backfill(project: str | None, phase: str | None) -> int:
    cfg = load_config(need_ce=False)
    # CE host and workspace only recognise CE links in descriptions; no CE key is needed.
    ce_url = _https("PLANE_CE_URL", os.environ.get("PLANE_CE_URL", ""))
    ce_ws = _slug("PLANE_CE_WORKSPACE", os.environ.get("PLANE_CE_WORKSPACE", ""))
    ensure_data_dir(cfg.data_dir)
    client = WriteClient(cfg.cloud_url, cfg.cloud_workspace, list(cfg.cloud_keys), CLOUD_RPM)
    state = State(cfg.data_dir / "state.json")
    ctx = RewriteContext(
        state=state,
        ce_url=ce_url,
        ce_workspace=ce_ws,
        app_url=app_url_for(cfg.cloud_url),
        cloud_workspace=cfg.cloud_workspace,
    )
    try:
        res = Backfill(client, Snapshot(cfg.data_dir), state, ctx).run(
            [phase] if phase else None, project
        )
    except (ApiError, BackfillError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for key, n in sorted(res.counts.items()):
        print(f"{key}: {n}")
    for key, rows in sorted(res.reports.items()):
        print(f"{key}: {len(rows)}")
        for row in rows:
            print(f"  {row}")
    for err in res.errors:
        print(f"error: {err}", file=sys.stderr)
    print(
        "backfill complete"
        if not res.errors
        else f"backfill finished with {len(res.errors)} error(s)"
    )
    return 1 if res.errors else 0


def _verify(project: str | None) -> int:
    cfg = load_config(need_ce=False)
    ce_url = _https("PLANE_CE_URL", os.environ.get("PLANE_CE_URL", ""))
    ce_ws = _slug("PLANE_CE_WORKSPACE", os.environ.get("PLANE_CE_WORKSPACE", ""))
    ensure_data_dir(cfg.data_dir)
    client = WriteClient(cfg.cloud_url, cfg.cloud_workspace, list(cfg.cloud_keys), CLOUD_RPM)
    state = State(cfg.data_dir / "state.json")
    ctx = RewriteContext(
        state=state,
        ce_url=ce_url,
        ce_workspace=ce_ws,
        app_url=app_url_for(cfg.cloud_url),
        cloud_workspace=cfg.cloud_workspace,
    )
    try:
        res = Verify(client, Snapshot(cfg.data_dir), state, ctx).run(project)
    except (ApiError, VerifyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    write_report(cfg.data_dir, res)
    for key, n in sorted(res.counts.items()):
        print(f"{key}: {n}")
    print(f"skips: {len(res.skips)}")
    print(f"report: {cfg.data_dir / 'report.md'}")
    if res.ok:
        print("verify PASS")
        return 0
    print(f"verify FAIL: {len(res.mismatches)} mismatch(es); see the report")
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plane_toolchain.migrate")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in COMMANDS:
        p = sub.add_parser(name)
        if name == "export":
            p.add_argument("--project", metavar="IDENT", help="export only this project identifier")
            p.add_argument(
                "--stage",
                choices=("structure", "details"),
                help="structure: what setup needs (fast); details: work items and the rest",
            )
        if name == "import-archived":
            p.add_argument("--zip", required=True, metavar="PATH", help="CE workspace export zip")
        if name in ("setup", "csv", "backfill", "verify"):
            p.add_argument("--project", metavar="IDENT", help="only this project identifier")
        if name == "backfill":
            p.add_argument("--phase", metavar="NAME", help=f"one phase of: {', '.join(PHASES)}")
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            return _status()
        if args.command == "export":
            return _export(args.project, args.stage)
        if args.command == "import-archived":
            return _import_archived(args.zip)
        if args.command == "setup":
            return _setup(args.project)
        if args.command == "csv":
            return _csv(args.project)
        if args.command == "backfill":
            return _backfill(args.project, args.phase)
        if args.command == "verify":
            return _verify(args.project)
        if args.command == "inventory":
            return _inventory()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"error: '{args.command}' is not implemented yet", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
