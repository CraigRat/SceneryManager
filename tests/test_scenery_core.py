"""Unit tests for scenery_core."""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scenery_core import (
    EUROPE_BRIDGE_O4XP,
    EUROPE_BRIDGE_XP12,
    Category,
    DiskStatus,
    Severity,
    add_unlisted_folder,
    backup_scenery_file,
    check_scenery_file,
    classify_by_name,
    load_scenery_file,
    save_scenery_file,
    sort_entries,
)


def _make_pack(cs_dir: Path, name: str, earth_nav: bool = False, library: bool = False) -> Path:
    d = cs_dir / name
    d.mkdir(parents=True, exist_ok=True)
    if earth_nav:
        (d / "Earth nav data").mkdir(exist_ok=True)
    if library:
        (d / "library.txt").write_text("A\n800\nLIBRARY\n", encoding="utf-8")
    return d


def _write_ini(cs_dir: Path, lines: list[str], newline: str = "\n") -> Path:
    ini = cs_dir / "scenery_packs.ini"
    header = ["I", "1000 Version", "SCENERY", ""]
    ini.write_bytes((newline.join(header + lines) + newline).encode("utf-8"))
    return ini


def test_classify_by_name_variants() -> None:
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
    cs = tmp_path / "Custom Scenery"
    cs.mkdir()
    ini = _write_ini(cs, ["SCENERY_PACK *GLOBAL_AIRPORTS*"])
    ts = datetime(2026, 12, 26, 18, 45, 10)

    bak1 = backup_scenery_file(ini, now=ts)
    assert bak1.name == "scenery_packs_bak20261226.ini"
    assert bak1.read_bytes() == ini.read_bytes()

    bak2 = backup_scenery_file(ini, now=ts)
    assert bak2.name == "scenery_packs_bak20261226_184510.ini"
    assert bak2.exists() and bak1.exists()

    bak3 = backup_scenery_file(ini, now=ts)
    assert bak3.name == "scenery_packs_bak20261226_184510_1.ini"


