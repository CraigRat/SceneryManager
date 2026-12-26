"""Tkinter desktop UI for inspecting, reordering, toggling, and backing up scenery_packs.ini."""

from __future__ import annotations

import copy
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from scenery_core import (
    APP_VERSION,
    BackupRevision,
    BackupTidyResult,
    Category,
    CheckReport,
    DiskStatus,
    SceneryEntry,
    SceneryFile,
    Severity,
    add_unlisted_folder,
    backup_scenery_file,
    check_scenery_file,
    classify_by_name,
    delete_backup_files,
    format_size_human,
    list_backup_files,
    load_scenery_file,
    plan_backup_retention,
    resolve_initial_ini_path,
    save_ini_path_config,
    save_scenery_file,
    sort_entries,
)

# ---------------------------------------------------------------------------
# UI configuration options and theme palette
# ---------------------------------------------------------------------------

# Special category filter dropdown options shown above individual Category labels.
CATEGORY_FILTER_ALL = "All Categories"  # Show every scenery entry regardless of category
CATEGORY_FILTER_ISSUES = "Issues Only"  # Show only entries that have one or more validation issues
CATEGORY_FILTER_SIMHEAVEN_GROUP = "simHeaven (All)"  # Show both simHeaven layers and 00-disable packs

# Radio button filter options in the bottom Validation Issues tab.
SEVERITY_FILTER_OPTIONS = ("All", "Error", "Warning", "Info")

# Maximum number of in-memory undo snapshots retained during an editing session.
MAX_UNDO_HISTORY = 50

# Default number of newest backup revisions prefilled in the Tidy Backups dialog.
DEFAULT_KEEP_LATEST_BACKUPS = 5

# Initial window geometry and minimum usable dimensions (pixels).
DEFAULT_WINDOW_GEOMETRY = "1180x760"
MIN_WINDOW_WIDTH = 920
MIN_WINDOW_HEIGHT = 560

# Tidy Backups dialog geometry and minimum dimensions (pixels).
TIDY_DIALOG_GEOMETRY = "840x480"
TIDY_DIALOG_MIN_WIDTH = 700
TIDY_DIALOG_MIN_HEIGHT = 380

# Base window title including version string (prefixed with '*' when unsaved changes exist).
APP_TITLE = f"X-Plane 12 Scenery Manager v{APP_VERSION}"

# KDE Breeze Dark color palette options for all Tk and ttk widgets.
THEME_PALETTE = {
    "windowBg": "#202326",  # Primary window and frame background
    "surfaceBg": "#292c30",  # Elevated control surface (buttons, headings, inactive tabs)
    "viewBg": "#141618",  # Treeview and text entry background
    "viewAltBg": "#1d1f22",  # Alternate list surface
    "border": "#3a3f44",  # Widget outlines and separators
    "hoverBg": "#34393e",  # Control hover fill
    "pressedBg": "#1e5774",  # Control active/pressed fill
    "foreground": "#fcfcfc",  # Primary text color
    "mutedForeground": "#a1a9b1",  # Secondary/hint text color
    "disabledForeground": "#7d858d",  # Disabled control and disabled scenery row text
    "accent": "#3daee9",  # Focus ring and active tab accent
    "accentDark": "#1e5774",  # Selection highlight and primary Save button fill
    "errorForeground": "#f17985",  # Error row text color
    "errorBg": "#3d1e22",  # Error row background tint
    "warningForeground": "#f6a244",  # Warning row text color
    "warningBg": "#3b2d18",  # Warning row background tint
    "infoForeground": "#7ec8f2",  # Info row text color
    "infoBg": "#1b2f3d",  # Info row background tint
    "globalAirportsBg": "#1e3c4f",  # Highlight tint for *GLOBAL_AIRPORTS* anchor row
    "disabledRowBg": "#1a1c1f",  # Muted background tint for disabled scenery rows
}


