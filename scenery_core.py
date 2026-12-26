"""Core logic for parsing, validating, backing up, sorting, and saving X-Plane 12 scenery_packs.ini."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Iterable

# ---------------------------------------------------------------------------
# Application version and configuration constants
# ---------------------------------------------------------------------------

# Semantic version string shared by the GUI title and CLI --version output.
__version__ = "1.0.0"
APP_VERSION = __version__

# Cross-platform fallback path for X-Plane 12's scenery_packs.ini when auto-detection finds nothing.
DEFAULT_INI_PATH = Path.home() / "X-Plane 12" / "Custom Scenery" / "scenery_packs.ini"

# Local JSON config file used to remember the user's selected scenery_packs.ini path.
CONFIG_FILE_NAME = "scenery_manager_config.json"
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / CONFIG_FILE_NAME

# Special X-Plane 12 virtual entry representing all built-in global airports.
GLOBAL_AIRPORTS_TOKEN = "*GLOBAL_AIRPORTS*"

# Maximum scenery_packs.ini file size (10 MiB) accepted by load_scenery_file
# to guard against accidentally opening huge or binary files.
MAX_INI_FILE_BYTES = 10 * 1024 * 1024

# Exact folder name for the shared simHeaven X-WORLD-Pro library pack.
SIMHEAVEN_LIBRARY_NAME = "simHeaven_X-WORLD-Pro_Library"

# Valid X-Plane header line-1 byte-order markers ("I" = Intel/PC, "A" = Apple/Mac).
VALID_HEADER_MARKERS = ("I", "A")

# Matches a valid scenery directive followed by horizontal whitespace and a path.
SCENERY_LINE_PATTERN = re.compile(r"^(SCENERY_PACK(?:_DISABLED)?)[ \t]+(.+)$")

# Matches a bare scenery directive that is missing its target path (malformed line).
BARE_DIRECTIVE_PATTERN = re.compile(r"^SCENERY_PACK(?:_DISABLED)?$")

# Matches the local "Custom Scenery/" or "Custom Scenery\" prefix (case-insensitive).
CUSTOM_SCENERY_PREFIX_PATTERN = re.compile(r"^Custom Scenery[/\\](.*)$", re.IGNORECASE)

# Matches modern simHeaven X-WORLD-Pro layer folders, capturing:
#   group 1 = continent/region, group 2 = numeric layer (e.g. 01..13), group 3 = layer type.
SIMHEAVEN_PRO_PATTERN = re.compile(
    r"^simHeaven_X-WORLD-Pro_(.+?)-(\d+)-([^/\\]+)$", re.IGNORECASE
)

# Matches legacy simHeaven X-WORLD / X-Europe / X-America / etc. layer folders.
SIMHEAVEN_LEGACY_PATTERN = re.compile(
    r"^simHeaven_X-(?:WORLD|Europe|America|Asia|Africa|Australia-Oceania|Antarctica)[_-](.+?)-(\d+)-([^/\\]+)$",
    re.IGNORECASE,
)

# Matches visual divider placeholder folders (e.g. "---- Airports ----", "____", "====").
DIVIDER_PATTERN = re.compile(r"^-{3,}.*-{3,}$|^_{3,}|^={3,}")

# Substring tokens identifying well-known X-Plane third-party object libraries.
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

# Folder prefixes belonging to AutoOrtho base ortho/mesh packs.
AUTOORTHO_PREFIXES = ("z_autoortho", "z_ao_")

# Folder prefixes belonging to AutoOrtho overlay packs.
AUTOORTHO_OVERLAY_PREFIXES = ("yautoortho_overlays", "y_autoortho_overlays")

# Folder name / prefix identifying XPMapEnhancement overlays and base packs.
XPME_OVERLAY_NAME = "xpme_overlays"
XPME_PREFIX = "xpme_"

# Mutually exclusive simHeaven Europe bridge mesh variants (O4XP vs default XP12 mesh).
EUROPE_BRIDGE_O4XP = "simHeaven_X-WORLD-Pro_Europe-01-bridges_O4XP-Mesh"
EUROPE_BRIDGE_XP12 = "simHeaven_X-WORLD-Pro_Europe-01-bridges_XP12-Mesh"


# ---------------------------------------------------------------------------
# Classification, disk status, and validation enums
# ---------------------------------------------------------------------------


class Category(Enum):
    """Scenery pack classification with display label and X-Plane load-order tier.

    Lower tier numbers are loaded higher in scenery_packs.ini (higher priority).
    """

    DIVIDER = ("Divider", 0)  # Visual separator entry (no scenery content)
    CUSTOM_AIRPORT = ("Custom Airport", 10)  # Third-party / custom airports (highest scenery priority)
    XP_AIRPORT = ("X-Plane Airport", 20)  # Laminar "X-Plane Airports - *" packs
    XP_LANDMARK = ("X-Plane Landmark", 30)  # Laminar "X-Plane Landmarks - *" packs
    GLOBAL_AIRPORTS = ("Global Airports", 40)  # Built-in "*GLOBAL_AIRPORTS*" virtual entry
    SIMHEAVEN_DISABLE = ("simHeaven Disable", 50)  # simHeaven 00-disable exclusion layer (above simHeaven)
    SIMHEAVEN = ("simHeaven", 55)  # simHeaven X-WORLD / regional layers (01..13)
    NON_SCENERY = ("Non-Scenery / Docs", 58)  # Documentation, add-on zip/info folders, or empty folders
    REGIONAL_SCENERY = ("Regional Scenery", 60)  # Non-airport regional scenery add-ons (e.g. Antarctica4XPlane)
    LIBRARY = ("Library", 65)  # Asset/object libraries (library.txt only)
    OVERLAY = ("Overlay", 70)  # Road/forest/building overlays (XPME, AutoOrtho, Ortho4XP)
    ORTHO_MESH = ("Ortho / Mesh", 80)  # Base photoreal ortho tiles and terrain meshes (lowest priority)

    def __init__(self, label: str, tier: int) -> None:
        """Store human-readable label and numeric sort tier on each Category option."""
        self.label = label
        self.tier = tier


class DiskStatus(Enum):
    """Filesystem health state detected for a scenery entry on disk."""

    VIRTUAL = "Virtual"  # Virtual X-Plane token (*GLOBAL_AIRPORTS*) with no folder on disk
    OK = "OK"  # Folder exists and contains Earth nav data/ or library.txt
    EMPTY = "Empty"  # Folder exists but contains neither Earth nav data/ nor library.txt
    BROKEN_SYMLINK = "Broken symlink"  # Symlink target does not exist or forms a symlink loop
    BROKEN_SYMLINK_OFFLINE = "Offline (unmounted)"  # XPME/AutoOrtho symlink unmounted while tool is off
    MISSING = "Missing"  # Path does not exist on disk or points to a regular file instead of a folder
    UNREADABLE = "Unreadable"  # Permission or OS error prevented inspecting the path
    INVALID_PATH = "Invalid path"  # Malformed path (empty pack name, NUL byte, or '..' traversal)


class Severity(Enum):
    """Validation issue severity levels ordered from most to least critical."""

    ERROR = "error"  # Breaks scenery loading, hides airports/overlays, or indicates a corrupt entry
    WARNING = "warning"  # Likely misconfiguration, duplicate, malformed line, or suboptimal order
    INFO = "info"  # Informational notice (e.g. offline FUSE symlink, unlisted folders, BOM)


# ---------------------------------------------------------------------------
# Core data models
# ---------------------------------------------------------------------------


@dataclass
class MalformedLine:
    """Represents a non-empty unrecognized or malformed line found in scenery_packs.ini."""

    lineNumber: int  # 1-based line number in the original INI file
    rawLine: str  # Original line content as read from disk
    reason: str  # Human-readable explanation of why the line is invalid


@dataclass
class SceneryEntry:
    """Represents a single SCENERY_PACK or SCENERY_PACK_DISABLED entry and its disk metadata."""

    rawPath: str  # Path token exactly as written in scenery_packs.ini
    enabled: bool = True  # True for SCENERY_PACK, False for SCENERY_PACK_DISABLED
    category: Category = Category.CUSTOM_AIRPORT  # Assigned load-order category
    diskStatus: DiskStatus = DiskStatus.OK  # Filesystem inspection result
    isSymlink: bool = False  # True if the entry path is a symbolic link
    symlinkTarget: str | None = None  # Raw target path if isSymlink is True
    hasEarthNavData: bool = False  # True if an 'Earth nav data' directory exists inside the pack
    hasLibraryTxt: bool = False  # True if a 'library.txt' file exists inside the pack
    continent: str | None = None  # Parsed simHeaven continent/region name, if applicable
    layerNumber: int | None = None  # Parsed simHeaven numeric layer (e.g. 1..13), if applicable
    layerName: str | None = None  # Parsed simHeaven layer descriptor (e.g. 'scenery'), if applicable
    sourceLineNumber: int | None = None  # 1-based source line number when loaded from disk

    @property
    def name(self) -> str:
        """Return display name (folder name for Custom Scenery paths, token otherwise).

        Returns an empty string when rawPath is blank or refers only to a bare
        prefix like 'Custom Scenery/' or '/'.
        """
        if self.rawPath == GLOBAL_AIRPORTS_TOKEN:
            return GLOBAL_AIRPORTS_TOKEN

        cleanedPath = self.rawPath.strip().rstrip("/\\")
        if not cleanedPath:
            return ""

        prefixMatch = CUSTOM_SCENERY_PREFIX_PATTERN.match(self.rawPath.strip())
        if prefixMatch:
            relativeRemainder = prefixMatch.group(1).strip("/\\")
            return relativeRemainder

        # Guard against bare "Custom Scenery" with no subfolder segment.
        if cleanedPath.lower() == "custom scenery":
            return ""

        if "/" in cleanedPath or "\\" in cleanedPath:
            pathSegments = [segment for segment in re.split(r"[/\\]", cleanedPath) if segment]
            return pathSegments[-1] if pathSegments else ""
        return cleanedPath

    @property
    def isLocalCustomScenery(self) -> bool:
        """Return True if this entry references a subfolder inside Custom Scenery."""
        prefixMatch = CUSTOM_SCENERY_PREFIX_PATTERN.match(self.rawPath.strip())
        if not prefixMatch:
            return False
        return bool(prefixMatch.group(1).strip("/\\"))

    @property
    def isXpmeOrAutoortho(self) -> bool:
        """Return True if this entry matches XPMapEnhancement or AutoOrtho naming."""
        lowerName = self.name.lower()
        return (
            lowerName.startswith(XPME_PREFIX)
            or lowerName.startswith(AUTOORTHO_PREFIXES)
            or lowerName.startswith(AUTOORTHO_OVERLAY_PREFIXES)
        )

    def to_ini_line(self) -> str:
        """Serialize this entry back into a valid scenery_packs.ini line."""
        directive = "SCENERY_PACK" if self.enabled else "SCENERY_PACK_DISABLED"
        formattedPath = self.rawPath.strip()
        if (
            formattedPath
            and formattedPath != GLOBAL_AIRPORTS_TOKEN
            and not formattedPath.endswith(("/", "\\"))
        ):
            formattedPath = f"{formattedPath}/"
        return f"{directive} {formattedPath}".rstrip()


@dataclass
class SceneryFile:
    """In-memory representation of a parsed scenery_packs.ini file."""

    path: Path  # Full path to the scenery_packs.ini file
    headerLines: list[str] = field(default_factory=lambda: ["I", "1000 Version", "SCENERY"])
    entries: list[SceneryEntry] = field(default_factory=list)  # Ordered list of scenery entries
    newline: str = "\n"  # Line-ending style detected on load ('\n' or '\r\n')
    isHeaderValid: bool = True  # True if header matches X-Plane's 'I/A', '1000 Version', 'SCENERY'
    malformedLines: list[MalformedLine] = field(default_factory=list)  # Unrecognized lines found on load
    hasEncodingErrors: bool = False  # True if invalid UTF-8 bytes were replaced during decoding
    hasNullBytes: bool = False  # True if NUL bytes were present (indicates binary/corrupted file)
    hasUtf8Bom: bool = False  # True if file started with a UTF-8 byte order mark

    @property
    def customSceneryDir(self) -> Path:
        """Return the Custom Scenery directory containing this scenery_packs.ini file."""
        return self.path.parent


@dataclass
class Issue:
    """A single validation finding produced by check_scenery_file."""

    severity: Severity  # Error, warning, or info level
    code: str  # Stable machine-readable identifier for the check rule
    message: str  # Human-readable explanation and remediation hint
    entryName: str | None = None  # Pack name associated with the issue, if any
    entryIndex: int | None = None  # 0-based index into SceneryFile.entries, if tied to a row
    sourceLineNumber: int | None = None  # 1-based line number in the INI file, if applicable


@dataclass
class CheckReport:
    """Aggregated validation results and unlisted folder scan for a SceneryFile."""

    issues: list[Issue] = field(default_factory=list)  # All issues in check order
    unlistedFolders: list[str] = field(default_factory=list)  # Folders on disk missing from the INI
    issuesByEntryIndex: dict[int, list[Issue]] = field(default_factory=dict)  # Issues grouped by row index

    @property
    def errorCount(self) -> int:
        """Return total number of ERROR-level issues."""
        return sum(1 for issue in self.issues if issue.severity == Severity.ERROR)

    @property
    def warningCount(self) -> int:
        """Return total number of WARNING-level issues."""
        return sum(1 for issue in self.issues if issue.severity == Severity.WARNING)

    @property
    def infoCount(self) -> int:
        """Return total number of INFO-level issues."""
        return sum(1 for issue in self.issues if issue.severity == Severity.INFO)


@dataclass
class BackupRevision:
    """Metadata for a single dated backup revision of scenery_packs.ini."""

    path: Path  # Full path to the backup file on disk
    fileName: str  # Basename of the backup file
    backupDate: datetime  # Timestamp parsed from the backup filename
    hasTimeComponent: bool  # True when filename includes _HHMMSS
    collisionCounter: int  # Numeric collision suffix (0 when absent)
    modifiedTime: datetime  # Filesystem modification time
    sizeBytes: int  # File size in bytes

    @property
    def displayTimestamp(self) -> str:
        """Return a human-readable revision timestamp derived from the backup filename."""
        if self.hasTimeComponent:
            baseTimestamp = self.backupDate.strftime("%Y-%m-%d %H:%M:%S")
            if self.collisionCounter > 0:
                return f"{baseTimestamp} (#{self.collisionCounter})"
            return baseTimestamp
        return f"{self.backupDate.strftime('%Y-%m-%d')} (first of day)"


@dataclass
class BackupTidyResult:
    """Outcome summary returned by delete_backup_files."""

    deletedPaths: list[Path] = field(default_factory=list)  # Backups successfully removed
    keptPaths: list[Path] = field(default_factory=list)  # Backups retained on disk
    failedDeletions: list[tuple[Path, str]] = field(default_factory=list)  # (path, reason) failures
    bytesFreed: int = 0  # Total disk space reclaimed in bytes


# ---------------------------------------------------------------------------
# User config persistence and X-Plane 12 path auto-detection
# ---------------------------------------------------------------------------


def get_fallback_user_config_path(platformName: str | None = None) -> Path:
    """Return a writable per-user config file path when the app directory is read-only.

    Parameters:
        platformName: Optional sys.platform override for cross-platform testing.

    Returns:
        Platform-appropriate path to scenery_manager_config.json inside user config space.
    """
    activePlatform = platformName or sys.platform
    if activePlatform.startswith("win"):
        appDataDir = os.environ.get("APPDATA")
        baseDir = Path(appDataDir) if appDataDir else (Path.home() / "AppData" / "Roaming")
        return baseDir / "SceneryManager" / CONFIG_FILE_NAME
    if activePlatform == "darwin":
        return Path.home() / "Library" / "Application Support" / "SceneryManager" / CONFIG_FILE_NAME
    xdgConfigHome = os.environ.get("XDG_CONFIG_HOME")
    baseDir = Path(xdgConfigHome) if xdgConfigHome else (Path.home() / ".config")
    return baseDir / "scenery-manager" / CONFIG_FILE_NAME


def _read_ini_path_from_json(configFilePath: Path) -> Path | None:
    """Read and validate the stored 'iniPath' value from a JSON config file, returning None on error."""
    try:
        if not configFilePath.is_file():
            return None
        parsedData = json.loads(configFilePath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None

    if not isinstance(parsedData, dict):
        return None
    storedPath = parsedData.get("iniPath")
    if not isinstance(storedPath, str) or not storedPath.strip():
        return None
    return Path(storedPath.strip())


def load_saved_ini_path(
    configPath: Path | None = None,
    platformName: str | None = None,
) -> Path | None:
    """Load the user's remembered scenery_packs.ini path from the config file.

    Checks the primary config path first, and when no explicit configPath override
    is given, also checks the per-user fallback config location.

    Parameters:
        configPath: Optional explicit config JSON path (defaults to DEFAULT_CONFIG_PATH).
        platformName: Optional sys.platform override for fallback resolution.

    Returns:
        Remembered Path if present in config, or None if missing/malformed.
    """
    primaryConfigPath = Path(configPath) if configPath is not None else DEFAULT_CONFIG_PATH
    savedPath = _read_ini_path_from_json(primaryConfigPath)
    if savedPath is not None:
        return savedPath

    if configPath is None:
        fallbackConfigPath = get_fallback_user_config_path(platformName=platformName)
        if fallbackConfigPath != primaryConfigPath:
            return _read_ini_path_from_json(fallbackConfigPath)

    return None


def _write_json_atomic(targetPath: Path, payload: dict[str, str]) -> None:
    """Atomically write a JSON dictionary to targetPath, creating parent directories if needed."""
    targetPath.parent.mkdir(parents=True, exist_ok=True)
    serializedJson = json.dumps(payload, indent=2) + "\n"
    tempFileDescriptor, tempFilePath = tempfile.mkstemp(
        prefix=".scenery_cfg_",
        suffix=".tmp",
        dir=str(targetPath.parent),
    )
    try:
        with os.fdopen(tempFileDescriptor, "w", encoding="utf-8") as tempFile:
            tempFile.write(serializedJson)
        os.replace(tempFilePath, targetPath)
    except Exception:
        if os.path.exists(tempFilePath):
            os.unlink(tempFilePath)
        raise


def save_ini_path_config(
    iniPath: Path | str,
    configPath: Path | None = None,
    platformName: str | None = None,
) -> Path | None:
    """Persist the user's chosen scenery_packs.ini path to the JSON config file.

    Writes atomically to DEFAULT_CONFIG_PATH (or explicit configPath). If the app
    directory is read-only and no explicit configPath was specified, falls back to
    the per-user config directory. Never raises on filesystem write failure.

    Parameters:
        iniPath: Scenery INI file path to remember.
        configPath: Optional explicit config JSON path (defaults to DEFAULT_CONFIG_PATH).
        platformName: Optional sys.platform override for fallback resolution.

    Returns:
        Path to the config file written, or None if writing failed.
    """
    normalizedPath = str(Path(iniPath).expanduser())
    payload = {"iniPath": normalizedPath}
    primaryConfigPath = Path(configPath) if configPath is not None else DEFAULT_CONFIG_PATH

    try:
        _write_json_atomic(primaryConfigPath, payload)
        return primaryConfigPath
    except OSError:
        if configPath is not None:
            return None

    fallbackConfigPath = get_fallback_user_config_path(platformName=platformName)
    try:
        _write_json_atomic(fallbackConfigPath, payload)
        return fallbackConfigPath
    except OSError:
        return None


def _read_xplane_install_pointer_files(homeDir: Path, platformName: str) -> list[Path]:
    """Read X-Plane 12's own x-plane_install_12.txt pointer file(s) for install directories."""
    pointerFiles: list[Path] = []
    if platformName.startswith("win"):
        localAppData = os.environ.get("LOCALAPPDATA")
        if localAppData:
            pointerFiles.append(Path(localAppData) / "x-plane_install_12.txt")
        pointerFiles.append(homeDir / "AppData" / "Local" / "x-plane_install_12.txt")
    elif platformName == "darwin":
        pointerFiles.append(homeDir / "Library" / "Preferences" / "x-plane_install_12.txt")
    else:
        pointerFiles.append(homeDir / ".x-plane" / "x-plane_install_12.txt")

    discoveredIniPaths: list[Path] = []
    seenPaths: set[str] = set()
    for pointerPath in pointerFiles:
        try:
            if not pointerPath.is_file():
                continue
            pointerLines = pointerPath.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue

        for rawLine in pointerLines:
            installDirText = rawLine.strip()
            if not installDirText:
                continue
            candidateIni = Path(installDirText) / "Custom Scenery" / "scenery_packs.ini"
            dedupeKey = str(candidateIni)
            if dedupeKey not in seenPaths:
                seenPaths.add(dedupeKey)
                discoveredIniPaths.append(candidateIni)

    return discoveredIniPaths