def test_clean_scenery_order_passes_all_checks(tmp_path: Path) -> None:
    cs = tmp_path / "Custom Scenery"
    _make_pack(cs, "Aerosoft - LPFR Faro", earth_nav=True)
    _make_pack(cs, "X-Plane Airports - EGPR Barra", earth_nav=True)
    _make_pack(cs, "X-Plane Landmarks - Sydney", earth_nav=True)
    _make_pack(cs, "simHeaven_X-WORLD-Pro_00-disable", earth_nav=True, library=True)
    _make_pack(cs, "simHeaven_X-WORLD-Pro_Australia-Oceania-03-vfr", earth_nav=True)
    _make_pack(cs, "simHeaven_X-WORLD-Pro_Australia-Oceania-04-regions", earth_nav=True, library=True)
    _make_pack(cs, "simHeaven_X-WORLD-Pro_Australia-Oceania-09-scenery", earth_nav=True)
    lib_dir = _make_pack(cs, "simHeaven_X-WORLD-Pro_Library", library=True)
    default_scenery = tmp_path / "default_scenery"
    default_scenery.mkdir()
    os.symlink(default_scenery, lib_dir / "XP12_libs")
    _make_pack(cs, "XPME_Overlays", earth_nav=True)
    _make_pack(cs, "XPME_Australia_Pacific", earth_nav=True)
    _make_pack(cs, "yAutoOrtho_Overlays", earth_nav=True)
    _make_pack(cs, "z_ao_aus_pac", earth_nav=True)

    ini = _write_ini(
        cs,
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

    sf = load_scenery_file(ini)
    report = check_scenery_file(sf)
    assert report.error_count == 0
    assert report.warning_count == 0
    assert report.info_count == 0


def test_detects_order_conflicts_and_autosort_fixes_them(tmp_path: Path) -> None:
    cs = tmp_path / "Custom Scenery"
    _make_pack(cs, "simHeaven_X-WORLD-Pro_Add-ons")
    _make_pack(cs, "simHeaven_X-WORLD-Pro_Europe-01-bridges_O4XP-Mesh", earth_nav=True)
    _make_pack(cs, "simHeaven_X-WORLD-Pro_Europe-01-bridges_XP12-Mesh", earth_nav=True)
    _make_pack(cs, "simHeaven_X-WORLD-Pro_Europe-09-scenery", earth_nav=True)
    _make_pack(cs, "simHeaven_X-WORLD-Pro_Europe-03-vfr", earth_nav=True)
    _make_pack(cs, "simHeaven_X-WORLD-Pro_Library", library=True)  # missing XP12_libs
    _make_pack(cs, "X-Plane Landmarks - Sydney", earth_nav=True)
    _make_pack(cs, "XPME_Overlays", earth_nav=True)
    _make_pack(cs, "z_ao_eur", earth_nav=True)
    _make_pack(cs, "Unlisted_Airport", earth_nav=True)

    ini = _write_ini(
        cs,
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

    sf = load_scenery_file(ini)
    report = check_scenery_file(sf)
    codes = {i.code for i in report.issues}

    assert "non_scenery_folder" in codes
    assert "ortho_above_global" in codes
    assert "overlay_above_global" in codes
    assert "airport_or_landmark_below_global" in codes
    assert "simheaven_layer_order" in codes
    assert "dual_europe_bridges" in codes
    assert "missing_xp12_libs" in codes
    assert "unlisted_folders" in codes

    # Auto-sort + disable one Europe bridge + disable Add-ons clears ordering & dual-bridge issues
    sf.entries = sort_entries(sf.entries)
    for e in sf.entries:
        if e.name in (EUROPE_BRIDGE_XP12, "simHeaven_X-WORLD-Pro_Add-ons"):
            e.enabled = False
    fixed_report = check_scenery_file(sf)
    fixed_codes = {i.code for i in fixed_report.issues}
    assert "ortho_above_global" not in fixed_codes
    assert "overlay_above_global" not in fixed_codes
    assert "airport_or_landmark_below_global" not in fixed_codes
    assert "simheaven_layer_order" not in fixed_codes
    assert "dual_europe_bridges" not in fixed_codes


def test_offline_xpme_symlink_is_info_while_other_broken_symlink_is_warning(tmp_path: Path) -> None:
    cs = tmp_path / "Custom Scenery"
    cs.mkdir()
    os.symlink(tmp_path / "not_mounted_xpme", cs / "XPME_Australia_Pacific")
    os.symlink(tmp_path / "missing_airport", cs / "Custom_Broken_Airport")

    ini = _write_ini(
        cs,
        [
            "SCENERY_PACK Custom Scenery/Custom_Broken_Airport/",
            "SCENERY_PACK *GLOBAL_AIRPORTS*",
            "SCENERY_PACK Custom Scenery/XPME_Australia_Pacific/",
        ],
    )

    sf = load_scenery_file(ini)
    assert sf.entries[0].disk_status == DiskStatus.BROKEN_SYMLINK
    assert sf.entries[2].disk_status == DiskStatus.BROKEN_SYMLINK_OFFLINE

    report = check_scenery_file(sf)
    sev_by_code = {i.code: i.severity for i in report.issues}
    assert sev_by_code["broken_symlink"] == Severity.WARNING
    assert sev_by_code["offline_symlink"] == Severity.INFO


def test_save_preserves_disabled_state_and_crlf(tmp_path: Path) -> None:
    cs = tmp_path / "Custom Scenery"
    _make_pack(cs, "Aerosoft - LPFR Faro", earth_nav=True)
    ini = _write_ini(
        cs,
        [
            "SCENERY_PACK_DISABLED Custom Scenery/Aerosoft - LPFR Faro/",
            "SCENERY_PACK *GLOBAL_AIRPORTS*",
        ],
        newline="\r\n",
    )

    sf = load_scenery_file(ini)
    assert sf.newline == "\r\n"
    assert sf.entries[0].enabled is False

    add_unlisted_folder(sf, "z_autoortho", enabled=True)
    bak = save_scenery_file(sf, create_backup=True, now=datetime(2026, 12, 26, 19, 0, 0))
    assert bak is not None and bak.exists()

    raw = ini.read_bytes()
    assert b"\r\n" in raw
    reloaded = load_scenery_file(ini)
    assert len(reloaded.entries) == 3
    assert reloaded.entries[0].enabled is False
    assert reloaded.entries[2].name == "z_autoortho"