class SceneryManagerApp:
    """Main Tkinter application window for managing X-Plane 12 scenery_packs.ini."""

    def __init__(self, rootWindow: tk.Tk, iniPath: Path | None = None) -> None:
        """Initialize application state, styling, widgets, shortcuts, and resolve initial INI path.

        Resolution order:
            1. Explicit iniPath argument
            2. Remembered path loaded from the user's config file
            3. Auto-detected X-Plane 12 installation path
            4. Interactive browse prompt when not found in expected locations

        Parameters:
            rootWindow: Root Tkinter window instance.
            iniPath: Optional explicit scenery_packs.ini file path.
        """
        self.root = rootWindow
        self.root.title(APP_TITLE)
        self.root.geometry(DEFAULT_WINDOW_GEOMETRY)
        self.root.minsize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)

        # Core document, validation report, and undo/dirty tracking state.
        self.sceneryFile: SceneryFile | None = None
        self.validationReport: CheckReport = CheckReport()
        self.undoStack: list[list[SceneryEntry]] = []
        self.savedUndoDepth: int | None = 0  # Undo stack depth matching the last saved disk state
        self.hasUnsavedChanges: bool = False

        # Mappings between Treeview item IDs and 0-based indices into sceneryFile.entries.
        self._treeItemToEntryIndex: dict[str, int] = {}
        self._issueItemToEntryIndex: dict[str, int | None] = {}

        # Resolve initial scenery_packs.ini from CLI arg, saved config, or auto-detection.
        resolvedPath, pathSource = resolve_initial_ini_path(explicitPath=iniPath)

        # Reactive Tk variables bound to toolbar inputs and status bar.
        self.iniPathVar = tk.StringVar(value=str(resolvedPath) if resolvedPath else "")
        self.searchQueryVar = tk.StringVar()
        self.categoryFilterVar = tk.StringVar(value=CATEGORY_FILTER_ALL)
        self.severityFilterVar = tk.StringVar(value="All")
        self.statusTextVar = tk.StringVar(value="Ready.")

        self._configure_styles()
        self._build_layout()
        self._bind_shortcuts()

        # Load the resolved file if available, or prompt the user to browse on first run.
        if resolvedPath is not None and resolvedPath.is_file():
            self.load_file(resolvedPath)
            if pathSource == "autodetected":
                self._update_status(f"Auto-detected {resolvedPath}")
        elif resolvedPath is not None and resolvedPath.is_dir():
            self._update_status(f"Path is a directory (select scenery_packs.ini): {resolvedPath}")
        elif pathSource == "explicit" and resolvedPath is not None:
            self._update_status(f"File not found: {resolvedPath} — click Browse... to select it.")
            self.root.after(120, lambda: self._prompt_for_initial_file(missingExplicitPath=resolvedPath))
        else:
            self._update_status(
                "Could not auto-detect scenery_packs.ini — click Browse... to select it."
            )
            self.root.after(120, self._prompt_for_initial_file)

    def _configure_styles(self) -> None:
        """Configure the ttk theme and widget style options using THEME_PALETTE."""
        palette = THEME_PALETTE
        self.root.configure(bg=palette["windowBg"])

        # Style Tk Combobox dropdown listbox popup (not controlled by ttk styles alone).
        self.root.option_add("*TCombobox*Listbox.background", palette["viewBg"])
        self.root.option_add("*TCombobox*Listbox.foreground", palette["foreground"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", palette["accentDark"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", palette["foreground"])
        self.root.option_add("*TCombobox*Listbox.font", "TkDefaultFont")

        ttkStyle = ttk.Style(self.root)
        availableThemes = ttkStyle.theme_names()
        for preferredTheme in ("clam", "alt", "default"):
            if preferredTheme in availableThemes:
                ttkStyle.theme_use(preferredTheme)
                break

        # Base fallback styling for all ttk widgets.
        ttkStyle.configure(
            ".",
            background=palette["windowBg"],
            foreground=palette["foreground"],
            fieldbackground=palette["viewBg"],
            bordercolor=palette["border"],
            darkcolor=palette["windowBg"],
            lightcolor=palette["surfaceBg"],
            troughcolor=palette["viewBg"],
            focuscolor=palette["accent"],
            insertcolor=palette["foreground"],
        )

        ttkStyle.configure("TFrame", background=palette["windowBg"])
        ttkStyle.configure("TLabel", background=palette["windowBg"], foreground=palette["foreground"])
        ttkStyle.configure(
            "Muted.TLabel", background=palette["windowBg"], foreground=palette["mutedForeground"]
        )
        ttkStyle.configure("TSeparator", background=palette["border"])
        ttkStyle.configure("TPanedwindow", background=palette["windowBg"])
        ttkStyle.configure("Sash", sashthickness=5, gripcount=0, background=palette["border"])

        # Standard action buttons.
        ttkStyle.configure(
            "TButton",
            background=palette["surfaceBg"],
            foreground=palette["foreground"],
            bordercolor=palette["border"],
            lightcolor=palette["surfaceBg"],
            darkcolor=palette["windowBg"],
            padding=(8, 4),
        )
        ttkStyle.map(
            "TButton",
            background=[
                ("disabled", palette["windowBg"]),
                ("pressed", palette["pressedBg"]),
                ("active", palette["hoverBg"]),
            ],
            foreground=[("disabled", palette["disabledForeground"])],
            bordercolor=[("focus", palette["accent"]), ("active", palette["accent"])],
        )

        # Highlighted primary Save button.
        ttkStyle.configure(
            "Save.TButton",
            font=("TkDefaultFont", 9, "bold"),
            background=palette["accentDark"],
            foreground=palette["foreground"],
            bordercolor=palette["accent"],
            padding=(10, 4),
        )
        ttkStyle.map(
            "Save.TButton",
            background=[
                ("disabled", palette["windowBg"]),
                ("pressed", "#164158"),
                ("active", "#28769c"),
            ],
            foreground=[("disabled", palette["disabledForeground"])],
            bordercolor=[("active", palette["accent"])],
        )

        # Text input boxes (path and search filter).
        ttkStyle.configure(
            "TEntry",
            fieldbackground=palette["viewBg"],
            foreground=palette["foreground"],
            insertcolor=palette["foreground"],
            bordercolor=palette["border"],
            lightcolor=palette["viewBg"],
            darkcolor=palette["viewBg"],
            padding=4,
        )
        ttkStyle.map(
            "TEntry",
            bordercolor=[("focus", palette["accent"])],
            lightcolor=[("focus", palette["accent"])],
            darkcolor=[("focus", palette["accent"])],
        )

        # Category filter dropdown combobox.
        ttkStyle.configure(
            "TCombobox",
            fieldbackground=palette["viewBg"],
            background=palette["surfaceBg"],
            foreground=palette["foreground"],
            arrowcolor=palette["foreground"],
            bordercolor=palette["border"],
            lightcolor=palette["surfaceBg"],
            darkcolor=palette["windowBg"],
            padding=3,
        )
        ttkStyle.map(
            "TCombobox",
            fieldbackground=[("readonly", palette["viewBg"])],
            foreground=[("readonly", palette["foreground"])],
            background=[("active", palette["hoverBg"])],
            arrowcolor=[("active", palette["accent"])],
            bordercolor=[("focus", palette["accent"]), ("active", palette["accent"])],
        )

        # Severity filter radio buttons.
        ttkStyle.configure(
            "TRadiobutton",
            background=palette["windowBg"],
            foreground=palette["foreground"],
            indicatorbackground=palette["viewBg"],
            indicatorcolor=palette["viewBg"],
            indicatormargin=4,
        )
        ttkStyle.map(
            "TRadiobutton",
            background=[("active", palette["windowBg"])],
            indicatorcolor=[("selected", palette["accent"]), ("pressed", palette["accentDark"])],
        )

        # Bottom details notebook tabs.
        ttkStyle.configure(
            "TNotebook",
            background=palette["windowBg"],
            bordercolor=palette["border"],
            tabmargins=(2, 4, 2, 0),
        )
        ttkStyle.configure(
            "TNotebook.Tab",
            background=palette["surfaceBg"],
            foreground=palette["mutedForeground"],
            bordercolor=palette["border"],
            padding=(12, 5),
        )
        ttkStyle.map(
            "TNotebook.Tab",
            background=[("selected", palette["windowBg"]), ("active", palette["hoverBg"])],
            foreground=[("selected", palette["foreground"]), ("active", palette["foreground"])],
            bordercolor=[("selected", palette["accent"])],
        )

        # Destructive confirmation button (used in Tidy Backups dialog).
        ttkStyle.configure(
            "Danger.TButton",
            font=("TkDefaultFont", 9, "bold"),
            background=palette["errorBg"],
            foreground=palette["errorForeground"],
            bordercolor=palette["errorForeground"],
            padding=(10, 4),
        )
        ttkStyle.map(
            "Danger.TButton",
            background=[
                ("disabled", palette["windowBg"]),
                ("pressed", "#5c242b"),
                ("active", "#4f252a"),
            ],
            foreground=[("disabled", palette["disabledForeground"])],
            bordercolor=[("disabled", palette["border"]), ("active", palette["errorForeground"])],
        )

        # Numeric spinbox (used for 'Keep latest N' backup count).
        ttkStyle.configure(
            "TSpinbox",
            fieldbackground=palette["viewBg"],
            background=palette["surfaceBg"],
            foreground=palette["foreground"],
            arrowcolor=palette["foreground"],
            insertcolor=palette["foreground"],
            bordercolor=palette["border"],
            lightcolor=palette["surfaceBg"],
            darkcolor=palette["windowBg"],
            padding=3,
        )
        ttkStyle.map(
            "TSpinbox",
            bordercolor=[("focus", palette["accent"]), ("active", palette["accent"])],
            arrowcolor=[("active", palette["accent"])],
        )

        # Scrollbars.
        ttkStyle.configure(
            "TScrollbar",
            background=palette["surfaceBg"],
            troughcolor=palette["viewBg"],
            bordercolor=palette["windowBg"],
            arrowcolor=palette["mutedForeground"],
            lightcolor=palette["surfaceBg"],
            darkcolor=palette["surfaceBg"],
        )
        ttkStyle.map(
            "TScrollbar",
            background=[("pressed", palette["accentDark"]), ("active", palette["hoverBg"])],
            arrowcolor=[("active", palette["foreground"])],
        )

        # Treeview tables and column headings.
        ttkStyle.configure(
            "Treeview",
            background=palette["viewBg"],
            fieldbackground=palette["viewBg"],
            foreground=palette["foreground"],
            bordercolor=palette["border"],
            lightcolor=palette["viewBg"],
            darkcolor=palette["viewBg"],
            rowheight=24,
        )
        ttkStyle.map(
            "Treeview",
            background=[("selected", palette["accentDark"])],
            foreground=[("selected", palette["foreground"])],
        )
        ttkStyle.configure(
            "Treeview.Heading",
            background=palette["surfaceBg"],
            foreground=palette["foreground"],
            bordercolor=palette["border"],
            lightcolor=palette["surfaceBg"],
            darkcolor=palette["windowBg"],
            font=("TkDefaultFont", 9, "bold"),
            padding=(6, 4),
        )
        ttkStyle.map(
            "Treeview.Heading",
            background=[("active", palette["hoverBg"]), ("pressed", palette["pressedBg"])],
        )

    def _build_layout(self) -> None:
        """Construct the top file bar, action toolbar, scenery list pane, bottom notebook, and status bar."""
        # --- Top file bar: path input, Browse, Reload, Backup Now, Save ---
        fileBar = ttk.Frame(self.root, padding=(10, 8, 10, 4))
        fileBar.pack(fill=tk.X)

        ttk.Label(fileBar, text="scenery_packs.ini:").pack(side=tk.LEFT, padx=(0, 6))
        pathEntry = ttk.Entry(fileBar, textvariable=self.iniPathVar)
        pathEntry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        pathEntry.bind("<Return>", lambda _event: self._load_from_path_entry())

        ttk.Button(fileBar, text="Browse...", command=self._browse_file).pack(side=tk.LEFT, padx=2)
        ttk.Button(fileBar, text="Reload", command=self._reload).pack(side=tk.LEFT, padx=2)
        ttk.Button(fileBar, text="Backup Now", command=self._backup_now).pack(side=tk.LEFT, padx=2)
        ttk.Button(
            fileBar, text="Tidy Backups...", command=self._open_tidy_backups_dialog
        ).pack(side=tk.LEFT, padx=2)
        self.saveButton = ttk.Button(
            fileBar, text="Save", style="Save.TButton", command=self._save
        )
        self.saveButton.pack(side=tk.LEFT, padx=(6, 0))

        # --- Action & filter toolbar: Search, Category Filter, Enable/Disable, Reorder, Auto-Sort, Undo ---
        actionToolbar = ttk.Frame(self.root, padding=(10, 4, 10, 6))
        actionToolbar.pack(fill=tk.X)

        ttk.Label(actionToolbar, text="Search:").pack(side=tk.LEFT, padx=(0, 4))
        searchEntry = ttk.Entry(actionToolbar, textvariable=self.searchQueryVar, width=22)
        searchEntry.pack(side=tk.LEFT, padx=(0, 8))
        self.searchQueryVar.trace_add("write", lambda *_: self._refresh_tree())

        # Filter dropdown options combining meta-filters with every Category enum label.
        categoryFilterValues = [
            CATEGORY_FILTER_ALL,
            CATEGORY_FILTER_ISSUES,
            CATEGORY_FILTER_SIMHEAVEN_GROUP,
            *[categoryOption.label for categoryOption in Category],
        ]
        ttk.Label(actionToolbar, text="Filter:").pack(side=tk.LEFT, padx=(0, 4))
        categoryCombo = ttk.Combobox(
            actionToolbar,
            textvariable=self.categoryFilterVar,
            values=categoryFilterValues,
            state="readonly",
            width=20,
        )
        categoryCombo.pack(side=tk.LEFT, padx=(0, 10))
        categoryCombo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_tree())

        ttk.Separator(actionToolbar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)

        ttk.Button(
            actionToolbar, text="Enable", command=lambda: self._set_selected_enabled(True)
        ).pack(side=tk.LEFT, padx=2)
        ttk.Button(
            actionToolbar, text="Disable", command=lambda: self._set_selected_enabled(False)
        ).pack(side=tk.LEFT, padx=2)
        ttk.Button(
            actionToolbar, text="▲ Up", width=6, command=lambda: self._move_selected(-1)
        ).pack(side=tk.LEFT, padx=(8, 2))
        ttk.Button(
            actionToolbar, text="▼ Down", width=7, command=lambda: self._move_selected(1)
        ).pack(side=tk.LEFT, padx=2)
        ttk.Button(
            actionToolbar,
            text="Top",
            width=5,
            command=lambda: self._move_selected_edge(moveToTop=True),
        ).pack(side=tk.LEFT, padx=2)
        ttk.Button(
            actionToolbar,
            text="Bottom",
            width=7,
            command=lambda: self._move_selected_edge(moveToTop=False),
        ).pack(side=tk.LEFT, padx=2)

        ttk.Separator(actionToolbar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)
        ttk.Button(actionToolbar, text="Auto-Sort", command=self._auto_sort).pack(
            side=tk.LEFT, padx=2
        )
        self.undoButton = ttk.Button(
            actionToolbar, text="Undo", command=self._undo, state=tk.DISABLED
        )
        self.undoButton.pack(side=tk.LEFT, padx=2)

        # --- Resizable vertical split: scenery list on top, validation/unlisted tabs on bottom ---
        panedContainer = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        panedContainer.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 6))

        # Top pane: ordered scenery entries table.
        entriesFrame = ttk.Frame(panedContainer)
        panedContainer.add(entriesFrame, weight=3)

        # Column options: position #, enabled status, category, pack name, disk state, check notes.
        entryColumns = ("position", "status", "category", "name", "disk", "issues")
        self.entriesTree = ttk.Treeview(
            entriesFrame, columns=entryColumns, show="headings", selectmode="extended"
        )
        self.entriesTree.heading("position", text="#", anchor=tk.E)
        self.entriesTree.heading("status", text="Status", anchor=tk.CENTER)
        self.entriesTree.heading("category", text="Category", anchor=tk.W)
        self.entriesTree.heading("name", text="Scenery Pack", anchor=tk.W)
        self.entriesTree.heading("disk", text="Disk", anchor=tk.W)
        self.entriesTree.heading("issues", text="Check Notes", anchor=tk.W)

        self.entriesTree.column("position", width=48, minwidth=40, stretch=False, anchor=tk.E)
        self.entriesTree.column("status", width=80, minwidth=68, stretch=False, anchor=tk.CENTER)
        self.entriesTree.column("category", width=138, minwidth=110, stretch=False, anchor=tk.W)
        self.entriesTree.column("name", width=420, minwidth=220, stretch=True, anchor=tk.W)
        self.entriesTree.column("disk", width=132, minwidth=95, stretch=False, anchor=tk.W)
        self.entriesTree.column("issues", width=290, minwidth=150, stretch=True, anchor=tk.W)

        # Row tag color styles for disabled packs, severity highlights, and *GLOBAL_AIRPORTS*.
        self.entriesTree.tag_configure(
            "disabled",
            foreground=THEME_PALETTE["disabledForeground"],
            background=THEME_PALETTE["disabledRowBg"],
        )
        self.entriesTree.tag_configure(
            "error",
            foreground=THEME_PALETTE["errorForeground"],
            background=THEME_PALETTE["errorBg"],
        )
        self.entriesTree.tag_configure(
            "warning",
            foreground=THEME_PALETTE["warningForeground"],
            background=THEME_PALETTE["warningBg"],
        )
        self.entriesTree.tag_configure(
            "info",
            foreground=THEME_PALETTE["infoForeground"],
            background=THEME_PALETTE["infoBg"],
        )
        self.entriesTree.tag_configure(
            "globalAirports",
            foreground=THEME_PALETTE["foreground"],
            background=THEME_PALETTE["globalAirportsBg"],
            font=("TkDefaultFont", 9, "bold"),
        )

        entriesYScrollbar = ttk.Scrollbar(
            entriesFrame, orient=tk.VERTICAL, command=self.entriesTree.yview
        )
        entriesXScrollbar = ttk.Scrollbar(
            entriesFrame, orient=tk.HORIZONTAL, command=self.entriesTree.xview
        )
        self.entriesTree.configure(
            yscrollcommand=entriesYScrollbar.set, xscrollcommand=entriesXScrollbar.set
        )

        self.entriesTree.grid(row=0, column=0, sticky="nsew")
        entriesYScrollbar.grid(row=0, column=1, sticky="ns")
        entriesXScrollbar.grid(row=1, column=0, sticky="ew")
        entriesFrame.rowconfigure(0, weight=1)
        entriesFrame.columnconfigure(0, weight=1)

        self.entriesTree.bind("<Double-1>", self._on_double_click)

        # --- Bottom pane: tabbed Validation Issues & Unlisted Folders panels ---
        self.detailsNotebook = ttk.Notebook(panedContainer)
        panedContainer.add(self.detailsNotebook, weight=2)

        # Tab 1: Validation Issues.
        issuesTab = ttk.Frame(self.detailsNotebook, padding=4)
        self.detailsNotebook.add(issuesTab, text="Issues (0)")

        severityBar = ttk.Frame(issuesTab)
        severityBar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(severityBar, text="Severity:").pack(side=tk.LEFT, padx=(0, 6))
        for severityLabel in SEVERITY_FILTER_OPTIONS:
            ttk.Radiobutton(
                severityBar,
                text=severityLabel,
                value=severityLabel,
                variable=self.severityFilterVar,
                command=self._refresh_issues,
            ).pack(side=tk.LEFT, padx=4)
        ttk.Label(
            severityBar,
            text="(Click an issue to jump to the pack)",
            style="Muted.TLabel",
        ).pack(side=tk.RIGHT, padx=4)

        issueColumns = ("severity", "line", "pack", "message")
        self.issuesTree = ttk.Treeview(
            issuesTab, columns=issueColumns, show="headings", selectmode="browse"
        )
        self.issuesTree.heading("severity", text="Severity", anchor=tk.CENTER)
        self.issuesTree.heading("line", text="#", anchor=tk.E)
        self.issuesTree.heading("pack", text="Pack", anchor=tk.W)
        self.issuesTree.heading("message", text="Details", anchor=tk.W)

        self.issuesTree.column("severity", width=80, stretch=False, anchor=tk.CENTER)
        self.issuesTree.column("line", width=56, stretch=False, anchor=tk.E)
        self.issuesTree.column("pack", width=290, stretch=False, anchor=tk.W)
        self.issuesTree.column("message", width=660, stretch=True, anchor=tk.W)

        self.issuesTree.tag_configure(
            "error",
            foreground=THEME_PALETTE["errorForeground"],
            background=THEME_PALETTE["errorBg"],
        )
        self.issuesTree.tag_configure(
            "warning",
            foreground=THEME_PALETTE["warningForeground"],
            background=THEME_PALETTE["warningBg"],
        )
        self.issuesTree.tag_configure(
            "info",
            foreground=THEME_PALETTE["infoForeground"],
            background=THEME_PALETTE["infoBg"],
        )

        issuesYScrollbar = ttk.Scrollbar(
            issuesTab, orient=tk.VERTICAL, command=self.issuesTree.yview
        )
        self.issuesTree.configure(yscrollcommand=issuesYScrollbar.set)
        self.issuesTree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        issuesYScrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.issuesTree.bind("<<TreeviewSelect>>", self._on_issue_select)

        # Tab 2: Unlisted Folders present in Custom Scenery/ but absent from scenery_packs.ini.
        unlistedTab = ttk.Frame(self.detailsNotebook, padding=4)
        self.detailsNotebook.add(unlistedTab, text="Unlisted Folders (0)")

        unlistedToolbar = ttk.Frame(unlistedTab)
        unlistedToolbar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(
            unlistedToolbar,
            text="Folders/symlinks in Custom Scenery not currently in scenery_packs.ini:",
        ).pack(side=tk.LEFT)
        ttk.Button(
            unlistedToolbar,
            text="Add Selected to INI",
            command=lambda: self._add_selected_unlisted(enabled=True),
        ).pack(side=tk.RIGHT, padx=2)
        ttk.Button(
            unlistedToolbar,
            text="Add Selected (Disabled)",
            command=lambda: self._add_selected_unlisted(enabled=False),
        ).pack(side=tk.RIGHT, padx=2)

        unlistedColumns = ("folder", "category")
        self.unlistedTree = ttk.Treeview(
            unlistedTab, columns=unlistedColumns, show="headings", selectmode="extended"
        )
        self.unlistedTree.heading("folder", text="Folder / Symlink Name", anchor=tk.W)
        self.unlistedTree.heading("category", text="Detected Category", anchor=tk.W)
        self.unlistedTree.column("folder", width=500, stretch=True, anchor=tk.W)
        self.unlistedTree.column("category", width=200, stretch=False, anchor=tk.W)

        unlistedYScrollbar = ttk.Scrollbar(
            unlistedTab, orient=tk.VERTICAL, command=self.unlistedTree.yview
        )
        self.unlistedTree.configure(yscrollcommand=unlistedYScrollbar.set)
        self.unlistedTree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        unlistedYScrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # --- Bottom status bar ---
        statusBar = ttk.Frame(self.root, padding=(10, 4, 10, 6))
        statusBar.pack(fill=tk.X)
        ttk.Label(statusBar, textvariable=self.statusTextVar).pack(side=tk.LEFT)

    def _bind_shortcuts(self) -> None:
        """Register keyboard shortcuts and window close confirmation handler.

        Shortcuts:
            Ctrl+S: Save scenery_packs.ini (with automatic dated backup)
            Ctrl+Z: Undo the most recent editing action
            Ctrl+R: Reload scenery_packs.ini from disk
            Space (in scenery list): Toggle enabled/disabled state for selected rows
            Alt+Up / Alt+Down (in scenery list): Move selected rows up or down one slot
        """
        self.root.bind("<Control-s>", lambda _event: self._save())
        self.root.bind("<Control-z>", lambda _event: self._undo())
        self.root.bind("<Control-r>", lambda _event: self._reload())
        self.entriesTree.bind("<space>", lambda _event: self._toggle_selected())
        self.entriesTree.bind("<Alt-Up>", lambda _event: self._move_selected(-1))
        self.entriesTree.bind("<Alt-Down>", lambda _event: self._move_selected(1))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # -----------------------------------------------------------------------
    # File operations
    # -----------------------------------------------------------------------

    def _load_from_path_entry(self) -> None:
        """Load the path typed into the top path box after confirming unsaved changes."""
        rawPathText = self.iniPathVar.get().strip()
        if not rawPathText:
            messagebox.showwarning("Empty Path", "Please enter or browse to a scenery_packs.ini file.")
            return
        if not self._confirm_discard_if_dirty():
            return
        self.load_file(Path(rawPathText))

    def _prompt_for_initial_file(self, missingExplicitPath: Path | None = None) -> None:
        """Prompt the user to browse for scenery_packs.ini when auto-detection does not find one."""
        if missingExplicitPath is not None:
            promptBody = (
                f"Could not find:\n{missingExplicitPath}\n\n"
                "Would you like to browse for your X-Plane 12 scenery_packs.ini file now?"
            )
        else:
            promptBody = (
                "Could not automatically find X-Plane 12's scenery_packs.ini in the expected locations.\n\n"
                "Would you like to browse for your scenery_packs.ini file now?\n"
                "(Your selection will be remembered for next time.)"
            )
        shouldBrowse = messagebox.askyesno("Locate scenery_packs.ini", promptBody, parent=self.root)
        if shouldBrowse:
            self._browse_file()

    def _browse_file(self) -> None:
        """Open a file chooser dialog to pick a scenery_packs.ini file."""
        rawCurrentPath = self.iniPathVar.get().strip()
        if rawCurrentPath:
            currentPath = Path(rawCurrentPath)
            initialDir = currentPath.parent if currentPath.parent.exists() else Path.home()
        else:
            initialDir = Path.home()
        selectedFilePath = filedialog.askopenfilename(
            title="Select X-Plane scenery_packs.ini",
            initialdir=str(initialDir),
            filetypes=[("INI files", "*.ini"), ("All files", "*.*")],
        )
        if not selectedFilePath:
            return
        if not self._confirm_discard_if_dirty():
            return
        self.iniPathVar.set(selectedFilePath)
        self.load_file(Path(selectedFilePath))

    def _reload(self) -> None:
        """Reload the currently selected scenery_packs.ini from disk after discard confirmation."""
        self._load_from_path_entry()

    def load_file(self, targetPath: Path) -> None:
        """Load and validate a scenery_packs.ini file, resetting undo and dirty state.

        Displays friendly error dialogs for missing files, directories, permission
        errors, or oversized files without crashing the UI.
        """
        if not targetPath.exists():
            messagebox.showerror("File Not Found", f"Could not find:\n{targetPath}")
            return
        if targetPath.is_dir():
            messagebox.showerror(
                "Invalid Selection",
                f"Expected a scenery_packs.ini file, but selected a directory:\n{targetPath}",
            )
            return

        try:
            loadedFile = load_scenery_file(targetPath)
        except (OSError, ValueError) as error:
            messagebox.showerror("Load Error", f"Failed to read {targetPath}:\n{error}")
            return

        self.sceneryFile = loadedFile
        self.iniPathVar.set(str(targetPath))
        save_ini_path_config(targetPath)
        self.undoStack.clear()
        self.savedUndoDepth = 0
        self.hasUnsavedChanges = False
        self.undoButton.configure(state=tk.DISABLED)
        self._run_checks_and_refresh()

        # Alert the user immediately when severe file-format corruption is detected.
        if loadedFile.hasNullBytes:
            messagebox.showwarning(
                "Possible Corrupt or Binary File",
                "This file contains NUL bytes and may be binary or corrupted.\n"
                "Review the Issues tab carefully before saving.",
            )

    def _backup_now(self) -> None:
        """Create an immediate dated backup of the currently loaded scenery_packs.ini."""
        if not self.sceneryFile or not self.sceneryFile.path.is_file():
            messagebox.showwarning("No File", "No scenery_packs.ini file is loaded.")
            return
        try:
            backupPath = backup_scenery_file(self.sceneryFile.path)
        except OSError as error:
            messagebox.showerror("Backup Error", f"Failed to create backup:\n{error}")
            return
        messagebox.showinfo("Backup Created", f"Backup saved to:\n{backupPath}")
        self._update_status(f"Backed up to {backupPath.name}")

    def _open_tidy_backups_dialog(self) -> None:
        """Open the modal Tidy Backups dialog for the current scenery_packs.ini path."""
        if self.sceneryFile:
            targetPath = self.sceneryFile.path
        else:
            rawPathText = self.iniPathVar.get().strip()
            if not rawPathText:
                messagebox.showwarning(
                    "No File Selected",
                    "Select or load a scenery_packs.ini file first.",
                )
                return
            targetPath = Path(rawPathText)
        if targetPath.is_dir():
            messagebox.showwarning(
                "Invalid Path",
                f"Select a scenery_packs.ini file rather than a directory:\n{targetPath}",
            )
            return
        if not targetPath.parent.is_dir():
            messagebox.showwarning(
                "Directory Not Found",
                f"Could not find directory:\n{targetPath.parent}",
            )
            return

        TidyBackupsDialog(
            parentWindow=self.root,
            iniPath=targetPath,
            onTidiedCallback=self._on_backups_tidied,
        )

    def _on_backups_tidied(self, tidyResult: BackupTidyResult) -> None:
        """Update the main status bar after backup revisions are deleted from TidyBackupsDialog."""
        if tidyResult.deletedPaths:
            freedText = format_size_human(tidyResult.bytesFreed)
            self._update_status(
                f"Deleted {len(tidyResult.deletedPaths)} backup(s) ({freedText} freed); "
                f"{len(tidyResult.keptPaths)} kept"
            )

    def _save(self) -> None:
        """Atomically save the current scenery_packs.ini with an automatic dated backup.

        If the loaded file contained malformed lines or NUL bytes, prompts for
        confirmation before rewriting the file into clean X-Plane format.
        """
        if not self.sceneryFile:
            return

        if self.sceneryFile.hasNullBytes or self.sceneryFile.malformedLines:
            malformedCount = len(self.sceneryFile.malformedLines)
            proceedWithSave = messagebox.askyesno(
                "Clean Up Malformed File on Save",
                f"This file had file-format issues ({malformedCount} unrecognized/malformed line(s)"
                + (", plus NUL bytes" if self.sceneryFile.hasNullBytes else "")
                + ").\n\nSaving will create a dated backup first and write a clean "
                "scenery_packs.ini containing only the valid entries shown above.\n\n"
                "Continue and save?",
            )
            if not proceedWithSave:
                return

        try:
            backupPath = save_scenery_file(self.sceneryFile, createBackup=True)
        except OSError as error:
            messagebox.showerror(
                "Save Error", f"Failed to save {self.sceneryFile.path}:\n{error}"
            )
            return

        # After a clean rewrite, clear load-time anomaly flags so validation reflects disk state.
        self.sceneryFile.isHeaderValid = True
        self.sceneryFile.malformedLines.clear()
        self.sceneryFile.hasEncodingErrors = False
        self.sceneryFile.hasNullBytes = False
        self.sceneryFile.hasUtf8Bom = False

        self.savedUndoDepth = len(self.undoStack)
        self.hasUnsavedChanges = False
        self._run_checks_and_refresh()

        statusMessage = f"Saved {self.sceneryFile.path.name}"
        if backupPath:
            statusMessage += f" (backup: {backupPath.name})"
        self._update_status(statusMessage)
        messagebox.showinfo("Saved", statusMessage)

    def _confirm_discard_if_dirty(self) -> bool:
        """Prompt the user before discarding unsaved edits; returns True if safe to proceed."""
        if not self.hasUnsavedChanges:
            return True
        return messagebox.askyesno(
            "Unsaved Changes",
            "You have unsaved changes. Discard them and continue?",
        )

    def _on_close(self) -> None:
        """Handle window close requests, prompting if unsaved changes are pending."""
        if self._confirm_discard_if_dirty():
            self.root.destroy()

    # -----------------------------------------------------------------------
    # Editing operations
    # -----------------------------------------------------------------------

    def _push_undo(self) -> None:
        """Record a deep copy of current scenery entries onto the undo stack and mark dirty."""
        if not self.sceneryFile:
            return

        # If a new edit branches off from below the previously saved depth, savedUndoDepth is invalidated.
        if self.savedUndoDepth is not None and len(self.undoStack) < self.savedUndoDepth:
            self.savedUndoDepth = None

        self.undoStack.append(copy.deepcopy(self.sceneryFile.entries))
        if len(self.undoStack) > MAX_UNDO_HISTORY:
            self.undoStack.pop(0)
            if self.savedUndoDepth is not None:
                self.savedUndoDepth = (
                    self.savedUndoDepth - 1 if self.savedUndoDepth > 0 else None
                )

        self.hasUnsavedChanges = True
        self.undoButton.configure(state=tk.NORMAL)

    def _undo(self) -> None:
        """Restore the previous scenery list snapshot from the undo stack."""
        if not self.sceneryFile or not self.undoStack:
            return
        self.sceneryFile.entries = self.undoStack.pop()
        self.hasUnsavedChanges = self.savedUndoDepth != len(self.undoStack)
        if not self.undoStack:
            self.undoButton.configure(state=tk.DISABLED)
        self._run_checks_and_refresh()
        self._update_status("Undid last change.")

    def _selected_entry_indices(self) -> list[int]:
        """Return sorted 0-based SceneryFile.entries indices for the currently selected rows."""
        selectedIndices = [
            self._treeItemToEntryIndex[itemId]
            for itemId in self.entriesTree.selection()
            if itemId in self._treeItemToEntryIndex
        ]
        return sorted(selectedIndices)

    def _reselect_indices(self, targetIndices: set[int]) -> None:
        """Re-apply Treeview selection and scroll to the first matching row for targetIndices."""
        matchingItemIds = [
            itemId
            for itemId, entryIndex in self._treeItemToEntryIndex.items()
            if entryIndex in targetIndices
        ]
        if matchingItemIds:
            self.entriesTree.selection_set(matchingItemIds)
            self.entriesTree.see(matchingItemIds[0])

    def _on_double_click(self, event: tk.Event) -> None:
        """Toggle enable/disable when double-clicking a data cell in the scenery list."""
        clickedRegion = self.entriesTree.identify_region(event.x, event.y)
        if clickedRegion != "cell":
            return
        self._toggle_selected()

    def _toggle_selected(self) -> None:
        """Invert the enabled/disabled state of all currently selected scenery entries."""
        if not self.sceneryFile:
            return
        selectedIndices = self._selected_entry_indices()
        if not selectedIndices:
            return
        self._push_undo()
        for entryIndex in selectedIndices:
            entry = self.sceneryFile.entries[entryIndex]
            entry.enabled = not entry.enabled
        self._run_checks_and_refresh(reselectIndices=set(selectedIndices))

    def _set_selected_enabled(self, enabled: bool) -> None:
        """Set all selected scenery entries to enabled (True) or disabled (False)."""
        if not self.sceneryFile:
            return
        selectedIndices = self._selected_entry_indices()
        if not selectedIndices:
            return
        if all(self.sceneryFile.entries[index].enabled == enabled for index in selectedIndices):
            return
        self._push_undo()
        for entryIndex in selectedIndices:
            self.sceneryFile.entries[entryIndex].enabled = enabled
        self._run_checks_and_refresh(reselectIndices=set(selectedIndices))

    def _move_selected(self, stepDelta: int) -> None:
        """Shift selected scenery entries up (stepDelta < 0) or down (stepDelta > 0) by one slot."""
        if not self.sceneryFile:
            return
        selectedIndices = self._selected_entry_indices()
        if not selectedIndices:
            return

        entries = self.sceneryFile.entries
        if stepDelta < 0:
            if selectedIndices[0] == 0:
                return
            self._push_undo()
            for entryIndex in selectedIndices:
                entries[entryIndex - 1], entries[entryIndex] = (
                    entries[entryIndex],
                    entries[entryIndex - 1],
                )
            updatedSelection = {index - 1 for index in selectedIndices}
        else:
            if selectedIndices[-1] >= len(entries) - 1:
                return
            self._push_undo()
            for entryIndex in reversed(selectedIndices):
                entries[entryIndex + 1], entries[entryIndex] = (
                    entries[entryIndex],
                    entries[entryIndex + 1],
                )
            updatedSelection = {index + 1 for index in selectedIndices}

        self._run_checks_and_refresh(reselectIndices=updatedSelection)

    def _move_selected_edge(self, moveToTop: bool) -> None:
        """Move selected scenery entries as a block to the very top or bottom of the list."""
        if not self.sceneryFile:
            return
        selectedIndices = self._selected_entry_indices()
        if not selectedIndices:
            return

        entries = self.sceneryFile.entries
        selectedIndexSet = set(selectedIndices)
        movingEntries = [
            entry for index, entry in enumerate(entries) if index in selectedIndexSet
        ]
        remainingEntries = [
            entry for index, entry in enumerate(entries) if index not in selectedIndexSet
        ]
        reorderedEntries = (
            (movingEntries + remainingEntries) if moveToTop else (remainingEntries + movingEntries)
        )
        if reorderedEntries == entries:
            return

        self._push_undo()
        self.sceneryFile.entries = reorderedEntries
        if moveToTop:
            updatedSelection = set(range(len(movingEntries)))
        else:
            updatedSelection = set(range(len(remainingEntries), len(entries)))
        self._run_checks_and_refresh(reselectIndices=updatedSelection)

    def _auto_sort(self) -> None:
        """Reorder all scenery entries using sort_entries after user confirmation."""
        if not self.sceneryFile:
            return
        sortedEntries = sort_entries(self.sceneryFile.entries)
        currentOrderSignature = [
            (entry.rawPath, entry.enabled) for entry in self.sceneryFile.entries
        ]
        sortedOrderSignature = [(entry.rawPath, entry.enabled) for entry in sortedEntries]
        if sortedOrderSignature == currentOrderSignature:
            messagebox.showinfo("Auto-Sort", "Entries are already in the recommended order.")
            return

        confirmed = messagebox.askyesno(
            "Auto-Sort Scenery",
            "Reorder all scenery packs according to X-Plane 12, simHeaven, "
            "XPMapEnhancement, and AutoOrtho priority rules?\n\n"
            "(Enabled/disabled states are preserved. You can Undo or inspect before saving.)",
        )
        if not confirmed:
            return

        self._push_undo()
        self.sceneryFile.entries = sortedEntries
        self._run_checks_and_refresh()
        self._update_status("Auto-sorted entries. Review and click Save to apply.")

    def _add_selected_unlisted(self, enabled: bool = True) -> None:
        """Append selected unlisted Custom Scenery folders into sceneryFile.entries.

        Parameters:
            enabled: When True, add as SCENERY_PACK; when False, add as SCENERY_PACK_DISABLED.
        """
        if not self.sceneryFile:
            return
        selectedItems = self.unlistedTree.selection()
        if not selectedItems:
            return

        foldersToAdd: list[str] = []
        for itemId in selectedItems:
            rowValues = self.unlistedTree.item(itemId, "values")
            if rowValues and rowValues[0]:
                foldersToAdd.append(str(rowValues[0]))
        if not foldersToAdd:
            return

        self._push_undo()
        addedIndices: set[int] = set()
        for folderName in foldersToAdd:
            add_unlisted_folder(self.sceneryFile, folderName, enabled=enabled)
            addedIndices.add(len(self.sceneryFile.entries) - 1)

        self._run_checks_and_refresh(reselectIndices=addedIndices)
        self._update_status(
            f"Added {len(addedIndices)} folder(s). Use Auto-Sort or Move Up/Down, then Save."
        )

    # -----------------------------------------------------------------------
    # Validation refresh and UI rendering
    # -----------------------------------------------------------------------

    def _run_checks_and_refresh(self, reselectIndices: set[int] | None = None) -> None:
        """Re-run check_scenery_file and refresh the scenery list, issues tab, unlisted tab, and status bar."""
        if not self.sceneryFile:
            return
        self.validationReport = check_scenery_file(self.sceneryFile)
        self._refresh_tree(reselectIndices=reselectIndices)
        self._refresh_issues()
        self._refresh_unlisted()
        self._update_status()

    def _matches_filter(self, entryIndex: int, entry: SceneryEntry) -> bool:
        """Return True if a scenery entry matches both the active search text and category filter."""
        searchQuery = self.searchQueryVar.get().strip().lower()
        if searchQuery:
            searchableText = (
                f"{entry.name} {entry.rawPath} {entry.category.label} {entry.diskStatus.value}"
            ).lower()
            if searchQuery not in searchableText:
                return False

        categoryFilter = self.categoryFilterVar.get()
        if categoryFilter == CATEGORY_FILTER_ALL:
            return True
        if categoryFilter == CATEGORY_FILTER_ISSUES:
            return entryIndex in self.validationReport.issuesByEntryIndex
        if categoryFilter == CATEGORY_FILTER_SIMHEAVEN_GROUP:
            return entry.category in (Category.SIMHEAVEN, Category.SIMHEAVEN_DISABLE)
        return entry.category.label == categoryFilter

    def _refresh_tree(self, reselectIndices: set[int] | None = None) -> None:
        """Repopulate the main scenery entries Treeview applying active filters and row highlights."""
        self.entriesTree.delete(*self.entriesTree.get_children())
        self._treeItemToEntryIndex.clear()
        if not self.sceneryFile:
            return

        for entryIndex, entry in enumerate(self.sceneryFile.entries):
            if not self._matches_filter(entryIndex, entry):
                continue

            entryIssues = self.validationReport.issuesByEntryIndex.get(entryIndex, [])
            statusText = "Enabled" if entry.enabled else "Disabled"
            diskText = entry.diskStatus.value
            if entry.isSymlink and entry.diskStatus == DiskStatus.OK:
                diskText = "OK (symlink)"

            issueSummary = ""
            severityTag = ""
            if entryIssues:
                issueSeverities = {issue.severity for issue in entryIssues}
                if Severity.ERROR in issueSeverities:
                    severityTag = "error"
                    issueSummary = f"[ERROR] {entryIssues[0].message}"
                elif Severity.WARNING in issueSeverities:
                    severityTag = "warning"
                    issueSummary = f"[WARN] {entryIssues[0].message}"
                else:
                    severityTag = "info"
                    issueSummary = f"[INFO] {entryIssues[0].message}"
                if len(entryIssues) > 1:
                    issueSummary += f" (+{len(entryIssues) - 1} more)"

            rowTags: tuple[str, ...]
            if entry.category == Category.GLOBAL_AIRPORTS and entry.enabled:
                rowTags = ("globalAirports",)
            elif not entry.enabled:
                rowTags = ("disabled",)
            elif severityTag:
                rowTags = (severityTag,)
            else:
                rowTags = ()

            displayName = entry.name or entry.rawPath
            itemId = self.entriesTree.insert(
                "",
                tk.END,
                values=(
                    entryIndex + 1,
                    statusText,
                    entry.category.label,
                    displayName,
                    diskText,
                    issueSummary,
                ),
                tags=rowTags,
            )
            self._treeItemToEntryIndex[itemId] = entryIndex

        if reselectIndices:
            self._reselect_indices(reselectIndices)

    def _refresh_issues(self) -> None:
        """Repopulate the Validation Issues Treeview respecting the selected severity filter."""
        self.issuesTree.delete(*self.issuesTree.get_children())
        self._issueItemToEntryIndex.clear()

        severityFilter = self.severityFilterVar.get().lower()
        for issue in self.validationReport.issues:
            if severityFilter != "all" and issue.severity.value != severityFilter:
                continue

            if issue.entryIndex is not None:
                locationText = str(issue.entryIndex + 1)
            elif issue.sourceLineNumber is not None:
                locationText = f"L{issue.sourceLineNumber}"
            else:
                locationText = "-"

            itemId = self.issuesTree.insert(
                "",
                tk.END,
                values=(
                    issue.severity.value.upper(),
                    locationText,
                    issue.entryName or "(general)",
                    issue.message,
                ),
                tags=(issue.severity.value,),
            )
            self._issueItemToEntryIndex[itemId] = issue.entryIndex

        totalIssues = len(self.validationReport.issues)
        self.detailsNotebook.tab(0, text=f"Issues ({totalIssues})")

    def _refresh_unlisted(self) -> None:
        """Repopulate the Unlisted Folders Treeview with detected categories."""
        self.unlistedTree.delete(*self.unlistedTree.get_children())
        for folderName in self.validationReport.unlistedFolders:
            detectedCategory = classify_by_name(folderName)
            categoryLabel = detectedCategory.label if detectedCategory else "Unclassified"
            self.unlistedTree.insert("", tk.END, values=(folderName, categoryLabel))
        self.detailsNotebook.tab(
            1, text=f"Unlisted Folders ({len(self.validationReport.unlistedFolders)})"
        )

    def _on_issue_select(self, _event: tk.Event) -> None:
        """Jump to and select the scenery entry associated with the clicked validation issue."""
        if not self.sceneryFile:
            return
        selectedItems = self.issuesTree.selection()
        if not selectedItems:
            return
        targetEntryIndex = self._issueItemToEntryIndex.get(selectedItems[0])
        if targetEntryIndex is None:
            return
        if not (0 <= targetEntryIndex < len(self.sceneryFile.entries)):
            return

        # Reset active filters when the target row is currently hidden.
        if targetEntryIndex not in self._treeItemToEntryIndex.values():
            self.searchQueryVar.set("")
            self.categoryFilterVar.set(CATEGORY_FILTER_ALL)
            self._refresh_tree()

        self._reselect_indices({targetEntryIndex})

    def _update_status(self, prefixMessage: str | None = None) -> None:
        """Refresh the status bar summary and dirty indicator in the window title."""
        if not self.sceneryFile:
            self.statusTextVar.set(prefixMessage or "No file loaded.")
            self.root.title(APP_TITLE)
            return

        totalCount = len(self.sceneryFile.entries)
        enabledCount = sum(1 for entry in self.sceneryFile.entries if entry.enabled)
        disabledCount = totalCount - enabledCount
        dirtyBanner = " | UNSAVED CHANGES" if self.hasUnsavedChanges else ""
        summaryText = (
            f"{totalCount} packs ({enabledCount} enabled, {disabledCount} disabled) | "
            f"{self.validationReport.errorCount} error(s), "
            f"{self.validationReport.warningCount} warning(s), "
            f"{self.validationReport.infoCount} info{dirtyBanner}"
        )
        self.statusTextVar.set(
            f"{prefixMessage}  —  {summaryText}" if prefixMessage else summaryText
        )
        self.root.title(f"*{APP_TITLE}" if self.hasUnsavedChanges else APP_TITLE)