def get_candidate_ini_paths(
    homeDir: Path | None = None,
    platformName: str | None = None,
) -> list[Path]:
    """Build an ordered list of expected X-Plane 12 scenery_packs.ini locations for this OS.

    Priority order:
        1. Install paths recorded by X-Plane 12 in x-plane_install_12.txt
        2. Common home/Desktop standalone X-Plane 12 directories
        3. Standard Steam library paths for the active OS
    """
    resolvedHome = homeDir if homeDir is not None else Path.home()
    activePlatform = platformName or sys.platform

    candidates: list[Path] = []
    candidates.extend(_read_xplane_install_pointer_files(resolvedHome, activePlatform))

    # Common standalone install directories across all operating systems.
    candidates.extend(
        [
            resolvedHome / "X-Plane 12" / "Custom Scenery" / "scenery_packs.ini",
            resolvedHome / "Desktop" / "X-Plane 12" / "Custom Scenery" / "scenery_packs.ini",
        ]
    )

    if activePlatform.startswith("win"):
        candidates.extend(
            [
                Path("C:/X-Plane 12/Custom Scenery/scenery_packs.ini"),
                Path("D:/X-Plane 12/Custom Scenery/scenery_packs.ini"),
                Path(
                    "C:/Program Files (x86)/Steam/steamapps/common/X-Plane 12/"
                    "Custom Scenery/scenery_packs.ini"
                ),
                Path(
                    "C:/Program Files/Steam/steamapps/common/X-Plane 12/"
                    "Custom Scenery/scenery_packs.ini"
                ),
                Path(
                    "D:/SteamLibrary/steamapps/common/X-Plane 12/"
                    "Custom Scenery/scenery_packs.ini"
                ),
            ]
        )
    elif activePlatform == "darwin":
        candidates.extend(
            [
                Path("/Applications/X-Plane 12/Custom Scenery/scenery_packs.ini"),
                resolvedHome
                / "Library"
                / "Application Support"
                / "Steam"
                / "steamapps"
                / "common"
                / "X-Plane 12"
                / "Custom Scenery"
                / "scenery_packs.ini",
            ]
        )
    else:
        candidates.extend(
            [
                resolvedHome
                / ".local"
                / "share"
                / "Steam"
                / "steamapps"
                / "common"
                / "X-Plane 12"
                / "Custom Scenery"
                / "scenery_packs.ini",
                resolvedHome
                / ".steam"
                / "steam"
                / "steamapps"
                / "common"
                / "X-Plane 12"
                / "Custom Scenery"
                / "scenery_packs.ini",
            ]
        )

    # Preserve order while removing duplicates.
    uniqueCandidates: list[Path] = []
    seenCandidateKeys: set[str] = set()
    for candidatePath in candidates:
        candidateKey = str(candidatePath)
        if candidateKey not in seenCandidateKeys:
            seenCandidateKeys.add(candidateKey)
            uniqueCandidates.append(candidatePath)

    return uniqueCandidates


