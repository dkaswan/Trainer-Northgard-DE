"""Live HashLink memory bridge and JIT patcher for Northgard: Definitive Edition."""

import struct
from win32_mem import ProcessMemory, find_process_pid


class NorthgardBridge:
    def __init__(self, metadata: dict):
        self.meta = metadata
        self.classes = metadata["classes"]
        self.header = metadata["header"]
        self.mem: ProcessMemory | None = None
        self.code_addr: int = 0
        self.mod_addr: int = 0
        self.globals_indexes: int = 0
        self.globals_data: int = 0
        self.functions_ptrs: int = 0
        self.jit_code: int = 0
        self.codesize: int = 0

        # Active JIT patches: findex -> (addr, original_bytes)
        self.patches: dict[int, tuple[int, bytes]] = {}
        # Player-only trampoline caves: findex -> (addr, original_bytes, cave_addr)
        self.caves: dict[int, tuple[int, bytes, int]] = {}
        # Per-instance closure patches: name -> (closure_fun_slot_addr, orig_fun_ptr, cave_addr)
        self._closure_patches: dict[str, tuple[int, int, int]] = {}

    def off(self, cls: str, field: str) -> int:
        return self.classes[cls]["fields"][field]["offset"]

    def func_idx(self, cls: str, method: str) -> int:
        return self.classes[cls]["methods"][method]

    def attach(self) -> tuple[bool, str]:
        self.detach()
        pid = find_process_pid("Northgard.exe")
        if not pid:
            return False, "Northgard.exe not running"
        try:
            self.mem = ProcessMemory(pid)
        except Exception as e:
            return False, str(e)

        if not self._locate_hl_module():
            self.detach()
            return False, "HashLink runtime not initialized yet (wait for game window)"

        return True, f"Attached to Northgard.exe (PID {pid})"

    def detach(self):
        if self.mem:
            try:
                if self.mem.is_alive():
                    self.unpatch_all()
            except Exception:
                pass
            self.mem.close()
            self.mem = None
        self.code_addr = 0
        self.mod_addr = 0
        self.globals_indexes = 0
        self.globals_data = 0
        self.functions_ptrs = 0
        self.patches.clear()

    def is_connected(self) -> bool:
        return bool(self.mem and self.mem.is_alive() and self.mod_addr)

    def _locate_hl_module(self) -> bool:
        h = self.header
        pat = struct.pack(
            "<IIII", h["ntypes"], h["nglobals"], h["nnatives"], h["nfunctions"]
        )
        hits = self.mem.scan_pattern(pat)
        code_addr = 0
        for addr in hits:
            # Check layout with nbytes (20 bytes before ntypes) or without nbytes (16 bytes)
            if (
                self.mem.read_i32(addr - 20) == h["version"]
                and self.mem.read_i32(addr - 16) == h["nints"]
                and self.mem.read_i32(addr - 12) == h["nfloats"]
                and self.mem.read_i32(addr - 8) == h["nstrings"]
            ):
                code_addr = addr - 20
                break
            if (
                self.mem.read_i32(addr - 16) == h["version"]
                and self.mem.read_i32(addr - 12) == h["nints"]
                and self.mem.read_i32(addr - 8) == h["nfloats"]
                and self.mem.read_i32(addr - 4) == h["nstrings"]
            ):
                code_addr = addr - 16
                break

        if not code_addr:
            return False

        mod_hits = self.mem.scan_pattern(struct.pack("<Q", code_addr))
        for m in mod_hits:
            codesize = self.mem.read_i32(m + 8)
            globals_size = self.mem.read_i32(m + 12)
            g_idx = self.mem.read_u64(m + 16)
            g_data = self.mem.read_u64(m + 24)
            f_ptrs = self.mem.read_u64(m + 32)
            jit_code = self.mem.read_u64(m + 48)
            if (
                codesize
                and codesize > 0x10000
                and globals_size
                and globals_size > 0x1000
                and g_idx
                and g_data
                and f_ptrs
                and jit_code
            ):
                fn0 = self.mem.read_u64(f_ptrs)
                if fn0 and jit_code <= fn0 < jit_code + codesize:
                    self.code_addr = code_addr
                    self.mod_addr = m
                    self.codesize = codesize
                    self.globals_indexes = g_idx
                    self.globals_data = g_data
                    self.functions_ptrs = f_ptrs
                    self.jit_code = jit_code
                    return True
        return False

    # ------------------------------------------------------------------
    # Object pointers
    # ------------------------------------------------------------------
    def get_game_ptr(self) -> int:
        if not self.is_connected():
            return 0
        g_idx = self.classes["Game"]["global"] - 1
        g_off = self.mem.read_i32(self.globals_indexes + g_idx * 4)
        if g_off is None:
            return 0
        dollar_game = self.mem.read_u64(self.globals_data + g_off)
        if not dollar_game:
            return 0
        return self.mem.read_u64(dollar_game + self.off("$Game", "inst")) or 0

    def get_state_ptr(self) -> int:
        g = self.get_game_ptr()
        if not g:
            return 0
        return self.mem.read_u64(g + self.off("Game", "state")) or 0

    def get_me_ptr(self) -> int:
        s = self.get_state_ptr()
        if not s:
            return 0
        return self.mem.read_u64(s + self.off("GameState", "me")) or 0

    def get_res_ptr(self) -> int:
        me = self.get_me_ptr()
        if not me:
            return 0
        return self.mem.read_u64(me + self.off("ent.Player", "res")) or 0

    def get_tech_ptr(self) -> int:
        me = self.get_me_ptr()
        if not me:
            return 0
        return self.mem.read_u64(me + self.off("ent.Player", "tech")) or 0

    # ------------------------------------------------------------------
    # Player info & scalar reads/writes
    # ------------------------------------------------------------------
    def get_player_info(self) -> dict:
        me = self.get_me_ptr()
        if not me:
            return {}
        name_ptr = self.mem.read_u64(me + self.off("ent.Player", "name"))
        clan_ptr = self.mem.read_u64(me + self.off("ent.Player", "clan"))
        return {
            "name": self.mem.read_hl_string(name_ptr) or "Player",
            "clan": self.mem.read_hl_string(clan_ptr) or "Unknown",
        }

    def read_resources(self) -> dict | None:
        res = self.get_res_ptr()
        if not res:
            return None
        data = {
            "food": self.mem.read_f64(res + self.off("ent.player.ResourcesComponent", "food")) or 0.0,
            "wood": self.mem.read_f64(res + self.off("ent.player.ResourcesComponent", "wood")) or 0.0,
            "money": self.mem.read_f64(res + self.off("ent.player.ResourcesComponent", "money")) or 0.0,
            "growth": self.mem.read_f64(res + self.off("ent.player.ResourcesComponent", "growth")) or 0.0,
            "happiness": self.mem.read_f64(res + self.off("ent.player.ResourcesComponent", "currentHappiness")) or 0.0,
            "population": self.mem.read_i32(res + self.off("ent.player.ResourcesComponent", "population")) or 0,
            "max_pop": self.mem.read_i32(res + self.off("ent.player.ResourcesComponent", "nbMaxPop")) or 0,
            "free_feast": self.mem.read_i32(res + self.off("ent.player.ResourcesComponent", "freeFeast")) or 0,
            "coef_cons": self.mem.read_f64(res + self.off("ent.player.ResourcesComponent", "coefCons")) or 1.0,
            "map_resources": {},
        }
        map_data_ptr = self.mem.read_u64(res + self.off("ent.player.ResourcesComponent", "resources"))
        if map_data_ptr:
            data["map_resources"] = self._read_hxbit_map_f64(map_data_ptr)

        tech = self.get_tech_ptr()
        if tech:
            data["free_tech"] = self.mem.read_i32(tech + self.off("ent.player.TechComponent", "freeTechPending")) or 0
            data["fame_level"] = self.mem.read_i32(tech + self.off("ent.player.TechComponent", "fameLevel")) or 0
            data["unlocked_techs"] = self.mem.read_i32(tech + self.off("ent.player.TechComponent", "unlockedTechCount")) or 0

        game = self.get_game_ptr()
        if game:
            data["game_speed"] = self.mem.read_f64(game + self.off("Game", "gameSpeed")) or 1.0
        return data

    CTRL_XOR_KEY = 0x0FE3AB57
    CTRL_FIELD_MAP = {
        "food": "ctrlFood",
        "wood": "ctrlWood",
        "money": "ctrlMoney",
    }

    def write_scalar_res(self, field: str, val: float, is_int: bool = False) -> bool:
        res = self.get_res_ptr()
        if not res:
            return False
        addr = res + self.off("ent.player.ResourcesComponent", field)
        if is_int:
            return self.mem.write_i32(addr, int(val))
        ctrl_field = self.CTRL_FIELD_MAP.get(field)
        if ctrl_field:
            ival = int(round(val))
            ctrl_addr = res + self.off("ent.player.ResourcesComponent", ctrl_field)
            self.mem.write_i32(ctrl_addr, ival ^ self.CTRL_XOR_KEY)
            return self.mem.write_f64(addr, float(ival))
        return self.mem.write_f64(addr, float(val))

    def add_scalar_res(self, field: str, delta: float, is_int: bool = False) -> bool:
        res = self.get_res_ptr()
        if not res:
            return False
        addr = res + self.off("ent.player.ResourcesComponent", field)
        if is_int:
            cur = self.mem.read_i32(addr) or 0
            return self.mem.write_i32(addr, cur + int(delta))
        cur = self.mem.read_f64(addr) or 0.0
        return self.write_scalar_res(field, cur + float(delta), is_int=False)

    # ------------------------------------------------------------------
    # hxbit.MapData -> haxe.ds.StringMap<Float> reader/writer
    # ------------------------------------------------------------------
    def _get_hl_bytes_map_ptr(self, map_data_ptr: int) -> int:
        smap = self.mem.read_u64(map_data_ptr + self.off("hxbit.MapData", "map"))
        if not smap:
            return 0
        # hxbit.MapData.map is IMap (HVIRTUAL, kind=15) wrapping haxe.ds.StringMap at +8
        t_ptr = self.mem.read_u64(smap)
        if t_ptr and self.mem.read_i32(t_ptr) == 15:
            smap = self.mem.read_u64(smap + 8)
            if not smap:
                return 0
        return self.mem.read_u64(smap + self.off("haxe.ds.StringMap", "h")) or 0

    def _read_hxbit_map_f64(self, map_data_ptr: int) -> dict[str, tuple[int, float]]:
        """Return {key_str: (vdynamic_val_addr, float_value)}."""
        hb = self._get_hl_bytes_map_ptr(map_data_ptr)
        if not hb:
            return {}
        entries_ptr = self.mem.read_u64(hb + 24)
        nentries = self.mem.read_i32(hb + 40)
        if not entries_ptr or nentries is None or nentries <= 0 or nentries > 512:
            return {}

        out = {}
        for i in range(nentries):
            key_ptr = self.mem.read_u64(entries_ptr + i * 16)
            val_dyn_ptr = self.mem.read_u64(entries_ptr + i * 16 + 8)
            if not key_ptr or not val_dyn_ptr:
                continue
            raw_k = self.mem.read_bytes(key_ptr, 64)
            if not raw_k:
                continue
            # UTF-16LE null-terminated
            chars = []
            for j in range(0, len(raw_k) - 1, 2):
                ch = raw_k[j] | (raw_k[j + 1] << 8)
                if ch == 0:
                    break
                if 32 <= ch < 127:
                    chars.append(chr(ch))
                else:
                    chars = []
                    break
            if not chars:
                continue
            key_str = "".join(chars)
            val_addr = val_dyn_ptr + 8
            val = self.mem.read_f64(val_addr)
            if val is not None and -1e9 <= val <= 1e9:
                out[key_str] = (val_addr, val)
        return out

    def write_map_resource(self, key_name: str, new_val: float, add: bool = False) -> bool:
        res = self.get_res_ptr()
        if not res:
            return False
        map_data_ptr = self.mem.read_u64(res + self.off("ent.player.ResourcesComponent", "resources"))
        if not map_data_ptr:
            return False
        entries = self._read_hxbit_map_f64(map_data_ptr)
        # Case-insensitive match
        for k, (val_addr, cur) in entries.items():
            if k.lower() == key_name.lower():
                target = (cur + new_val) if add else new_val
                return self.mem.write_f64(val_addr, float(target))
        return False

    # ------------------------------------------------------------------
    # Player Units iteration (God Mode & Speed)
    # ------------------------------------------------------------------
    def _iter_player_units(self) -> list[int]:
        me = self.get_me_ptr()
        if not me:
            return []
        arr_obj = self.mem.read_u64(me + self.off("ent.Player", "units"))
        if not arr_obj:
            return []
        length = self.mem.read_i32(arr_obj + self.off("hl.types.ArrayObj", "length"))
        varray = self.mem.read_u64(arr_obj + self.off("hl.types.ArrayObj", "array"))
        if not varray or not length or length <= 0 or length > 2000:
            return []
        raw = self.mem.read_bytes(varray + 24, length * 8)
        if not raw:
            return []
        return [u for u in struct.unpack(f"<{length}Q", raw) if u]

    def apply_unit_god_mode_and_speed(self, god_mode: bool, speed_mult: float):
        units = self._iter_player_units()
        if not units:
            return
        off_hit = self.off("ent.BaseUnit", "hitLife")
        off_sick = self.off("ent.BaseUnit", "sickCounter")
        off_spd = self.off("ent.Unit", "scriptSpeedAdjust")
        for u in units:
            if god_mode:
                self.mem.write_f64(u + off_hit, 0.0)
                self.mem.write_f64(u + off_sick, 0.0)
            if speed_mult > 1.01:
                self.mem.write_f64(u + off_spd, float(speed_mult))

    def reset_unit_speed(self):
        units = self._iter_player_units()
        off_spd = self.off("ent.Unit", "scriptSpeedAdjust")
        for u in units:
            self.mem.write_f64(u + off_spd, 1.0)

    # ------------------------------------------------------------------
    # Tech, World, Weather & Game Speed
    # ------------------------------------------------------------------
    def add_free_tech(self, amount: int = 1) -> bool:
        tech = self.get_tech_ptr()
        if not tech:
            return False
        addr = tech + self.off("ent.player.TechComponent", "freeTechPending")
        cur = self.mem.read_i32(addr) or 0
        return self.mem.write_i32(addr, cur + amount)

    def add_free_warchief(self, amount: int = 1) -> bool:
        tech = self.get_tech_ptr()
        if not tech:
            return False
        addr = tech + self.off("ent.player.TechComponent", "freeWarchiefPending")
        cur = self.mem.read_i32(addr) or 0
        return self.mem.write_i32(addr, cur + amount)

    def set_game_speed(self, speed: float) -> bool:
        g = self.get_game_ptr()
        if not g:
            return False
        return self.mem.write_f64(g + self.off("Game", "gameSpeed"), float(speed))

    def set_fast_scouting(self, enabled: bool) -> bool:
        s = self.get_state_ptr()
        if not s:
            return False
        return self.mem.write_f64(
            s + self.off("GameState", "scoutDistanceFactor"), 10.0 if enabled else 1.0
        )

    def set_no_events_attacks(self, enabled: bool) -> bool:
        g = self.get_game_ptr()
        if not g:
            return False
        v = 1 if enabled else 0
        ok1 = self.mem.write_u8(g + self.off("Game", "noEvent"), v)
        ok2 = self.mem.write_u8(g + self.off("Game", "noAttack"), v)
        ok3 = self.mem.write_u8(g + self.off("Game", "noRain"), v)
        return ok1 and ok2 and ok3

    def force_clear_winter(self):
        s = self.get_state_ptr()
        if not s:
            return
        self.mem.write_u8(s + self.off("GameState", "inWinter"), 0)

    # ------------------------------------------------------------------
    # JIT Function Patching (with clean backup & restore)
    # ------------------------------------------------------------------
    def get_func_addr(self, findex: int) -> int:
        if not self.is_connected():
            return 0
        return self.mem.read_u64(self.functions_ptrs + findex * 8) or 0

    def patch_func(self, findex: int, patch_bytes: bytes) -> bool:
        if findex in self.patches:
            return True
        addr = self.get_func_addr(findex)
        if not addr:
            return False
        orig = self.mem.read_bytes(addr, len(patch_bytes))
        if not orig:
            return False
        if self.mem.protect_and_write(addr, patch_bytes):
            self.patches[findex] = (addr, orig)
            return True
        return False

    def unpatch_func(self, findex: int) -> bool:
        info = self.patches.pop(findex, None)
        if info:
            addr, orig = info
            return self.mem.protect_and_write(addr, orig)
        cinfo = self.caves.pop(findex, None)
        if cinfo:
            addr, orig, cave = cinfo
            ok = self.mem.protect_and_write(addr, orig)
            self.mem.free_exec(cave)
            return ok
        return True

    def unpatch_all(self):
        for findex in list(self.patches.keys()):
            self.unpatch_func(findex)
        for findex in list(self.caves.keys()):
            self.unpatch_func(findex)
        for name in list(self._closure_patches.keys()):
            slot_addr, orig_fn, cave = self._closure_patches.pop(name)
            self.mem.write_bytes(slot_addr, struct.pack("<Q", orig_fn))
            self.mem.free_exec(cave)

    @staticmethod
    def _calc_hl_prologue_len(raw: bytes, min_len: int = 12) -> int:
        """Compute instruction-aligned prologue length >= min_len for HashLink x64 JIT."""
        pos = 0
        n = len(raw)
        while pos < min_len and pos < n:
            b = raw[pos]
            if b in (0x53, 0x55, 0x56, 0x57):  # push rbx/rbp/rsi/rdi
                pos += 1
            elif raw[pos : pos + 3] in (b"\x48\x8B\xEC", b"\x48\x89\xE5"):  # mov rbp, rsp
                pos += 3
            elif raw[pos : pos + 3] == b"\x48\x83\xEC":  # sub rsp, imm8
                pos += 4
            elif raw[pos : pos + 3] == b"\x48\x81\xEC":  # sub rsp, imm32
                pos += 7
            elif b in (0x48, 0x4C) and pos + 2 < n and raw[pos + 1] == 0x89:
                modrm = raw[pos + 2]
                mod = (modrm >> 6) & 3
                rm = modrm & 7
                extra = 1 if (mod != 3 and rm == 4) else 0  # SIB byte
                disp = 1 if mod == 1 else (4 if mod == 2 else 0)
                pos += 3 + extra + disp
            elif raw[pos : pos + 3] == b"\xF2\x48\x0F" and pos + 4 < n and raw[pos + 3] == 0x11:
                modrm = raw[pos + 4]
                mod = (modrm >> 6) & 3
                rm = modrm & 7
                extra = 1 if (mod != 3 and rm == 4) else 0
                disp = 1 if mod == 1 else (4 if mod == 2 else 0)
                pos += 5 + extra + disp
            else:
                return 0
        return pos if pos >= min_len else 0

    def patch_player_only_f64(
        self, findex: int, val: float, target_ptr: int, ptr_deref_offset: int | None = None
    ) -> bool:
        if findex in self.caves:
            return True
        if not target_ptr:
            return False
        addr = self.get_func_addr(findex)
        if not addr:
            return False
        raw = self.mem.read_bytes(addr, 32)
        if not raw:
            return False
        stolen_len = self._calc_hl_prologue_len(raw, 12)
        if stolen_len == 0:
            return False
        cave = self.mem.alloc_exec(128)
        if not cave:
            return False

        code = bytearray()
        if ptr_deref_offset is None:
            # mov rax, target_ptr; cmp rcx, rax (preserves rdx/r8/r9!)
            code += b"\x48\xB8" + struct.pack("<Q", target_ptr)
            code += b"\x48\x39\xC1"
        else:
            # mov rax, target_ptr; cmp [rcx + offset], rax (preserves rdx/r8/r9!)
            code += b"\x48\xB8" + struct.pack("<Q", target_ptr)
            code += b"\x48\x39\x81" + struct.pack("<i", ptr_deref_offset)

        # jne +16 (skip mov rax, f64; movq xmm0, rax; ret)
        code += b"\x75\x10"
        code += b"\x48\xB8" + struct.pack("<d", float(val))
        code += b"\x66\x48\x0F\x6E\xC0\xC3"

        # Stolen prologue + jmp back to addr + stolen_len
        code += raw[:stolen_len]
        code += b"\x48\xB8" + struct.pack("<Q", addr + stolen_len)
        code += b"\xFF\xE0"

        if not self.mem.write_bytes(cave, bytes(code)):
            self.mem.free_exec(cave)
            return False

        jmp_patch = b"\x48\xB8" + struct.pack("<Q", cave) + b"\xFF\xE0"
        if stolen_len > 12:
            jmp_patch += b"\x90" * (stolen_len - 12)

        if not self.mem.protect_and_write(addr, jmp_patch):
            self.mem.free_exec(cave)
            return False

        self.caves[findex] = (addr, raw[:stolen_len], cave)
        return True

    # High-level JIT toggles (Player-Only)
    def toggle_instant_build(self, enabled: bool) -> bool:
        fi = self.func_idx("ent.Building", "getBuildTime")
        if not enabled:
            return self.unpatch_func(fi)
        me = self.get_me_ptr()
        creator_off = self.off("ent.Building", "creator")
        # Return 0.5s so buildSteps/animations initialize cleanly without skipping frames
        return self.patch_player_only_f64(fi, 0.5, me, ptr_deref_offset=creator_off)

    def toggle_reveal_map(self, enabled: bool) -> bool:
        fi_fog = self.func_idx("Game", "get_hasWarFog")
        return self.patch_func(fi_fog, b"\x31\xC0\xC3") if enabled else self.unpatch_func(fi_fog)

    def toggle_no_winter_hook(self, enabled: bool) -> bool:
        fi = self.func_idx("GameState", "isWinter")
        ok = self.patch_func(fi, b"\x31\xC0\xC3") if enabled else self.unpatch_func(fi)
        if enabled:
            self.force_clear_winter()
        return ok

    def toggle_instant_villager_hook(self, enabled: bool) -> bool:
        fi = self.func_idx("ent.player.ResourcesComponent", "getNextVillagerTime")
        if not enabled:
            return self.unpatch_func(fi)
        return self.patch_player_only_f64(fi, 1.0, self.get_res_ptr())

    def toggle_max_happiness_hook(self, enabled: bool) -> bool:
        fi = self.func_idx("ent.player.ResourcesComponent", "getHappiness")
        if not enabled:
            return self.unpatch_func(fi)
        ok = self.patch_player_only_f64(fi, 50.0, self.get_res_ptr())
        if ok:
            self.write_scalar_res("currentHappiness", 50.0)
            self.write_scalar_res("prevHappiness", 50.0)
            self.write_scalar_res("lowHappy", 0.0)
        return ok

    def toggle_max_pop_hook(self, enabled: bool, cap: int = 100) -> bool:
        key = "computeMaxPop"
        if not enabled:
            info = self._closure_patches.pop(key, None)
            if not info:
                return True
            slot_addr, orig_fn, cave = info
            ok = self.mem.write_bytes(slot_addr, struct.pack("<Q", orig_fn))
            self.mem.free_exec(cave)
            return ok

        res = self.get_res_ptr()
        if not res:
            return False
        closure_ptr = self.mem.read_u64(res + self.off("ent.player.ResourcesComponent", "computeMaxPop"))
        if not closure_ptr:
            return False
        slot_addr = closure_ptr + 8
        orig_fn = self.mem.read_u64(slot_addr)
        if not orig_fn:
            return False

        if key in self._closure_patches:
            _, _, cave = self._closure_patches[key]
        else:
            cave = self.mem.alloc_exec(32)
            if not cave:
                return False
            self._closure_patches[key] = (slot_addr, orig_fn, cave)

        stub = b"\xB8" + struct.pack("<i", int(cap)) + b"\xC3"
        if not self.mem.write_bytes(cave, stub):
            return False
        if not self.mem.write_bytes(slot_addr, struct.pack("<Q", cave)):
            return False
        self.write_scalar_res("nbMaxPop", cap, is_int=True)
        return True
