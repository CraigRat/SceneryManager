"""Unit tests for scenery_core and main CLI validation, including malformed-file robustness."""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main as cliMain
import scenery_core
from scenery_core import (
    APP_VERSION,
    EUROPE_BRIDGE_O4XP,
    EUROPE_BRIDGE_XP12,
    Category,
    DiskStatus,
    Severity,
    add_unlisted_folder,
    autodetect_scenery_ini_path,
    backup_scenery_file,
    check_scenery_file,
    classify_by_name,
    delete_backup_files,
    format_xp12_libs_hint,
    list_backup_files,
    load_saved_ini_path,
    load_scenery_file,
    plan_backup_retention,
    resolve_initial_ini_path,
    save_ini_path_config,
    save_scenery_file,
    sort_entries,
)


@pytest.fixture(autouse=True)
def _isolate_config_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect DEFAULT_CONFIG_PATH to a temporary file so tests never touch workspace config."""
    monkeypatch.setattr(scenery_core, "DEFAULT_CONFIG_PATH", tmp_path / "isolated_config.json")


def _make_pack(
    customSceneryDir: Path,
    packName: str,
    earthNav: bool = False,
    library: bool = False,
) -> Path:
    """Create a mock scenery pack folder inside customSceneryDir with optional markers."""
    packDir = customSceneryDir / packName
    packDir.mkdir(parents=True, exist_ok=True)
    if earthNav:
        (packDir / "Earth nav data").mkdir(exist_ok=True)
    if library:
        (packDir / "library.txt").write_text("A\n800\nLIBRARY\n", encoding="utf-8")
    return packDir


def _write_ini(
    customSceneryDir: Path,
    bodyLines: list[str],
    newline: str = "\n",
    headerLines: list[str] | None = None,
) -> Path:
    """Write a scenery_packs.ini file inside customSceneryDir with the given header and body."""
    customSceneryDir.mkdir(parents=True, exist_ok=True)
    iniPath = customSceneryDir / "scenery_packs.ini"
    resolvedHeader = headerLines if headerLines is not None else ["I", "1000 Version", "SCENERY", ""]
    iniPath.write_bytes((newline.join(resolvedHeader + bodyLines) + newline).encode("utf-8"))
    return iniPath


def test_classify_by_name_variants() -> None:
    """Verify name-based classification across airports, simHeaven, XPME, AutoOrtho, Ortho4XP, and libraries."""
    assert classify_by_name("*GLOBAL_AIRPORTS*") == Category.GLOBAL_AIRPORTS
    assert classify_by_name("Aerosoft - LFMN Nice Cote d Azur X") == Category.CUSTOM_AIRPORT
    assert classify_by_name("X-Plane Airports - EGPR Barra") == Category.XP_AIRPORT
    assert classify_by_name("X-Plane Landmarks - Sydney") == Category.XP_LANDMARK
    assert classify_by_name("simHeaven_X-WORLD-Pro_00-disable") == Category.SIMHEAVEN_DISABLE
    assert classify_by_name("simHeaven_X-WORLD-Pro_Library") == Category.LIBRARY
    assert classify_by_name("simHeaven_X-WORLD-Pro_Add-ons") == Category.NON_SCENERY
    assert classify_by_name("simHeaven_X-WORLD-Pro_Europe-09-scenery") == Category.SIMHEAVEN
    assert classify_by_name("XPME_Overlays") == Category.OVERLAY
    assert classify_by_name("XPME_Australia_Pacific") == Category.ORTHO_MESH
    assert classify_by_name("yAutoOrtho_Overlays") == Category.OVERLAY
    assert classify_by_name("z_autoortho") == Category.ORTHO_MESH
    assert classify_by_name("z_ao_aus_pac") == Category.ORTHO_MESH
    assert classify_by_name("yOrtho4XP_Overlays") == Category.OVERLAY
    assert classify_by_name("zOrtho4XP_+48+011") == Category.ORTHO_MESH
    assert classify_by_name("OpenSceneryX") == Category.LIBRARY
    assert classify_by_name("---------- Custom Airports ----------") == Category.DIVIDER


def test_backup_creates_dated_copy_without_overwriting(tmp_path: Path) -> None:
    """Verify backups append timestamps and numeric counters rather than overwriting existing backups."""
    customSceneryDir = tmp_path / "Custom Scenery"
    customSceneryDir.mkdir()
    iniPath = _write_ini(customSceneryDir, ["SCENERY_PACK *GLOBAL_AIRPORTS*"])
    fixedTimestamp = datetime(2026, 12, 26, 18, 45, 10)

    firstBackup = backup_scenery_file(iniPath, now=fixedTimestamp)
    assert firstBackup.name == "scenery_packs_bak20261226.ini"
    assert firstBackup.read_bytes() == iniPath.read_bytes()

    secondBackup = backup_scenery_file(iniPath, now=fixedTimestamp)
    assert secondBackup.name == "scenery_packs_bak20261226_184510.ini"
    assert secondBackup.exists() and firstBackup.exists()

    thirdBackup = backup_scenery_file(iniPath, now=fixedTimestamp)
    assert thirdBackup.name == "scenery_packs_bak20261226_184510_1.ini"


def test_clean_scenery_order_passes_all_checks(tmp_path: Path) -> None:
    """Verify a properly ordered scenery_packs.ini produces zero errors, warnings, and info notices."""
    customSceneryDir = tmp_path / "Custom Scenery"
    _make_pack(customSceneryDir, "Aerosoft - LPFR Faro", earthNav=True)
    _make_pack(customSceneryDir, "X-Plane Airports - EGPR Barra", earthNav=True)
    _make_pack(customSceneryDir, "X-Plane Landmarks - Sydney", earthNav=True)
    _make_pack(customSceneryDir, "simHeaven_X-WORLD-Pro_00-disable", earthNav=True, library=True)
    _make_pack(customSceneryDir, "simHeaven_X-WORLD-Pro_Australia-Oceania-03-vfr", earthNav=True)
    _make_pack(
        customSceneryDir,
        "simHeaven_X-WORLD-Pro_Australia-Oceania-04-regions",
        earthNav=True,
        library=True,
    )
    _make_pack(customSceneryDir, "simHeaven_X-WORLD-Pro_Australia-Oceania-09-scenery", earthNav=True)
    simHeavenLibDir = _make_pack(customSceneryDir, "simHeaven_X-WORLD-Pro_Library", library=True)
    defaultSceneryDir = tmp_path / "default_scenery"
    defaultSceneryDir.mkdir()
    os.symlink(defaultSceneryDir, simHeavenLibDir / "XP12_libs")
    _make_pack(customSceneryDir, "XPME_Overlays", earthNav=True)
    _make_pack(customSceneryDir, "XPME_Australia_Pacific", earthNav=True)
    _make_pack(customSceneryDir, "yAutoOrtho_Overlays", earthNav=True)
    _make_pack(customSceneryDir, "z_ao_aus_pac", earthNav=True)

    iniPath = _write_ini(
        customSceneryDir,
        [
            "SCENERY_PACK Custom Scenery/Aerosoft - LPFR Faro/",
            "SCENERY_PACK Custom Scenery/X-Plane Airports - EGPR Barra/",
            "SCENERY_PACK Custom Scenery/X-Plane Landmarks - Sydney/",
            "SCENERY_PACK *GLOBAL_AIRPORTS*",
            "SCENERY_PACK Custom Scenery/simHeaven_X-WORLD-Pro_00-disable/",
            "SCENERY_PACK Custom Scenery/simHeaven_X-WORLD-Pro_Australia-Oceania-03-vfr/",
            "SCENERY_PACK Custom Scenery/simHeaven_X-WORLD-Pro_Australia-Oceania-04-regions/",
            "SCENERY_PACK Custom Scenery/simHeaven_X-WORLD-Pro_Australia-Oceania-09-scenery/",
            "SCENERY_PACK Custom Scenery/simHeaven_X-WORLD-Pro_Library/",
            "SCENERY_PACK Custom Scenery/XPME_Overlays/",
            "SCENERY_PACK Custom Scenery/yAutoOrtho_Overlays/",
            "SCENERY_PACK Custom Scenery/XPME_Australia_Pacific/",
            "SCENERY_PACK Custom Scenery/z_ao_aus_pac/",
        ],
    )

    sceneryFile = load_scenery_file(iniPath)
    validationReport = check_scenery_file(sceneryFile)
    assert validationReport.errorCount == 0
    assert validationReport.warningCount == 0
    assert validationReport.infoCount == 0


def test_detects_order_conflicts_and_autosort_fixes_them(tmp_path: Path) -> None:
    """Verify ordering conflicts, dual Europe bridges, missing XP12_libs, and auto-sort remediation."""
    customSceneryDir = tmp_path / "Custom Scenery"
    _make_pack(customSceneryDir, "simHeaven_X-WORLD-Pro_Add-ons")
    _make_pack(customSceneryDir, EUROPE_BRIDGE_O4XP, earthNav=True)
    _make_pack(customSceneryDir, EUROPE_BRIDGE_XP12, earthNav=True)
    _make_pack(customSceneryDir, "simHeaven_X-WORLD-Pro_Europe-09-scenery", earthNav=True)
    _make_pack(customSceneryDir, "simHeaven_X-WORLD-Pro_Europe-03-vfr", earthNav=True)
    _make_pack(customSceneryDir, "simHeaven_X-WORLD-Pro_Library", library=True)  # missing XP12_libs
    _make_pack(customSceneryDir, "X-Plane Landmarks - Sydney", earthNav=True)
    _make_pack(customSceneryDir, "XPME_Overlays", earthNav=True)
    _make_pack(customSceneryDir, "z_ao_eur", earthNav=True)
    _make_pack(customSceneryDir, "Unlisted_Airport", earthNav=True)

    iniPath = _write_ini(
        customSceneryDir,
        [
            "SCENERY_PACK Custom Scenery/simHeaven_X-WORLD-Pro_Add-ons/",
            "SCENERY_PACK Custom Scenery/z_ao_eur/",
            "SCENERY_PACK Custom Scenery/XPME_Overlays/",
            "SCENERY_PACK *GLOBAL_AIRPORTS*",
            f"SCENERY_PACK Custom Scenery/{EUROPE_BRIDGE_O4XP}/",
            f"SCENERY_PACK Custom Scenery/{EUROPE_BRIDGE_XP12}/",
            "SCENERY_PACK Custom Scenery/simHeaven_X-WORLD-Pro_Europe-09-scenery/",
            "SCENERY_PACK Custom Scenery/simHeaven_X-WORLD-Pro_Europe-03-vfr/",
            "SCENERY_PACK Custom Scenery/simHeaven_X-WORLD-Pro_Library/",
            "SCENERY_PACK Custom Scenery/X-Plane Landmarks - Sydney/",
        ],
    )

    sceneryFile = load_scenery_file(iniPath)
    initialReport = check_scenery_file(sceneryFile)
    issueCodes = {issue.code for issue in initialReport.issues}

    assert "non_scenery_folder" in issueCodes
    assert "ortho_above_global" in issueCodes
    assert "overlay_above_global" in issueCodes
    assert "airport_or_landmark_below_global" in issueCodes
    assert "simheaven_layer_order" in issueCodes
    assert "dual_europe_bridges" in issueCodes
    assert "missing_xp12_libs" in issueCodes
    assert "unlisted_folders" in issueCodes

    # Auto-sort + disable one Europe bridge + disable Add-ons clears ordering & dual-bridge issues.
    sceneryFile.entries = sort_entries(sceneryFile.entries)
    for entry in sceneryFile.entries:
        if entry.name in (EUROPE_BRIDGE_XP12, "simHeaven_X-WORLD-Pro_Add-ons"):
            entry.enabled = False
    fixedReport = check_scenery_file(sceneryFile)
    fixedCodes = {issue.code for issue in fixedReport.issues}
    assert "ortho_above_global" not in fixedCodes
    assert "overlay_above_global" not in fixedCodes
    assert "airport_or_landmark_below_global" not in fixedCodes
    assert "simheaven_layer_order" not in fixedCodes
    assert "dual_europe_bridges" not in fixedCodes


def test_offline_xpme_symlink_is_info_while_other_broken_symlink_is_warning(tmp_path: Path) -> None:
    """Verify unmounted XPME symlinks report INFO while other broken symlinks report WARNING."""
    customSceneryDir = tmp_path / "Custom Scenery"
    customSceneryDir.mkdir()
    os.symlink(tmp_path / "not_mounted_xpme", customSceneryDir / "XPME_Australia_Pacific")
    os.symlink(tmp_path / "missing_airport", customSceneryDir / "Custom_Broken_Airport")

    iniPath = _write_ini(
        customSceneryDir,
        [
            "SCENERY_PACK Custom Scenery/Custom_Broken_Airport/",
            "SCENERY_PACK *GLOBAL_AIRPORTS*",
            "SCENERY_PACK Custom Scenery/XPME_Australia_Pacific/",
        ],
    )

    sceneryFile = load_scenery_file(iniPath)
    assert sceneryFile.entries[0].diskStatus == DiskStatus.BROKEN_SYMLINK
    assert sceneryFile.entries[2].diskStatus == DiskStatus.BROKEN_SYMLINK_OFFLINE

    validationReport = check_scenery_file(sceneryFile)
    severityByCode = {issue.code: issue.severity for issue in validationReport.issues}
    assert severityByCode["broken_symlink"] == Severity.WARNING
    assert severityByCode["offline_symlink"] == Severity.INFO


def test_save_preserves_disabled_state_and_crlf(tmp_path: Path) -> None:
    """Verify save_scenery_file preserves SCENERY_PACK_DISABLED flags, CRLF endings, and creates backups."""
    customSceneryDir = tmp_path / "Custom Scenery"
    _make_pack(customSceneryDir, "Aerosoft - LPFR Faro", earthNav=True)
    iniPath = _write_ini(
        customSceneryDir,
        [
            "SCENERY_PACK_DISABLED Custom Scenery/Aerosoft - LPFR Faro/",
            "SCENERY_PACK *GLOBAL_AIRPORTS*",
        ],
        newline="\r\n",
    )

    sceneryFile = load_scenery_file(iniPath)
    assert sceneryFile.newline == "\r\n"
    assert sceneryFile.entries[0].enabled is False

    add_unlisted_folder(sceneryFile, "z_autoortho", enabled=True)
    backupPath = save_scenery_file(
        sceneryFile, createBackup=True, now=datetime(2026, 12, 26, 19, 0, 0)
    )
    assert backupPath is not None and backupPath.exists()

    rawContent = iniPath.read_bytes()
    assert b"\r\n" in rawContent
    reloadedFile = load_scenery_file(iniPath)
    assert len(reloadedFile.entries) == 3
    assert reloadedFile.entries[0].enabled is False
    assert reloadedFile.entries[2].name == "z_autoortho"


# ---------------------------------------------------------------------------
# Malformed files, encoding, path edge cases, and CLI robustness tests
# ---------------------------------------------------------------------------


def test_empty_and_garbage_ini_files_are_handled_safely(tmp_path: Path) -> None:
    """Verify 0-byte and completely malformed files load without crashing and emit clear issues."""
    customSceneryDir = tmp_path / "Custom Scenery"
    customSceneryDir.mkdir()

    emptyIniPath = customSceneryDir / "empty.ini"
    emptyIniPath.write_bytes(b"")
    emptyFile = load_scenery_file(emptyIniPath)
    assert emptyFile.isHeaderValid is False
    assert emptyFile.entries == []
    emptyReport = check_scenery_file(emptyFile)
    emptyCodes = {issue.code for issue in emptyReport.issues}
    assert "invalid_header" in emptyCodes
    assert "missing_global_airports" in emptyCodes

    garbageIniPath = customSceneryDir / "garbage.ini"
    garbageIniPath.write_text("not a header\njust random text\n12345\n", encoding="utf-8")
    garbageFile = load_scenery_file(garbageIniPath)
    assert garbageFile.isHeaderValid is False
    assert garbageFile.entries == []
    assert len(garbageFile.malformedLines) == 3
    garbageReport = check_scenery_file(garbageFile)
    malformedIssues = [issue for issue in garbageReport.issues if issue.code == "malformed_line"]
    assert len(malformedIssues) == 3
    assert [issue.sourceLineNumber for issue in malformedIssues] == [1, 2, 3]


def test_malformed_body_lines_and_missing_header_still_parse_valid_entries(tmp_path: Path) -> None:
    """Verify bare directives, typos, and stray comments are reported while valid packs still load."""
    customSceneryDir = tmp_path / "Custom Scenery"
    _make_pack(customSceneryDir, "My_Airport", earthNav=True)
    iniPath = _write_ini(
        customSceneryDir,
        [
            "SCENERY_PACK",
            "SCNERY_PACK Custom Scenery/Typo_Airport/",
            "# stray comment",
            "SCENERY_PACK Custom Scenery/My_Airport/",
            "SCENERY_PACK *GLOBAL_AIRPORTS*",
        ],
    )

    sceneryFile = load_scenery_file(iniPath)
    assert sceneryFile.isHeaderValid is True
    assert len(sceneryFile.entries) == 2
    assert len(sceneryFile.malformedLines) == 3
    assert sceneryFile.malformedLines[0].lineNumber == 5
    assert "missing a scenery pack path" in sceneryFile.malformedLines[0].reason.lower()

    validationReport = check_scenery_file(sceneryFile)
    malformedIssues = [issue for issue in validationReport.issues if issue.code == "malformed_line"]
    assert len(malformedIssues) == 3


def test_utf8_bom_invalid_utf8_and_null_bytes_detection(tmp_path: Path) -> None:
    """Verify UTF-8 BOMs, invalid UTF-8 bytes, and binary NUL bytes are detected and reported."""
    customSceneryDir = tmp_path / "Custom Scenery"
    customSceneryDir.mkdir()

    # UTF-8 BOM before a valid header should still validate the header and flag utf8_bom_detected.
    bomIniPath = customSceneryDir / "bom_scenery_packs.ini"
    bomIniPath.write_bytes(
        b"\xef\xbb\xbfI\n1000 Version\nSCENERY\n\nSCENERY_PACK *GLOBAL_AIRPORTS*\n"
    )
    bomFile = load_scenery_file(bomIniPath)
    assert bomFile.isHeaderValid is True
    assert bomFile.hasUtf8Bom is True
    bomReport = check_scenery_file(bomFile)
    assert "utf8_bom_detected" in {issue.code for issue in bomReport.issues}
    assert bomReport.errorCount == 0

    # Saving strips the BOM cleanly.
    save_scenery_file(bomFile, createBackup=False)
    assert not bomIniPath.read_bytes().startswith(b"\xef\xbb\xbf")

    # Binary / corrupted file with invalid UTF-8 and NUL bytes.
    corruptIniPath = customSceneryDir / "corrupt.ini"
    corruptIniPath.write_bytes(b"I\n1000 Version\nSCENERY\n\n\x00\xff\xfeSCENERY_PACK *GLOBAL_AIRPORTS*\n")
    corruptFile = load_scenery_file(corruptIniPath)
    assert corruptFile.hasNullBytes is True
    assert corruptFile.hasEncodingErrors is True
    corruptReport = check_scenery_file(corruptFile)
    corruptCodes = {issue.code for issue in corruptReport.issues}
    assert "binary_file_content" in corruptCodes
    assert "invalid_utf8_encoding" in corruptCodes


def test_invalid_paths_path_traversal_windows_separators_and_symlink_loop(tmp_path: Path) -> None:
    """Verify empty/traversal paths report INVALID_PATH, Windows slashes resolve, and symlink loops don't crash."""
    customSceneryDir = tmp_path / "Custom Scenery"
    _make_pack(customSceneryDir, "WinAirport", earthNav=True)

    # Create a circular symlink loop: loop_a -> loop_b -> loop_a.
    loopAPath = customSceneryDir / "Loop_A"
    loopBPath = customSceneryDir / "Loop_B"
    os.symlink(loopBPath, loopAPath)
    os.symlink(loopAPath, loopBPath)

    iniPath = _write_ini(
        customSceneryDir,
        [
            r"SCENERY_PACK Custom Scenery\WinAirport\\",
            "SCENERY_PACK Custom Scenery/",
            "SCENERY_PACK Custom Scenery/../Outside/",
            "SCENERY_PACK Custom Scenery/Loop_A/",
            "SCENERY_PACK *GLOBAL_AIRPORTS*",
        ],
    )

    sceneryFile = load_scenery_file(iniPath)
    winEntry, emptyPrefixEntry, traversalEntry, loopEntry, _globalEntry = sceneryFile.entries

    assert winEntry.name == "WinAirport"
    assert winEntry.isLocalCustomScenery is True
    assert winEntry.diskStatus == DiskStatus.OK

    assert emptyPrefixEntry.name == ""
    assert emptyPrefixEntry.diskStatus == DiskStatus.INVALID_PATH

    assert traversalEntry.diskStatus == DiskStatus.INVALID_PATH
    assert loopEntry.diskStatus == DiskStatus.BROKEN_SYMLINK

    validationReport = check_scenery_file(sceneryFile)
    invalidPathIssues = [
        issue for issue in validationReport.issues if issue.code == "invalid_entry_path"
    ]
    assert len(invalidPathIssues) == 2