def autodetect_scenery_ini_path(
    homeDir: Path | None = None,
    platformName: str | None = None,
) -> Path | None:
    """Return the first existing X-Plane 12 scenery_packs.ini found in expected locations, or None."""
    for candidatePath in get_candidate_ini_paths(homeDir=homeDir, platformName=platformName):
        try:
            if candidatePath.is_file():
                return candidatePath
        except OSError:
            continue
    return None


def resolve_initial_ini_path(
    explicitPath: Path | str | None = None,
    configPath: Path | None = None,
    homeDir: Path | None = None,
    platformName: str | None = None,
) -> tuple[Path | None, str]:
    """Resolve the startup scenery_packs.ini path and report where it came from.

    Resolution order:
        1. explicitPath (CLI argument, if supplied) -> source 'explicit'
        2. Remembered path from config file (if it still exists on disk) -> source 'config'
        3. Auto-detected X-Plane 12 install path -> source 'autodetected'
        4. None -> source 'not_found'

    Returns:
        Tuple of (resolvedPathOrNone, sourceLabel).
    """
    if explicitPath is not None and str(explicitPath).strip():
        return Path(explicitPath).expanduser(), "explicit"

    savedPath = load_saved_ini_path(configPath=configPath, platformName=platformName)
    if savedPath is not None:
        try:
            if savedPath.is_file():
                return savedPath, "config"
        except OSError:
            pass

    detectedPath = autodetect_scenery_ini_path(homeDir=homeDir, platformName=platformName)
    if detectedPath is not None:
        return detectedPath, "autodetected"

    return None, "not_found"


# ---------------------------------------------------------------------------
# Parsing, classification, and disk inspection helpers
# ---------------------------------------------------------------------------


def _parse_simheaven_layer(packName: str) -> tuple[str | None, int | None, str | None]:
    """Extract (continent, layerNumber, layerName) from a simHeaven pack name.

    Returns (None, None, None) when the pack name does not follow a known
    simHeaven numbered layer convention.
    """
    layerMatch = SIMHEAVEN_PRO_PATTERN.match(packName) or SIMHEAVEN_LEGACY_PATTERN.match(packName)
    if not layerMatch:
        return None, None, None
    continentName = layerMatch.group(1)
    layerNumberText = layerMatch.group(2)
    layerDescriptor = layerMatch.group(3)
    return continentName, int(layerNumberText), layerDescriptor


def _is_unsafe_or_empty_path(rawPath: str, packName: str) -> bool:
    """Return True if rawPath is empty, contains NUL bytes, or uses '..' traversal."""
    strippedPath = rawPath.strip()
    if not strippedPath or not packName:
        return True
    if "\x00" in strippedPath:
        return True
    pathSegments = [segment for segment in re.split(r"[/\\]", strippedPath) if segment]
    if any(segment == ".." for segment in pathSegments):
        return True
    return False


