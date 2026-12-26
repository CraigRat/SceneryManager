#!/usr/bin/env python3
"""Entry point for the X-Plane 12 Scenery Manager (GUI and CLI checker)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from scenery_core import (
    DEFAULT_INI_PATH,
    backup_scenery_file,
    check_scenery_file,
    format_report_text,
    load_scenery_file,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check, back up, reorder, and enable/disable X-Plane 12 scenery_packs.ini entries."
    )
    parser.add_argument(
        "ini_path",
        nargs="?",
        default=str(DEFAULT_INI_PATH),
        help=f"Path to scenery_packs.ini (default: {DEFAULT_INI_PATH})",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run validation in terminal mode instead of launching the Tkinter UI.",
    )
    parser.add_argument(
        "--backup",
        action="store_true",
        help="Create a dated backup of scenery_packs.ini (used with --check or before opening UI).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    ini_path = Path(args.ini_path)

    if args.backup:
        if not ini_path.exists():
            print(f"Error: file not found: {ini_path}", file=sys.stderr)
            return 2
        bak = backup_scenery_file(ini_path)
        print(f"Backup created: {bak}")

    if args.check:
        if not ini_path.exists():
            print(f"Error: file not found: {ini_path}", file=sys.stderr)
            return 2
        scenery_file = load_scenery_file(ini_path)
        report = check_scenery_file(scenery_file)
        print(format_report_text(scenery_file, report))
        return 1 if report.error_count > 0 else 0

    from scenery_ui import run_gui

    run_gui(ini_path=ini_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
