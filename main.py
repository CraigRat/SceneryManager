#!/usr/bin/env python3
"""Entry point for the X-Plane 12 Scenery Manager (GUI and CLI checker).

Exit codes:
    0: Success (or CLI validation/tidy completed with zero errors).
    1: CLI validation completed and found one or more ERROR-level issues.
    2: File/argument error (missing path, directory, unreadable/oversized file,
       invalid revision selector, deletion failure) or GUI launch failure.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from scenery_core import (
    APP_VERSION,
    BackupRevision,
    backup_scenery_file,
    check_scenery_file,
    delete_backup_files,
    format_backups_report,
    format_report_text,
    format_size_human,
    list_backup_files,
    load_scenery_file,
    plan_backup_retention,
    resolve_initial_ini_path,
    save_ini_path_config,
)


def parse_args(argumentList: list[str] | None = None) -> argparse.Namespace:
    """Build and parse command-line arguments for GUI, validation, and backup-tidy modes.

    Options:
        iniPath: Optional positional path to scenery_packs.ini (defaults to remembered
                 config path or auto-detected X-Plane 12 installation).
        -V, --version: Print the application version string and exit.
        --check: Run validation in terminal mode and print a summary instead of opening the GUI.
        --backup: Create a dated backup copy of scenery_packs.ini before checking or opening the GUI.
        --tidy-backups: List or tidy dated backup .ini files in terminal mode.
        --keep-revs N: Keep the newest N backup revisions and delete all older ones.
        --delete-rev SPEC: Delete specific revision number(s) (1 = newest) or backup filename(s).
        --dry-run: Preview backup tidy deletions without removing any files.

    Parameters:
        argumentList: Optional argument vector (defaults to sys.argv[1:] when None).

    Returns:
        Parsed argparse.Namespace containing all CLI option values.
    """
    parser = argparse.ArgumentParser(
        description="Check, back up, tidy backups, reorder, and enable/disable X-Plane 12 scenery_packs.ini entries."
    )
    # Version option: print application version string and exit immediately.
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"X-Plane 12 Scenery Manager {APP_VERSION}",
    )
    # Positional option: path to the target scenery_packs.ini file.
    parser.add_argument(
        "iniPath",
        nargs="?",
        default=None,
        help=(
            "Path to scenery_packs.ini "
            "(default: remembered config path or auto-detected X-Plane 12 install)"
        ),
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
    # Flag option: inspect or clean up dated backup .ini files in terminal mode.
    parser.add_argument(
        "--tidy-backups",
        dest="tidyBackups",
        action="store_true",
        help="List or tidy dated backup .ini files next to scenery_packs.ini.",
    )
    # Value option: retain only the N newest backup revisions and delete older revisions.
    parser.add_argument(
        "--keep-revs",
        dest="keepRevs",
        type=int,
        default=None,
        metavar="N",
        help="Keep the newest N backup revisions and delete older ones (implies --tidy-backups).",
    )
    # Repeatable option: delete specific backup revision numbers (1 = newest) or filenames.
    parser.add_argument(
        "--delete-rev",
        dest="deleteRevs",
        action="append",
        default=[],
        metavar="REV",
        help=(
            "Delete specific backup revision number(s) (1 = newest) or backup filename(s); "
            "accepts comma-separated values or repeated flags (implies --tidy-backups)."
        ),
    )
    # Flag option: preview tidy actions without modifying disk.
    parser.add_argument(
        "--dry-run",
        dest="dryRun",
        action="store_true",
        help="Preview which backup revisions would be kept or deleted without deleting files.",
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


def _resolve_delete_selectors(
    backupRevisions: list[BackupRevision], rawSelectors: list[str]
) -> tuple[list[BackupRevision], str | None]:
    """Resolve CLI --delete-rev revision numbers or filenames into BackupRevision objects.

    Parameters:
        backupRevisions: Newest-first list of available backup revisions.
        rawSelectors: Values supplied via --delete-rev (may include comma-separated items).

    Returns:
        Tuple of (matchedRevisions, errorMessage). On error, matchedRevisions is empty.
    """
    byFileName = {revision.fileName: revision for revision in backupRevisions}
    selectedPaths: set[Path] = set()
    selectedRevisions: list[BackupRevision] = []

    tokens: list[str] = []
    for rawItem in rawSelectors:
        for piece in rawItem.split(","):
            cleanedToken = piece.strip()
            if cleanedToken:
                tokens.append(cleanedToken)

    if not tokens:
        return [], "Error: --delete-rev requires at least one revision number or filename."

    for selectorToken in tokens:
        matchedRevision: BackupRevision | None = None
        if selectorToken.isdigit():
            revNumber = int(selectorToken)
            if 1 <= revNumber <= len(backupRevisions):
                matchedRevision = backupRevisions[revNumber - 1]
            else:
                return [], (
                    f"Error: revision #{revNumber} is out of range "
                    f"(valid revisions: 1..{len(backupRevisions)})."
                )
        else:
            matchedRevision = byFileName.get(selectorToken)
            if matchedRevision is None:
                return [], f"Error: backup file not found in revisions: '{selectorToken}'"

        if matchedRevision.path not in selectedPaths:
            selectedPaths.add(matchedRevision.path)
            selectedRevisions.append(matchedRevision)

    return selectedRevisions, None


def _run_tidy_backups_cli(
    iniPath: Path,
    keepRevs: int | None,
    deleteRevs: list[str],
    dryRun: bool,
) -> int:
    """Execute CLI backup listing or tidying and print a clear summary.

    Returns:
        Exit code 0 on success, or 2 on invalid arguments or deletion errors.
    """
    if iniPath.is_dir():
        print(_validate_target_file(iniPath), file=sys.stderr)
        return 2
    if not iniPath.parent.is_dir():
        print(f"Error: directory not found: {iniPath.parent}", file=sys.stderr)
        return 2
    if keepRevs is not None and deleteRevs:
        print("Error: use either --keep-revs or --delete-rev, not both.", file=sys.stderr)
        return 2
    if keepRevs is not None and keepRevs < 0:
        print(f"Error: --keep-revs must be >= 0 (got {keepRevs}).", file=sys.stderr)
        return 2

    backupRevisions = list_backup_files(iniPath)
    if not backupRevisions:
        print(format_backups_report(iniPath, backupRevisions))
        return 0

    # No retention or deletion option supplied: print the numbered revision list.
    if keepRevs is None and not deleteRevs:
        print(format_backups_report(iniPath, backupRevisions))
        return 0

    revisionsToDelete: list[BackupRevision]
    revisionsToKeep: list[BackupRevision]
    if keepRevs is not None:
        revisionsToKeep, revisionsToDelete = plan_backup_retention(backupRevisions, keepRevs)
    else:
        revisionsToDelete, selectorError = _resolve_delete_selectors(backupRevisions, deleteRevs)
        if selectorError:
            print(selectorError, file=sys.stderr)
            return 2
        deletePathSet = {revision.path for revision in revisionsToDelete}
        revisionsToKeep = [
            revision for revision in backupRevisions if revision.path not in deletePathSet
        ]

    if not revisionsToDelete:
        print(
            f"Nothing to delete — all {len(backupRevisions)} backup revision(s) "
            "are already within your selection."
        )
        return 0

    plannedBytes = sum(revision.sizeBytes for revision in revisionsToDelete)
    if dryRun:
        print(
            f"[DRY RUN] Would delete {len(revisionsToDelete)} revision(s) "
            f"({format_size_human(plannedBytes)}) and keep {len(revisionsToKeep)} revision(s):"
        )
        for revision in revisionsToDelete:
            print(f"  DELETE  {revision.fileName} ({revision.displayTimestamp})")
        for revision in revisionsToKeep:
            print(f"  KEEP    {revision.fileName} ({revision.displayTimestamp})")
        return 0

    tidyResult = delete_backup_files(iniPath, [revision.path for revision in revisionsToDelete])
    print(
        f"Deleted {len(tidyResult.deletedPaths)} backup revision(s) "
        f"({format_size_human(tidyResult.bytesFreed)} freed); "
        f"{len(tidyResult.keptPaths)} revision(s) kept."
    )
    for deletedPath in tidyResult.deletedPaths:
        print(f"  DELETED  {deletedPath.name}")

    if tidyResult.failedDeletions:
        for failedPath, reason in tidyResult.failedDeletions:
            print(f"Error: failed to delete {failedPath.name}: {reason}", file=sys.stderr)
        return 2

    return 0


def main(argumentList: list[str] | None = None) -> int:
    """Run the Scenery Manager CLI backup/tidy/validation flow or launch the Tkinter desktop GUI.

    Parameters:
        argumentList: Optional argument vector for testing or programmatic invocation.

    Returns:
        Process exit code (0 = ok, 1 = validation errors, 2 = I/O, argument, or launch error).
    """
    parsedArgs = parse_args(argumentList)
    shouldTidyBackups = (
        parsedArgs.tidyBackups
        or parsedArgs.keepRevs is not None
        or bool(parsedArgs.deleteRevs)
    )
    isCliAction = parsedArgs.backup or shouldTidyBackups or parsedArgs.check

    resolvedPath, _pathSource = resolve_initial_ini_path(explicitPath=parsedArgs.iniPath)

    if isCliAction and resolvedPath is None:
        print(
            "Error: could not locate scenery_packs.ini automatically. "
            "Pass its path on the command line.",
            file=sys.stderr,
        )
        return 2

    if parsedArgs.backup:
        assert resolvedPath is not None
        validationError = _validate_target_file(resolvedPath)
        if validationError:
            print(validationError, file=sys.stderr)
            return 2
        try:
            backupPath = backup_scenery_file(resolvedPath)
        except OSError as error:
            print(f"Error: failed to create backup: {error}", file=sys.stderr)
            return 2
        save_ini_path_config(resolvedPath)
        print(f"Backup created: {backupPath}")

    if shouldTidyBackups:
        assert resolvedPath is not None
        tidyExitCode = _run_tidy_backups_cli(
            iniPath=resolvedPath,
            keepRevs=parsedArgs.keepRevs,
            deleteRevs=parsedArgs.deleteRevs,
            dryRun=parsedArgs.dryRun,
        )
        if tidyExitCode != 0 or not parsedArgs.check:
            return tidyExitCode

    if parsedArgs.check:
        assert resolvedPath is not None
        validationError = _validate_target_file(resolvedPath)
        if validationError:
            print(validationError, file=sys.stderr)
            return 2
        try:
            sceneryFile = load_scenery_file(resolvedPath)
            validationReport = check_scenery_file(sceneryFile)
        except (OSError, ValueError) as error:
            print(f"Error: failed to read scenery file '{resolvedPath}': {error}", file=sys.stderr)
            return 2
        save_ini_path_config(resolvedPath)
        print(format_report_text(sceneryFile, validationReport))
        return 1 if validationReport.errorCount > 0 else 0

    try:
        from scenery_ui import run_gui

        explicitGuiPath = Path(parsedArgs.iniPath) if parsedArgs.iniPath else None
        run_gui(iniPath=explicitGuiPath)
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
