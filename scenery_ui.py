"""Tkinter desktop UI for inspecting, reordering, toggling, and backing up scenery_packs.ini."""

from __future__ import annotations

import copy
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from scenery_core import (
    DEFAULT_INI_PATH,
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
    load_scenery_file,
    save_scenery_file,
    sort_entries,
)


CATEGORY_FILTER_ALL = "All Categories"
CATEGORY_FILTER_ISSUES = "Issues Only"
CATEGORY_FILTER_SIMHEAVEN_GROUP = "simHeaven (All)"

# KDE Breeze Dark palette (matches ~/.config/kdeglobals)
THEME = {
    "window_bg": "#202326",
    "surface_bg": "#292c30",
    "view_bg": "#141618",
    "view_alt_bg": "#1d1f22",
    "border": "#3a3f44",
    "hover_bg": "#34393e",
    "pressed_bg": "#1e5774",
    "fg": "#fcfcfc",
    "muted_fg": "#a1a9b1",
    "disabled_fg": "#7d858d",
    "accent": "#3daee9",
    "accent_dark": "#1e5774",
    "error_fg": "#f17985",
    "error_bg": "#3d1e22",
    "warning_fg": "#f6a244",
    "warning_bg": "#3b2d18",
    "info_fg": "#7ec8f2",
    "info_bg": "#1b2f3d",
    "global_bg": "#1e3c4f",
    "disabled_row_bg": "#1a1c1f",
}