def classify_by_name(packName: str) -> Category | None:
    """Classify a scenery pack based solely on X-Plane naming conventions.

    Parameters:
        packName: Display/folder name of the scenery pack.

    Returns:
        A matching Category option, or None when disk inspection is needed to decide.
    """
    if packName == GLOBAL_AIRPORTS_TOKEN:
        return Category.GLOBAL_AIRPORTS
    if DIVIDER_PATTERN.match(packName.strip()):
        return Category.DIVIDER

    lowerName = packName.lower()

    # Laminar Research default airport & landmark packs.
    if lowerName.startswith("x-plane airports -") or lowerName.startswith("x-plane airports "):
        return Category.XP_AIRPORT
    if lowerName.startswith("x-plane landmarks -") or lowerName.startswith("x-plane landmarks "):
        return Category.XP_LANDMARK

    # Overlays (evaluated before base ortho/XPME checks because XPME_Overlays starts with xpme_).
    if (
        lowerName == XPME_OVERLAY_NAME
        or lowerName.startswith(XPME_OVERLAY_NAME + "_")
        or lowerName.startswith(AUTOORTHO_OVERLAY_PREFIXES)
        or lowerName.startswith("yortho4xp_overlays")
        or lowerName.startswith("y_ortho4xp_overlays")
        or lowerName.endswith("_overlays")
        or lowerName.endswith("_overlay")
    ):
        return Category.OVERLAY

    # Base photoreal ortho and terrain mesh packs (XPME, AutoOrtho, Ortho4XP, HD/UHD Mesh).
    if (
        lowerName.startswith(XPME_PREFIX)
        or lowerName.startswith(AUTOORTHO_PREFIXES)
        or lowerName.startswith("zortho4xp")
        or lowerName.startswith("zortho")
        or lowerName.startswith("z_ortho")
        or lowerName.startswith("zzz_")
        or lowerName.startswith("hd_mesh")
        or lowerName.startswith("uhd_mesh")
        or "ortho4xp" in lowerName
    ):
        return Category.ORTHO_MESH

    # simHeaven X-WORLD / X-Europe / regional packs and companion folders.
    if lowerName.startswith("simheaven_"):
        if "00-disable" in lowerName:
            return Category.SIMHEAVEN_DISABLE
        if "library" in lowerName:
            return Category.LIBRARY
        if "add-ons" in lowerName or "addons" in lowerName:
            return Category.NON_SCENERY
        return Category.SIMHEAVEN

    # Known third-party scenery object libraries.
    if (
        any(libraryToken in lowerName for libraryToken in KNOWN_LIBRARY_TOKENS)
        or lowerName.endswith("_library")
        or lowerName.endswith(" library")
    ):
        return Category.LIBRARY

    # Regional non-airport packs and explicit mesh add-ons.
    if lowerName.startswith("antarctica4xplane"):
        return Category.REGIONAL_SCENERY
    if lowerName.endswith("_mesh") or "_mesh_" in lowerName:
        return Category.ORTHO_MESH

    # Common third-party payware/freeware airport prefixes.
    if lowerName.startswith("aerosoft") or lowerName.startswith("orbx_a_"):
        return Category.CUSTOM_AIRPORT

    return None


def inspect_entry_disk(entry: SceneryEntry, customSceneryDir: Path) -> None:
    """Inspect disk state for a SceneryEntry and populate status, symlink, and content flags.

    Handles virtual tokens, Windows-style separators, symlinks (including offline
    XPME/AutoOrtho FUSE mounts and circular symlinks), malformed paths, and OS
    permission errors without raising.
    """
    # Reset inspection fields so re-inspection is always deterministic.
    entry.isSymlink = False
    entry.symlinkTarget = None
    entry.hasEarthNavData = False
    entry.hasLibraryTxt = False

    if entry.rawPath == GLOBAL_AIRPORTS_TOKEN:
        entry.diskStatus = DiskStatus.VIRTUAL
        return

    packName = entry.name
    if _is_unsafe_or_empty_path(entry.rawPath, packName):
        entry.diskStatus = DiskStatus.INVALID_PATH
        return

    # Resolve Custom Scenery relative entries against the parent folder of scenery_packs.ini.
    prefixMatch = CUSTOM_SCENERY_PREFIX_PATTERN.match(entry.rawPath.strip())
    if prefixMatch:
        relativeSubPath = prefixMatch.group(1).strip("/\\").replace("\\", "/")
        targetPath = customSceneryDir / relativeSubPath
    else:
        targetPath = Path(entry.rawPath.strip())

    try:
        entry.isSymlink = targetPath.is_symlink()
        if entry.isSymlink:
            try:
                entry.symlinkTarget = os.readlink(targetPath)
            except OSError:
                entry.symlinkTarget = None

        pathExists = targetPath.exists()
        if entry.isSymlink and not pathExists:
            if entry.isXpmeOrAutoortho:
                entry.diskStatus = DiskStatus.BROKEN_SYMLINK_OFFLINE
            else:
                entry.diskStatus = DiskStatus.BROKEN_SYMLINK
            return

        if not pathExists or not targetPath.is_dir():
            entry.diskStatus = DiskStatus.MISSING
            return

        entry.hasEarthNavData = (targetPath / "Earth nav data").is_dir()
        entry.hasLibraryTxt = (targetPath / "library.txt").is_file()
    except OSError:
        entry.diskStatus = DiskStatus.UNREADABLE
        return

    if entry.hasEarthNavData or entry.hasLibraryTxt:
        entry.diskStatus = DiskStatus.OK
    else:
        entry.diskStatus = DiskStatus.EMPTY


def classify_entry(entry: SceneryEntry, customSceneryDir: Path) -> None:
    """Inspect disk contents and assign category and simHeaven metadata to a SceneryEntry."""
    inspect_entry_disk(entry, customSceneryDir)
    packName = entry.name
    detectedCategory = classify_by_name(packName)

    # Fall back to disk contents when naming conventions do not match a specific category.
    if detectedCategory is None:
        if entry.diskStatus == DiskStatus.OK and entry.hasLibraryTxt and not entry.hasEarthNavData:
            detectedCategory = Category.LIBRARY
        elif entry.diskStatus == DiskStatus.EMPTY:
            detectedCategory = Category.NON_SCENERY
        else:
            detectedCategory = Category.CUSTOM_AIRPORT

    entry.category = detectedCategory
    if detectedCategory == Category.SIMHEAVEN:
        entry.continent, entry.layerNumber, entry.layerName = _parse_simheaven_layer(packName)
    else:
        entry.continent = None
        entry.layerNumber = None
        entry.layerName = None


# ---------------------------------------------------------------------------
# File I/O: loading, backing up, and atomic saving
# ---------------------------------------------------------------------------


def _is_valid_header(headerLines: list[str]) -> bool:
    """Validate that headerLines matches X-Plane's standard three-line scenery header."""
    nonEmptyHeader = [line.strip() for line in headerLines if line.strip()]
    return (
        len(nonEmptyHeader) == 3
        and nonEmptyHeader[0] in VALID_HEADER_MARKERS
        and "1000 Version" in nonEmptyHeader[1]
        and nonEmptyHeader[2] == "SCENERY"
    )


def load_scenery_file(iniPath: Path | str = DEFAULT_INI_PATH) -> SceneryFile:
    """Parse scenery_packs.ini and inspect referenced Custom Scenery folders.

    Robustly handles malformed headers, stray or typoed body lines, UTF-8 BOMs,
    invalid UTF-8 bytes, NUL bytes, Windows CRLF endings, and empty files without
    silently discarding diagnostics.

    Parameters:
        iniPath: Path to scenery_packs.ini.

    Returns:
        A populated SceneryFile instance with entries and any detected file anomalies.

    Raises:
        FileNotFoundError: If iniPath does not exist.
        IsADirectoryError: If iniPath points to a directory instead of a file.
        ValueError: If the file exceeds MAX_INI_FILE_BYTES.
        OSError: If the file cannot be read.
    """
    resolvedPath = Path(iniPath)
    if not resolvedPath.exists():
        raise FileNotFoundError(f"Scenery file not found: {resolvedPath}")
    if resolvedPath.is_dir():
        raise IsADirectoryError(f"Expected a file, but got a directory: {resolvedPath}")

    fileSizeBytes = resolvedPath.stat().st_size
    if fileSizeBytes > MAX_INI_FILE_BYTES:
        raise ValueError(
            f"File '{resolvedPath}' is too large ({fileSizeBytes:,} bytes; "
            f"limit is {MAX_INI_FILE_BYTES:,} bytes) to be a valid scenery_packs.ini."
        )

    rawBytes = resolvedPath.read_bytes()
    hasNullBytes = b"\x00" in rawBytes
    hasUtf8Bom = rawBytes.startswith(b"\xef\xbb\xbf")
    newline = "\r\n" if b"\r\n" in rawBytes else "\n"

    bytesToDecode = rawBytes[3:] if hasUtf8Bom else rawBytes
    hasEncodingErrors = False
    try:
        decodedText = bytesToDecode.decode("utf-8")
    except UnicodeDecodeError:
        decodedText = bytesToDecode.decode("utf-8", errors="replace")
        hasEncodingErrors = True

    allLines = decodedText.splitlines()

    # Locate the boundary between header lines and body lines.
    # Header ends either right after the 'SCENERY' marker line (plus trailing blank lines)
    # or immediately before the first SCENERY_PACK* line if the 'SCENERY' marker is absent.
    headerLines: list[str] = []
    malformedLines: list[MalformedLine] = []
    bodyStartIndex = 0

    sceneryMarkerIndex: int | None = None
    firstPackIndex: int | None = None
    for lineIndex, lineText in enumerate(allLines):
        strippedLine = lineText.strip()
        if strippedLine.startswith("SCENERY_PACK"):
            firstPackIndex = lineIndex
            break
        if strippedLine == "SCENERY" and sceneryMarkerIndex is None:
            sceneryMarkerIndex = lineIndex

    if sceneryMarkerIndex is not None:
        bodyStartIndex = sceneryMarkerIndex + 1
        # Keep any blank spacer lines right after SCENERY as part of the header.
        while bodyStartIndex < len(allLines) and not allLines[bodyStartIndex].strip():
            bodyStartIndex += 1
        headerLines = allLines[:bodyStartIndex]
    elif firstPackIndex is not None:
        headerLines = allLines[:firstPackIndex]
        bodyStartIndex = firstPackIndex
    else:
        # Neither 'SCENERY' nor any 'SCENERY_PACK' line was found in the entire file.
        # Preserve only leading header-like lines; flag remaining non-empty lines as malformed.
        bodyStartIndex = 0
        headerLines = []

    isHeaderValid = _is_valid_header(headerLines)

    entries: list[SceneryEntry] = []
    customSceneryDir = resolvedPath.parent
    for offset, lineText in enumerate(allLines[bodyStartIndex:]):
        sourceLineNumber = bodyStartIndex + offset + 1
        strippedLine = lineText.strip()
        if not strippedLine:
            continue

        if BARE_DIRECTIVE_PATTERN.match(strippedLine):
            malformedLines.append(
                MalformedLine(
                    lineNumber=sourceLineNumber,
                    rawLine=lineText,
                    reason="Directive is missing a scenery pack path.",
                )
            )
            continue

        lineMatch = SCENERY_LINE_PATTERN.match(strippedLine)
        if not lineMatch:
            malformedLines.append(
                MalformedLine(
                    lineNumber=sourceLineNumber,
                    rawLine=lineText,
                    reason="Unrecognized line (expected SCENERY_PACK or SCENERY_PACK_DISABLED).",
                )
            )
            continue

        directive, rawPath = lineMatch.group(1), lineMatch.group(2).strip()
        entry = SceneryEntry(
            rawPath=rawPath,
            enabled=(directive == "SCENERY_PACK"),
            sourceLineNumber=sourceLineNumber,
        )
        classify_entry(entry, customSceneryDir)
        entries.append(entry)

    # Provide a standard X-Plane header fallback when saving a file that lacked one.
    normalizedHeaderLines = (
        headerLines if headerLines and isHeaderValid else ["I", "1000 Version", "SCENERY", ""]
    )

    return SceneryFile(
        path=resolvedPath,
        headerLines=normalizedHeaderLines,
        entries=entries,
        newline=newline,
        isHeaderValid=isHeaderValid,
        malformedLines=malformedLines,
        hasEncodingErrors=hasEncodingErrors,
        hasNullBytes=hasNullBytes,
        hasUtf8Bom=hasUtf8Bom,
    )


