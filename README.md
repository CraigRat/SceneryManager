# X-Plane 12 Scenery Manager

> **Disclosure:** This project was developed with AI assistance.

Python/Tkinter desktop tool (and CLI checker) to inspect, validate, back up, reorder, and enable/disable entries in X-Plane 12's `scenery_packs.ini`.

## Supported Scenery & Checks

- Custom & Aerosoft/Orbx airports
- Laminar `X-Plane Airports - *` and `X-Plane Landmarks - *`
- `*GLOBAL_AIRPORTS*`
- `simHeaven_X-WORLD-Pro_*` (layers `01`–`13`, `00-disable`, `Library` + `XP12_libs` link check, `Add-ons` detection, dual Europe `01-bridges` conflict check)
- **XPMapEnhancement** (`XPME_Overlays`, `XPME_*`, offline FUSE symlink awareness)
- **AutoOrtho** (`yAutoOrtho_Overlays`, `z_autoortho`, `z_ao_*`, offline FUSE symlink awareness)
- Ortho4XP / custom meshes & third-party libraries
- **File & path robustness checks**:
  - Validates X-Plane header (`I`/`A`, `1000 Version`, `SCENERY`) and detects UTF-8 BOMs (stripped cleanly on save)
  - Flags unrecognized/malformed lines, bare directives, invalid UTF-8 bytes, and binary NUL bytes instead of silently dropping them
  - Detects duplicate entries, missing/unreadable folders, broken or circular symlinks, Windows-style backslash paths, and empty or unsafe (`..`) paths
  - Discovers unlisted folders/symlinks in `Custom Scenery/` so they can be added from the UI

## Requirements

- Python 3.10+ with Tkinter (`python3-tk`) — no third-party packages required (only `pytest` for running unit tests).

## Usage

### Launch the GUI
```bash
./launch_ui.sh
```

Or run directly with Python:
```bash
python3 main.py
```

Or specify a different file path:
```bash
./launch_ui.sh "/path/to/Custom Scenery/scenery_packs.ini"
```

On startup, the app resolves `scenery_packs.ini` in this order:
1. Explicit CLI path argument (if provided)
2. Last used path remembered in `scenery_manager_config.json` (excluded from git)
3. Auto-detected X-Plane 12 installation (via X-Plane's `x-plane_install_12.txt` and common standalone/Steam paths on Linux, macOS, and Windows)
4. Interactive file-picker prompt in the GUI if not found automatically

### Print Version
```bash
python3 main.py --version
```

### CLI Check Only
```bash
python3 main.py --check
```

### Create a Dated Backup and Check
```bash
python3 main.py --backup --check
```

### List or Tidy Backed-Up `.ini` Revisions (CLI)
```bash
# List all dated backups newest-first with revision numbers
python3 main.py --tidy-backups

# Preview keeping only the 5 newest backups (no files deleted)
python3 main.py --keep-revs 5 --dry-run

# Keep the 5 newest backups and delete older ones
python3 main.py --keep-revs 5

# Delete specific revisions by revision number (1 = newest) or filename
python3 main.py --delete-rev 3,4
python3 main.py --delete-rev scenery_packs_bak20261226.ini
```

### CLI Exit Codes
- `0` — Success / validation completed with no errors
- `1` — Validation completed with one or more `ERROR`-level issues
- `2` — File error (missing path, directory, unreadable/oversized file) or GUI launch failure

## Backups & Safe Saving

Backups are saved next to `scenery_packs.ini` using the format `scenery_packs_bakYYYYMMDD.ini`. If a backup already exists for today, a timestamp (`_HHMMSS`, plus a numeric suffix on same-second collisions) is appended so previous backups are never overwritten. Saving from the GUI always creates a backup automatically and writes atomically via a temporary file while preserving line endings and file permissions.

Use **Tidy Backups...** in the GUI (or `--tidy-backups` / `--keep-revs` / `--delete-rev` on the CLI) to inspect existing dated backup revisions, mark individual revisions to keep or delete, or quickly keep only the latest `N` revisions. Only verified dated backup files for the active `.ini` are ever deleted—the live `scenery_packs.ini` and unrelated files are always protected.

## Keyboard Shortcuts

- **Double-click / `Space`**: Toggle Enable / Disable
- **`Alt+Up` / `Alt+Down`**: Move selected pack(s) up / down
- **`Ctrl+Z`**: Undo last change
- **`Ctrl+S`**: Save (with automatic dated backup)
- **`Ctrl+R`**: Reload from disk

## Running Tests

```bash
pytest
```

## License

Licensed under the **GNU General Public License v3.0 (GPL-3.0)**. See [LICENSE](LICENSE) for full terms.