def test_directory_and_oversized_file_errors_and_cli_exit_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify directory paths, oversized files, and CLI --check/--backup return clean errors and exit codes."""
    customSceneryDir = tmp_path / "Custom Scenery"
    customSceneryDir.mkdir()

    # Passing a directory directly to load_scenery_file raises IsADirectoryError.
    with pytest.raises(IsADirectoryError):
        load_scenery_file(customSceneryDir)

    # Passing a directory to CLI --check returns exit code 2 without crashing.
    dirExitCode = cliMain.main(["--check", str(customSceneryDir)])
    assert dirExitCode == 2
    assert "directory" in capsys.readouterr().err.lower()

    # Oversized file guard rejects files larger than MAX_INI_FILE_BYTES.
    hugeIniPath = customSceneryDir / "huge.ini"
    hugeIniPath.write_bytes(b"A" * 200)
    monkeypatch.setattr(scenery_core, "MAX_INI_FILE_BYTES", 100)
    with pytest.raises(ValueError, match="too large"):
        load_scenery_file(hugeIniPath)
    hugeExitCode = cliMain.main(["--check", str(hugeIniPath)])
    assert hugeExitCode == 2
    assert "too large" in capsys.readouterr().err.lower()

    # Valid file returns exit code 0 on --check and creates backup on --backup.
    monkeypatch.setattr(scenery_core, "MAX_INI_FILE_BYTES", 10 * 1024 * 1024)
    cleanIniPath = _write_ini(customSceneryDir, ["SCENERY_PACK *GLOBAL_AIRPORTS*"])
    okExitCode = cliMain.main(["--backup", "--check", str(cleanIniPath)])
    stdoutText = capsys.readouterr().out
    assert okExitCode == 0
    assert "Backup created:" in stdoutText
    assert "All checks passed" in stdoutText


# ---------------------------------------------------------------------------
# Backup revision discovery, retention, safe deletion, and CLI tidy tests
# ---------------------------------------------------------------------------


def test_list_backups_sorts_newest_first_and_ignores_unrelated_or_invalid_files(
    tmp_path: Path,
) -> None:
    """Verify backup listing orders newest-first and ignores active INI, invalid dates, symlinks, and dirs."""
    customSceneryDir = tmp_path / "Custom Scenery"
    customSceneryDir.mkdir()
    iniPath = _write_ini(customSceneryDir, ["SCENERY_PACK *GLOBAL_AIRPORTS*"])

    # Create valid backups across days and within the same second.
    dayOneFirst = backup_scenery_file(iniPath, now=datetime(2026, 12, 25, 9, 0, 0))
    dayTwoFirst = backup_scenery_file(iniPath, now=datetime(2026, 12, 26, 10, 0, 0))
    dayTwoSecond = backup_scenery_file(iniPath, now=datetime(2026, 12, 26, 18, 45, 10))
    dayTwoCollision = backup_scenery_file(iniPath, now=datetime(2026, 12, 26, 18, 45, 10))

    # Create decoy files that must NEVER be returned as valid backups.
    (customSceneryDir / "other_bak20261227.ini").write_text("unrelated", encoding="utf-8")
    (customSceneryDir / "scenery_packs_bak20269999.ini").write_text("bad date", encoding="utf-8")
    (customSceneryDir / "scenery_packs_bak20261227.ini").mkdir()  # directory decoy
    os.symlink(dayOneFirst, customSceneryDir / "scenery_packs_bak20261228.ini")  # symlink decoy

    revisions = list_backup_files(iniPath)
    assert [revision.path for revision in revisions] == [
        dayTwoCollision,
        dayTwoSecond,
        dayTwoFirst,
        dayOneFirst,
    ]


def test_plan_backup_retention_and_safe_deletion(tmp_path: Path) -> None:
    """Verify retention planning and that delete_backup_files refuses non-backup targets."""
    customSceneryDir = tmp_path / "Custom Scenery"
    customSceneryDir.mkdir()
    iniPath = _write_ini(customSceneryDir, ["SCENERY_PACK *GLOBAL_AIRPORTS*"])
    unrelatedFile = customSceneryDir / "notes.ini"
    unrelatedFile.write_text("keep me", encoding="utf-8")
    outsideFile = tmp_path / "scenery_packs_bak20261225.ini"
    outsideFile.write_text("outside", encoding="utf-8")

    backupOne = backup_scenery_file(iniPath, now=datetime(2026, 12, 24, 10, 0, 0))
    backupTwo = backup_scenery_file(iniPath, now=datetime(2026, 12, 25, 10, 0, 0))
    backupThree = backup_scenery_file(iniPath, now=datetime(2026, 12, 26, 10, 0, 0))

    revisions = list_backup_files(iniPath)
    assert len(revisions) == 3

    revisionsToKeep, revisionsToDelete = plan_backup_retention(revisions, keepLatest=2)
    assert [revision.path for revision in revisionsToKeep] == [backupThree, backupTwo]
    assert [revision.path for revision in revisionsToDelete] == [backupOne]

    keepNone, deleteAll = plan_backup_retention(revisions, keepLatest=0)
    assert keepNone == []
    assert len(deleteAll) == 3

    with pytest.raises(ValueError):
        plan_backup_retention(revisions, keepLatest=-1)

    # Attempt to delete one valid backup plus unsafe targets (active INI, unrelated file, outside file).
    tidyResult = delete_backup_files(iniPath, [backupOne, iniPath, unrelatedFile, outsideFile])
    assert tidyResult.deletedPaths == [backupOne]
    assert tidyResult.bytesFreed > 0
    assert not backupOne.exists()
    assert set(tidyResult.keptPaths) == {backupTwo, backupThree}
    assert len(tidyResult.failedDeletions) == 3
    assert iniPath.exists()
    assert unrelatedFile.exists()
    assert outsideFile.exists()


def test_cli_tidy_backups_list_keep_revs_delete_rev_and_dry_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify CLI --tidy-backups, --keep-revs, --delete-rev, --dry-run, and argument validation."""
    customSceneryDir = tmp_path / "Custom Scenery"
    customSceneryDir.mkdir()
    iniPath = _write_ini(customSceneryDir, ["SCENERY_PACK *GLOBAL_AIRPORTS*"])

    revOldest = backup_scenery_file(iniPath, now=datetime(2026, 12, 23, 10, 0, 0))
    revThird = backup_scenery_file(iniPath, now=datetime(2026, 12, 24, 10, 0, 0))
    revSecond = backup_scenery_file(iniPath, now=datetime(2026, 12, 25, 10, 0, 0))
    revNewest = backup_scenery_file(iniPath, now=datetime(2026, 12, 26, 10, 0, 0))

    # 1. Listing mode prints all 4 revisions without modifying disk.
    listCode = cliMain.main(["--tidy-backups", str(iniPath)])
    assert listCode == 0
    listOut = capsys.readouterr().out
    assert "Found 4 revision(s)" in listOut
    assert revNewest.name in listOut

    # 2. Dry-run with --keep-revs 2 previews deletions without deleting files.
    dryCode = cliMain.main(["--keep-revs", "2", "--dry-run", str(iniPath)])
    assert dryCode == 0
    dryOut = capsys.readouterr().out
    assert "[DRY RUN]" in dryOut
    assert revOldest.exists() and revThird.exists()

    # 3. Selective deletion by revision number (#2) and filename (revOldest).
    selectiveCode = cliMain.main(
        ["--delete-rev", f"2,{revOldest.name}", str(iniPath)]
    )
    assert selectiveCode == 0
    capsys.readouterr()
    assert not revSecond.exists()
    assert not revOldest.exists()
    assert revNewest.exists() and revThird.exists()

    # 4. Retain only the single newest revision.
    keepOneCode = cliMain.main(["--keep-revs", "1", str(iniPath)])
    assert keepOneCode == 0
    capsys.readouterr()
    assert revNewest.exists()
    assert not revThird.exists()

    # 5. Reject conflicting or invalid CLI options cleanly with exit code 2.
    conflictCode = cliMain.main(["--keep-revs", "1", "--delete-rev", "1", str(iniPath)])
    assert conflictCode == 2
    assert "not both" in capsys.readouterr().err.lower()

    outOfRangeCode = cliMain.main(["--delete-rev", "99", str(iniPath)])
    assert outOfRangeCode == 2
    assert "out of range" in capsys.readouterr().err.lower()

    negativeCode = cliMain.main(["--keep-revs", "-2", str(iniPath)])
    assert negativeCode == 2
    assert ">= 0" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Version string, config persistence, path auto-detection, and OS hint tests
