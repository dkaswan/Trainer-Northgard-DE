"""Northgard: Definitive Edition — Polished Single-Window F1-F12 Trainer."""

import os
import threading
import time
import tkinter as tk
from tkinter import messagebox
import winsound

from hl_metadata import DEFAULT_GAME_DIR, load_or_build_metadata
from northgard_bridge import NorthgardBridge
from win32_mem import is_key_just_pressed

# Virtual Key codes F1..F12
VK_KEYS = [0x70 + i for i in range(12)]  # F1=0x70 .. F12=0x7B

# Dark Norse-inspired palette
BG_DARK = "#0b1017"
BG_CARD = "#131b26"
BG_ROW = "#192332"
BG_ROW_HOVER = "#202d40"
BG_INPUT = "#243247"
BORDER = "#2a3950"
FG_TEXT = "#e2e8f0"
FG_MUTED = "#8fa3bf"
ACCENT = "#38bdf8"
GREEN = "#10b981"
AMBER = "#f59e0b"
RED = "#ef4444"


class NorthgardTrainerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Northgard: Definitive Edition — F1–F12 Trainer")
        self.root.geometry("640x750")
        self.root.minsize(620, 720)
        self.root.configure(bg=BG_DARK)

        self.base_dir = os.path.dirname(os.path.abspath(__file__))
        self.cache_path = os.path.join(self.base_dir, "hl_cache.json")

        try:
            self.meta = load_or_build_metadata(DEFAULT_GAME_DIR, self.cache_path)
        except Exception as e:
            messagebox.showerror("Metadata Error", f"Failed to load hlboot.dat:\n{e}")
            self.root.destroy()
            return

        self.bridge = NorthgardBridge(self.meta)
        self.running = True

        self.states = {
            "god": False,
            "freeze_res": False,
            "zero_cons": False,
            "instant_build": False,
            "instant_recruit": False,
            "max_happy": False,
            "max_pop": False,
            "no_winter": False,
            "fast_speed": False,
        }
        self.frozen_targets: dict[str, float] = {}
        self.status_pills: dict[str, tk.Label] = {}
        self.action_pills: dict[int, tk.Label] = {}
        self.stat_vals: dict[str, tk.Label] = {}
        self.game_speed: float = 1.0

        # Unique (low_hz, high_hz) pitch per F-key
        self.tones = {
            0: (440, 659),   # F1
            1: (523, 784),   # F2
            2: (554, 831),   # F3
            3: (587, 880),   # F4
            4: (622, 932),   # F5
            5: (659, 988),   # F6
            6: (698, 1046),  # F7
            7: (740, 1109),  # F8
            8: (784, 1175),  # F9
            9: (831, 1245),  # F10
            10: (494, 740),  # F11
            11: (880, 1318), # F12
        }

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._background_loop, daemon=True).start()

    def _build_ui(self):
        # Header card
        hdr = tk.Frame(
            self.root,
            bg=BG_CARD,
            padx=16,
            pady=12,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        hdr.pack(fill="x", padx=14, pady=(12, 8))

        left = tk.Frame(hdr, bg=BG_CARD)
        left.pack(side="left", fill="x", expand=True)

        title_row = tk.Frame(left, bg=BG_CARD)
        title_row.pack(anchor="w")
        tk.Label(
            title_row,
            text="NORTHGARD: DEFINITIVE EDITION",
            font=("Segoe UI", 13, "bold"),
            fg=ACCENT,
            bg=BG_CARD,
        ).pack(side="left")
        tk.Label(
            title_row,
            text="  F1–F12",
            font=("Consolas", 9, "bold"),
            fg=FG_MUTED,
            bg=BG_CARD,
        ).pack(side="left", pady=(3, 0))

        self.conn_lbl = tk.Label(
            left,
            text="● WAITING FOR NORTHGARD.EXE...",
            font=("Segoe UI", 9, "bold"),
            fg=AMBER,
            bg=BG_CARD,
        )
        self.conn_lbl.pack(anchor="w", pady=(3, 1))

        self.player_lbl = tk.Label(
            left,
            text="Clan: —   •   Player: —",
            font=("Segoe UI", 9),
            fg=FG_MUTED,
            bg=BG_CARD,
        )
        self.player_lbl.pack(anchor="w")

        tk.Button(
            hdr,
            text="Re-Attach",
            command=self._manual_attach,
            bg=ACCENT,
            fg="#08101a",
            activebackground="#7dd3fc",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=14,
            pady=6,
            cursor="hand2",
        ).pack(side="right", padx=(8, 0))

        # Live stats dashboard (2 clean rows, zero clipping)
        dash = tk.Frame(
            self.root,
            bg=BG_CARD,
            padx=12,
            pady=10,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        dash.pack(fill="x", padx=14, pady=(0, 8))

        top_tiles = tk.Frame(dash, bg=BG_CARD)
        top_tiles.pack(fill="x")

        for key, label, color in (
            ("food", "FOOD", GREEN),
            ("wood", "WOOD", GREEN),
            ("money", "KRÖWNS", AMBER),
            ("pop", "POP", ACCENT),
            ("happy", "HAPPY", GREEN),
        ):
            tile = tk.Frame(top_tiles, bg=BG_ROW, padx=10, pady=5)
            tile.pack(side="left", fill="x", expand=True, padx=(0, 6))
            tk.Label(
                tile, text=label, font=("Segoe UI", 7, "bold"), fg=FG_MUTED, bg=BG_ROW
            ).pack(anchor="w")
            lbl = tk.Label(
                tile, text="—", font=("Consolas", 10, "bold"), fg=color, bg=BG_ROW
            )
            lbl.pack(anchor="w")
            self.stat_vals[key] = lbl

        # Game Speed tile (always visible, never clipped)
        spd_tile = tk.Frame(top_tiles, bg=BG_ROW, padx=10, pady=5)
        spd_tile.pack(side="right")
        tk.Label(
            spd_tile, text="GAME SPEED", font=("Segoe UI", 7, "bold"), fg=FG_MUTED, bg=BG_ROW
        ).pack(anchor="center")
        spd_ctrl = tk.Frame(spd_tile, bg=BG_ROW)
        spd_ctrl.pack()
        tk.Button(
            spd_ctrl,
            text="−",
            command=lambda: self._change_game_speed(-0.5),
            bg=BG_INPUT,
            fg=FG_TEXT,
            activebackground=BORDER,
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            width=3,
            cursor="hand2",
        ).pack(side="left")
        self.speed_lbl = tk.Label(
            spd_ctrl,
            text="1.0x",
            width=5,
            font=("Consolas", 10, "bold"),
            fg=ACCENT,
            bg=BG_ROW,
        )
        self.speed_lbl.pack(side="left", padx=3)
        tk.Button(
            spd_ctrl,
            text="+",
            command=lambda: self._change_game_speed(0.5),
            bg=BG_INPUT,
            fg=ACCENT,
            activebackground=BORDER,
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            width=3,
            cursor="hand2",
        ).pack(side="left")

        # Secondary resources strip
        self.extra_lbl = tk.Label(
            dash,
            text="Stone: —   |   Iron: —   |   Lore: —   |   Fame: —",
            font=("Consolas", 8),
            fg=FG_MUTED,
            bg=BG_CARD,
        )
        self.extra_lbl.pack(anchor="w", pady=(7, 0))

        # F1-F12 Hotkeys card
        panel = tk.Frame(
            self.root,
            bg=BG_CARD,
            padx=10,
            pady=8,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        panel.pack(fill="both", expand=True, padx=14, pady=(0, 8))

        rows = [
            ("F1", "God Mode (Units Invincible + Auto-Cure)", "god", True),
            ("F2", "Add +5000 Food, Wood & Kröwns", "add_basic", False),
            ("F3", "Add +1000 Stone, Iron, Lore & Fame", "add_special", False),
            ("F4", "Freeze All Resources", "freeze_res", True),
            ("F5", "Zero Resource Consumption (No Upkeep)", "zero_cons", True),
            ("F6", "Instant Build & Construction (Player Only)", "instant_build", True),
            ("F7", "Instant Villager Recruitment (Player Only)", "instant_recruit", True),
            ("F8", "Max / Freeze Happiness +50 (Player Only)", "max_happy", True),
            ("F9", "Max Population Cap 100 (Player Only)", "max_pop", True),
            ("F10", "+5 Free Lore Techs & +1 Free Warchief", "add_tech", False),
            ("F11", "No Winter & Disable Events/Attacks", "no_winter", True),
            ("F12", "Fast Speed (2.5x Game & Unit Speed)", "fast_speed", True),
        ]

        for idx, (fkey, desc, action_id, is_toggle) in enumerate(rows):
            r = tk.Frame(
                panel,
                bg=BG_ROW,
                padx=10,
                pady=5,
                highlightbackground=BORDER,
                highlightthickness=1,
            )
            r.pack(fill="x", pady=2)

            key_lbl = tk.Label(
                r,
                text=fkey,
                width=4,
                font=("Consolas", 9, "bold"),
                fg=ACCENT,
                bg=BG_INPUT,
                pady=2,
            )
            key_lbl.pack(side="left", padx=(0, 12))

            desc_lbl = tk.Label(
                r,
                text=desc,
                font=("Segoe UI", 9),
                fg=FG_TEXT,
                bg=BG_ROW,
                anchor="w",
            )
            desc_lbl.pack(side="left", fill="x", expand=True)

            pill_text = "OFF" if is_toggle else "RUN"
            pill_fg = FG_MUTED if is_toggle else "#08101a"
            pill_bg = BG_INPUT if is_toggle else ACCENT
            pill = tk.Label(
                r,
                text=pill_text,
                width=7,
                font=("Segoe UI", 8, "bold"),
                fg=pill_fg,
                bg=pill_bg,
                pady=3,
                cursor="hand2",
            )
            pill.pack(side="right")

            # Hover & click support
            for w in (r, key_lbl, desc_lbl, pill):
                w.bind("<Button-1>", lambda _e, i=idx: self._trigger_key(i))
            r.bind("<Enter>", lambda _e, frame=r, dl=desc_lbl: self._hover_row(frame, dl, True))
            r.bind("<Leave>", lambda _e, frame=r, dl=desc_lbl: self._hover_row(frame, dl, False))

            if is_toggle:
                self.status_pills[action_id] = pill
            else:
                self.action_pills[idx] = pill

        # Footer
        ftr = tk.Frame(
            self.root,
            bg=BG_CARD,
            padx=14,
            pady=8,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        ftr.pack(fill="x", padx=14, pady=(0, 12))

        tk.Label(
            ftr,
            text="Press F1–F12 in-game or click any row. All JIT patches restore automatically on exit.",
            font=("Segoe UI", 8),
            fg=FG_MUTED,
            bg=BG_CARD,
        ).pack(side="left")

        tk.Button(
            ftr,
            text="Reset All",
            command=self._reset_all,
            bg=RED,
            fg="white",
            activebackground="#f87171",
            font=("Segoe UI", 8, "bold"),
            relief="flat",
            padx=12,
            pady=4,
            cursor="hand2",
        ).pack(side="right")

    def _hover_row(self, frame: tk.Frame, desc_lbl: tk.Label, entering: bool):
        bg = BG_ROW_HOVER if entering else BG_ROW
        frame.config(bg=bg)
        desc_lbl.config(bg=bg)

    # ------------------------------------------------------------------
    # Audio notifications
    # ------------------------------------------------------------------
    def _play_tones(self, tones: list[tuple[int, int]]):
        def _worker():
            for freq, dur in tones:
                try:
                    winsound.Beep(freq, dur)
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def _beep_toggle(self, idx: int, enabled: bool):
        lo, hi = self.tones[idx]
        if enabled:
            self._play_tones([(lo, 75), (hi, 120)])
        else:
            self._play_tones([(hi, 75), (lo, 120)])

    def _beep_action(self, idx: int):
        lo, hi = self.tones[idx]
        mid = (lo + hi) // 2
        self._play_tones([(lo, 60), (mid, 60), (hi, 110)])
        pill = self.action_pills.get(idx)
        if pill:
            pill.config(bg=GREEN, text="DONE")
            self.root.after(450, lambda p=pill: p.config(bg=ACCENT, text="RUN"))

    # ------------------------------------------------------------------
    # Key / Action handlers
    # ------------------------------------------------------------------
    def _set_pill(self, key: str, enabled: bool):
        pill = self.status_pills.get(key)
        if not pill:
            return
        if enabled:
            pill.config(text="ON", fg="#08101a", bg=GREEN)
        else:
            pill.config(text="OFF", fg=FG_MUTED, bg=BG_INPUT)

    def _trigger_key(self, idx: int):
        if not self.bridge.is_connected():
            self._play_tones([(280, 120)])
            return

        if idx == 0:  # F1 God Mode
            val = not self.states["god"]
            self.states["god"] = val
            self._set_pill("god", val)
            self._beep_toggle(idx, val)

        elif idx == 1:  # F2 +5000 Basic Resources
            for k in ("food", "wood", "money"):
                self.bridge.add_scalar_res(k, 5000)
            self._beep_action(idx)

        elif idx == 2:  # F3 +1000 Special Resources
            for k in ("Stone", "Iron", "Lore", "Fame"):
                self.bridge.write_map_resource(k, 1000, add=True)
            self._beep_action(idx)

        elif idx == 3:  # F4 Freeze Resources
            val = not self.states["freeze_res"]
            self.states["freeze_res"] = val
            if val:
                res = self.bridge.read_resources() or {}
                self.frozen_targets = {
                    "food": max(res.get("food", 0.0), 9999.0),
                    "wood": max(res.get("wood", 0.0), 9999.0),
                    "money": max(res.get("money", 0.0), 9999.0),
                }
                for mk, (_, mv) in res.get("map_resources", {}).items():
                    self.frozen_targets[f"map:{mk}"] = max(mv, 1000.0)
            self._set_pill("freeze_res", val)
            self._beep_toggle(idx, val)

        elif idx == 4:  # F5 Zero Consumption
            val = not self.states["zero_cons"]
            self.states["zero_cons"] = val
            self.bridge.write_scalar_res("coefCons", 0.0 if val else 1.0)
            self._set_pill("zero_cons", val)
            self._beep_toggle(idx, val)

        elif idx == 5:  # F6 Instant Build
            val = not self.states["instant_build"]
            self.states["instant_build"] = val
            self.bridge.toggle_instant_build(val)
            self._set_pill("instant_build", val)
            self._beep_toggle(idx, val)

        elif idx == 6:  # F7 Instant Recruit
            val = not self.states["instant_recruit"]
            self.states["instant_recruit"] = val
            self.bridge.toggle_instant_villager_hook(val)
            self._set_pill("instant_recruit", val)
            self._beep_toggle(idx, val)

        elif idx == 7:  # F8 Max Happiness
            val = not self.states["max_happy"]
            self.states["max_happy"] = val
            self.bridge.toggle_max_happiness_hook(val)
            self._set_pill("max_happy", val)
            self._beep_toggle(idx, val)

        elif idx == 8:  # F9 Max Population Cap
            val = not self.states["max_pop"]
            self.states["max_pop"] = val
            self.bridge.toggle_max_pop_hook(val, 100)
            self._set_pill("max_pop", val)
            self._beep_toggle(idx, val)

        elif idx == 9:  # F10 +5 Free Tech & +1 Free Warchief
            self.bridge.add_free_tech(5)
            self.bridge.add_free_warchief(1)
            self._beep_action(idx)

        elif idx == 10:  # F11 No Winter & No Events
            val = not self.states["no_winter"]
            self.states["no_winter"] = val
            self.bridge.toggle_no_winter_hook(val)
            self.bridge.set_no_events_attacks(val)
            self._set_pill("no_winter", val)
            self._beep_toggle(idx, val)

        elif idx == 11:  # F12 Fast Speed 2.5x
            val = not self.states["fast_speed"]
            self.states["fast_speed"] = val
            self.game_speed = 2.5 if val else 1.0
            self.bridge.set_game_speed(self.game_speed)
            self.speed_lbl.config(text=f"{self.game_speed:.1f}x")
            if not val:
                self.bridge.reset_unit_speed()
            self._set_pill("fast_speed", val)
            self._beep_toggle(idx, val)

    def _change_game_speed(self, delta: float):
        if not self.bridge.is_connected():
            self._play_tones([(280, 100)])
            return
        new_spd = max(0.5, min(5.0, round((self.game_speed + delta) * 2) / 2))
        self.game_speed = new_spd
        self.bridge.set_game_speed(new_spd)
        self.speed_lbl.config(text=f"{new_spd:.1f}x")
        self._play_tones([(880 if delta > 0 else 440, 80)])

    def _manual_attach(self):
        ok, msg = self.bridge.attach()
        if ok:
            self._play_tones([(523, 70), (784, 110)])
        else:
            messagebox.showwarning("Attach", msg)

    def _reset_all(self):
        for k in list(self.states.keys()):
            self.states[k] = False
            self._set_pill(k, False)
        if self.bridge.is_connected():
            self.bridge.unpatch_all()
            self.bridge.reset_unit_speed()
            self.bridge.set_no_events_attacks(False)
            self.bridge.set_game_speed(1.0)
            self.bridge.write_scalar_res("coefCons", 1.0)
        self.game_speed = 1.0
        self.speed_lbl.config(text="1.0x")
        self._play_tones([(659, 70), (440, 120)])

    # ------------------------------------------------------------------
    # Background polling loop
    # ------------------------------------------------------------------
    def _background_loop(self):
        while self.running:
            try:
                if not self.bridge.is_connected():
                    self.bridge.attach()
                    self.root.after(0, self._update_disconnected_ui)
                    time.sleep(1.0)
                    continue

                for idx, vk in enumerate(VK_KEYS):
                    if is_key_just_pressed(vk):
                        self.root.after(0, self._trigger_key, idx)

                spd = 2.5 if self.states["fast_speed"] else 1.0
                if self.states["god"] or spd > 1.01:
                    self.bridge.apply_unit_god_mode_and_speed(self.states["god"], spd)

                if self.states["zero_cons"]:
                    self.bridge.write_scalar_res("coefCons", 0.0)

                if self.states["no_winter"]:
                    self.bridge.force_clear_winter()

                if self.states["freeze_res"]:
                    for k, target in self.frozen_targets.items():
                        if k.startswith("map:"):
                            self.bridge.write_map_resource(k[4:], target, add=False)
                        else:
                            self.bridge.write_scalar_res(k, target)

                res = self.bridge.read_resources()
                pinfo = self.bridge.get_player_info()
                self.root.after(0, self._update_connected_ui, res, pinfo)
                time.sleep(0.12)
            except Exception:
                time.sleep(0.5)

    def _update_disconnected_ui(self):
        if not self.running:
            return
        self.conn_lbl.config(text="● WAITING FOR NORTHGARD.EXE...", fg=AMBER)
        self.player_lbl.config(text="Clan: —   •   Player: —")
        for lbl in self.stat_vals.values():
            lbl.config(text="—")
        self.extra_lbl.config(text="Stone: —   |   Iron: —   |   Lore: —   |   Fame: —")

    def _update_connected_ui(self, res: dict | None, pinfo: dict):
        if not self.running:
            return
        pid = self.bridge.mem.pid if self.bridge.mem else "?"
        self.conn_lbl.config(text=f"● ATTACHED (PID {pid})", fg=GREEN)
        if pinfo:
            self.player_lbl.config(
                text=f"Clan: {pinfo.get('clan', '—')}   •   Player: {pinfo.get('name', '—')}"
            )
        if res:
            self.stat_vals["food"].config(text=f"{res['food']:.0f}")
            self.stat_vals["wood"].config(text=f"{res['wood']:.0f}")
            self.stat_vals["money"].config(text=f"{res['money']:.0f}")
            self.stat_vals["pop"].config(text=f"{res['population']}/{res['max_pop']}")
            self.stat_vals["happy"].config(text=f"{res['happiness']:+.0f}")

            mres = res.get("map_resources", {})
            lower_map = {mk.lower(): mv[1] for mk, mv in mres.items()}
            parts = []
            for name in ("Stone", "Iron", "Lore", "Fame"):
                v = lower_map.get(name.lower())
                parts.append(f"{name}: {v:.0f}" if v is not None else f"{name}: —")
            self.extra_lbl.config(text="   |   ".join(parts))

            cur_spd = res.get("game_speed", self.game_speed)
            self.game_speed = cur_spd
            self.speed_lbl.config(text=f"{cur_spd:.1f}x")

    def _on_close(self):
        self.running = False
        self.bridge.detach()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = NorthgardTrainerApp(root)
    root.mainloop()
