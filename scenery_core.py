"""Core logic for parsing, validating, backing up, sorting, and saving X-Plane 12 scenery_packs.ini."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Iterable


DEFAULT_INI_PATH = Path("/home/craigrat/X-Plane 12/Custom Scenery/scenery_packs.ini")
GLOBAL_AIRPORTS_TOKEN = "*GLOBAL_AIRPORTS*"
SCENERY_LINE_RE = re.compile(r"^(SCENERY_PACK(?:_DISABLED)?)\s+(.+)$")

SIMHEAVEN_PRO_RE = re.compile(
    r"^simHeaven_X-WORLD-Pro_(.+?)-(\d+)-([^/\\]+)$", re.IGNORECASE
)
SIMHEAVEN_LEGACY_RE = re.compile(
    r"^simHeaven_X-(?:WORLD|Europe|America|Asia|Africa|Australia-Oceania|Antarctica)[_-](.+?)-(\d+)-([^/\\]+)$",
    re.IGNORECASE,
)
DIVIDER_RE = re.compile(r"^-{3,}.*-{3,}$|^_{3,}|^={3,}")

KNOWN_LIBRARY_TOKENS = (
    "opensceneryx",
    "misterx_library",
    "cdb-library",
    "ff_library",
    "r2_library",
    "3d_people_library",
    "bs2001",
    "ra_library",
    "the-fruit-stand",
    "world-models",
    "x-codr_library",
    "orbx_xp12_library",
    "sam_library",
    "handyobjects",
    "gt_library",
    "ruscenery",
    "re_library",
    "pm_library",
    "naps_library",
    "jb_library",
    "rescue_library",
    "vegetation_library",
    "x-world-pro_library",
    "x-world_vegetation_library",
)

AUTOORTHO_PREFIXES = ("z_autoortho", "z_ao_")
AUTOORTHO_OVERLAY_PREFIXES = ("yautoortho_overlays", "y_autoortho_overlays")
XPME_OVERLAY_NAME = "xpme_overlays"
XPME_PREFIX = "xpme_"

EUROPE_BRIDGE_O4XP = "simHeaven_X-WORLD-Pro_Europe-01-bridges_O4XP-Mesh"
EUROPE_BRIDGE_XP12 = "simHeaven_X-WORLD-Pro_Europe-01-bridges_XP12-Mesh"


class Category(Enum):
    DIVIDER = ("Divider", 0)
    CUSTOM_AIRPORT = ("Custom Airport", 10)
    XP_AIRPORT = ("X-Plane Airport", 20)
    XP_LANDMARK = ("X-Plane Landmark", 30)
    GLOBAL_AIRPORTS = ("Global Airports", 40)
    SIMHEAVEN_DISABLE = ("simHeaven Disable", 50)
    SIMHEAVEN = ("simHeaven", 55)
    NON_SCENERY = ("Non-Scenery / Docs", 58)
    REGIONAL_SCENERY = ("Regional Scenery", 60)
    LIBRARY = ("Library", 65)
    OVERLAY = ("Overlay", 70)
    ORTHO_MESH = ("Ortho / Mesh", 80)

    def __init__(self, label: str, tier: int) -> None:
        self.label = label
        self.tier = tier


class DiskStatus(Enum):
    VIRTUAL = "Virtual"
    OK = "OK"
    EMPTY = "Empty"
    BROKEN_SYMLINK = "Broken symlink"
    BROKEN_SYMLINK_OFFLINE = "Offline (unmounted)"
    MISSING = "Missing"


class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass
class SceneryEntry:
    raw_path: str
    enabled: bool = True
    category: Category = Category.CUSTOM_AIRPORT
    disk_status: DiskStatus = DiskStatus.OK
    is_symlink: bool = False
    symlink_target: str | None = None
    has_earth_nav: bool = False
    has_library_txt: bool = False
    continent: str | None = None
    layer_num: int | None = None
    layer_name: str | None = None

    @property
    def name(self) -> str:
        """Display name (folder basename for Custom Scenery paths, token otherwise)."""
        if self.raw_path == GLOBAL_AIRPORTS_TOKEN:
            return GLOBAL_AIRPORTS_TOKEN
        cleaned = self.raw_path.rstrip("/\\")
        if cleaned.startswith("Custom Scenery/"):
            return cleaned[len("Custom Scenery/"):]
        if "/" in cleaned or "\\" in cleaned:
            return re.split(r"[/\\]", cleaned)[-1]
        return cleaned

    @property
    def is_local_custom_scenery(self) -> bool:
        return self.raw_path.rstrip("/\\").startswith("Custom Scenery/")

    @property
    def is_xpme_or_autoortho(self) -> bool:
        low = self.name.lower()
        return (
            low.startswith(XPME_PREFIX)
            or low.startswith(AUTOORTHO_PREFIXES)
            or low.startswith(AUTOORTHO_OVERLAY_PREFIXES)
        )

    def to_ini_line(self) -> str:
        directive = "SCENERY_PACK" if self.enabled else "SCENERY_PACK_DISABLED"
        path = self.raw_path
        if path != GLOBAL_AIRPORTS_TOKEN and not path.endswith(("/", "\\")):
            path = path + "/"
        return f"{directive} {path}"


@dataclass
class SceneryFile:
    path: Path
    header_lines: list[str] = field(default_factory=lambda: ["I", "1000 Version", "SCENERY"])
    entries: list[SceneryEntry] = field(default_factory=list)
    newline: str = "\n"
    trailing_lines: list[str] = field(default_factory=list)
    header_valid: bool = True

    @property
    def custom_scenery_dir(self) -> Path:
        return self.path.parent


@dataclass
class Issue:
    severity: Severity
    code: str
    message: str
    entry_name: str | None = None
    line_index: int | None = None  # 0-based index into entries list when applicable


@dataclass
class CheckReport:
    issues: list[Issue] = field(default_factory=list)
    unlisted_folders: list[str] = field(default_factory=list)
    entry_issues: dict[int, list[Issue]] = field(default_factory=dict)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == Severity.ERROR)

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == Severity.WARNING)

    @property
    def info_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == Severity.INFO)


def _extract_name(raw_path: str) -> str:
    if raw_path == GLOBAL_AIRPORTS_TOKEN:
        return GLOBAL_AIRPORTS_TOKEN
    cleaned = raw_path.rstrip("/\\")
    if cleaned.startswith("Custom Scenery/"):
        return cleaned[len("Custom Scenery/"):]
    return re.split(r"[/\\]", cleaned)[-1]


def _parse_simheaven_layer(name: str) -> tuple[str | None, int | None, str | None]:
    m = SIMHEAVEN_PRO_RE.match(name) or SIMHEAVEN_LEGACY_RE.match(name)
    if not m:
        return None, None, None
    continent, layer_str, layer_name = m.group(1), m.group(2), m.group(3)
    return continent, int(layer_str), layer_name


def classify_by_name(name: str) -> Category | None:
    """Classify a scenery pack based on naming conventions alone."""
    if name == GLOBAL_AIRPORTS_TOKEN:
        return Category.GLOBAL_AIRPORTS
    if DIVIDER_RE.match(name.strip()):
        return Category.DIVIDER

    low = name.lower()

    if low.startswith("x-plane airports -") or low.startswith("x-plane airports "):
        return Category.XP_AIRPORT
    if low.startswith("x-plane landmarks -") or low.startswith("x-plane landmarks "):
        return Category.XP_LANDMARK

    # Overlays (must run before ortho/XPME base checks)
    if (
        low == XPME_OVERLAY_NAME
        or low.startswith(XPME_OVERLAY_NAME + "_")
        or low.startswith(AUTOORTHO_OVERLAY_PREFIXES)
        or low.startswith("yortho4xp_overlays")
        or low.startswith("y_ortho4xp_overlays")
        or low.endswith("_overlays")
        or low.endswith("_overlay")
    ):
        return Category.OVERLAY

    # XPMapEnhancement / AutoOrtho / Ortho4XP / Mesh base packs
    if (
        low.startswith(XPME_PREFIX)
        or low.startswith(AUTOORTHO_PREFIXES)
        or low.startswith("zortho4xp")
        or low.startswith("zortho")
        or low.startswith("z_ortho")
        or low.startswith("zzz_")
        or low.startswith("hd_mesh")
        or low.startswith("uhd_mesh")
        or "ortho4xp" in low
    ):
        return Category.ORTHO_MESH

    # simHeaven packs
    if low.startswith("simheaven_"):
        if "00-disable" in low:
            return Category.SIMHEAVEN_DISABLE
        if "library" in low:
            return Category.LIBRARY
        if "add-ons" in low or "addons" in low:
            return Category.NON_SCENERY
        return Category.SIMHEAVEN

    # Known libraries
    if any(tok in low for tok in KNOWN_LIBRARY_TOKENS) or low.endswith("_library") or low.endswith(" library"):
        return Category.LIBRARY

    # Regional / mesh add-ons
    if low.startswith("antarctica4xplane"):
        return Category.REGIONAL_SCENERY
    if low.endswith("_mesh") or "_mesh_" in low:
        return Category.ORTHO_MESH

    # Default airport prefixes
    if low.startswith("aerosoft") or low.startswith("orbx_a_"):
        return Category.CUSTOM_AIRPORT

    return None


def inspect_entry_disk(entry: SceneryEntry, custom_scenery_dir: Path) -> None:
    """Populate disk_status, symlink info, and content flags for an entry."""
    if entry.raw_path == GLOBAL_AIRPORTS_TOKEN:
        entry.disk_status = DiskStatus.VIRTUAL
        return

    name = entry.name
    if entry.raw_path.rstrip("/\\").startswith("Custom Scenery/"):
        target_path = custom_scenery_dir / name
    else:
        target_path = Path(entry.raw_path)

    entry.is_symlink = target_path.is_symlink()
    if entry.is_symlink:
        try:
            entry.symlink_target = os.readlink(target_path)
        except OSError:
            entry.symlink_target = None

    if entry.is_symlink and not target_path.exists():
        if entry.is_xpme_or_autoortho:
            entry.disk_status = DiskStatus.BROKEN_SYMLINK_OFFLINE
        else:
            entry.disk_status = DiskStatus.BROKEN_SYMLINK
        return

    if not target_path.exists():
        entry.disk_status = DiskStatus.MISSING
        return

    if not target_path.is_dir():
        entry.disk_status = DiskStatus.MISSING
        return

    entry.has_earth_nav = (target_path / "Earth nav data").is_dir()
    entry.has_library_txt = (target_path / "library.txt").is_file()

    if entry.has_earth_nav or entry.has_library_txt:
        entry.disk_status = DiskStatus.OK
    else:
        entry.disk_status = DiskStatus.EMPTY


def classify_entry(entry: SceneryEntry, custom_scenery_dir: Path) -> None:
    """Inspect disk and assign category and simHeaven layer metadata."""
    inspect_entry_disk(entry, custom_scenery_dir)
    name = entry.name
    cat = classify_by_name(name)

    if cat is None:
        if entry.disk_status == DiskStatus.OK and entry.has_library_txt and not entry.has_earth_nav:
            cat = Category.LIBRARY
        elif entry.disk_status == DiskStatus.EMPTY:
            cat = Category.NON_SCENERY
        else:
            cat = Category.CUSTOM_AIRPORT

    entry.category = cat
    if cat == Category.SIMHEAVEN:
        entry.continent, entry.layer_num, entry.layer_name = _parse_simheaven_layer(name)
    else:
        entry.continent = None
        entry.layer_num = None
        entry.layer_name = None


def load_scenery_file(ini_path: Path | str = DEFAULT_INI_PATH) -> SceneryFile:
    """Parse scenery_packs.ini and inspect referenced Custom Scenery folders."""
    path = Path(ini_path)
    raw_bytes = path.read_bytes()
    newline = "\r\n" if b"\r\n" in raw_bytes else "\n"
    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()

    header_lines: list[str] = []
    entries: list[SceneryEntry] = []
    header_valid = True

    idx = 0
    while idx < len(lines) and not lines[idx].strip().startswith("SCENERY_PACK"):
        header_lines.append(lines[idx])
        idx += 1

    non_empty_header = [h.strip() for h in header_lines if h.strip()]
    if (
        len(non_empty_header) < 3
        or non_empty_header[0] != "I"
        or "1000 Version" not in non_empty_header[1]
        or non_empty_header[2] != "SCENERY"
    ):
        header_valid = False

    custom_scenery_dir = path.parent
    for line in lines[idx:]:
        stripped = line.strip()
        if not stripped:
            continue
        m = SCENERY_LINE_RE.match(stripped)
        if not m:
            continue
        directive, raw_path = m.group(1), m.group(2).strip()
        entry = SceneryEntry(raw_path=raw_path, enabled=(directive == "SCENERY_PACK"))
        classify_entry(entry, custom_scenery_dir)
        entries.append(entry)

    return SceneryFile(
        path=path,
        header_lines=header_lines if header_lines else ["I", "1000 Version", "SCENERY", ""],
        entries=entries,
        newline=newline,
        header_valid=header_valid,
    )


def backup_scenery_file(ini_path: Path | str, now: datetime | None = None) -> Path:
    """Create a dated backup next to the ini file without overwriting an earlier backup."""
    path = Path(ini_path)
    ts = now or datetime.now()
    stem = path.stem  # scenery_packs
    suffix = path.suffix or ".ini"
    date_tag = ts.strftime("%Y%m%d")
    backup_path = path.with_name(f"{stem}_bak{date_tag}{suffix}")
    if backup_path.exists():
        full_tag = ts.strftime("%Y%m%d_%H%M%S")
        backup_path = path.with_name(f"{stem}_bak{full_tag}{suffix}")
        counter = 1
        while backup_path.exists():
            backup_path = path.with_name(f"{stem}_bak{full_tag}_{counter}{suffix}")
            counter += 1
    shutil.copy2(path, backup_path)
    return backup_path


def save_scenery_file(
    scenery_file: SceneryFile,
    create_backup: bool = True,
    now: datetime | None = None,
) -> Path | None:
    """Atomically write scenery_packs.ini, optionally creating a dated backup first."""
    backup_path: Path | None = None
    if create_backup and scenery_file.path.exists():
        backup_path = backup_scenery_file(scenery_file.path, now=now)

    header = list(scenery_file.header_lines)
    # Ensure a blank line separates header from SCENERY_PACK entries
    if header and header[-1].strip() != "":
        header.append("")

    body = [entry.to_ini_line() for entry in scenery_file.entries]
    content = scenery_file.newline.join(header + body) + scenery_file.newline

    fd, tmp_name = tempfile.mkstemp(
        prefix=".scenery_packs_", suffix=".tmp", dir=str(scenery_file.path.parent)
    )
    try:
        with os.fdopen(fd, "wb") as tmp_file:
            tmp_file.write(content.encode("utf-8"))
        os.replace(tmp_name, scenery_file.path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise

    return backup_path


def _sort_key(entry: SceneryEntry) -> tuple:
    cat = entry.category
    low = entry.name.lower()
    if cat == Category.SIMHEAVEN:
        cont = (entry.continent or "zzz").lower()
        layer = entry.layer_num if entry.layer_num is not None else 999
        return (cat.tier, cont, layer, low)
    if cat == Category.NON_SCENERY:
        return (cat.tier, 0, 0, low)
    return (cat.tier, 0, 0, low)


def sort_entries(entries: Iterable[SceneryEntry]) -> list[SceneryEntry]:
    """Return entries ordered according to X-Plane 12 + simHeaven + XPME/AutoOrtho rules.

    Dividers are omitted from automatic sorting only if present? No — keep them in their
    current position? Actually placing dividers at the top would look odd; move non-dividers
    sorted cleanly while keeping existing dividers grouped? Best UX: drop dividers only if user
    wants — here we keep dividers at the top (tier 0) or better, group them out with category
    preserving all entries so nothing is silently deleted!
    """
    return sorted(entries, key=_sort_key)


def add_unlisted_folder(scenery_file: SceneryFile, folder_name: str, enabled: bool = True) -> SceneryEntry:
    """Create a classified SceneryEntry for a Custom Scenery folder and append it."""
    entry = SceneryEntry(raw_path=f"Custom Scenery/{folder_name}/", enabled=enabled)
    classify_entry(entry, scenery_file.custom_scenery_dir)
    scenery_file.entries.append(entry)
    return entry


def find_unlisted_folders(scenery_file: SceneryFile) -> list[str]:
    """Return directory/symlink names in Custom Scenery/ that are missing from the ini."""
    cs_dir = scenery_file.custom_scenery_dir
    if not cs_dir.is_dir():
        return []
    listed = {e.name for e in scenery_file.entries if e.is_local_custom_scenery}
    unlisted: list[str] = []
    for child in sorted(cs_dir.iterdir(), key=lambda p: p.name.lower()):
        if child.name.startswith("."):
            continue
        if child.name in listed:
            continue
        if child.is_dir() or child.is_symlink():
            unlisted.append(child.name)
    return unlisted


def _add_issue(report: CheckReport, issue: Issue) -> None:
    report.issues.append(issue)
    if issue.line_index is not None:
        report.entry_issues.setdefault(issue.line_index, []).append(issue)


def check_scenery_file(scenery_file: SceneryFile) -> CheckReport:
    """Run ordering, dependency, disk, and conflict checks on a parsed SceneryFile."""
    report = CheckReport()
    entries = scenery_file.entries

    # 1. Header check
    if not scenery_file.header_valid:
        _add_issue(
            report,
            Issue(
                Severity.ERROR,
                "invalid_header",
                "Header should start with 'I', '1000 Version', and 'SCENERY'.",
            ),
        )

    # 2. Duplicate entries
    seen: dict[str, int] = {}
    for idx, entry in enumerate(entries):
        key = entry.name.lower()
        if key in seen:
            _add_issue(
                report,
                Issue(
                    Severity.WARNING,
                    "duplicate_entry",
                    f"Duplicate entry '{entry.name}' (already at #{seen[key] + 1}).",
                    entry_name=entry.name,
                    line_index=idx,
                ),
            )
        else:
            seen[key] = idx

    # 3. Locate *GLOBAL_AIRPORTS*
    ga_indices = [i for i, e in enumerate(entries) if e.category == Category.GLOBAL_AIRPORTS]
    ga_idx: int | None = ga_indices[0] if ga_indices else None
    if ga_idx is None:
        _add_issue(
            report,
            Issue(
                Severity.ERROR,
                "missing_global_airports",
                "Missing 'SCENERY_PACK *GLOBAL_AIRPORTS*' entry.",
            ),
        )
    elif not entries[ga_idx].enabled:
        _add_issue(
            report,
            Issue(
                Severity.WARNING,
                "disabled_global_airports",
                "'*GLOBAL_AIRPORTS*' is disabled; default airports will not load.",
                entry_name=GLOBAL_AIRPORTS_TOKEN,
                line_index=ga_idx,
            ),
        )

    # Track simHeaven & overlay/ortho indices for relative checks
    enabled_sh_indices = [
        i for i, e in enumerate(entries) if e.category == Category.SIMHEAVEN and e.enabled
    ]
    first_sh_idx = enabled_sh_indices[0] if enabled_sh_indices else None
    last_sh_idx = enabled_sh_indices[-1] if enabled_sh_indices else None

    enabled_overlay_indices = [
        i for i, e in enumerate(entries) if e.category == Category.OVERLAY and e.enabled
    ]
    first_overlay_idx = enabled_overlay_indices[0] if enabled_overlay_indices else None

    # Track simHeaven layers per continent
    last_layer_by_continent: dict[str, tuple[int, str, int]] = {}

    for idx, entry in enumerate(entries):
        if entry.category == Category.DIVIDER:
            continue

        # 4. Disk & symlink checks
        if entry.disk_status == DiskStatus.MISSING:
            _add_issue(
                report,
                Issue(
                    Severity.ERROR,
                    "missing_on_disk",
                    f"'{entry.name}' does not exist on disk.",
                    entry_name=entry.name,
                    line_index=idx,
                ),
            )
        elif entry.disk_status == DiskStatus.BROKEN_SYMLINK:
            _add_issue(
                report,
                Issue(
                    Severity.WARNING,
                    "broken_symlink",
                    f"'{entry.name}' is a broken symlink (-> {entry.symlink_target or '?'}).",
                    entry_name=entry.name,
                    line_index=idx,
                ),
            )
        elif entry.disk_status == DiskStatus.BROKEN_SYMLINK_OFFLINE:
            _add_issue(
                report,
                Issue(
                    Severity.INFO,
                    "offline_symlink",
                    f"'{entry.name}' symlink target is currently unmounted/empty "
                    f"(expected while XPMapEnhancement/AutoOrtho is stopped).",
                    entry_name=entry.name,
                    line_index=idx,
                ),
            )
        elif entry.disk_status == DiskStatus.EMPTY and entry.category == Category.NON_SCENERY:
            sev = Severity.WARNING if entry.enabled else Severity.INFO
            _add_issue(
                report,
                Issue(
                    sev,
                    "non_scenery_folder",
                    f"'{entry.name}' has no 'Earth nav data' or 'library.txt' "
                    f"(docs/add-ons or non-scenery folder — consider disabling or moving out).",
                    entry_name=entry.name,
                    line_index=idx,
                ),
            )
        elif entry.disk_status == DiskStatus.EMPTY and entry.category == Category.SIMHEAVEN:
            _add_issue(
                report,
                Issue(
                    Severity.INFO,
                    "empty_simheaven",
                    f"'{entry.name}' is currently an empty placeholder folder.",
                    entry_name=entry.name,
                    line_index=idx,
                ),
            )

        # 5. Relative ordering checks against *GLOBAL_AIRPORTS*
        if ga_idx is not None:
            if entry.category in (Category.CUSTOM_AIRPORT, Category.XP_AIRPORT, Category.XP_LANDMARK):
                if idx > ga_idx:
                    sev = Severity.ERROR if entry.enabled else Severity.INFO
                    _add_issue(
                        report,
                        Issue(
                            sev,
                            "airport_or_landmark_below_global",
                            f"'{entry.name}' ({entry.category.label}) is below '*GLOBAL_AIRPORTS*' "
                            f"and should be above it.",
                            entry_name=entry.name,
                            line_index=idx,
                        ),
                    )
            elif entry.category in (Category.SIMHEAVEN, Category.SIMHEAVEN_DISABLE):
                if idx < ga_idx:
                    if entry.disk_status == DiskStatus.EMPTY:
                        sev = Severity.WARNING
                    else:
                        sev = Severity.ERROR if entry.enabled else Severity.INFO
                    _add_issue(
                        report,
                        Issue(
                            sev,
                            "simheaven_above_global",
                            f"'{entry.name}' is above '*GLOBAL_AIRPORTS*'; simHeaven packs belong below it.",
                            entry_name=entry.name,
                            line_index=idx,
                        ),
                    )
            elif entry.category == Category.ORTHO_MESH:
                if idx < ga_idx:
                    sev = Severity.ERROR if entry.enabled else Severity.INFO
                    _add_issue(
                        report,
                        Issue(
                            sev,
                            "ortho_above_global",
                            f"'{entry.name}' ({entry.category.label}) is above '*GLOBAL_AIRPORTS*'; "
                            f"mesh/ortho packs will hide airports and overlays.",
                            entry_name=entry.name,
                            line_index=idx,
                        ),
                    )
            elif entry.category == Category.OVERLAY:
                if idx < ga_idx:
                    sev = Severity.ERROR if entry.enabled else Severity.INFO
                    _add_issue(
                        report,
                        Issue(
                            sev,
                            "overlay_above_global",
                            f"'{entry.name}' ({entry.category.label}) is above '*GLOBAL_AIRPORTS*'.",
                            entry_name=entry.name,
                            line_index=idx,
                        ),
                    )

        # 6. simHeaven 00-disable must be above other simHeaven packs
        if entry.category == Category.SIMHEAVEN_DISABLE and entry.enabled:
            if first_sh_idx is not None and idx > first_sh_idx:
                _add_issue(
                    report,
                    Issue(
                        Severity.ERROR,
                        "simheaven_disable_order",
                        f"'{entry.name}' must be above all other simHeaven packs to take effect.",
                        entry_name=entry.name,
                        line_index=idx,
                    ),
                )

        # 7. simHeaven internal layer order within the same continent
        if entry.category == Category.SIMHEAVEN and entry.continent and entry.layer_num is not None:
            prev = last_layer_by_continent.get(entry.continent)
            if prev is not None and entry.layer_num < prev[0]:
                _add_issue(
                    report,
                    Issue(
                        Severity.WARNING,
                        "simheaven_layer_order",
                        f"'{entry.name}' (layer {entry.layer_num:02d}) is below '{prev[1]}' "
                        f"(layer {prev[0]:02d}); layers should run 01 -> 13.",
                        entry_name=entry.name,
                        line_index=idx,
                    ),
                )
            else:
                last_layer_by_continent[entry.continent] = (entry.layer_num, entry.name, idx)

        # 8. Overlay vs simHeaven & Ortho checks
        if entry.category == Category.OVERLAY and entry.enabled:
            if last_sh_idx is not None and idx < last_sh_idx:
                _add_issue(
                    report,
                    Issue(
                        Severity.WARNING,
                        "overlay_above_simheaven",
                        f"'{entry.name}' is above simHeaven packs; place overlays below simHeaven "
                        f"and above ortho/mesh packs.",
                        entry_name=entry.name,
                        line_index=idx,
                    ),
                )

        # 9. Ortho/Mesh vs Overlay & simHeaven checks
        if entry.category == Category.ORTHO_MESH and entry.enabled:
            if first_overlay_idx is not None and idx < first_overlay_idx:
                _add_issue(
                    report,
                    Issue(
                        Severity.ERROR,
                        "ortho_above_overlay",
                        f"'{entry.name}' is above overlay packs and will block them from rendering.",
                        entry_name=entry.name,
                        line_index=idx,
                    ),
                )
            elif last_sh_idx is not None and idx < last_sh_idx:
                _add_issue(
                    report,
                    Issue(
                        Severity.ERROR,
                        "ortho_above_simheaven",
                        f"'{entry.name}' is above simHeaven packs and will block them from rendering.",
                        entry_name=entry.name,
                        line_index=idx,
                    ),
                )

    # 10. Dual Europe bridge mesh check
    o4xp_entries = [
        (i, e) for i, e in enumerate(entries) if e.name == EUROPE_BRIDGE_O4XP and e.enabled
    ]
    xp12_entries = [
        (i, e) for i, e in enumerate(entries) if e.name == EUROPE_BRIDGE_XP12 and e.enabled
    ]
    if o4xp_entries and xp12_entries:
        for i, e in (o4xp_entries[0], xp12_entries[0]):
            _add_issue(
                report,
                Issue(
                    Severity.WARNING,
                    "dual_europe_bridges",
                    "Both Europe bridge mesh variants (O4XP-Mesh and XP12-Mesh) are enabled. "
                    "Disable the one that does not match your Europe terrain mesh.",
                    entry_name=e.name,
                    line_index=i,
                ),
            )

    # 11. simHeaven_X-WORLD-Pro_Library XP12_libs symlink check
    lib_dir = scenery_file.custom_scenery_dir / "simHeaven_X-WORLD-Pro_Library"
    if lib_dir.is_dir():
        xp12_libs = lib_dir / "XP12_libs"
        if not xp12_libs.exists():
            lib_idx = next(
                (i for i, e in enumerate(entries) if e.name == "simHeaven_X-WORLD-Pro_Library"),
                None,
            )
            _add_issue(
                report,
                Issue(
                    Severity.ERROR,
                    "missing_xp12_libs",
                    "simHeaven_X-WORLD-Pro_Library is missing a valid 'XP12_libs' link. "
                    "Run install_XWP_Linux_Mac.sh inside that folder.",
                    entry_name="simHeaven_X-WORLD-Pro_Library",
                    line_index=lib_idx,
                ),
            )

    # 12. Unlisted folders on disk
    report.unlisted_folders = find_unlisted_folders(scenery_file)
    if report.unlisted_folders:
        _add_issue(
            report,
            Issue(
                Severity.INFO,
                "unlisted_folders",
                f"{len(report.unlisted_folders)} folder(s)/symlink(s) in Custom Scenery are not listed "
                f"in scenery_packs.ini: {', '.join(report.unlisted_folders)}",
            ),
        )

    return report


def format_report_text(scenery_file: SceneryFile, report: CheckReport) -> str:
    """Format a human-readable CLI summary of the check report."""
    lines = [
        f"File: {scenery_file.path}",
        f"Entries: {len(scenery_file.entries)} "
        f"({sum(1 for e in scenery_file.entries if e.enabled)} enabled, "
        f"{sum(1 for e in scenery_file.entries if not e.enabled)} disabled)",
        f"Issues: {report.error_count} error(s), {report.warning_count} warning(s), {report.info_count} info",
        "",
    ]
    if not report.issues:
        lines.append("All checks passed — scenery_packs.ini looks great!")
        return "\n".join(lines)

    for sev in (Severity.ERROR, Severity.WARNING, Severity.INFO):
        group = [i for i in report.issues if i.severity == sev]
        if not group:
            continue
        lines.append(f"[{sev.value.upper()}] ({len(group)})")
        for issue in group:
            loc = f" (#{issue.line_index + 1})" if issue.line_index is not None else ""
            lines.append(f"  - {issue.message}{loc}")
        lines.append("")

    return "\n".join(lines).rstrip()
