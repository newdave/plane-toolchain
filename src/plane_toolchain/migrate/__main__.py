"""Migration CLI: python -m plane_toolchain.migrate <command>."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from plane_toolchain.migrate.config import ConfigError, load_config
from plane_toolchain.migrate.state import State

COMMANDS = ("export", "inventory", "import", "verify", "status")


def _status() -> int:
    cfg = load_config(need_ce=False, need_cloud=False)
    counts = State(cfg.data_dir / "state.json").counts()
    if not counts:
        print("no state recorded")
    for kind, n in counts.items():
        print(f"{kind}: {n}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plane_toolchain.migrate")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in COMMANDS:
        sub.add_parser(name)
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            return _status()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"error: '{args.command}' is not implemented yet", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