def backup_scenery_file(iniPath: Path | str, now: datetime | None = None) -> Path:
    """Create a dated backup next to scenery_packs.ini without overwriting prior backups.

    Naming format:
        - First backup of the day: <stem>_bakYYYYMMDD<suffix>
        - Subsequent backups same day: <stem>_bakYYYYMMDD_HHMMSS<suffix>
        - Same-second collisions: <stem>_bakYYYYMMDD_HHMMSS_<counter><suffix>

    Parameters:
        iniPath: Source scenery_packs.ini file to back up.
        now: Optional datetime override (useful for deterministic testing).

    Returns:
        Path to the newly created backup file.
    """
    sourcePath = Path(iniPath)
    if not sourcePath.exists():
        raise FileNotFoundError(f"Cannot back up missing file: {sourcePath}")
    if sourcePath.is_dir():
        raise IsADirectoryError(f"Cannot back up a directory: {sourcePath}")

    timestamp = now or datetime.now()
    fileStem = sourcePath.stem
    fileSuffix = sourcePath.suffix or ".ini"
    dateTag = timestamp.strftime("%Y%m%d")
    backupPath = sourcePath.with_name(f"{fileStem}_bak{dateTag}{fileSuffix}")

    if backupPath.exists():
        fullTimestampTag = timestamp.strftime("%Y%m%d_%H%M%S")
        backupPath = sourcePath.with_name(f"{fileStem}_bak{fullTimestampTag}{fileSuffix}")
        collisionCounter = 1
        while backupPath.exists():
            backupPath = sourcePath.with_name(
                f"{fileStem}_bak{fullTimestampTag}_{collisionCounter}{fileSuffix}"
            )
            collisionCounter += 1

    shutil.copy2(sourcePath, backupPath)
    return backupPath


def _build_backup_pattern(iniPath: Path) -> re.Pattern[str]:
    """Build a strict anchored regex matching dated backup filenames for iniPath.

    Matches only filenames produced by backup_scenery_file:
        - <stem>_bakYYYYMMDD<suffix>
        - <stem>_bakYYYYMMDD_HHMMSS<suffix>
        - <stem>_bakYYYYMMDD_HHMMSS_<counter><suffix>
    """
    escapedStem = re.escape(iniPath.stem)
    escapedSuffix = re.escape(iniPath.suffix or ".ini")
    return re.compile(
        rf"^{escapedStem}_bak(?P<date>\d{{8}})(?:_(?P<time>\d{{6}})(?:_(?P<counter>\d+))?)?{escapedSuffix}$"
    )


def list_backup_files(iniPath: Path | str) -> list[BackupRevision]:
    """Discover all dated backup revisions next to iniPath, ordered newest-first.

    Only regular non-symlink files matching the dated backup naming scheme for
    iniPath are returned; the active INI file itself and unrelated files are
    always excluded.

    Parameters:
        iniPath: Path to the active scenery_packs.ini file.

    Returns:
        List of BackupRevision objects sorted from newest revision to oldest.
    """
    sourcePath = Path(iniPath)
    backupDir = sourcePath.parent
    if not backupDir.is_dir():
        return []

    backupPattern = _build_backup_pattern(sourcePath)
    revisionsWithKeys: list[tuple[tuple[int, int, int, int, int, str], BackupRevision]] = []

    try:
        directoryEntries = list(backupDir.iterdir())
    except OSError:
        return []

    for candidatePath in directoryEntries:
        if candidatePath.name == sourcePath.name:
            continue
        nameMatch = backupPattern.match(candidatePath.name)
        if not nameMatch:
            continue

        # Refuse symlinks and directories so backup tidying only touches regular backup files.
        try:
            if candidatePath.is_symlink() or not candidatePath.is_file():
                continue
            fileStats = candidatePath.stat()
        except OSError:
            continue

        datePart = nameMatch.group("date")
        timePart = nameMatch.group("time")
        counterPart = nameMatch.group("counter")

        try:
            if timePart is not None:
                parsedDate = datetime.strptime(f"{datePart}_{timePart}", "%Y%m%d_%H%M%S")
                hasTimeComponent = True
                timeInt = int(timePart)
            else:
                parsedDate = datetime.strptime(datePart, "%Y%m%d")
                hasTimeComponent = False
                timeInt = 0
        except ValueError:
            # Ignore filenames with invalid calendar dates or times (e.g. 20269999).
            continue

        collisionCounter = int(counterPart) if counterPart is not None else 0
        revision = BackupRevision(
            path=candidatePath,
            fileName=candidatePath.name,
            backupDate=parsedDate,
            hasTimeComponent=hasTimeComponent,
            collisionCounter=collisionCounter,
            modifiedTime=datetime.fromtimestamp(fileStats.st_mtime),
            sizeBytes=fileStats.st_size,
        )
        sortKey = (
            int(datePart),
            1 if hasTimeComponent else 0,
            timeInt,
            collisionCounter,
            fileStats.st_mtime_ns,
            candidatePath.name,
        )
        revisionsWithKeys.append((sortKey, revision))

    revisionsWithKeys.sort(key=lambda pair: pair[0], reverse=True)
    return [revision for _sortKey, revision in revisionsWithKeys]


def plan_backup_retention(
    backupRevisions: list[BackupRevision], keepLatest: int
) -> tuple[list[BackupRevision], list[BackupRevision]]:
    """Split a newest-first list of backup revisions into (revisionsToKeep, revisionsToDelete).

    Parameters:
        backupRevisions: Backup revisions ordered newest-first (as returned by list_backup_files).
        keepLatest: Non-negative number of newest revisions to retain.

    Returns:
        Tuple of (revisionsToKeep, revisionsToDelete).

    Raises:
        ValueError: If keepLatest is negative.
    """
    if keepLatest < 0:
        raise ValueError(f"keepLatest must be >= 0, got {keepLatest}.")
    if keepLatest == 0:
        return [], list(backupRevisions)
    return list(backupRevisions[:keepLatest]), list(backupRevisions[keepLatest:])


def delete_backup_files(
    iniPath: Path | str, pathsToDelete: Iterable[Path | str]
) -> BackupTidyResult:
    """Safely delete selected backup revisions belonging to iniPath.

    Every requested path is verified against the current list_backup_files(iniPath)
    inventory before unlinking. Any path that is not a valid dated backup for
    iniPath (including the active INI file, symlinks, directories, or files outside
    the Custom Scenery folder) is rejected and recorded in failedDeletions.

    Parameters:
        iniPath: Path to the active scenery_packs.ini file.
        pathsToDelete: Backup file paths selected for deletion.

    Returns:
        BackupTidyResult detailing deletedPaths, keptPaths, failedDeletions, and bytesFreed.
    """
    validBackups = list_backup_files(iniPath)
    validByResolvedPath: dict[Path, BackupRevision] = {
        revision.path.resolve(): revision for revision in validBackups
    }

    result = BackupTidyResult()
    deletedResolvedPaths: set[Path] = set()
    requestedResolvedPaths: set[Path] = set()

    for rawTarget in pathsToDelete:
        targetPath = Path(rawTarget)
        try:
            resolvedTarget = targetPath.resolve()
        except OSError as error:
            result.failedDeletions.append((targetPath, f"Invalid path: {error}"))
            continue

        # Deduplicate repeated requests for the same path.
        if resolvedTarget in requestedResolvedPaths:
            continue
        requestedResolvedPaths.add(resolvedTarget)

        matchingRevision = validByResolvedPath.get(resolvedTarget)
        if matchingRevision is None:
            result.failedDeletions.append(
                (targetPath, "Refused: path is not a valid dated backup of the target INI file.")
            )
            continue

        try:
            matchingRevision.path.unlink()
        except OSError as error:
            result.failedDeletions.append((matchingRevision.path, str(error)))
            continue

        deletedResolvedPaths.add(resolvedTarget)
        result.deletedPaths.append(matchingRevision.path)
        result.bytesFreed += matchingRevision.sizeBytes

    result.keptPaths = [
        revision.path
        for revision in validBackups
        if revision.path.resolve() not in deletedResolvedPaths
    ]
    return result