# ---------------------------------------------------------------------------


def test_config_save_load_and_malformed_config_handling(tmp_path: Path) -> None:
    """Verify iniPath config persistence round-trips cleanly and tolerates corrupted JSON."""
    configFile = tmp_path / "scenery_manager_config.json"
    iniPath = tmp_path / "Custom Scenery" / "scenery_packs.ini"
    iniPath.parent.mkdir(parents=True)
    iniPath.write_text("I\n1000 Version\nSCENERY\n", encoding="utf-8")

    assert load_saved_ini_path(configPath=configFile) is None

    writtenPath = save_ini_path_config(iniPath, configPath=configFile)
    assert writtenPath == configFile
    assert load_saved_ini_path(configPath=configFile) == iniPath

    # Corrupted JSON or invalid schema returns None without crashing.
    configFile.write_text("{not valid json", encoding="utf-8")
    assert load_saved_ini_path(configPath=configFile) is None

    configFile.write_text('{"iniPath": 12345}', encoding="utf-8")
    assert load_saved_ini_path(configPath=configFile) is None


def test_autodetect_and_resolve_initial_ini_path_priority(tmp_path: Path) -> None:
    """Verify path auto-detection (pointer file & standard paths) and resolution priority order."""
    fakeHome = tmp_path / "fake_home"
    fakeHome.mkdir()
    configFile = tmp_path / "config.json"

    # 1. Nothing exists -> not_found.
    missingPath, missingSource = resolve_initial_ini_path(
        configPath=configFile, homeDir=fakeHome, platformName="linux"
    )
    assert missingPath is None
    assert missingSource == "not_found"

    # 2. Standard standalone install under home is auto-detected.
    homeIni = _write_ini(
        fakeHome / "X-Plane 12" / "Custom Scenery", ["SCENERY_PACK *GLOBAL_AIRPORTS*"]
    )
    detectedPath = autodetect_scenery_ini_path(homeDir=fakeHome, platformName="linux")
    assert detectedPath == homeIni

    resolvedAuto, autoSource = resolve_initial_ini_path(
        configPath=configFile, homeDir=fakeHome, platformName="linux"
    )
    assert resolvedAuto == homeIni
    assert autoSource == "autodetected"

    # 3. X-Plane's x-plane_install_12.txt pointer file takes precedence over generic paths.
    pointerInstallDir = tmp_path / "CustomDrive" / "X-Plane 12"
    pointerIni = _write_ini(
        pointerInstallDir / "Custom Scenery", ["SCENERY_PACK *GLOBAL_AIRPORTS*"]
    )
    pointerFile = fakeHome / ".x-plane" / "x-plane_install_12.txt"
    pointerFile.parent.mkdir(parents=True)
    pointerFile.write_text(f"{pointerInstallDir}\n", encoding="utf-8")
    assert autodetect_scenery_ini_path(homeDir=fakeHome, platformName="linux") == pointerIni

    # 4. Remembered config path takes precedence over auto-detection when it exists.
    rememberedIni = _write_ini(
        tmp_path / "Remembered" / "Custom Scenery", ["SCENERY_PACK *GLOBAL_AIRPORTS*"]
    )
    save_ini_path_config(rememberedIni, configPath=configFile)
    resolvedConfig, configSource = resolve_initial_ini_path(
        configPath=configFile, homeDir=fakeHome, platformName="linux"
    )
    assert resolvedConfig == rememberedIni
    assert configSource == "config"

    # 5. Stale/deleted remembered path falls back cleanly to auto-detection.
    rememberedIni.unlink()
    resolvedFallback, fallbackSource = resolve_initial_ini_path(
        configPath=configFile, homeDir=fakeHome, platformName="linux"
    )
    assert resolvedFallback == pointerIni
    assert fallbackSource == "autodetected"

    # 6. Explicit path always takes highest priority.
    explicitTarget = tmp_path / "explicit.ini"
    resolvedExplicit, explicitSource = resolve_initial_ini_path(
        explicitPath=explicitTarget,
        configPath=configFile,
        homeDir=fakeHome,
        platformName="linux",
    )
    assert resolvedExplicit == explicitTarget
    assert explicitSource == "explicit"


