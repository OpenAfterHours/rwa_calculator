"""
The ``rwa-calc`` command line.

Pipeline position:
    shell -> rwa_calc.cli.main -> rwa_calc.ui.app.main.main (``ui``)

Key responsibilities:
- Parse the command line and dispatch to a subcommand. This module holds no
  calculation or server logic of its own.
- Carry the distribution's own name: ``uvx rwa-calc`` runs the console script
  called ``rwa-calc``, so without one the short form cannot work.

Commands:
    rwa-calc ui
        Start the local web UI and REST API, and open it in the browser. The
        ``rwa-ui`` console script starts the same thing.
    rwa-calc --version

References:
- docs/specifications/interfaces.md — CLI
- https://docs.astral.sh/uv/guides/tools/ — how ``uvx`` picks a command
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence

from rwa_calc import __version__

EXIT_OK = 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run one ``rwa-calc`` command and return the process exit code.

    Args:
        argv: The arguments after the command name; ``None`` reads the process's.

    Returns:
        0 when the command ran, or when no command was given and the help was
        printed. A usage error exits with argparse's own code, 2.
    """
    parser = _build_parser()
    args = parser.parse_args(argv)
    handler: Callable[[argparse.Namespace], int] | None = getattr(args, "handler", None)
    if handler is None:
        parser.print_help(sys.stdout)
        return EXIT_OK
    return handler(args)


def _build_parser() -> argparse.ArgumentParser:
    """Build the parser with every subcommand registered."""
    parser = argparse.ArgumentParser(
        prog="rwa-calc",
        description="UK credit risk RWA calculator for UK CRR and Basel 3.1.",
    )
    parser.add_argument("--version", action="version", version=f"rwa-calc {__version__}")
    commands = parser.add_subparsers(title="commands", metavar="<command>")

    ui = commands.add_parser(
        "ui",
        help="start the local web UI and REST API, and open it in the browser",
        description="Start the local web UI and REST API, and open it in the browser.",
    )
    ui.set_defaults(handler=_ui)
    return parser


def _ui(_args: argparse.Namespace) -> int:
    """``rwa-calc ui`` — start the web UI; returns when the server stops."""
    # Imported here so that --help and --version do not load the UI and engine.
    from rwa_calc.ui.app.main import main as start_ui

    start_ui()
    return EXIT_OK
