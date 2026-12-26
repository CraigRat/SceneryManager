# X-Plane 12 Scenery Manager

Python/Tkinter desktop tool (and CLI checker) to inspect, back up, reorder, and enable/disable entries in X-Plane 12's `scenery_packs.ini`.

Supports:
- Custom & Aerosoft/Orbx airports
- Laminar `X-Plane Airports - *` and `X-Plane Landmarks - *`
- `*GLOBAL_AIRPORTS*`
- `simHeaven_X-WORLD-Pro_*` (layers `01`–`13`, `00-disable`, `Library` + `XP12_libs` link check, `Add-ons` detection, dual Europe `01-bridges` conflict check)
- **XPMapEnhancement** (`XPME_Overlays`, `XPME_*`, offline FUSE symlink awareness)
- **AutoOrtho** (`yAutoOrtho_Overlays`, `z_autoortho`, `z_ao_*`, offline FUSE symlink awareness)
- Ortho4XP / custom meshes & third-party libraries

## Requirements

- Python 3.10+ with Tkinter (`python3-tk`) — no third-party packages required.

## Usage

### Launch the GUI
```bash
python3 main.py
```

Or specify a different file path:
```bash
python3 main.py "/path/to/Custom Scenery/scenery_packs.ini"
```

### CLI Check Only
```bash
python3 main.py --check
```

### Create a Dated Backup and Check
```bash
python3 main.py --backup --check
```

## Backups

Backups are saved next to `scenery_packs.ini` using the format `scenery_packs_bakYYYYMMDD.ini`. If a backup already exists for today, a timestamp (`_HHMMSS`) is appended so previous backups are never overwritten. Saving from the GUI always creates a backup automatically.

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