def format_size_human(sizeBytes: int) -> str:
    """Format a byte count into a compact human-readable string (B, KB, MB, GB)."""
    if sizeBytes < 1024:
        return f"{sizeBytes} B"
    scaledValue = float(sizeBytes)
    for unitLabel in ("KB", "MB", "GB"):
        scaledValue /= 1024.0
        if scaledValue < 1024.0 or unitLabel == "GB":
            return f"{scaledValue:.1f} {unitLabel}"
    return f"{sizeBytes} B"


def format_backups_report(iniPath: Path | str, backupRevisions: list[BackupRevision]) -> str:
    """Format a numbered human-readable listing of backup revisions for CLI display."""
    targetPath = Path(iniPath)
    if not backupRevisions:
        return f"No dated backups found for {targetPath}."

    totalBytes = sum(revision.sizeBytes for revision in backupRevisions)
    outputLines = [
        f"Backups for: {targetPath}",
        f"Found {len(backupRevisions)} revision(s) ({format_size_human(totalBytes)} total), newest first:",
        "",
    ]
    for revIndex, revision in enumerate(backupRevisions, start=1):
        outputLines.append(
            f"  [{revIndex:>2}] {revision.fileName}  |  {revision.displayTimestamp}  |  "
            f"{format_size_human(revision.sizeBytes)}"
        )
    return "\n".join(outputLines)


def save_scenery_file(
    sceneryFile: SceneryFile,
    createBackup: bool = True,
    now: datetime | None = None,
) -> Path | None:
    """Atomically write scenery_packs.ini to disk, optionally creating a dated backup first.

    Writes to a temporary file in the same directory and replaces the target atomically
    so a crash or I/O error never truncates scenery_packs.ini. Preserves existing file
    permissions when overwriting an existing file.

    Parameters:
        sceneryFile: Parsed and potentially modified SceneryFile to serialize.
        createBackup: When True, create a dated backup before overwriting an existing file.
        now: Optional datetime override passed to backup_scenery_file.

    Returns:
        Path to the created backup file, or None if no backup was created.
    """
    backupPath: Path | None = None
    existingMode: int | None = None

    if sceneryFile.path.exists():
        if sceneryFile.path.is_dir():
            raise IsADirectoryError(f"Cannot save over a directory: {sceneryFile.path}")
        existingMode = sceneryFile.path.stat().st_mode
        if createBackup:
            backupPath = backup_scenery_file(sceneryFile.path, now=now)

    headerLines = list(sceneryFile.headerLines)
    if not headerLines:
        headerLines = ["I", "1000 Version", "SCENERY", ""]
    # Ensure a blank line separates the header from the first SCENERY_PACK line.
    if headerLines[-1].strip() != "":
        headerLines.append("")

    bodyLines = [entry.to_ini_line() for entry in sceneryFile.entries]
    serializedContent = sceneryFile.newline.join(headerLines + bodyLines) + sceneryFile.newline

    tempFileDescriptor, tempFilePath = tempfile.mkstemp(
        prefix=".scenery_packs_",
        suffix=".tmp",
        dir=str(sceneryFile.path.parent),
    )
    try:
        with os.fdopen(tempFileDescriptor, "wb") as tempFile:
            tempFile.write(serializedContent.encode("utf-8"))
        if existingMode is not None:
            try:
                os.chmod(tempFilePath, existingMode)
            except OSError:
                pass
        os.replace(tempFilePath, sceneryFile.path)
    except Exception:
        if os.path.exists(tempFilePath):
            os.unlink(tempFilePath)
        raise

    return backupPath


# ---------------------------------------------------------------------------
# Sorting and folder discovery
# ---------------------------------------------------------------------------


def _sort_key(entry: SceneryEntry) -> tuple[int, str, int, str]:
    """Compute a consistent, type-safe sort key for X-Plane 12 scenery load order.

    Sort priority:
        1. Category tier (airports -> landmarks -> global -> simHeaven -> libs -> overlays -> ortho)
        2. simHeaven continent name (alphabetical, empty string for non-simHeaven packs)
        3. simHeaven numeric layer (01..13, 0 for non-simHeaven packs)
        4. Pack display name (case-insensitive alphabetical tie-breaker)
    """
    entryCategory = entry.category
    lowerName = entry.name.lower()
    if entryCategory == Category.SIMHEAVEN:
        continentKey = (entry.continent or "zzz").lower()
        layerSortValue = entry.layerNumber if entry.layerNumber is not None else 999
        return (entryCategory.tier, continentKey, layerSortValue, lowerName)
    return (entryCategory.tier, "", 0, lowerName)


def sort_entries(entries: Iterable[SceneryEntry]) -> list[SceneryEntry]:
    """Return a new list of entries sorted by X-Plane 12, simHeaven, XPME, and AutoOrtho rules.

    All entries (including dividers and disabled packs) are preserved so nothing is
    silently deleted during sorting.
    """
    return sorted(entries, key=_sort_key)


def add_unlisted_folder(
    sceneryFile: SceneryFile, folderName: str, enabled: bool = True
) -> SceneryEntry:
    """Create a classified SceneryEntry for a Custom Scenery folder and append it to sceneryFile.

    Parameters:
        sceneryFile: Target SceneryFile to update in place.
        folderName: Name of the subfolder/symlink inside Custom Scenery.
        enabled: Whether the new entry starts enabled (SCENERY_PACK) or disabled.

    Returns:
        The newly created and classified SceneryEntry.
    """
    cleanedFolderName = folderName.strip().strip("/\\")
    entry = SceneryEntry(rawPath=f"Custom Scenery/{cleanedFolderName}/", enabled=enabled)
    classify_entry(entry, sceneryFile.customSceneryDir)
    sceneryFile.entries.append(entry)
    return entry


def find_unlisted_folders(sceneryFile: SceneryFile) -> list[str]:
    """Return folder/symlink names in Custom Scenery/ that are not listed in scenery_packs.ini.

    Hidden entries (starting with '.') are ignored. Returns an empty list if the
    directory does not exist or cannot be read.
    """
    customSceneryDir = sceneryFile.customSceneryDir
    if not customSceneryDir.is_dir():
        return []

    listedLowerNames = {
        entry.name.lower() for entry in sceneryFile.entries if entry.isLocalCustomScenery
    }
    unlistedFolders: list[str] = []

    try:
        children = sorted(customSceneryDir.iterdir(), key=lambda childPath: childPath.name.lower())
    except OSError:
        return []

    for childPath in children:
        if childPath.name.startswith("."):
            continue
        if childPath.name.lower() in listedLowerNames:
            continue
        try:
            if childPath.is_dir() or childPath.is_symlink():
                unlistedFolders.append(childPath.name)
        except OSError:
            continue

    return unlistedFolders


# ---------------------------------------------------------------------------
# Validation engine and CLI report formatter
# ---------------------------------------------------------------------------


def _add_issue(report: CheckReport, issue: Issue) -> None:
    """Append an Issue to report and index it under report.issuesByEntryIndex when applicable."""
    report.issues.append(issue)
    if issue.entryIndex is not None:
        report.issuesByEntryIndex.setdefault(issue.entryIndex, []).append(issue)


def format_xp12_libs_hint(
    simHeavenLibraryDir: Path, platformName: str | None = None
) -> str:
    """Build an OS-aware remediation hint for a missing simHeaven XP12_libs link.

    Inspects simHeavenLibraryDir for actual Windows (.bat) or Linux/macOS (.sh)
    link scripts when present, and mentions both platforms so cross-platform users
    always see the right script to run.

    Parameters:
        simHeavenLibraryDir: Path to the simHeaven_X-WORLD-Pro_Library directory.
        platformName: Optional sys.platform override for testing.

    Returns:
        Human-readable instruction sentence tailored to the active operating system.
    """
    activePlatform = platformName or sys.platform
    detectedWindowsScript: str | None = None
    detectedUnixScript: str | None = None

    try:
        childNames = sorted(child.name for child in simHeavenLibraryDir.iterdir())
    except OSError:
        childNames = []

    for childName in childNames:
        lowerChild = childName.lower()
        if lowerChild.endswith(".bat") and detectedWindowsScript is None:
            detectedWindowsScript = childName
        elif lowerChild.endswith(".sh") and detectedUnixScript is None:
            detectedUnixScript = childName

    windowsScriptLabel = detectedWindowsScript or "set_link_WIN.bat (or install_XWP_Win.bat)"
    unixScriptLabel = detectedUnixScript or "install_XWP_Linux_Mac.sh"

    if activePlatform.startswith("win"):
        return (
            f"Run {windowsScriptLabel} inside that folder "
            f"(or {unixScriptLabel} on Linux/macOS)."
        )
    return (
        f"Run {unixScriptLabel} inside that folder "
        f"(or {windowsScriptLabel} on Windows)."
    )