class TidyBackupsDialog(tk.Toplevel):
    """Modal dialog for inspecting backed-up .ini revisions and choosing which to keep or delete."""

    def __init__(
        self,
        parentWindow: tk.Tk,
        iniPath: Path,
        onTidiedCallback: Callable[[BackupTidyResult], None] | None = None,
    ) -> None:
        """Initialize the Tidy Backups dialog and load all dated backup revisions for iniPath.

        Parameters:
            parentWindow: Parent Tk root window.
            iniPath: Active scenery_packs.ini path whose sibling backups will be managed.
            onTidiedCallback: Optional callback invoked with BackupTidyResult after deletion.
        """
        super().__init__(parentWindow)
        self.iniPath = iniPath
        self.onTidiedCallback = onTidiedCallback

        # Current backup revisions (newest-first) and per-path delete mark set.
        self.backupRevisions: list[BackupRevision] = []
        self.markedForDelete: set[Path] = set()
        self._treeItemToPath: dict[str, Path] = {}

        # Reactive Tk variables for the Keep-Latest spinbox and footer summary.
        self.keepLatestVar = tk.StringVar(value=str(DEFAULT_KEEP_LATEST_BACKUPS))
        self.summaryTextVar = tk.StringVar(value="")

        self.title(f"Tidy Backups — {iniPath.name}")
        self.geometry(TIDY_DIALOG_GEOMETRY)
        self.minsize(TIDY_DIALOG_MIN_WIDTH, TIDY_DIALOG_MIN_HEIGHT)
        self.configure(bg=THEME_PALETTE["windowBg"])
        self.transient(parentWindow)
        self.grab_set()

        self._build_dialog_layout()
        self._bind_dialog_shortcuts()
        self._reload_backups()

    def _build_dialog_layout(self) -> None:
        """Build the quick-selection toolbar, revisions Treeview, and confirmation footer."""
        # Top instruction header.
        headerFrame = ttk.Frame(self, padding=(10, 8, 10, 4))
        headerFrame.pack(fill=tk.X)
        ttk.Label(
            headerFrame,
            text=(
                f"Dated backups for {self.iniPath.name} (newest first). "
                "Double-click or press Space to toggle Keep / DELETE:"
            ),
        ).pack(side=tk.LEFT)

        # Quick selection toolbar: Keep Latest N, Keep/Delete Selected, Keep All, Mark All Delete.
        controlBar = ttk.Frame(self, padding=(10, 4, 10, 6))
        controlBar.pack(fill=tk.X)

        ttk.Label(controlBar, text="Keep latest:").pack(side=tk.LEFT, padx=(0, 4))
        keepLatestSpinbox = ttk.Spinbox(
            controlBar,
            from_=0,
            to=999,
            width=5,
            textvariable=self.keepLatestVar,
        )
        keepLatestSpinbox.pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(
            controlBar,
            text="Apply Keep Latest",
            command=self._apply_keep_latest,
        ).pack(side=tk.LEFT, padx=(0, 6))

        ttk.Separator(controlBar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)

        ttk.Button(
            controlBar,
            text="Keep Selected",
            command=lambda: self._mark_selected(shouldDelete=False),
        ).pack(side=tk.LEFT, padx=2)
        ttk.Button(
            controlBar,
            text="Delete Selected",
            command=lambda: self._mark_selected(shouldDelete=True),
        ).pack(side=tk.LEFT, padx=2)

        ttk.Separator(controlBar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)

        ttk.Button(
            controlBar,
            text="Keep All",
            command=lambda: self._mark_all(shouldDelete=False),
        ).pack(side=tk.LEFT, padx=2)
        ttk.Button(
            controlBar,
            text="Mark All Delete",
            command=lambda: self._mark_all(shouldDelete=True),
        ).pack(side=tk.LEFT, padx=2)

        # Backup revisions table.
        tableFrame = ttk.Frame(self, padding=(10, 0, 10, 6))
        tableFrame.pack(fill=tk.BOTH, expand=True)

        backupColumns = ("rev", "action", "fileName", "timestamp", "size")
        self.backupsTree = ttk.Treeview(
            tableFrame, columns=backupColumns, show="headings", selectmode="extended"
        )
        self.backupsTree.heading("rev", text="Rev #", anchor=tk.E)
        self.backupsTree.heading("action", text="Action", anchor=tk.CENTER)
        self.backupsTree.heading("fileName", text="Backup File", anchor=tk.W)
        self.backupsTree.heading("timestamp", text="Backup Date / Time", anchor=tk.W)
        self.backupsTree.heading("size", text="Size", anchor=tk.E)

        self.backupsTree.column("rev", width=56, minwidth=48, stretch=False, anchor=tk.E)
        self.backupsTree.column("action", width=86, minwidth=72, stretch=False, anchor=tk.CENTER)
        self.backupsTree.column("fileName", width=330, minwidth=200, stretch=True, anchor=tk.W)
        self.backupsTree.column("timestamp", width=190, minwidth=140, stretch=False, anchor=tk.W)
        self.backupsTree.column("size", width=86, minwidth=68, stretch=False, anchor=tk.E)

        self.backupsTree.tag_configure(
            "keep",
            foreground=THEME_PALETTE["foreground"],
            background=THEME_PALETTE["viewBg"],
        )
        self.backupsTree.tag_configure(
            "delete",
            foreground=THEME_PALETTE["errorForeground"],
            background=THEME_PALETTE["errorBg"],
        )

        backupsYScrollbar = ttk.Scrollbar(
            tableFrame, orient=tk.VERTICAL, command=self.backupsTree.yview
        )
        self.backupsTree.configure(yscrollcommand=backupsYScrollbar.set)
        self.backupsTree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        backupsYScrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.backupsTree.bind("<Double-1>", self._on_double_click)

        # Bottom summary and action buttons.
        footerBar = ttk.Frame(self, padding=(10, 4, 10, 10))
        footerBar.pack(fill=tk.X)

        ttk.Label(footerBar, textvariable=self.summaryTextVar).pack(side=tk.LEFT)

        ttk.Button(footerBar, text="Close", command=self.destroy).pack(side=tk.RIGHT, padx=(4, 0))
        self.deleteMarkedButton = ttk.Button(
            footerBar,
            text="Delete Marked...",
            style="Danger.TButton",
            command=self._confirm_and_delete,
            state=tk.DISABLED,
        )
        self.deleteMarkedButton.pack(side=tk.RIGHT, padx=4)
        ttk.Button(footerBar, text="Refresh", command=self._reload_backups).pack(
            side=tk.RIGHT, padx=4
        )

    def _bind_dialog_shortcuts(self) -> None:
        """Register Space (toggle Keep/DELETE) and Escape (close dialog) shortcuts."""
        self.backupsTree.bind("<space>", lambda _event: self._toggle_selected())
        self.bind("<Escape>", lambda _event: self.destroy())

    def _reload_backups(self) -> None:
        """Scan disk for backup revisions and preserve delete marks for still-existing files."""
        self.backupRevisions = list_backup_files(self.iniPath)
        existingPaths = {revision.path for revision in self.backupRevisions}
        self.markedForDelete.intersection_update(existingPaths)
        self._refresh_table()

    def _refresh_table(self, reselectPaths: set[Path] | None = None) -> None:
        """Repopulate the backup revisions table, summary counts, and Delete button state."""
        self.backupsTree.delete(*self.backupsTree.get_children())
        self._treeItemToPath.clear()

        for revNumber, revision in enumerate(self.backupRevisions, start=1):
            isMarkedDelete = revision.path in self.markedForDelete
            actionLabel = "DELETE" if isMarkedDelete else "Keep"
            rowTag = "delete" if isMarkedDelete else "keep"
            itemId = self.backupsTree.insert(
                "",
                tk.END,
                values=(
                    revNumber,
                    actionLabel,
                    revision.fileName,
                    revision.displayTimestamp,
                    format_size_human(revision.sizeBytes),
                ),
                tags=(rowTag,),
            )
            self._treeItemToPath[itemId] = revision.path

        if reselectPaths:
            matchingItems = [
                itemId
                for itemId, backupPath in self._treeItemToPath.items()
                if backupPath in reselectPaths
            ]
            if matchingItems:
                self.backupsTree.selection_set(matchingItems)
                self.backupsTree.see(matchingItems[0])

        totalCount = len(self.backupRevisions)
        deleteRevisions = [
            revision for revision in self.backupRevisions if revision.path in self.markedForDelete
        ]
        deleteCount = len(deleteRevisions)
        keepCount = totalCount - deleteCount
        freedBytes = sum(revision.sizeBytes for revision in deleteRevisions)

        if totalCount == 0:
            self.summaryTextVar.set("No dated backup files found.")
        else:
            self.summaryTextVar.set(
                f"{totalCount} backup(s) total  |  Keep: {keepCount}  |  "
                f"Delete: {deleteCount} ({format_size_human(freedBytes)} to free)"
            )

        self.deleteMarkedButton.configure(state=tk.NORMAL if deleteCount > 0 else tk.DISABLED)

    def _selected_backup_paths(self) -> set[Path]:
        """Return the set of backup Paths currently highlighted in the Treeview."""
        return {
            self._treeItemToPath[itemId]
            for itemId in self.backupsTree.selection()
            if itemId in self._treeItemToPath
        }

    def _on_double_click(self, event: tk.Event) -> None:
        """Toggle Keep/DELETE when double-clicking a cell in the backups table."""
        if self.backupsTree.identify_region(event.x, event.y) != "cell":
            return
        self._toggle_selected()

    def _toggle_selected(self) -> None:
        """Toggle the Keep/DELETE mark on all currently selected backup revisions."""
        selectedPaths = self._selected_backup_paths()
        if not selectedPaths:
            return
        for backupPath in selectedPaths:
            if backupPath in self.markedForDelete:
                self.markedForDelete.remove(backupPath)
            else:
                self.markedForDelete.add(backupPath)
        self._refresh_table(reselectPaths=selectedPaths)

    def _mark_selected(self, shouldDelete: bool) -> None:
        """Explicitly mark selected revisions as DELETE (True) or Keep (False)."""
        selectedPaths = self._selected_backup_paths()
        if not selectedPaths:
            return
        if shouldDelete:
            self.markedForDelete.update(selectedPaths)
        else:
            self.markedForDelete.difference_update(selectedPaths)
        self._refresh_table(reselectPaths=selectedPaths)

    def _mark_all(self, shouldDelete: bool) -> None:
        """Mark every backup revision as DELETE (True) or Keep (False)."""
        if shouldDelete:
            self.markedForDelete = {revision.path for revision in self.backupRevisions}
        else:
            self.markedForDelete.clear()
        self._refresh_table()

    def _apply_keep_latest(self) -> None:
        """Apply the 'Keep latest N' rule from the spinbox, marking older revisions for deletion."""
        rawCountText = self.keepLatestVar.get().strip()
        try:
            keepCount = int(rawCountText)
            if keepCount < 0:
                raise ValueError("negative count")
        except ValueError:
            messagebox.showwarning(
                "Invalid Number",
                "Enter a whole number 0 or greater for 'Keep latest'.",
                parent=self,
            )
            return

        _revisionsToKeep, revisionsToDelete = plan_backup_retention(
            self.backupRevisions, keepLatest=keepCount
        )
        self.markedForDelete = {revision.path for revision in revisionsToDelete}
        self._refresh_table()

    def _confirm_and_delete(self) -> None:
        """Prompt for confirmation and delete all backup revisions currently marked DELETE."""
        revisionsToDelete = [
            revision for revision in self.backupRevisions if revision.path in self.markedForDelete
        ]
        if not revisionsToDelete:
            return

        keepCount = len(self.backupRevisions) - len(revisionsToDelete)
        totalBytes = sum(revision.sizeBytes for revision in revisionsToDelete)
        extraCaution = (
            "\n\nWarning: This will delete ALL dated backups for this file."
            if keepCount == 0
            else ""
        )
        confirmed = messagebox.askyesno(
            "Confirm Backup Deletion",
            f"Permanently delete {len(revisionsToDelete)} backup revision(s) "
            f"({format_size_human(totalBytes)}) and keep {keepCount} revision(s)?{extraCaution}",
            parent=self,
        )
        if not confirmed:
            return

        tidyResult = delete_backup_files(
            self.iniPath, [revision.path for revision in revisionsToDelete]
        )
        self._reload_backups()

        if self.onTidiedCallback:
            self.onTidiedCallback(tidyResult)

        if tidyResult.failedDeletions:
            failureLines = "\n".join(
                f"• {failedPath.name}: {reason}"
                for failedPath, reason in tidyResult.failedDeletions
            )
            messagebox.showwarning(
                "Some Backups Could Not Be Deleted",
                f"Deleted {len(tidyResult.deletedPaths)} backup(s), "
                f"but {len(tidyResult.failedDeletions)} failed:\n\n{failureLines}",
                parent=self,
            )
        else:
            messagebox.showinfo(
                "Backups Tidied",
                f"Deleted {len(tidyResult.deletedPaths)} backup revision(s) "
                f"({format_size_human(tidyResult.bytesFreed)} freed).\n"
                f"{len(tidyResult.keptPaths)} revision(s) kept.",
                parent=self,
            )


def run_gui(iniPath: Path | None = None) -> None:
    """Create the root Tk window and start the Scenery Manager desktop event loop.

    Parameters:
        iniPath: Optional initial path to scenery_packs.ini.
    """
    rootWindow = tk.Tk()
    SceneryManagerApp(rootWindow, iniPath=iniPath)
    rootWindow.mainloop()
