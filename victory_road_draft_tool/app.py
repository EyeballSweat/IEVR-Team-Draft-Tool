"""
Victory Road Draft Tool

Features:
- Loads players from data/players.json and formations from data/formations.json
- Requires selecting a formation before drafting starters/bench
- Drafts 11 starters + 5 bench with no duplicates
- Filtering/searching player list
- Exports selected team to exports/team_<timestamp>.json

Data files (relative to project root or bundled exe):
- data/players.json
- data/formations.json
- images/<sprites>

Packaging:
- pyinstaller --noconsole --onefile --add-data "data;data" --add-data "images;images" app.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from PIL import Image, ImageTk


# -------------------------
# Path helpers (PyInstaller)
# -------------------------


def app_base_dir() -> Path:
    """
    Returns the base directory where data/ and images/ are located.
    Works for both:
    - running from source
    - running from a PyInstaller onefile exe
    """
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


# -------------------------
# Domain models
# -------------------------


@dataclass(frozen=True)
class Player:
    id: str
    name_sub: str
    name_dub: str
    image: str
    element: str
    position: str
    team: Optional[str]
    is_scout: bool
    debut_game: str

    def display_name(self) -> str:
        return f"{self.name_sub} / {self.name_dub}"

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Player":
        required = ["id", "name_sub", "name_dub", "image", "element", "position", "team", "is_scout", "debut_game"]
        missing = [k for k in required if k not in d]
        if missing:
            raise ValueError(f"Player missing keys: {missing}")

        if not isinstance(d["id"], str) or not d["id"].strip():
            raise ValueError("Player 'id' must be a non-empty string.")
        if not isinstance(d["name_sub"], str) or not d["name_sub"].strip():
            raise ValueError(f"Player '{d.get('id', '?')}' name_sub must be a non-empty string.")
        if not isinstance(d["name_dub"], str) or not d["name_dub"].strip():
            raise ValueError(f"Player '{d.get('id', '?')}' name_dub must be a non-empty string.")
        if not isinstance(d["image"], str) or not d["image"].strip():
            raise ValueError(f"Player '{d['id']}' image must be a non-empty string.")
        if not isinstance(d["element"], str):
            raise ValueError(f"Player '{d['id']}' element must be a string.")
        if not isinstance(d["position"], str):
            raise ValueError(f"Player '{d['id']}' position must be a string.")
        if d["team"] is not None and not isinstance(d["team"], str):
            raise ValueError(f"Player '{d['id']}' team must be string or null.")
        if not isinstance(d["is_scout"], bool):
            raise ValueError(f"Player '{d['id']}' is_scout must be boolean.")
        if not isinstance(d["debut_game"], str):
            raise ValueError(f"Player '{d['id']}' debut_game must be a string.")

        return Player(
            id=d["id"],
            name_sub=d["name_sub"],
            name_dub=d["name_dub"],
            image=d["image"],
            element=d["element"],
            position=d["position"],
            team=d["team"],
            is_scout=d["is_scout"],
            debut_game=d["debut_game"],
        )


@dataclass(frozen=True)
class FormationSlot:
    label: str
    allowed_positions: Optional[Tuple[str, ...]] = None

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "FormationSlot":
        if "label" not in d or not isinstance(d["label"], str) or not d["label"].strip():
            raise ValueError("Formation slot must have non-empty 'label' string.")
        allowed_positions = None
        if "allowed_positions" in d:
            ap = d["allowed_positions"]
            if not isinstance(ap, list) or not all(isinstance(x, str) for x in ap):
                raise ValueError(f"Slot '{d['label']}' allowed_positions must be an array of strings.")
            allowed_positions = tuple(ap)
        return FormationSlot(label=d["label"], allowed_positions=allowed_positions)


@dataclass(frozen=True)
class Formation:
    id: str
    name: str
    slots: Tuple[FormationSlot, ...]

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Formation":
        if "id" not in d or not isinstance(d["id"], str) or not d["id"].strip():
            raise ValueError("Formation must have non-empty 'id' string.")
        if "name" not in d or not isinstance(d["name"], str) or not d["name"].strip():
            raise ValueError(f"Formation '{d.get('id', '?')}' must have non-empty 'name' string.")
        if "slots" not in d or not isinstance(d["slots"], list):
            raise ValueError(f"Formation '{d['id']}' must have 'slots' array.")
        slots = tuple(FormationSlot.from_dict(x) for x in d["slots"])
        if len(slots) != 11:
            raise ValueError(f"Formation '{d['id']}' must define exactly 11 slots; got {len(slots)}.")
        return Formation(id=d["id"], name=d["name"], slots=slots)


# -------------------------
# Data loading
# -------------------------


def load_json(path: Path) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"Missing file: {path}")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_players(base: Path) -> List[Player]:
    data_path = base / "data" / "players.json"
    raw = load_json(data_path)
    if not isinstance(raw, list):
        raise ValueError("players.json must be a JSON array.")
    players = [Player.from_dict(x) for x in raw]
    seen: Set[str] = set()
    for p in players:
        if p.id in seen:
            raise ValueError(f"Duplicate player id in players.json: {p.id}")
        seen.add(p.id)

    # Validate image paths exist
    for p in players:
        img_path = base / p.image
        if not img_path.exists():
            raise FileNotFoundError(f"Player image not found for '{p.id}': {img_path}")
    return players


def load_formations(base: Path) -> List[Formation]:
    data_path = base / "data" / "formations.json"
    raw = load_json(data_path)
    if not isinstance(raw, list):
        raise ValueError("formations.json must be a JSON array.")
    formations = [Formation.from_dict(x) for x in raw]
    seen: Set[str] = set()
    for f in formations:
        if f.id in seen:
            raise ValueError(f"Duplicate formation id in formations.json: {f.id}")
        seen.add(f.id)
    return formations


# -------------------------
# GUI utilities
# -------------------------


class ScrollableFrame(ttk.Frame):
    def __init__(self, parent: tk.Widget):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, borderwidth=0, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)

        self.inner.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _on_mousewheel(self, event: tk.Event) -> None:
        if sys.platform.startswith("win"):
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        else:
            self.canvas.yview_scroll(int(-1 * event.delta), "units")


def safe_lower(s: Optional[str]) -> str:
    return (s or "").lower()


# -------------------------
# Main app
# -------------------------


class DraftApp(tk.Tk):
    STARTERS_COUNT = 11
    BENCH_COUNT = 5

    THUMB_SIZE = (56, 56)

    def __init__(self) -> None:
        super().__init__()
        self.title("Victory Road Draft Tool (Offline)")
        self.geometry("1200x720")
        self.minsize(1100, 650)

        self.base = app_base_dir()
        ensure_dir(self.user_exports_dir())

        # Data
        self.players: List[Player] = []
        self.formations: List[Formation] = []
        self.players_by_id: Dict[str, Player] = {}

        # State
        self.selected_formation: Optional[Formation] = None
        self.starters: List[Optional[str]] = [None] * self.STARTERS_COUNT  # player ids
        self.bench: List[Optional[str]] = [None] * self.BENCH_COUNT
        self.active_slot: Optional[Tuple[str, int]] = None  # ("starter"/"bench", index)

        # Images cache (keep references)
        self._thumb_cache: Dict[str, ImageTk.PhotoImage] = {}

        # Filters
        self.search_var = tk.StringVar()
        self.element_var = tk.StringVar(value="(Any)")
        self.position_var = tk.StringVar(value="(Any)")
        self.team_var = tk.StringVar(value="(Any)")
        self.scout_var = tk.StringVar(value="(Any)")  # (Any) / Scout / Not Scout

        # UI
        self._build_ui()

        # Load
        try:
            self._load_all_data()
        except Exception as e:
            messagebox.showerror("Startup Error", str(e))
            raise

        self._refresh_filters_options()
        self._refresh_player_list()
        self._refresh_team_panels()
        self._set_drafting_enabled(False)

    # -------------------------
    # Paths
    # -------------------------

    def user_exports_dir(self) -> Path:
        """
        Export destination.
        For source run: <project>/exports
        For exe: next to exe, create exports/
        """
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            return exe_dir / "exports"
        return self.base / "exports"

    # -------------------------
    # Data load
    # -------------------------

    def _load_all_data(self) -> None:
        self.players = load_players(self.base)
        self.formations = load_formations(self.base)
        self.players_by_id = {p.id: p for p in self.players}

        self.formation_combo["values"] = [f"{f.name} ({f.id})" for f in self.formations]
        self.formation_combo.set("")

    # -------------------------
    # UI build
    # -------------------------

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1, uniform="col")
        self.columnconfigure(1, weight=1, uniform="col")
        self.columnconfigure(2, weight=2, uniform="col")
        self.rowconfigure(0, weight=1)

        left = ttk.Frame(self, padding=10)
        mid = ttk.Frame(self, padding=10)
        right = ttk.Frame(self, padding=10)

        left.grid(row=0, column=0, sticky="nsew")
        mid.grid(row=0, column=1, sticky="nsew")
        right.grid(row=0, column=2, sticky="nsew")

        # --- Left: formation + team panels ---
        lf = ttk.LabelFrame(left, text="1) Pick Formation (Required)", padding=10)
        lf.pack(fill="x", pady=(0, 10))

        self.formation_combo = ttk.Combobox(lf, state="readonly", width=40)
        self.formation_combo.pack(side="left", fill="x", expand=True)
        self.formation_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_select_formation())
        ttk.Button(lf, text="Select", command=self._on_select_formation).pack(side="left", padx=(8, 0))

        self.formation_info = ttk.Label(left, text="No formation selected.", wraplength=330, justify="left")
        self.formation_info.pack(fill="x", pady=(0, 10))

        starters_box = ttk.LabelFrame(left, text="Starters (11)", padding=10)
        starters_box.pack(fill="both", expand=True, pady=(0, 10))

        self.starters_frame = ttk.Frame(starters_box)
        self.starters_frame.pack(fill="both", expand=True)

        bench_box = ttk.LabelFrame(left, text="Bench (5)", padding=10)
        bench_box.pack(fill="x")

        self.bench_frame = ttk.Frame(bench_box)
        self.bench_frame.pack(fill="x")

        actions = ttk.LabelFrame(left, text="Actions", padding=10)
        actions.pack(fill="x", pady=(10, 0))
        ttk.Button(actions, text="Export Team (JSON)", command=self._export_team).pack(fill="x", pady=(0, 6))
        ttk.Button(actions, text="Reset Team", command=self._reset_team).pack(fill="x")

        # --- Middle: slot selection instructions + details ---
        mid_box = ttk.LabelFrame(mid, text="2) Choose Slot Then Pick Player", padding=10)
        mid_box.pack(fill="both", expand=True)

        self.active_slot_label = ttk.Label(mid_box, text="Active Slot: (none)")
        self.active_slot_label.pack(anchor="w")

        self.slot_rules_label = ttk.Label(mid_box, text="Slot rules will appear here.", wraplength=360, justify="left")
        self.slot_rules_label.pack(anchor="w", pady=(6, 12))

        self.player_detail = ttk.LabelFrame(mid_box, text="Player Details", padding=10)
        self.player_detail.pack(fill="both", expand=True)

        self.detail_name = ttk.Label(self.player_detail, text="Name: -", wraplength=340, justify="left")
        self.detail_name.pack(anchor="w")
        self.detail_meta = ttk.Label(self.player_detail, text="Element/Position/Team/Scout/Debut: -", wraplength=340, justify="left")
        self.detail_meta.pack(anchor="w", pady=(6, 10))
        self.detail_img_label = ttk.Label(self.player_detail)
        self.detail_img_label.pack(anchor="w")

        # --- Right: filters + player list ---
        right_box = ttk.LabelFrame(right, text="3) Player Database", padding=10)
        right_box.pack(fill="both", expand=True)

        filters = ttk.Frame(right_box)
        filters.pack(fill="x")

        ttk.Label(filters, text="Search:").grid(row=0, column=0, sticky="w")
        search_entry = ttk.Entry(filters, textvariable=self.search_var)
        search_entry.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        filters.columnconfigure(1, weight=1)

        ttk.Label(filters, text="Element:").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.element_combo = ttk.Combobox(filters, state="readonly", textvariable=self.element_var)
        self.element_combo.grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=(6, 0))

        ttk.Label(filters, text="Position:").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.position_combo = ttk.Combobox(filters, state="readonly", textvariable=self.position_var)
        self.position_combo.grid(row=2, column=1, sticky="ew", padx=(6, 0), pady=(6, 0))

        ttk.Label(filters, text="Team:").grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.team_combo = ttk.Combobox(filters, state="readonly", textvariable=self.team_var)
        self.team_combo.grid(row=3, column=1, sticky="ew", padx=(6, 0), pady=(6, 0))

        ttk.Label(filters, text="Scout:").grid(row=4, column=0, sticky="w", pady=(6, 0))
        self.scout_combo = ttk.Combobox(filters, state="readonly", textvariable=self.scout_var)
        self.scout_combo.grid(row=4, column=1, sticky="ew", padx=(6, 0), pady=(6, 0))

        ttk.Button(filters, text="Apply Filters", command=self._refresh_player_list).grid(row=5, column=0, columnspan=2, sticky="ew", pady=(10, 0))

        ttk.Separator(right_box).pack(fill="x", pady=10)

        self.player_list_frame = ScrollableFrame(right_box)
        self.player_list_frame.pack(fill="both", expand=True)

        # Bind search typing
        self.search_var.trace_add("write", lambda *_: self._refresh_player_list())

    # -------------------------
    # Formation selection logic
    # -------------------------

    def _on_select_formation(self) -> None:
        if not self.formations:
            messagebox.showwarning("Formation", "No formations loaded.")
            return

        idx = self.formation_combo.current()

        # Robust fallback for cases where Tk shows a value but current() returns -1
        if idx < 0:
            selected_text = self.formation_combo.get()
            values = list(self.formation_combo["values"])
            if selected_text in values:
                idx = values.index(selected_text)

        if idx < 0 or idx >= len(self.formations):
            messagebox.showwarning("Formation", "Please choose a formation from the dropdown.")
            return

        self.selected_formation = self.formations[idx]
        self.formation_info.configure(
            text=(
                f"Selected: {self.selected_formation.name} ({self.selected_formation.id})\n"
                f"Slots: {', '.join(s.label for s in self.selected_formation.slots)}"
            )
        )

        self._reset_team(clear_formation=False)
        self._set_drafting_enabled(True)
        self._refresh_team_panels()
        self._refresh_player_list()

    def _set_drafting_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for btn in getattr(self, "_slot_buttons", []):
            btn.configure(state=state)

        # player list buttons also disabled until formation chosen
        for btn in getattr(self, "_player_pick_buttons", []):
            btn.configure(state=state)

        if not enabled:
            self.active_slot = None
            self.active_slot_label.configure(text="Active Slot: (none)")
            self.slot_rules_label.configure(text="Pick a formation first. Then click a starter/bench slot.")
        else:
            self.slot_rules_label.configure(text="Click a Starter or Bench slot on the left. Then choose a player.")

    # -------------------------
    # Team panel rendering
    # -------------------------

    def _refresh_team_panels(self) -> None:
        for w in self.starters_frame.winfo_children():
            w.destroy()
        for w in self.bench_frame.winfo_children():
            w.destroy()

        self._slot_buttons: List[ttk.Button] = []

        # starters
        slots = self.selected_formation.slots if self.selected_formation else tuple(
            FormationSlot(label=f"S{i+1}") for i in range(self.STARTERS_COUNT)
        )

        for i in range(self.STARTERS_COUNT):
            slot_label = slots[i].label if i < len(slots) else f"S{i+1}"
            pid = self.starters[i]
            text = self._slot_text(slot_label, pid)
            btn = ttk.Button(self.starters_frame, text=text, command=lambda i=i: self._activate_slot("starter", i))
            btn.pack(fill="x", pady=2)
            self._slot_buttons.append(btn)

        ttk.Separator(self.bench_frame).pack(fill="x", pady=(0, 6))

        # bench row of buttons
        row = ttk.Frame(self.bench_frame)
        row.pack(fill="x")
        for i in range(self.BENCH_COUNT):
            pid = self.bench[i]
            text = f"B{i+1}\n{self.players_by_id[pid].display_name() if pid else '-'}"
            btn = ttk.Button(row, text=text, command=lambda i=i: self._activate_slot("bench", i))
            btn.pack(side="left", fill="x", expand=True, padx=2)
            self._slot_buttons.append(btn)

    def _slot_text(self, slot_label: str, pid: Optional[str]) -> str:
        if not pid:
            return f"{slot_label}: -"
        return f"{slot_label}: {self.players_by_id[pid].display_name()}"

    def _activate_slot(self, kind: str, index: int) -> None:
        if not self.selected_formation:
            messagebox.showwarning("Formation Required", "You must select a formation before picking players.")
            return

        self.active_slot = (kind, index)
        self.active_slot_label.configure(text=f"Active Slot: {kind.upper()} #{index + 1}")

        # Slot rules display
        allowed = None
        if kind == "starter":
            slot = self.selected_formation.slots[index]
            allowed = slot.allowed_positions
            if allowed:
                self.slot_rules_label.configure(text=f"Starter slot '{slot.label}' allows positions: {', '.join(allowed)}")
            else:
                self.slot_rules_label.configure(text=f"Starter slot '{slot.label}' allows any position.")
        else:
            self.slot_rules_label.configure(text="Bench allows any position.")

        self._refresh_player_list()

    # -------------------------
    # Filters
    # -------------------------

    def _refresh_filters_options(self) -> None:
        elements = sorted({p.element for p in self.players})
        positions = sorted({p.position for p in self.players})
        teams = sorted({p.team for p in self.players if p.team is not None})

        self.element_combo["values"] = ["(Any)"] + elements
        self.position_combo["values"] = ["(Any)"] + positions
        self.team_combo["values"] = ["(Any)"] + teams
        self.scout_combo["values"] = ["(Any)", "Scout", "Not Scout"]

        self.element_combo.current(0)
        self.position_combo.current(0)
        self.team_combo.current(0)
        self.scout_combo.current(0)

    def _player_matches_filters(self, p: Player) -> bool:
        q = safe_lower(self.search_var.get()).strip()
        if q:
            hay = " ".join(
                [
                    p.id,
                    p.name_sub,
                    p.name_dub,
                    p.element,
                    p.position,
                    p.team or "",
                    "scout" if p.is_scout else "not scout",
                    p.debut_game,
                ]
            ).lower()
            if q not in hay:
                return False

        if self.element_var.get() != "(Any)" and p.element != self.element_var.get():
            return False
        if self.position_var.get() != "(Any)" and p.position != self.position_var.get():
            return False
        if self.team_var.get() != "(Any)":
            if (p.team or "") != self.team_var.get():
                return False
        if self.scout_var.get() == "Scout" and not p.is_scout:
            return False
        if self.scout_var.get() == "Not Scout" and p.is_scout:
            return False

        # Formation slot restriction (only when a starter slot is active)
        if self.active_slot and self.selected_formation:
            kind, idx = self.active_slot
            if kind == "starter":
                allowed = self.selected_formation.slots[idx].allowed_positions
                if allowed and p.position not in allowed:
                    return False

        return True

    # -------------------------
    # Player list rendering
    # -------------------------

    def _refresh_player_list(self) -> None:
        for w in self.player_list_frame.inner.winfo_children():
            w.destroy()

        self._player_pick_buttons = []

        filtered = [p for p in self.players if self._player_matches_filters(p)]

        # Sort: unpicked first, then name
        picked = self._picked_player_ids()
        filtered.sort(key=lambda p: (p.id in picked, p.name_sub.lower(), p.name_dub.lower()))

        for p in filtered:
            card = ttk.Frame(self.player_list_frame.inner, padding=6)
            card.pack(fill="x", pady=3)

            thumb = self._get_thumb(p.id)
            img_label = ttk.Label(card, image=thumb)
            img_label.image = thumb  # keep ref
            img_label.pack(side="left")

            meta = ttk.Frame(card)
            meta.pack(side="left", fill="x", expand=True, padx=(10, 10))

            top = f"{p.display_name()}  [{p.position} | {p.element}]"
            if p.is_scout:
                top += "  (Scout)"
            ttk.Label(meta, text=top).pack(anchor="w")

            team_txt = p.team if p.team else "(No team)"
            ttk.Label(meta, text=f"Team: {team_txt}   |   Debut: {p.debut_game}", wraplength=560, justify="left").pack(anchor="w")

            btns = ttk.Frame(card)
            btns.pack(side="right")

            is_picked = p.id in picked
            pick_btn = ttk.Button(btns, text="Pick", command=lambda pid=p.id: self._pick_player(pid))
            pick_btn.pack()

            detail_btn = ttk.Button(btns, text="Details", command=lambda pid=p.id: self._show_details(pid))
            detail_btn.pack(pady=(6, 0))

            if is_picked:
                pick_btn.configure(state="disabled")

            self._player_pick_buttons.append(pick_btn)

        # Enable/disable based on formation chosen
        self._set_drafting_enabled(self.selected_formation is not None)

    def _get_thumb(self, player_id: str) -> ImageTk.PhotoImage:
        if player_id in self._thumb_cache:
            return self._thumb_cache[player_id]
        p = self.players_by_id[player_id]
        img_path = self.base / p.image
        im = Image.open(img_path).convert("RGBA")
        im.thumbnail(self.THUMB_SIZE)
        tkimg = ImageTk.PhotoImage(im)
        self._thumb_cache[player_id] = tkimg
        return tkimg

    def _show_details(self, player_id: str) -> None:
        p = self.players_by_id[player_id]
        self.detail_name.configure(text=f"Name: {p.display_name()}")
        team_txt = p.team if p.team else "(No team)"
        self.detail_meta.configure(
            text=f"Element: {p.element}\n"
                 f"Position: {p.position}\n"
                 f"Team: {team_txt}\n"
                 f"Scout: {'Yes' if p.is_scout else 'No'}\n"
                 f"Debut: {p.debut_game}"
        )
        thumb = self._get_thumb(player_id)
        self.detail_img_label.configure(image=thumb)
        self.detail_img_label.image = thumb

    # -------------------------
    # Picking logic
    # -------------------------

    def _picked_player_ids(self) -> Set[str]:
        s: Set[str] = set()
        for pid in self.starters:
            if pid:
                s.add(pid)
        for pid in self.bench:
            if pid:
                s.add(pid)
        return s

    def _pick_player(self, player_id: str) -> None:
        if not self.selected_formation:
            messagebox.showwarning("Formation Required", "You must select a formation before picking players.")
            return
        if not self.active_slot:
            messagebox.showwarning("Select Slot", "Click a starter/bench slot first (left side).")
            return

        if player_id in self._picked_player_ids():
            messagebox.showwarning("Duplicate Not Allowed", "That player is already picked.")
            return

        kind, idx = self.active_slot
        if kind == "starter":
            # enforce allowed_positions if defined
            slot = self.selected_formation.slots[idx]
            allowed = slot.allowed_positions
            if allowed and self.players_by_id[player_id].position not in allowed:
                messagebox.showwarning(
                    "Position Not Allowed",
                    f"Slot '{slot.label}' allows positions: {', '.join(allowed)}"
                )
                return
            self.starters[idx] = player_id
        else:
            self.bench[idx] = player_id

        self._refresh_team_panels()
        self._refresh_player_list()
        self._show_details(player_id)

    # -------------------------
    # Export/reset
    # -------------------------

    def _reset_team(self, clear_formation: bool = True) -> None:
        if clear_formation:
            self.selected_formation = None
            self.formation_combo.set("")
            self.formation_info.configure(text="No formation selected.")
        self.starters = [None] * self.STARTERS_COUNT
        self.bench = [None] * self.BENCH_COUNT
        self.active_slot = None
        self.active_slot_label.configure(text="Active Slot: (none)")
        self._refresh_team_panels()
        self._refresh_player_list()
        self._set_drafting_enabled(self.selected_formation is not None)

    def _team_complete(self) -> bool:
        return all(self.starters) and all(self.bench)

    def _export_team(self) -> None:
        if not self.selected_formation:
            messagebox.showwarning("Formation Required", "Select a formation first.")
            return

        if not self._team_complete():
            messagebox.showwarning("Team Incomplete", "You must fill all 11 starters and all 5 bench slots before exporting.")
            return

        ts = time.strftime("%Y%m%d_%H%M%S")
        out_path = self.user_exports_dir() / f"team_{ts}.json"

        starters_out = []
        for i, pid in enumerate(self.starters):
            slot = self.selected_formation.slots[i]
            p = self.players_by_id[pid]  # type: ignore[index]
            starters_out.append(
                {
                    "slot": slot.label,
                    "player": self._player_to_export_dict(p),
                }
            )

        bench_out = []
        for i, pid in enumerate(self.bench):
            p = self.players_by_id[pid]  # type: ignore[index]
            bench_out.append({"slot": f"B{i+1}", "player": self._player_to_export_dict(p)})

        export_obj = {
            "formation": {"id": self.selected_formation.id, "name": self.selected_formation.name},
            "starters": starters_out,
            "bench": bench_out,
        }

        ensure_dir(self.user_exports_dir())
        out_path.write_text(json.dumps(export_obj, indent=2, ensure_ascii=False), encoding="utf-8")
        messagebox.showinfo("Exported", f"Saved:\n{out_path}")

    def _player_to_export_dict(self, p: Player) -> Dict[str, Any]:
        return {
            "id": p.id,
            "name_sub": p.name_sub,
            "name_dub": p.name_dub,
            "element": p.element,
            "position": p.position,
            "team": p.team,
            "is_scout": p.is_scout,
            "debut_game": p.debut_game,
            "image": p.image,
        }


def main() -> None:
    app = DraftApp()
    app.mainloop()


if __name__ == "__main__":
    main()
