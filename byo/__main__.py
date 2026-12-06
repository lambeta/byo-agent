"""Entrypoint — bare 'byo' chats; subcommands open the other surfaces."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from byo import __version__

USAGE = """byo — a small local agent you can read.

  byo                 chat in the terminal
  byo dashboard       the local dashboard at http://127.0.0.1:7777
  byo trajectory      render the newest recorded trajectory
  byo mcp             report configured MCP servers and their status
  byo ontology        export the local ontology as JSON
  byo --version       print the version
  byo --help          this text
"""


def _ontology_parser() -> argparse.ArgumentParser:
    """Parse the ontology CLI surface described by the dashboard-and-CLI contract."""
    from byo.config import resolve_home

    default_home = resolve_home()
    parser = argparse.ArgumentParser(
        prog="byo ontology",
        description="Export the local ontology as JSON.",
    )
    parser.add_argument(
        "--home",
        type=Path,
        default=default_home,
        metavar="PATH",
        help=f"agent home whose state.db is used (default: {default_home})",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    exporter = commands.add_parser("export", help="write the local ontology as byo-ontology/1 JSON")
    exporter.add_argument("--output", required=True, metavar="PATH", help="file to write")
    exporter.add_argument("--type", metavar="TYPE", help="export only this object type")
    return parser


def _run_export(args: argparse.Namespace, conn: Any) -> int:
    from byo.ontology.exporter import ExportError, export_home
    from byo.ontology.store import StoreError

    try:
        payload = export_home(conn, args.output, type_filter=args.type)
    except (ExportError, StoreError, OSError) as exc:
        message = getattr(exc, "message", str(exc))
        print(f"byo ontology export: {message}", file=sys.stderr)
        return 1
    print(
        f"exported {len(payload['object_types'])} object types,"
        f" {len(payload['link_types'])} link types,"
        f" {len(payload['objects'])} objects, {len(payload['links'])} links"
        f" to {args.output}"
    )
    return 0


def _run_ontology(argv: list[str]) -> int:
    try:
        args = _ontology_parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 2

    from byo.config import ConfigError, load_settings
    from byo.db import connect

    try:
        settings = load_settings(home=args.home)
        settings.ensure_home()
    except (ConfigError, OSError) as exc:
        print(f"byo ontology: {exc}", file=sys.stderr)
        return 1
    try:
        conn = connect(args.home)
    except OSError as exc:
        print(f"byo ontology: cannot open {args.home / 'state.db'}: {exc}", file=sys.stderr)
        return 1
    try:
        return _run_export(args, conn)
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        from byo.gateway.cli import main as chat

        return chat()
    command = args[0]
    if command in ("--version", "-V"):
        print(__version__)
        return 0
    if command in ("--help", "-h", "help"):
        print(USAGE, end="")
        return 0
    if command == "dashboard":
        try:
            from byo.ops.dashboard import main as dashboard
        except ImportError:
            print("dashboard is not available in this build", file=sys.stderr)
            return 2
        return dashboard()
    if command == "trajectory":
        try:
            from byo.ops.show_trajectory import main as show
        except ImportError:
            print("the trajectory view is not available in this build", file=sys.stderr)
            return 2
        return show(args[1:])
    if command == "mcp":
        try:
            from byo.ops.mcp_report import main as mcp_report
        except ImportError:
            print("the MCP report is not available in this build", file=sys.stderr)
            return 2
        return mcp_report()
    if command == "ontology":
        return _run_ontology(args[1:])
    print(f"byo: unknown command {command!r}\n", file=sys.stderr)
    print(USAGE, end="", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