def check_scenery_file(
    sceneryFile: SceneryFile, platformName: str | None = None
) -> CheckReport:
    """Run file integrity, ordering, dependency, disk, and conflict checks on a SceneryFile.

    Checks performed:
        1. File encoding, NUL bytes, UTF-8 BOM, header validity, and malformed lines
        2. Duplicate entries (case-insensitive)
        3. Presence and enabled status of *GLOBAL_AIRPORTS*
        4. Per-entry path validity, disk existence, symlink status, and readability
        5. Relative ordering against *GLOBAL_AIRPORTS*
        6. simHeaven 00-disable placement above all other simHeaven packs
        7. simHeaven internal layer sequence (01 -> 13) per continent
        8. Overlay ordering relative to simHeaven
        9. Ortho/Mesh ordering relative to overlays and simHeaven
       10. Dual simHeaven Europe 01-bridges mesh variant conflict
       11. simHeaven_X-WORLD-Pro_Library XP12_libs link verification
       12. Unlisted folders/symlinks present in Custom Scenery/
    """
    report = CheckReport()
    entries = sceneryFile.entries

    # 1a. Binary content, encoding, and BOM checks.
    if sceneryFile.hasNullBytes:
        _add_issue(
            report,
            Issue(
                Severity.ERROR,
                "binary_file_content",
                "File contains NUL bytes and may be binary or corrupted.",
            ),
        )
    if sceneryFile.hasEncodingErrors:
        _add_issue(
            report,
            Issue(
                Severity.WARNING,
                "invalid_utf8_encoding",
                "File contained invalid UTF-8 byte sequences that were replaced during reading.",
            ),
        )
    if sceneryFile.hasUtf8Bom:
        _add_issue(
            report,
            Issue(
                Severity.INFO,
                "utf8_bom_detected",
                "File starts with a UTF-8 BOM; saving will rewrite it as plain UTF-8.",
            ),
        )

    # 1b. Header validation.
    if not sceneryFile.isHeaderValid:
        _add_issue(
            report,
            Issue(
                Severity.ERROR,
                "invalid_header",
                "Header should start with 'I' (or 'A'), '1000 Version', and 'SCENERY'.",
            ),
        )

    # 1c. Malformed or unrecognized lines captured during parsing.
    for malformed in sceneryFile.malformedLines:
        previewText = malformed.rawLine.strip()
        if len(previewText) > 80:
            previewText = f"{previewText[:77]}..."
        _add_issue(
            report,
            Issue(
                Severity.WARNING,
                "malformed_line",
                f"Line {malformed.lineNumber}: {malformed.reason} Content: '{previewText}'",
                sourceLineNumber=malformed.lineNumber,
            ),
        )

    # 2. Duplicate entries (case-insensitive).
    seenByLowerName: dict[str, int] = {}
    for entryIndex, entry in enumerate(entries):
        lowerName = entry.name.lower()
        if not lowerName:
            continue
        if lowerName in seenByLowerName:
            firstIndex = seenByLowerName[lowerName]
            _add_issue(
                report,
                Issue(
                    Severity.WARNING,
                    "duplicate_entry",
                    f"Duplicate entry '{entry.name}' (already at #{firstIndex + 1}).",
                    entryName=entry.name,
                    entryIndex=entryIndex,
                    sourceLineNumber=entry.sourceLineNumber,
                ),
            )
        else:
            seenByLowerName[lowerName] = entryIndex

    # 3. Locate *GLOBAL_AIRPORTS*.
    globalAirportsIndices = [
        index for index, entry in enumerate(entries) if entry.category == Category.GLOBAL_AIRPORTS
    ]
    globalAirportsIndex: int | None = globalAirportsIndices[0] if globalAirportsIndices else None
    if globalAirportsIndex is None:
        _add_issue(
            report,
            Issue(
                Severity.ERROR,
                "missing_global_airports",
                "Missing 'SCENERY_PACK *GLOBAL_AIRPORTS*' entry.",
            ),
        )
    elif not entries[globalAirportsIndex].enabled:
        _add_issue(
            report,
            Issue(
                Severity.WARNING,
                "disabled_global_airports",
                "'*GLOBAL_AIRPORTS*' is disabled; default airports will not load.",
                entryName=GLOBAL_AIRPORTS_TOKEN,
                entryIndex=globalAirportsIndex,
                sourceLineNumber=entries[globalAirportsIndex].sourceLineNumber,
            ),
        )

    # Pre-compute reference indices for relative ordering checks.
    enabledSimHeavenIndices = [
        index
        for index, entry in enumerate(entries)
        if entry.category == Category.SIMHEAVEN and entry.enabled
    ]
    firstSimHeavenIndex = enabledSimHeavenIndices[0] if enabledSimHeavenIndices else None
    lastSimHeavenIndex = enabledSimHeavenIndices[-1] if enabledSimHeavenIndices else None

    enabledOverlayIndices = [
        index
        for index, entry in enumerate(entries)
        if entry.category == Category.OVERLAY and entry.enabled
    ]
    firstOverlayIndex = enabledOverlayIndices[0] if enabledOverlayIndices else None

    # Track the highest simHeaven layer seen so far for each continent (lowercase key).
    lastLayerByContinent: dict[str, tuple[int, str, int]] = {}

    for entryIndex, entry in enumerate(entries):
        if entry.category == Category.DIVIDER:
            continue

        # 4. Path validity, disk existence, symlink, and folder-content checks.
        if entry.diskStatus == DiskStatus.INVALID_PATH:
            _add_issue(
                report,
                Issue(
                    Severity.ERROR,
                    "invalid_entry_path",
                    f"Entry has an invalid or unsafe path: '{entry.rawPath}'.",
                    entryName=entry.name or entry.rawPath,
                    entryIndex=entryIndex,
                    sourceLineNumber=entry.sourceLineNumber,
                ),
            )
            continue
        if entry.diskStatus == DiskStatus.UNREADABLE:
            _add_issue(
                report,
                Issue(
                    Severity.ERROR,
                    "unreadable_on_disk",
                    f"'{entry.name}' could not be read due to filesystem permissions or an OS error.",
                    entryName=entry.name,
                    entryIndex=entryIndex,
                    sourceLineNumber=entry.sourceLineNumber,
                ),
            )
        elif entry.diskStatus == DiskStatus.MISSING:
            _add_issue(
                report,
                Issue(
                    Severity.ERROR,
                    "missing_on_disk",
                    f"'{entry.name}' does not exist on disk.",
                    entryName=entry.name,
                    entryIndex=entryIndex,
                    sourceLineNumber=entry.sourceLineNumber,
                ),
            )
        elif entry.diskStatus == DiskStatus.BROKEN_SYMLINK:
            _add_issue(
                report,
                Issue(
                    Severity.WARNING,
                    "broken_symlink",
                    f"'{entry.name}' is a broken symlink (-> {entry.symlinkTarget or '?'}).",
                    entryName=entry.name,
                    entryIndex=entryIndex,
                    sourceLineNumber=entry.sourceLineNumber,
                ),
            )
        elif entry.diskStatus == DiskStatus.BROKEN_SYMLINK_OFFLINE:
            _add_issue(
                report,
                Issue(
                    Severity.INFO,
                    "offline_symlink",
                    f"'{entry.name}' symlink target is currently unmounted/empty "
                    f"(expected while XPMapEnhancement/AutoOrtho is stopped).",
                    entryName=entry.name,
                    entryIndex=entryIndex,
                    sourceLineNumber=entry.sourceLineNumber,
                ),
            )
        elif entry.diskStatus == DiskStatus.EMPTY and entry.category == Category.NON_SCENERY:
            issueSeverity = Severity.WARNING if entry.enabled else Severity.INFO
            _add_issue(
                report,
                Issue(
                    issueSeverity,
                    "non_scenery_folder",
                    f"'{entry.name}' has no 'Earth nav data' or 'library.txt' "
                    f"(docs/add-ons or non-scenery folder — consider disabling or moving out).",
                    entryName=entry.name,
                    entryIndex=entryIndex,
                    sourceLineNumber=entry.sourceLineNumber,
                ),
            )
        elif entry.diskStatus == DiskStatus.EMPTY and entry.category == Category.SIMHEAVEN:
            _add_issue(
                report,
                Issue(
                    Severity.INFO,
                    "empty_simheaven",
                    f"'{entry.name}' is currently an empty placeholder folder.",
                    entryName=entry.name,
                    entryIndex=entryIndex,
                    sourceLineNumber=entry.sourceLineNumber,
                ),
            )

        # 5. Relative ordering checks against *GLOBAL_AIRPORTS*.
        if globalAirportsIndex is not None:
            if entry.category in (Category.CUSTOM_AIRPORT, Category.XP_AIRPORT, Category.XP_LANDMARK):
                if entryIndex > globalAirportsIndex:
                    issueSeverity = Severity.ERROR if entry.enabled else Severity.INFO
                    _add_issue(
                        report,
                        Issue(
                            issueSeverity,
                            "airport_or_landmark_below_global",
                            f"'{entry.name}' ({entry.category.label}) is below '*GLOBAL_AIRPORTS*' "
                            f"and should be above it.",
                            entryName=entry.name,
                            entryIndex=entryIndex,
                            sourceLineNumber=entry.sourceLineNumber,
                        ),
                    )
            elif entry.category in (Category.SIMHEAVEN, Category.SIMHEAVEN_DISABLE):
                if entryIndex < globalAirportsIndex:
                    if entry.diskStatus == DiskStatus.EMPTY:
                        issueSeverity = Severity.WARNING
                    else:
                        issueSeverity = Severity.ERROR if entry.enabled else Severity.INFO
                    _add_issue(
                        report,
                        Issue(
                            issueSeverity,
                            "simheaven_above_global",
                            f"'{entry.name}' is above '*GLOBAL_AIRPORTS*'; simHeaven packs belong below it.",
                            entryName=entry.name,
                            entryIndex=entryIndex,
                            sourceLineNumber=entry.sourceLineNumber,
                        ),
                    )
            elif entry.category == Category.ORTHO_MESH:
                if entryIndex < globalAirportsIndex:
                    issueSeverity = Severity.ERROR if entry.enabled else Severity.INFO
                    _add_issue(
                        report,
                        Issue(
                            issueSeverity,
                            "ortho_above_global",
                            f"'{entry.name}' ({entry.category.label}) is above '*GLOBAL_AIRPORTS*'; "
                            f"mesh/ortho packs will hide airports and overlays.",
                            entryName=entry.name,
                            entryIndex=entryIndex,
                            sourceLineNumber=entry.sourceLineNumber,
                        ),
                    )
            elif entry.category == Category.OVERLAY:
                if entryIndex < globalAirportsIndex:
                    issueSeverity = Severity.ERROR if entry.enabled else Severity.INFO
                    _add_issue(
                        report,
                        Issue(
                            issueSeverity,
                            "overlay_above_global",
                            f"'{entry.name}' ({entry.category.label}) is above '*GLOBAL_AIRPORTS*'.",
                            entryName=entry.name,
                            entryIndex=entryIndex,
                            sourceLineNumber=entry.sourceLineNumber,
                        ),
                    )

        # 6. simHeaven 00-disable must appear above all other simHeaven packs.
        if entry.category == Category.SIMHEAVEN_DISABLE and entry.enabled:
            if firstSimHeavenIndex is not None and entryIndex > firstSimHeavenIndex:
                _add_issue(
                    report,
                    Issue(
                        Severity.ERROR,
                        "simheaven_disable_order",
                        f"'{entry.name}' must be above all other simHeaven packs to take effect.",
                        entryName=entry.name,
                        entryIndex=entryIndex,
                        sourceLineNumber=entry.sourceLineNumber,
                    ),
                )

        # 7. simHeaven internal layer ordering (01 -> 13) within the same continent.
        if entry.category == Category.SIMHEAVEN and entry.continent and entry.layerNumber is not None:
            continentKey = entry.continent.lower()
            previousLayerInfo = lastLayerByContinent.get(continentKey)
            if previousLayerInfo is not None and entry.layerNumber < previousLayerInfo[0]:
                _add_issue(
                    report,
                    Issue(
                        Severity.WARNING,
                        "simheaven_layer_order",
                        f"'{entry.name}' (layer {entry.layerNumber:02d}) is below '{previousLayerInfo[1]}' "
                        f"(layer {previousLayerInfo[0]:02d}); layers should run 01 -> 13.",
                        entryName=entry.name,
                        entryIndex=entryIndex,
                        sourceLineNumber=entry.sourceLineNumber,
                    ),
                )
            else:
                lastLayerByContinent[continentKey] = (entry.layerNumber, entry.name, entryIndex)

        # 8. Overlay ordering relative to simHeaven packs.
        if entry.category == Category.OVERLAY and entry.enabled:
            if lastSimHeavenIndex is not None and entryIndex < lastSimHeavenIndex:
                _add_issue(
                    report,
                    Issue(
                        Severity.WARNING,
                        "overlay_above_simheaven",
                        f"'{entry.name}' is above simHeaven packs; place overlays below simHeaven "
                        f"and above ortho/mesh packs.",
                        entryName=entry.name,
                        entryIndex=entryIndex,
                        sourceLineNumber=entry.sourceLineNumber,
                    ),
                )

        # 9. Ortho/Mesh ordering relative to overlays and simHeaven packs.
        if entry.category == Category.ORTHO_MESH and entry.enabled:
            if firstOverlayIndex is not None and entryIndex < firstOverlayIndex:
                _add_issue(
                    report,
                    Issue(
                        Severity.ERROR,
                        "ortho_above_overlay",
                        f"'{entry.name}' is above overlay packs and will block them from rendering.",
                        entryName=entry.name,
                        entryIndex=entryIndex,
                        sourceLineNumber=entry.sourceLineNumber,
                    ),
                )
            elif lastSimHeavenIndex is not None and entryIndex < lastSimHeavenIndex:
                _add_issue(
                    report,
                    Issue(
                        Severity.ERROR,
                        "ortho_above_simheaven",
                        f"'{entry.name}' is above simHeaven packs and will block them from rendering.",
                        entryName=entry.name,
                        entryIndex=entryIndex,
                        sourceLineNumber=entry.sourceLineNumber,
                    ),
                )

    # 10. Dual simHeaven Europe 01-bridges mesh variant conflict check.
    ortho4xpBridgeEntries = [
        (index, entry)
        for index, entry in enumerate(entries)
        if entry.name.lower() == EUROPE_BRIDGE_O4XP.lower() and entry.enabled
    ]
    xp12BridgeEntries = [
        (index, entry)
        for index, entry in enumerate(entries)
        if entry.name.lower() == EUROPE_BRIDGE_XP12.lower() and entry.enabled
    ]
    if ortho4xpBridgeEntries and xp12BridgeEntries:
        for bridgeIndex, bridgeEntry in (ortho4xpBridgeEntries[0], xp12BridgeEntries[0]):
            _add_issue(
                report,
                Issue(
                    Severity.WARNING,
                    "dual_europe_bridges",
                    "Both Europe bridge mesh variants (O4XP-Mesh and XP12-Mesh) are enabled. "
                    "Disable the one that does not match your Europe terrain mesh.",
                    entryName=bridgeEntry.name,
                    entryIndex=bridgeIndex,
                    sourceLineNumber=bridgeEntry.sourceLineNumber,
                ),
            )

    # 11. simHeaven_X-WORLD-Pro_Library XP12_libs symlink check.
    simHeavenLibraryDir = sceneryFile.customSceneryDir / SIMHEAVEN_LIBRARY_NAME
    try:
        hasLibraryDir = simHeavenLibraryDir.is_dir()
    except OSError:
        hasLibraryDir = False

    if hasLibraryDir:
        xp12LibsPath = simHeavenLibraryDir / "XP12_libs"
        try:
            xp12LibsExists = xp12LibsPath.exists()
        except OSError:
            xp12LibsExists = False

        if not xp12LibsExists:
            simHeavenLibraryIndex = next(
                (
                    index
                    for index, entry in enumerate(entries)
                    if entry.name.lower() == SIMHEAVEN_LIBRARY_NAME.lower()
                ),
                None,
            )
            isLibraryDisabled = (
                simHeavenLibraryIndex is not None and not entries[simHeavenLibraryIndex].enabled
            )
            issueSeverity = Severity.INFO if isLibraryDisabled else Severity.ERROR
            xp12LibsHint = format_xp12_libs_hint(simHeavenLibraryDir, platformName=platformName)
            _add_issue(
                report,
                Issue(
                    issueSeverity,
                    "missing_xp12_libs",
                    f"{SIMHEAVEN_LIBRARY_NAME} is missing a valid 'XP12_libs' link. "
                    f"{xp12LibsHint}",
                    entryName=SIMHEAVEN_LIBRARY_NAME,
                    entryIndex=simHeavenLibraryIndex,
                ),
            )

    # 12. Unlisted folders/symlinks in Custom Scenery/ not yet in scenery_packs.ini.
    report.unlistedFolders = find_unlisted_folders(sceneryFile)
    if report.unlistedFolders:
        _add_issue(
            report,
            Issue(
                Severity.INFO,
                "unlisted_folders",
                f"{len(report.unlistedFolders)} folder(s)/symlink(s) in Custom Scenery are not listed "
                f"in scenery_packs.ini: {', '.join(report.unlistedFolders)}",
            ),
        )

    return report


