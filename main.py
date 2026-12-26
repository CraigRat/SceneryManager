#!/usr/bin/env python3
"""Entry point for the X-Plane 12 Scenery Manager (GUI and CLI checker).

Exit codes:
    0: Success (or CLI validation completed with zero errors).
    1: CLI validation completed and found one or more ERROR-level issues.
    2: File error (missing path, directory, unreadable/oversized file) or GUI launch failure.
"""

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


def parse_args(argumentList: list[str] | None = None) -> argparse.Namespace:
    """Build and parse command-line arguments for GUI and CLI modes.

    Options:
        iniPath: Optional positional path to scenery_packs.ini (defaults to DEFAULT_INI_PATH).
        --check: Run validation in terminal mode and print a summary instead of opening the GUI.
        --backup: Create a dated backup copy of scenery_packs.ini before checking or opening the GUI.

    Parameters:
        argumentList: Optional argument vector (defaults to sys.argv[1:] when None).

    Returns:
        Parsed argparse.Namespace containing iniPath, check, and backup attributes.
    """
    parser = argparse.ArgumentParser(
        description="Check, back up, reorder, and enable/disable X-Plane 12 scenery_packs.ini entries."
    )
    # Positional option: path to the target scenery_packs.ini file.
    parser.add_argument(
        "iniPath",
        nargs="?",
        default=str(DEFAULT_INI_PATH),
        help=f"Path to scenery_packs.ini (default: {DEFAULT_INI_PATH})",
    )
    # Flag option: run non-interactive validation in the terminal.
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run validation in terminal mode instead of launching the Tkinter UI.",
    )
    # Flag option: create a dated backup before running checks or launching the GUI.
    parser.add_argument(
        "--backup",
        action="store_true",
        help="Create a dated backup of scenery_packs.ini (used with --check or before opening UI).",
    )
    return parser.parse_args(argumentList)


def _validate_target_file(iniPath: Path) -> str | None:
    """Validate that iniPath exists and refers to a regular file rather than a directory.

    Returns:
        An error message string if invalid, or None if the path is usable.
    """
    if not iniPath.exists():
        return f"Error: file not found: {iniPath}"
    if iniPath.is_dir():
        candidateIni = iniPath / "scenery_packs.ini"
        if candidateIni.is_file():
            return (
                f"Error: '{iniPath}' is a directory. "
                f"Did you mean '{candidateIni}'?"
            )
        return f"Error: path is a directory, not a file: {iniPath}"
    return None


def main(argumentList: list[str] | None = None) -> int:
    """Run the Scenery Manager CLI backup/validation flow or launch the Tkinter desktop GUI.

    Parameters:
        argumentList: Optional argument vector for testing or programmatic invocation.

    Returns:
        Process exit code (0 = ok, 1 = validation errors, 2 = I/O or launch error).
    """
    parsedArgs = parse_args(argumentList)
    iniPath = Path(parsedArgs.iniPath)

    if parsedArgs.backup:
        validationError = _validate_target_file(iniPath)
        if validationError:
            print(validationError, file=sys.stderr)
            return 2
        try:
            backupPath = backup_scenery_file(iniPath)
        except OSError as error:
            print(f"Error: failed to create backup: {error}", file=sys.stderr)
            return 2
        print(f"Backup created: {backupPath}")

    if parsedArgs.check:
        validationError = _validate_target_file(iniPath)
        if validationError:
            print(validationError, file=sys.stderr)
            return 2
        try:
            sceneryFile = load_scenery_file(iniPath)
            validationReport = check_scenery_file(sceneryFile)
        except (OSError, ValueError) as error:
            print(f"Error: failed to read scenery file '{iniPath}': {error}", file=sys.stderr)
            return 2
        print(format_report_text(sceneryFile, validationReport))
        return 1 if validationReport.errorCount > 0 else 0

    try:
        from scenery_ui import run_gui

        run_gui(iniPath=iniPath)
    except ImportError as error:
        print(
            f"Error: Tkinter UI could not be imported ({error}). "
            "Install python3-tk or run with --check for terminal mode.",
            file=sys.stderr,
        )
        return 2
    except Exception as error:
        print(f"Error: failed to launch GUI: {error}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
