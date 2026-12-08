"""The command-line parser and the main entry point."""

import argparse
import sys
from pathlib import Path

from .apply import apply
from .doctor import doctor
from .key import offer_key
from .label import label
from .revert import revert
from .skills import skills
from .update import update


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "operation",
        choices=[
            "apply",
            "update",
            "revert",
            "label",
            "doctor",
            "skills-install",
            "skills-uninstall",
            "skills-update",
        ],
    )
    parser.add_argument("target", type=Path, help="target project checkout")
    parser.add_argument(
        "--platform",
        choices=("cloud", "selfhosted"),
        help="apply only: target platform (default cloud)",
    )
    parser.add_argument("--url", help="hosted MCP endpoint written to config/local.env")
    parser.add_argument("--workspace", help="workspace slug written to config/local.env")
    parser.add_argument("--project", help="project UUID written to config/local.env")
    parser.add_argument(
        "--no-preapprove",
        action="store_true",
        help="apply only: do not add plane to enabledMcpjsonServers in .claude/settings.json",
    )
    parser.add_argument(
        "--no-key-prompt",
        action="store_true",
        help="apply only: never ask for the Plane API key",
    )
    parser.add_argument(
        "--replace-toolchain",
        action="store_true",
        help="apply and update: replace a deployed toolchain copy whose content differs",
    )
    parser.add_argument(
        "--fix",
        action="store_true",
        help="doctor only: apply the repairs inside the project that lose nothing",
    )
    args = parser.parse_args(argv)
    try:
        if args.operation == "apply":
            values = {
                "PLANE_MCP_URL": args.url,
                "PLANE_WORKSPACE": args.workspace,
                "PLANE_PROJECT": args.project,
            }
            apply(
                args.target,
                values,
                preapprove=not args.no_preapprove,
                platform=args.platform,
                replace_toolchain=args.replace_toolchain,
            )
            offer_key(
                args.target.resolve(strict=True),
                not args.no_key_prompt and sys.stdin.isatty(),
            )
        elif args.operation == "update":
            update(args.target, replace_toolchain=args.replace_toolchain)
        elif args.operation == "label":
            label(args.target)
        elif args.operation == "doctor":
            sys.exit(doctor(args.target, fix=args.fix))
        elif args.operation.startswith("skills-"):
            skills(args.target, args.operation.removeprefix("skills-"))
        else:
            revert(args.target)
    except (ValueError, OSError) as error:
        sys.exit(str(error))
    except Exception as error:  # noqa: BLE001 - one line, never a traceback
        sys.exit(f"Installer failed ({type(error).__name__}): {error}")


if __name__ == "__main__":
    main()