def format_report_text(sceneryFile: SceneryFile, report: CheckReport) -> str:
    """Format a human-readable CLI summary of a SceneryFile validation CheckReport.

    Parameters:
        sceneryFile: The checked SceneryFile.
        report: Validation CheckReport produced by check_scenery_file.

    Returns:
        Multi-line formatted report string grouped by severity.
    """
    enabledCount = sum(1 for entry in sceneryFile.entries if entry.enabled)
    disabledCount = len(sceneryFile.entries) - enabledCount

    outputLines = [
        f"File: {sceneryFile.path}",
        f"Entries: {len(sceneryFile.entries)} ({enabledCount} enabled, {disabledCount} disabled)",
        f"Issues: {report.errorCount} error(s), {report.warningCount} warning(s), {report.infoCount} info",
        "",
    ]
    if not report.issues:
        outputLines.append("All checks passed — scenery_packs.ini looks great!")
        return "\n".join(outputLines)

    for severityLevel in (Severity.ERROR, Severity.WARNING, Severity.INFO):
        groupedIssues = [issue for issue in report.issues if issue.severity == severityLevel]
        if not groupedIssues:
            continue
        outputLines.append(f"[{severityLevel.value.upper()}] ({len(groupedIssues)})")
        for issue in groupedIssues:
            locationSuffix = f" (#{issue.entryIndex + 1})" if issue.entryIndex is not None else ""
            outputLines.append(f"  - {issue.message}{locationSuffix}")
        outputLines.append("")

    return "\n".join(outputLines).rstrip()