class SceneryManagerApp:
    def __init__(self, root: tk.Tk, ini_path: Path | None = None) -> None:
        self.root = root
        self.root.title("X-Plane 12 Scenery Manager")
        self.root.geometry("1180x760")
        self.root.minsize(920, 560)

        self.scenery_file: SceneryFile | None = None
        self.report: CheckReport = CheckReport()
        self.undo_stack: list[list[SceneryEntry]] = []
        self.dirty: bool = False
        self._iid_to_index: dict[str, int] = {}
        self._issue_iid_to_entry_index: dict[str, int | None] = {}

        self.path_var = tk.StringVar(value=str(ini_path or DEFAULT_INI_PATH))
        self.search_var = tk.StringVar()
        self.category_var = tk.StringVar(value=CATEGORY_FILTER_ALL)
        self.severity_var = tk.StringVar(value="All")
        self.status_var = tk.StringVar(value="Ready.")

        self._configure_styles()
        self._build_layout()
        self._bind_shortcuts()

        target = Path(self.path_var.get())
        if target.exists():
            self.load_file(target)

    def _configure_styles(self) -> None:
        t = THEME
        self.root.configure(bg=t["window_bg"])

        # Style Tk Combobox dropdown popup (not controlled by ttk alone)
        self.root.option_add("*TCombobox*Listbox.background", t["view_bg"])
        self.root.option_add("*TCombobox*Listbox.foreground", t["fg"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", t["accent_dark"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", t["fg"])
        self.root.option_add("*TCombobox*Listbox.font", "TkDefaultFont")

        style = ttk.Style(self.root)
        available = style.theme_names()
        for preferred in ("clam", "alt", "default"):
            if preferred in available:
                style.theme_use(preferred)
                break

        style.configure(
            ".",
            background=t["window_bg"],
            foreground=t["fg"],
            fieldbackground=t["view_bg"],
            bordercolor=t["border"],
            darkcolor=t["window_bg"],
            lightcolor=t["surface_bg"],
            troughcolor=t["view_bg"],
            focuscolor=t["accent"],
            insertcolor=t["fg"],
        )

        style.configure("TFrame", background=t["window_bg"])
        style.configure("TLabel", background=t["window_bg"], foreground=t["fg"])
        style.configure("Muted.TLabel", background=t["window_bg"], foreground=t["muted_fg"])
        style.configure("TSeparator", background=t["border"])
        style.configure("TPanedwindow", background=t["window_bg"])
        style.configure("Sash", sashthickness=5, gripcount=0, background=t["border"])

        style.configure(
            "TButton",
            background=t["surface_bg"],
            foreground=t["fg"],
            bordercolor=t["border"],
            lightcolor=t["surface_bg"],
            darkcolor=t["window_bg"],
            padding=(8, 4),
        )
        style.map(
            "TButton",
            background=[
                ("disabled", t["window_bg"]),
                ("pressed", t["pressed_bg"]),
                ("active", t["hover_bg"]),
            ],
            foreground=[("disabled", t["disabled_fg"])],
            bordercolor=[("focus", t["accent"]), ("active", t["accent"])],
        )

        style.configure(
            "Save.TButton",
            font=("TkDefaultFont", 9, "bold"),
            background=t["accent_dark"],
            foreground=t["fg"],
            bordercolor=t["accent"],
            padding=(10, 4),
        )
        style.map(
            "Save.TButton",
            background=[
                ("disabled", t["window_bg"]),
                ("pressed", "#164158"),
                ("active", "#28769c"),
            ],
            foreground=[("disabled", t["disabled_fg"])],
            bordercolor=[("active", t["accent"])],
        )

        style.configure(
            "TEntry",
            fieldbackground=t["view_bg"],
            foreground=t["fg"],
            insertcolor=t["fg"],
            bordercolor=t["border"],
            lightcolor=t["view_bg"],
            darkcolor=t["view_bg"],
            padding=4,
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", t["accent"])],
            lightcolor=[("focus", t["accent"])],
            darkcolor=[("focus", t["accent"])],
        )

        style.configure(
            "TCombobox",
            fieldbackground=t["view_bg"],
            background=t["surface_bg"],
            foreground=t["fg"],
            arrowcolor=t["fg"],
            bordercolor=t["border"],
            lightcolor=t["surface_bg"],
            darkcolor=t["window_bg"],
            padding=3,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", t["view_bg"])],
            foreground=[("readonly", t["fg"])],
            background=[("active", t["hover_bg"])],
            arrowcolor=[("active", t["accent"])],
            bordercolor=[("focus", t["accent"]), ("active", t["accent"])],
        )

        style.configure(
            "TRadiobutton",
            background=t["window_bg"],
            foreground=t["fg"],
            indicatorbackground=t["view_bg"],
            indicatorcolor=t["view_bg"],
            indicatormargin=4,
        )
        style.map(
            "TRadiobutton",
            background=[("active", t["window_bg"])],
            indicatorcolor=[("selected", t["accent"]), ("pressed", t["accent_dark"])],
        )

        style.configure(
            "TNotebook",
            background=t["window_bg"],
            bordercolor=t["border"],
            tabmargins=(2, 4, 2, 0),
        )
        style.configure(
            "TNotebook.Tab",
            background=t["surface_bg"],
            foreground=t["muted_fg"],
            bordercolor=t["border"],
            padding=(12, 5),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", t["window_bg"]), ("active", t["hover_bg"])],
            foreground=[("selected", t["fg"]), ("active", t["fg"])],
            bordercolor=[("selected", t["accent"])],
        )

        style.configure(
            "TScrollbar",
            background=t["surface_bg"],
            troughcolor=t["view_bg"],
            bordercolor=t["window_bg"],
            arrowcolor=t["muted_fg"],
            lightcolor=t["surface_bg"],
            darkcolor=t["surface_bg"],
        )
        style.map(
            "TScrollbar",
            background=[("pressed", t["accent_dark"]), ("active", t["hover_bg"])],
            arrowcolor=[("active", t["fg"])],
        )

        style.configure(
            "Treeview",
            background=t["view_bg"],
            fieldbackground=t["view_bg"],
            foreground=t["fg"],
            bordercolor=t["border"],
            lightcolor=t["view_bg"],
            darkcolor=t["view_bg"],
            rowheight=24,
        )
        style.map(
            "Treeview",
            background=[("selected", t["accent_dark"])],
            foreground=[("selected", t["fg"])],
        )
        style.configure(
            "Treeview.Heading",
            background=t["surface_bg"],
            foreground=t["fg"],
            bordercolor=t["border"],
            lightcolor=t["surface_bg"],
            darkcolor=t["window_bg"],
            font=("TkDefaultFont", 9, "bold"),
            padding=(6, 4),
        )
        style.map(
            "Treeview.Heading",
            background=[("active", t["hover_bg"]), ("pressed", t["pressed_bg"])],
        )

    def _build_layout(self) -> None:
        # Top file bar
        file_bar = ttk.Frame(self.root, padding=(10, 8, 10, 4))
        file_bar.pack(fill=tk.X)

        ttk.Label(file_bar, text="scenery_packs.ini:").pack(side=tk.LEFT, padx=(0, 6))
        path_entry = ttk.Entry(file_bar, textvariable=self.path_var)
        path_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        path_entry.bind("<Return>", lambda _e: self.load_file(Path(self.path_var.get())))

        ttk.Button(file_bar, text="Browse...", command=self._browse_file).pack(side=tk.LEFT, padx=2)
        ttk.Button(file_bar, text="Reload", command=self._reload).pack(side=tk.LEFT, padx=2)
        ttk.Button(file_bar, text="Backup Now", command=self._backup_now).pack(side=tk.LEFT, padx=2)
        self.save_btn = ttk.Button(
            file_bar, text="Save", style="Save.TButton", command=self._save
        )
        self.save_btn.pack(side=tk.LEFT, padx=(6, 0))

        # Action & filter toolbar
        tool_bar = ttk.Frame(self.root, padding=(10, 4, 10, 6))
        tool_bar.pack(fill=tk.X)

        ttk.Label(tool_bar, text="Search:").pack(side=tk.LEFT, padx=(0, 4))
        search_entry = ttk.Entry(tool_bar, textvariable=self.search_var, width=22)
        search_entry.pack(side=tk.LEFT, padx=(0, 8))
        self.search_var.trace_add("write", lambda *_: self._refresh_tree())

        filter_values = [
            CATEGORY_FILTER_ALL,
            CATEGORY_FILTER_ISSUES,
            CATEGORY_FILTER_SIMHEAVEN_GROUP,
            *[c.label for c in Category],
        ]
        ttk.Label(tool_bar, text="Filter:").pack(side=tk.LEFT, padx=(0, 4))
        cat_combo = ttk.Combobox(
            tool_bar, textvariable=self.category_var, values=filter_values, state="readonly", width=20
        )
        cat_combo.pack(side=tk.LEFT, padx=(0, 10))
        cat_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_tree())

        ttk.Separator(tool_bar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)

        ttk.Button(tool_bar, text="Enable", command=lambda: self._set_selected_enabled(True)).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(tool_bar, text="Disable", command=lambda: self._set_selected_enabled(False)).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(tool_bar, text="▲ Up", width=6, command=lambda: self._move_selected(-1)).pack(
            side=tk.LEFT, padx=(8, 2)
        )
        ttk.Button(tool_bar, text="▼ Down", width=7, command=lambda: self._move_selected(1)).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(tool_bar, text="Top", width=5, command=lambda: self._move_selected_edge(top=True)).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(tool_bar, text="Bottom", width=7, command=lambda: self._move_selected_edge(top=False)).pack(
            side=tk.LEFT, padx=2
        )

        ttk.Separator(tool_bar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)
        ttk.Button(tool_bar, text="Auto-Sort", command=self._auto_sort).pack(side=tk.LEFT, padx=2)
        self.undo_btn = ttk.Button(tool_bar, text="Undo", command=self._undo, state=tk.DISABLED)
        self.undo_btn.pack(side=tk.LEFT, padx=2)

        # Vertical PanedWindow: scenery list on top, checks/unlisted on bottom
        paned = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 6))

        # --- Top pane: scenery entries ---
        list_frame = ttk.Frame(paned)
        paned.add(list_frame, weight=3)

        columns = ("pos", "status", "category", "name", "disk", "issues")
        self.tree = ttk.Treeview(
            list_frame, columns=columns, show="headings", selectmode="extended"
        )
        self.tree.heading("pos", text="#", anchor=tk.E)
        self.tree.heading("status", text="Status", anchor=tk.CENTER)
        self.tree.heading("category", text="Category", anchor=tk.W)
        self.tree.heading("name", text="Scenery Pack", anchor=tk.W)
        self.tree.heading("disk", text="Disk", anchor=tk.W)
        self.tree.heading("issues", text="Check Notes", anchor=tk.W)

        self.tree.column("pos", width=48, minwidth=40, stretch=False, anchor=tk.E)
        self.tree.column("status", width=80, minwidth=68, stretch=False, anchor=tk.CENTER)
        self.tree.column("category", width=138, minwidth=110, stretch=False, anchor=tk.W)
        self.tree.column("name", width=420, minwidth=220, stretch=True, anchor=tk.W)
        self.tree.column("disk", width=132, minwidth=95, stretch=False, anchor=tk.W)
        self.tree.column("issues", width=290, minwidth=150, stretch=True, anchor=tk.W)

        self.tree.tag_configure(
            "disabled",
            foreground=THEME["disabled_fg"],
            background=THEME["disabled_row_bg"],
        )
        self.tree.tag_configure("error", foreground=THEME["error_fg"], background=THEME["error_bg"])
        self.tree.tag_configure(
            "warning", foreground=THEME["warning_fg"], background=THEME["warning_bg"]
        )
        self.tree.tag_configure("info", foreground=THEME["info_fg"], background=THEME["info_bg"])
        self.tree.tag_configure(
            "global_airports",
            foreground=THEME["fg"],
            background=THEME["global_bg"],
            font=("TkDefaultFont", 9, "bold"),
        )

        yscroll = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.tree.yview)
        xscroll = ttk.Scrollbar(list_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)

        self.tree.bind("<Double-1>", self._on_double_click)

        # --- Bottom pane: notebook ---
        self.notebook = ttk.Notebook(paned)
        paned.add(self.notebook, weight=2)

        # Tab 1: Validation Issues
        issues_tab = ttk.Frame(self.notebook, padding=4)
        self.notebook.add(issues_tab, text="Issues (0)")

        sev_bar = ttk.Frame(issues_tab)
        sev_bar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(sev_bar, text="Severity:").pack(side=tk.LEFT, padx=(0, 6))
        for sev_label in ("All", "Error", "Warning", "Info"):
            ttk.Radiobutton(
                sev_bar,
                text=sev_label,
                value=sev_label,
                variable=self.severity_var,
                command=self._refresh_issues,
            ).pack(side=tk.LEFT, padx=4)
        ttk.Label(
            sev_bar,
            text="(Click an issue to jump to the pack)",
            style="Muted.TLabel",
        ).pack(side=tk.RIGHT, padx=4)

        issue_cols = ("severity", "line", "pack", "message")
        self.issues_tree = ttk.Treeview(
            issues_tab, columns=issue_cols, show="headings", selectmode="browse"
        )
        self.issues_tree.heading("severity", text="Severity", anchor=tk.CENTER)
        self.issues_tree.heading("line", text="#", anchor=tk.E)
        self.issues_tree.heading("pack", text="Pack", anchor=tk.W)
        self.issues_tree.heading("message", text="Details", anchor=tk.W)

        self.issues_tree.column("severity", width=80, stretch=False, anchor=tk.CENTER)
        self.issues_tree.column("line", width=48, stretch=False, anchor=tk.E)
        self.issues_tree.column("pack", width=290, stretch=False, anchor=tk.W)
        self.issues_tree.column("message", width=660, stretch=True, anchor=tk.W)

        self.issues_tree.tag_configure(
            "error", foreground=THEME["error_fg"], background=THEME["error_bg"]
        )
        self.issues_tree.tag_configure(
            "warning", foreground=THEME["warning_fg"], background=THEME["warning_bg"]
        )
        self.issues_tree.tag_configure(
            "info", foreground=THEME["info_fg"], background=THEME["info_bg"]
        )

        iyscroll = ttk.Scrollbar(issues_tab, orient=tk.VERTICAL, command=self.issues_tree.yview)
        self.issues_tree.configure(yscrollcommand=iyscroll.set)
        self.issues_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        iyscroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.issues_tree.bind("<<TreeviewSelect>>", self._on_issue_select)

        # Tab 2: Unlisted Folders
        unlisted_tab = ttk.Frame(self.notebook, padding=4)
        self.notebook.add(unlisted_tab, text="Unlisted Folders (0)")

        ul_bar = ttk.Frame(unlisted_tab)
        ul_bar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(
            ul_bar, text="Folders/symlinks in Custom Scenery not currently in scenery_packs.ini:"
        ).pack(side=tk.LEFT)
        ttk.Button(
            ul_bar, text="Add Selected to INI", command=self._add_selected_unlisted
        ).pack(side=tk.RIGHT, padx=2)
        ttk.Button(
            ul_bar, text="Add Selected (Disabled)", command=lambda: self._add_selected_unlisted(enabled=False)
        ).pack(side=tk.RIGHT, padx=2)

        ul_cols = ("folder", "category")
        self.unlisted_tree = ttk.Treeview(
            unlisted_tab, columns=ul_cols, show="headings", selectmode="extended"
        )
        self.unlisted_tree.heading("folder", text="Folder / Symlink Name", anchor=tk.W)
        self.unlisted_tree.heading("category", text="Detected Category", anchor=tk.W)
        self.unlisted_tree.column("folder", width=500, stretch=True, anchor=tk.W)
        self.unlisted_tree.column("category", width=200, stretch=False, anchor=tk.W)

        uyscroll = ttk.Scrollbar(unlisted_tab, orient=tk.VERTICAL, command=self.unlisted_tree.yview)
        self.unlisted_tree.configure(yscrollcommand=uyscroll.set)
        self.unlisted_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        uyscroll.pack(side=tk.RIGHT, fill=tk.Y)

        # Status bar
        status_bar = ttk.Frame(self.root, padding=(10, 4, 10, 6))
        status_bar.pack(fill=tk.X)
        ttk.Label(status_bar, textvariable=self.status_var).pack(side=tk.LEFT)

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-s>", lambda _e: self._save())
        self.root.bind("<Control-z>", lambda _e: self._undo())
        self.root.bind("<Control-r>", lambda _e: self._reload())
        self.tree.bind("<space>", lambda _e: self._toggle_selected())
        self.tree.bind("<Alt-Up>", lambda _e: self._move_selected(-1))
        self.tree.bind("<Alt-Down>", lambda _e: self._move_selected(1))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # --- File operations ---

    def _browse_file(self) -> None:
        initial = Path(self.path_var.get())
        chosen = filedialog.askopenfilename(
            title="Select X-Plane scenery_packs.ini",
            initialdir=str(initial.parent if initial.parent.exists() else Path.home()),
            filetypes=[("INI files", "*.ini"), ("All files", "*.*")],
        )
        if not chosen:
            return
        if not self._confirm_discard_if_dirty():
            return
        self.path_var.set(chosen)
        self.load_file(Path(chosen))

    def _reload(self) -> None:
        if not self._confirm_discard_if_dirty():
            return
        self.load_file(Path(self.path_var.get()))

    def load_file(self, path: Path) -> None:
        if not path.exists():
            messagebox.showerror("File Not Found", f"Could not find:\n{path}")
            return
        try:
            self.scenery_file = load_scenery_file(path)
        except OSError as exc:
            messagebox.showerror("Load Error", f"Failed to read {path}:\n{exc}")
            return

        self.path_var.set(str(path))
        self.undo_stack.clear()
        self.dirty = False
        self._run_checks_and_refresh()

    def _backup_now(self) -> None:
        if not self.scenery_file or not self.scenery_file.path.exists():
            messagebox.showwarning("No File", "No scenery_packs.ini file is loaded.")
            return
        try:
            bak = backup_scenery_file(self.scenery_file.path)
        except OSError as exc:
            messagebox.showerror("Backup Error", f"Failed to create backup:\n{exc}")
            return
        messagebox.showinfo("Backup Created", f"Backup saved to:\n{bak}")
        self._update_status(f"Backed up to {bak.name}")

    def _save(self) -> None:
        if not self.scenery_file:
            return
        try:
            bak = save_scenery_file(self.scenery_file, create_backup=True)
        except OSError as exc:
            messagebox.showerror("Save Error", f"Failed to save {self.scenery_file.path}:\n{exc}")
            return
        self.dirty = False
        self._run_checks_and_refresh()
        msg = f"Saved {self.scenery_file.path.name}"
        if bak:
            msg += f" (backup: {bak.name})"
        self._update_status(msg)
        messagebox.showinfo("Saved", msg)

    def _confirm_discard_if_dirty(self) -> bool:
        if not self.dirty:
            return True
        return messagebox.askyesno(
            "Unsaved Changes",
            "You have unsaved changes. Discard them and continue?",
        )

    def _on_close(self) -> None:
        if self._confirm_discard_if_dirty():
            self.root.destroy()

    # --- Editing operations ---

    def _push_undo(self) -> None:
        if not self.scenery_file:
            return
        self.undo_stack.append(copy.deepcopy(self.scenery_file.entries))
        if len(self.undo_stack) > 50:
            self.undo_stack.pop(0)
        self.dirty = True
        self.undo_btn.configure(state=tk.NORMAL)

    def _undo(self) -> None:
        if not self.scenery_file or not self.undo_stack:
            return
        self.scenery_file.entries = self.undo_stack.pop()
        self.dirty = bool(self.undo_stack)
        if not self.undo_stack:
            self.undo_btn.configure(state=tk.DISABLED)
        self._run_checks_and_refresh()
        self._update_status("Undid last change.")

    def _selected_entry_indices(self) -> list[int]:
        indices = [
            self._iid_to_index[iid]
            for iid in self.tree.selection()
            if iid in self._iid_to_index
        ]
        return sorted(indices)

    def _reselect_indices(self, target_indices: set[int]) -> None:
        iids = [iid for iid, idx in self._iid_to_index.items() if idx in target_indices]
        if iids:
            self.tree.selection_set(iids)
            self.tree.see(iids[0])

    def _on_double_click(self, event: tk.Event) -> None:
        region = self.tree.identify_region(event.x, event.y)
        if region != "cell":
            return
        self._toggle_selected()

    def _toggle_selected(self) -> None:
        if not self.scenery_file:
            return
        indices = self._selected_entry_indices()
        if not indices:
            return
        self._push_undo()
        for idx in indices:
            self.scenery_file.entries[idx].enabled = not self.scenery_file.entries[idx].enabled
        self._run_checks_and_refresh(reselect=set(indices))

    def _set_selected_enabled(self, enabled: bool) -> None:
        if not self.scenery_file:
            return
        indices = self._selected_entry_indices()
        if not indices:
            return
        if all(self.scenery_file.entries[i].enabled == enabled for i in indices):
            return
        self._push_undo()
        for idx in indices:
            self.scenery_file.entries[idx].enabled = enabled
        self._run_checks_and_refresh(reselect=set(indices))

    def _move_selected(self, delta: int) -> None:
        if not self.scenery_file:
            return
        indices = self._selected_entry_indices()
        if not indices:
            return
        entries = self.scenery_file.entries
        new_selected = set(indices)

        if delta < 0:
            if indices[0] == 0:
                return
            self._push_undo()
            for idx in indices:
                entries[idx - 1], entries[idx] = entries[idx], entries[idx - 1]
            new_selected = {i - 1 for i in indices}
        else:
            if indices[-1] >= len(entries) - 1:
                return
            self._push_undo()
            for idx in reversed(indices):
                entries[idx + 1], entries[idx] = entries[idx], entries[idx + 1]
            new_selected = {i + 1 for i in indices}

        self._run_checks_and_refresh(reselect=new_selected)

    def _move_selected_edge(self, top: bool) -> None:
        if not self.scenery_file:
            return
        indices = self._selected_entry_indices()
        if not indices:
            return
        entries = self.scenery_file.entries
        selected_set = set(indices)
        moving = [e for i, e in enumerate(entries) if i in selected_set]
        rest = [e for i, e in enumerate(entries) if i not in selected_set]
        new_order = (moving + rest) if top else (rest + moving)
        if new_order == entries:
            return
        self._push_undo()
        self.scenery_file.entries = new_order
        if top:
            new_selected = set(range(len(moving)))
        else:
            new_selected = set(range(len(rest), len(entries)))
        self._run_checks_and_refresh(reselect=new_selected)

    def _auto_sort(self) -> None:
        if not self.scenery_file:
            return
        sorted_list = sort_entries(self.scenery_file.entries)
        if [e.raw_path for e in sorted_list] == [e.raw_path for e in self.scenery_file.entries]:
            messagebox.showinfo("Auto-Sort", "Entries are already in the recommended order.")
            return
        confirm = messagebox.askyesno(
            "Auto-Sort Scenery",
            "Reorder all scenery packs according to X-Plane 12, simHeaven, "
            "XPMapEnhancement, and AutoOrtho priority rules?\n\n"
            "(Enabled/disabled states are preserved. You can Undo or inspect before saving.)",
        )
        if not confirm:
            return
        self._push_undo()
        self.scenery_file.entries = sorted_list
        self._run_checks_and_refresh()
        self._update_status("Auto-sorted entries. Review and click Save to apply.")

    def _add_selected_unlisted(self, enabled: bool = True) -> None:
        if not self.scenery_file:
            return
        selection = self.unlisted_tree.selection()
        if not selection:
            return
        self._push_undo()
        added_indices: set[int] = set()
        for iid in selection:
            vals = self.unlisted_tree.item(iid, "values")
            if not vals:
                continue
            folder_name = vals[0]
            add_unlisted_folder(self.scenery_file, folder_name, enabled=enabled)
            added_indices.add(len(self.scenery_file.entries) - 1)
        self._run_checks_and_refresh(reselect=added_indices)
        self._update_status(
            f"Added {len(added_indices)} folder(s). Use Auto-Sort or Move Up/Down, then Save."
        )

    # --- Refresh & rendering ---

    def _run_checks_and_refresh(self, reselect: set[int] | None = None) -> None:
        if not self.scenery_file:
            return
        self.report = check_scenery_file(self.scenery_file)
        self._refresh_tree(reselect=reselect)
        self._refresh_issues()
        self._refresh_unlisted()
        self._update_status()

    def _matches_filter(self, idx: int, entry: SceneryEntry) -> bool:
        query = self.search_var.get().strip().lower()
        if query:
            haystack = f"{entry.name} {entry.category.label} {entry.disk_status.value}".lower()
            if query not in haystack:
                return False

        cat_filter = self.category_var.get()
        if cat_filter == CATEGORY_FILTER_ALL:
            return True
        if cat_filter == CATEGORY_FILTER_ISSUES:
            return idx in self.report.entry_issues
        if cat_filter == CATEGORY_FILTER_SIMHEAVEN_GROUP:
            return entry.category in (Category.SIMHEAVEN, Category.SIMHEAVEN_DISABLE)
        return entry.category.label == cat_filter

    def _refresh_tree(self, reselect: set[int] | None = None) -> None:
        self.tree.delete(*self.tree.get_children())
        self._iid_to_index.clear()
        if not self.scenery_file:
            return

        for idx, entry in enumerate(self.scenery_file.entries):
            if not self._matches_filter(idx, entry):
                continue

            entry_issues = self.report.entry_issues.get(idx, [])
            status_text = "Enabled" if entry.enabled else "Disabled"
            disk_text = entry.disk_status.value
            if entry.is_symlink and entry.disk_status == DiskStatus.OK:
                disk_text = "OK (symlink)"

            issue_summary = ""
            row_tag = ""
            if entry_issues:
                severities = {i.severity for i in entry_issues}
                if Severity.ERROR in severities:
                    row_tag = "error"
                    issue_summary = f"[ERROR] {entry_issues[0].message}"
                elif Severity.WARNING in severities:
                    row_tag = "warning"
                    issue_summary = f"[WARN] {entry_issues[0].message}"
                else:
                    row_tag = "info"
                    issue_summary = f"[INFO] {entry_issues[0].message}"
                if len(entry_issues) > 1:
                    issue_summary += f" (+{len(entry_issues) - 1} more)"

            tags: tuple[str, ...]
            if entry.category == Category.GLOBAL_AIRPORTS and entry.enabled:
                tags = ("global_airports",)
            elif not entry.enabled:
                tags = ("disabled",)
            elif row_tag:
                tags = (row_tag,)
            else:
                tags = ()

            iid = self.tree.insert(
                "",
                tk.END,
                values=(
                    idx + 1,
                    status_text,
                    entry.category.label,
                    entry.name,
                    disk_text,
                    issue_summary,
                ),
                tags=tags,
            )
            self._iid_to_index[iid] = idx

        if reselect:
            self._reselect_indices(reselect)

    def _refresh_issues(self) -> None:
        self.issues_tree.delete(*self.issues_tree.get_children())
        self._issue_iid_to_entry_index.clear()

        sev_filter = self.severity_var.get().lower()
        for issue in self.report.issues:
            if sev_filter != "all" and issue.severity.value != sev_filter:
                continue
            line_text = str(issue.line_index + 1) if issue.line_index is not None else "-"
            iid = self.issues_tree.insert(
                "",
                tk.END,
                values=(
                    issue.severity.value.upper(),
                    line_text,
                    issue.entry_name or "(general)",
                    issue.message,
                ),
                tags=(issue.severity.value,),
            )
            self._issue_iid_to_entry_index[iid] = issue.line_index

        total_issues = len(self.report.issues)
        self.notebook.tab(0, text=f"Issues ({total_issues})")

    def _refresh_unlisted(self) -> None:
        self.unlisted_tree.delete(*self.unlisted_tree.get_children())
        for folder in self.report.unlisted_folders:
            cat = classify_by_name(folder)
            cat_label = cat.label if cat else "Unclassified"
            self.unlisted_tree.insert("", tk.END, values=(folder, cat_label))
        self.notebook.tab(1, text=f"Unlisted Folders ({len(self.report.unlisted_folders)})")

    def _on_issue_select(self, _event: tk.Event) -> None:
        sel = self.issues_tree.selection()
        if not sel:
            return
        entry_idx = self._issue_iid_to_entry_index.get(sel[0])
        if entry_idx is None:
            return

        # If currently filtered out, reset filters so user can see the target row
        if not any(idx == entry_idx for idx in self._iid_to_index.values()):
            self.search_var.set("")
            self.category_var.set(CATEGORY_FILTER_ALL)
            self._refresh_tree()

        self._reselect_indices({entry_idx})

    def _update_status(self, prefix: str | None = None) -> None:
        if not self.scenery_file:
            self.status_var.set(prefix or "No file loaded.")
            return
        total = len(self.scenery_file.entries)
        enabled = sum(1 for e in self.scenery_file.entries if e.enabled)
        disabled = total - enabled
        dirty_text = " | UNSAVED CHANGES" if self.dirty else ""
        base = (
            f"{total} packs ({enabled} enabled, {disabled} disabled) | "
            f"{self.report.error_count} error(s), "
            f"{self.report.warning_count} warning(s), "
            f"{self.report.info_count} info{dirty_text}"
        )
        self.status_var.set(f"{prefix}  —  {base}" if prefix else base)
        title = "X-Plane 12 Scenery Manager"
        self.root.title(f"*{title}" if self.dirty else title)


def run_gui(ini_path: Path | None = None) -> None:
    root = tk.Tk()
    SceneryManagerApp(root, ini_path=ini_path)
    root.mainloop()
