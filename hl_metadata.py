"""HashLink bytecode (hlboot.dat) metadata parser and cache for Northgard: Definitive Edition."""

import json
import os
import struct

DEFAULT_GAME_DIR = r"D:\Program Files (x86)\Steam\steamapps\common\Northgard"
HLBOOT_FILENAME = "hlboot.dat"

# HashLink type kinds
HVOID = 0
HUI8 = 1
HUI16 = 2
HI32 = 3
HI64 = 4
HF32 = 5
HF64 = 6
HBOOL = 7
HBYTES = 8
HDYN = 9
HFUN = 10
HOBJ = 11
HARRAY = 12
HTYPE = 13
HREF = 14
HVIRTUAL = 15
HDYNOBJ = 16
HABSTRACT = 17
HENUM = 18
HNULL = 19
HMETHOD = 20
HSTRUCT = 21
HPACKED = 22

# Size in bytes on 64-bit HashLink
TYPE_SIZES_64 = {
    HVOID: 0,
    HUI8: 1,
    HBOOL: 1,
    HUI16: 2,
    HI32: 4,
    HF32: 4,
    HI64: 8,
    HF64: 8,
}


class _HLReader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def u8(self) -> int:
        v = self.data[self.pos]
        self.pos += 1
        return v

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return v

    def uindex(self) -> int:
        b = self.u8()
        if (b & 0x80) == 0:
            return b
        if (b & 0x40) == 0:
            return ((b & 0x3F) << 8) | self.u8()
        b2 = self.u8()
        b3 = self.u8()
        b4 = self.u8()
        return ((b & 0x1F) << 24) | (b2 << 16) | (b3 << 8) | b4

    def index(self) -> int:
        b = self.u8()
        if (b & 0x80) == 0:
            return b & 0x7F
        if (b & 0x40) == 0:
            v = self.u8() | ((b & 0x1F) << 8)
            return -v if (b & 0x20) else v
        b2 = self.u8()
        b3 = self.u8()
        b4 = self.u8()
        v = ((b & 0x1F) << 24) | (b2 << 16) | (b3 << 8) | b4
        return -v if (b & 0x20) else v

    def read_strings(self, count: int) -> list[str]:
        total_len = self.i32()
        raw = self.data[self.pos : self.pos + total_len]
        self.pos += total_len
        sizes = [self.uindex() for _ in range(count)]
        res = []
        off = 0
        for sz in sizes:
            res.append(raw[off : off + sz].decode("utf-8", errors="replace"))
            off += sz + 1
        return res


def _type_size_64(kind: int) -> int:
    return TYPE_SIZES_64.get(kind, 8)


def _compute_fields_64(types: list[dict], tid: int) -> dict[str, dict]:
    """Compute exact 64-bit byte offsets for all fields (including inherited) of an HOBJ/HSTRUCT."""
    chain = []
    cur = tid
    while cur >= 0:
        t = types[cur]
        chain.append(t)
        cur = t.get("super", -1)
    chain.reverse()

    offset = 8  # First 8 bytes of every hl_obj is hl_type* t
    fields = {}
    for t in chain:
        for fname, ftype_id in t.get("fields", []):
            fkind = types[ftype_id]["kind"]
            sz = _type_size_64(fkind)
            if sz > 0:
                offset = (offset + sz - 1) & ~(sz - 1)
            fields[fname] = {
                "offset": offset,
                "size": sz,
                "kind": fkind,
                "type_id": ftype_id,
            }
            offset += sz
    return fields