def test_cli_version_and_remembered_config_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify --version prints APP_VERSION and CLI remembers/uses the saved iniPath."""
    with pytest.raises(SystemExit) as exitInfo:
        cliMain.main(["--version"])
    assert exitInfo.value.code == 0
    assert APP_VERSION in capsys.readouterr().out

    # First run with explicit path saves it to the isolated config file.
    customSceneryDir = tmp_path / "Custom Scenery"
    cleanIni = _write_ini(customSceneryDir, ["SCENERY_PACK *GLOBAL_AIRPORTS*"])
    assert cliMain.main(["--check", str(cleanIni)]) == 0
    capsys.readouterr()
    assert load_saved_ini_path() == cleanIni

    # Second run with no positional path loads the remembered path automatically.
    assert cliMain.main(["--check"]) == 0
    secondOut = capsys.readouterr().out
    assert str(cleanIni) in secondOut
    assert "All checks passed" in secondOut


def test_os_aware_xp12_libs_hint_for_linux_mac_and_windows(tmp_path: Path) -> None:
    """Verify missing XP12_libs hint adapts to OS and detects actual .bat/.sh scripts when present."""
    customSceneryDir = tmp_path / "Custom Scenery"
    simHeavenLibDir = _make_pack(customSceneryDir, "simHeaven_X-WORLD-Pro_Library", library=True)
    iniPath = _write_ini(
        customSceneryDir,
        [
            "SCENERY_PACK *GLOBAL_AIRPORTS*",
            "SCENERY_PACK Custom Scenery/simHeaven_X-WORLD-Pro_Library/",
        ],
    )

    sceneryFile = load_scenery_file(iniPath)

    # Default hints mention both Linux/macOS and Windows scripts with OS-appropriate lead.
    linuxReport = check_scenery_file(sceneryFile, platformName="linux")
    linuxIssue = next(issue for issue in linuxReport.issues if issue.code == "missing_xp12_libs")
    assert "install_XWP_Linux_Mac.sh" in linuxIssue.message
    assert "set_link_WIN.bat" in linuxIssue.message
    assert linuxIssue.message.index("install_XWP_Linux_Mac.sh") < linuxIssue.message.index("Windows")

    winReport = check_scenery_file(sceneryFile, platformName="win32")
    winIssue = next(issue for issue in winReport.issues if issue.code == "missing_xp12_libs")
    assert "set_link_WIN.bat" in winIssue.message
    assert "install_XWP_Linux_Mac.sh" in winIssue.message
    assert winIssue.message.index("set_link_WIN.bat") < winIssue.message.index("Linux/macOS")

    # When an actual custom .bat script exists in the folder, the Windows hint names it directly.
    (simHeavenLibDir / "install_XWP_Win.bat").write_text("@echo off\n", encoding="utf-8")
    detectedWinHint = format_xp12_libs_hint(simHeavenLibDir, platformName="win32")
    assert detectedWinHint.startswith("Run install_XWP_Win.bat inside that folder")