def parse_hlboot_metadata(hlboot_path: str) -> dict:
    """Parse hlboot.dat and return compact metadata for the trainer."""
    with open(hlboot_path, "rb") as f:
        data = f.read()

    if data[:3] != b"HLB":
        raise ValueError("Invalid hlboot.dat magic (expected HLB)")

    r = _HLReader(data)
    r.pos = 3
    ver = r.u8()
    flags = r.uindex()
    nints = r.uindex()
    nfloats = r.uindex()
    nstrings = r.uindex()
    if ver >= 5:
        _nbytes = r.uindex()
    ntypes = r.uindex()
    nglobals = r.uindex()
    nnatives = r.uindex()
    nfunctions = r.uindex()
    nconstants = r.uindex()
    entrypoint = r.uindex()

    r.pos += nints * 4 + nfloats * 8
    strings = r.read_strings(nstrings)

    ndebugfiles = 0
    if flags & 1:
        ndebugfiles = r.uindex()
        _ = r.read_strings(ndebugfiles)

    types = []
    for i in range(ntypes):
        kind = r.u8()
        t = {"id": i, "kind": kind}
        if kind in (HFUN, HMETHOD):
            nargs = r.u8()
            t["args"] = [r.index() for _ in range(nargs)]
            t["ret"] = r.index()
        elif kind in (HOBJ, HSTRUCT):
            name_idx = r.index()
            super_idx = r.index()
            global_val = r.uindex()
            nfields = r.uindex()
            nproto = r.uindex()
            nbindings = r.uindex()
            fields = [(strings[r.index()], r.index()) for _ in range(nfields)]
            proto = [
                (strings[r.index()], r.uindex(), r.index()) for _ in range(nproto)
            ]
            bindings = [(r.uindex(), r.uindex()) for _ in range(nbindings)]
            t["name"] = strings[name_idx]
            t["super"] = super_idx
            t["global"] = global_val
            t["fields"] = fields
            t["proto"] = proto
            t["bindings"] = bindings
        elif kind == HVIRTUAL:
            nfields = r.uindex()
            t["fields"] = [(strings[r.index()], r.index()) for _ in range(nfields)]
        elif kind == HABSTRACT:
            t["name"] = strings[r.index()]
        elif kind == HENUM:
            t["name"] = strings[r.index()]
            t["global"] = r.uindex()
            nconstructs = r.uindex()
            constructs = []
            for _ in range(nconstructs):
                cname = strings[r.index()]
                nparams = r.uindex()
                params = [r.index() for _ in range(nparams)]
                constructs.append((cname, params))
            t["constructs"] = constructs
        elif kind in (HREF, HNULL, HPACKED):
            t["tparam"] = r.index()
        types.append(t)

    target_classes = [
        "$Game",
        "Game",
        "GameState",
        "ent.Player",
        "ent.player.ResourcesComponent",
        "ent.player.TechComponent",
        "ent.player.WorldComponent",
        "ent.player.StatsComponent",
        "ent.BaseUnit",
        "ent.Unit",
        "ent.Building",
        "ent.DebugVars",
        "hl.types.ArrayObj",
        "hxbit.MapData",
        "haxe.ds.StringMap",
    ]

    by_name = {t["name"]: t for t in types if "name" in t}
    classes_meta = {}
    for cname in target_classes:
        t = by_name.get(cname)
        if not t:
            continue
        classes_meta[cname] = {
            "type_id": t["id"],
            "global": t.get("global", 0),
            "fields": _compute_fields_64(types, t["id"]),
            "methods": {pname: findex for pname, findex, _ in t.get("proto", [])},
        }

    return {
        "file_size": len(data),
        "file_mtime": os.path.getmtime(hlboot_path),
        "header": {
            "version": ver,
            "nints": nints,
            "nfloats": nfloats,
            "nstrings": nstrings,
            "ntypes": ntypes,
            "nglobals": nglobals,
            "nnatives": nnatives,
            "nfunctions": nfunctions,
            "nconstants": nconstants,
            "entrypoint": entrypoint,
            "ndebugfiles": ndebugfiles,
        },
        "classes": classes_meta,
    }


def load_or_build_metadata(game_dir: str = DEFAULT_GAME_DIR, cache_path: str = None) -> dict:
    """Load cached metadata if hlboot.dat hasn't changed, otherwise parse hlboot.dat."""
    hlboot_path = os.path.join(game_dir, HLBOOT_FILENAME)
    if not os.path.isfile(hlboot_path):
        raise FileNotFoundError(f"Could not find hlboot.dat at: {hlboot_path}")

    fsize = os.path.getsize(hlboot_path)
    fmtime = os.path.getmtime(hlboot_path)

    if cache_path and os.path.isfile(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("file_size") == fsize and abs(cached.get("file_mtime", 0) - fmtime) < 1.0:
                return cached
        except Exception:
            pass

    meta = parse_hlboot_metadata(hlboot_path)
    if cache_path:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
    return meta
