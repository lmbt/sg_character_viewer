#!/usr/bin/env python3
"""foitc.py — Skullgirls .foit decompiler / compiler.

Decompiles a .foit into editable JSON and compiles that JSON back into a
byte-exact .foit. Structure knowledge comes from the engine's recursive
animation loader (see FOIT_FORMAT.md in sg_character_viewer/); every field
the format understands is a named JSON value, and every opaque region is
preserved verbatim as a hex blob so recompilation loses nothing.

File layout (all little-endian):

    [u32 off][preamble][record body @ off]

for EVERY record, root and children alike. The preamble starts with "VRSN"
+ u32 version (9); the root's additionally carries palette .pal names and a
small name table (opaque here, preserved verbatim). Offsets always point
immediately past their own preamble, so the compiler recomputes them
streamingly and record bodies may freely change size.

Editable-with-confidence JSON fields:
    record:  name, dur, config[177], labels[]
    frame:   dur (base per-cel duration, 60ths of a second), link (index of
             the state entered when this one ends), poses (1-based pose-pool
             index triplets per cel), cel dur overrides
    pose:    hit / hurt / push boxes ([x1,x2,y1,y2] engine units, y-down),
             shape directories (cols/rows/bitmap/art offset+plane lengths)
Everything else round-trips as hex blobs; edit those only if you know the
byte layout (they contain event/sound triggers, spawns, and config data).

`next` values (present when frame flags & 0xC) are global IDs shared across
characters, not file offsets — safe under resizing edits.

Usage:
    foitc.py decompile <char.foit> <out.json>
    foitc.py compile   <in.json>   <out.foit>
    foitc.py verify    <char.foit> [more.foit ...]   # round-trip byte check
    foitc.py verify --all <dir>
"""
import json
import os
import struct
import sys

try:
    import foithash
except ImportError:  # keep foitc usable if the vocabulary module is absent
    foithash = None

FORMAT = "sg-foit v1"


def _hashval(v):
    """Accept a stored hash as an int, a '0x..' string, or a NAME (which is
    djb2-xor hashed). Lets authors write `extra: ["HasProjectileArmor"]`."""
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        s = v.strip()
        if s[:2].lower() == "0x":
            return int(s, 16)
        if foithash is None:
            raise ValueError(f"cannot hash name {v!r}: foithash.py not importable")
        return foithash.name_hash(s)
    raise ValueError(f"bad hash value {v!r}")


def _names(vals):
    """Parallel name annotations for a list of hashes (None where unknown)."""
    if foithash is None:
        return None
    return [foithash.hash_name(v) for v in vals]


# ── stream ───────────────────────────────────────────────────────────────────

class R:
    __slots__ = ("d", "pos")

    def __init__(self, data):
        self.d = data
        self.pos = 0

    def read(self, n):
        if self.pos + n > len(self.d):
            raise EOFError(f"read {n} at 0x{self.pos:x} beyond EOF 0x{len(self.d):x}")
        b = self.d[self.pos:self.pos + n]
        self.pos += n
        return b

    def u8(self):  return self.read(1)[0]
    def u16(self): return struct.unpack("<H", self.read(2))[0]
    def u32(self): return struct.unpack("<I", self.read(4))[0]

    def seek(self, off):
        if off > len(self.d):
            raise EOFError(f"seek 0x{off:x} beyond EOF 0x{len(self.d):x}")
        self.pos = off

    def skip(self, n):
        self.seek(self.pos + n)

    def str8(self):
        return self.read(self.u8()).decode("latin1")


class W:
    def __init__(self):
        self.b = bytearray()

    def raw(self, data):  self.b += data
    def u8(self, v):   self.b += bytes([v])
    def u16(self, v):  self.b += struct.pack("<H", v)
    def u32(self, v):  self.b += struct.pack("<I", v)

    def str8(self, s):
        enc = s.encode("latin1")
        if len(enc) > 255:
            raise ValueError(f"string too long for u8 length: {s!r}")
        self.u8(len(enc))
        self.raw(enc)

    def hexblob(self, h):
        self.raw(bytes.fromhex(h))


# ── opaque-structure walkers (ported 1:1 from the engine loader) ─────────────
# These only advance the cursor over structures we don't interpret; the bytes
# they cover are captured as hex blobs by span().

def walk_48c5a0(s):
    """Linked list of 3-value nodes."""
    while True:
        a = s.u8(); b = s.u8(); c = s.u8()
        fl = s.u8()
        s.u8()
        s.read(1 if a & 1 else 4)
        s.read(1 if b & 1 else 4)
        s.read(1 if c & 1 else 4)
        if not (fl & 2):
            return


def walk_46c580(s):
    s.read(3)
    s.u16()
    fl = s.u8()
    if fl & 2:
        walk_48c5a0(s)
    s.read(15)


def walk_46db40(s):
    s.u16(); s.u16()
    cnt = s.u16()
    fl = s.u8()
    if fl & 2:
        walk_46c580(s)
    for _ in range(cnt):
        walk_46c580(s)


def walk_4849b0(s):
    s.read(27)
    fb = s.u8()
    s.u8()
    if fb & 1:  walk_48c5a0(s)
    if fb & 2:  walk_48c5a0(s)
    if fb & 4:  walk_48c5a0(s)
    if fb & 8:  walk_48c5a0(s)
    if fb & 0x10:
        s.u16()


def walk_48c3f0(s):
    while True:
        s.u16(); s.u32(); s.u32()
        fl = s.u8()
        if fl & 2:
            walk_48c5a0(s)
        if s.u8() == 0:
            return


def walk_44d1b0(s, durs=None):
    """Render-frame attribute node list. If `durs` is a list, append the
    stream offset of each duration-override u16 encountered."""
    while True:
        b1 = s.u8(); s.u8(); b3 = s.u8()
        if b3 & 0x80:
            walk_48c5a0(s)
        if b1 & 1:
            if durs is not None:
                durs.append(s.pos)
            s.u16()
        if b3 & 0x40:
            s.u8()
        f = s.u8()
        if f:
            if f & 1:
                walk_4849b0(s)
            if f & 2:
                walk_48c3f0(s)
            if f & 4:
                n = s.u8()
                s.read(4 * n)
        if s.u8() == 0:
            return
        walk_46db40(s)


def walk_48b9f0(s):
    total = 0
    n = s.u8()
    for _ in range(n):
        total += s.u8()
        s.u8(); s.u8()
        ln = s.u8()
        s.read(ln)
    m = s.u8()
    for _ in range(m):
        s.u32(); s.u32()
    return total


def walk_485a50(s):
    """The big per-animation event/sound component."""
    count = s.u16()
    nsum = walk_48b9f0(s)
    for _ in range(count):
        s.read(4 * nsum)
        s.read(8)
        s.u8(); s.u8()
        for _ in range(s.u8()):
            s.u8()
        for _ in range(s.u8()):
            s.u32(); s.u32(); s.u8()
            if s.u8():
                walk_48c5a0(s)
                s.skip(s.u32())
                s.u8()
        for _ in range(s.u8()):
            ln = s.u32()
            s.read(ln)
            s.u32()
            s.read(s.u8())
            s.u8(); s.u8(); s.read(4); s.u8()
            s.u32(); s.u32(); s.u32()
            s.skip(s.u32())
            if s.u8():
                walk_48c5a0(s)
                s.skip(s.u32())
                s.u8()
        s.u32()
        for _ in range(s.u8()):
            s.u32()
            walk_48c5a0(s)
            s.skip(s.u32())
            s.u8()
        for _ in range(s.u8()):
            s.u16()
        for _ in range(s.u8()):
            s.u32(); s.u32()
            walk_48c5a0(s)
            s.skip(s.u32())


def span(s, walker, *args):
    """Run a walker and return the hex of the bytes it consumed."""
    start = s.pos
    walker(s, *args)
    return s.d[start:s.pos].hex()


# ── decompile ────────────────────────────────────────────────────────────────

def read_shape(s):
    sh = {
        "total": s.u16(), "cols": s.u16(), "rows": s.u16(), "tiles": s.u16(),
        "fl": s.u8(), "extra_pair": None, "bitmap": None,
        "art": None, "inline": None,
    }
    if sh["fl"] & 4:
        sh["extra_pair"] = [s.u32(), s.u32()]
    if sh["fl"] & 0x10:
        rowbytes = (sh["total"] >> 3) + (1 if sh["total"] & 7 else 0)
        sh["bitmap"] = s.read(rowbytes).hex()
        if sh["fl"] & 0x20:
            sh["art"] = list(struct.unpack("<4I", s.read(16)))
        else:
            sh["inline"] = []
            for _ in range(3):
                n = s.u32()
                sh["inline"].append(s.read(n).hex())
    return sh


def read_pose(s):
    p = {"hdr": [s.u32(), s.u32()], "b": s.u8()}
    cnt = s.u8()
    p["blk12"] = s.read(12 * cnt).hex()
    fl8 = s.u8()
    p["shapes"] = []
    for bit in range(8):
        if fl8 & (1 << bit):
            sh = read_shape(s)
            sh["layer"] = bit
            p["shapes"].append(sh)
    p["ten"] = list(struct.unpack("<10I", s.read(40)))
    for key in ("hit", "hurt", "push"):
        n = s.u16()
        p[key] = [list(struct.unpack("<4i", s.read(16))) for _ in range(n)]
    return p


def read_frame(s):
    f = {"flags": s.u8(), "next": None}
    if f["flags"] & 4:
        f["next"] = s.u32()
    elif f["flags"] & 8:
        f["next"] = s.u32()
    f["dur"] = s.u8()
    f["extra"] = []
    if f["flags"] & 2:
        for _ in range(s.u8()):
            f["extra"].append(s.u32())
    if f["extra"]:
        f["extra_names"] = _names(f["extra"])
    if f["next"] is not None and foithash is not None:
        f["next_name"] = foithash.hash_name(f["next"])
    n_sub = s.u16()
    f["link"] = s.u16()

    # cel list (read_44ce60)
    cnt = s.u16()
    f["cels"] = []
    for _ in range(cnt):
        tri = [s.u16(), s.u16(), s.u16()]
        start = s.pos
        durs = []
        walk_44d1b0(s, durs)
        attr = s.d[start:s.pos]
        cel = {"tri": tri, "attr": attr.hex(), "dur": None, "dur_at": None}
        if durs:
            off = durs[0] - start
            cel["dur_at"] = off
            cel["dur"] = struct.unpack_from("<H", attr, off)[0]
        f["cels"].append(cel)
    f["cel_t1"] = s.u8()
    f["cel_t1_blob"] = None
    if f["cel_t1"]:
        start = s.pos
        walk_46db40(s)
        walk_44d1b0(s)
        f["cel_t1_blob"] = s.d[start:s.pos].hex()
    f["cel_t2"] = s.u8()
    f["cel_t2_blob"] = span(s, walk_48c5a0) if f["cel_t2"] else None

    f["subs"] = []
    for _ in range(n_sub):
        v = s.u16()
        f["subs"].append({"id": v, "blob": span(s, walk_46db40)})
    return f


def read_record(s, depth=0, max_depth=64):
    if depth > max_depth:
        raise RecursionError("animation tree too deep")
    word_pos = s.pos
    off = s.u32()
    preamble = s.d[s.pos:off]
    s.seek(off)

    rec = {"preamble": preamble.hex()}
    rec["name"] = s.str8()
    rec["dur"] = s.u32()
    rec["has_event"] = s.u8()
    rec["event"] = span(s, walk_485a50) if rec["has_event"] else None
    n = s.u8()
    rec["ee"] = [[s.u32(), s.u8()] for _ in range(n)]
    if rec["ee"] and foithash is not None:
        rec["ee_names"] = [foithash.hash_name(v32) for v32, _ in rec["ee"]]
    rec["config"] = list(struct.unpack("<177I", s.read(4 * 177)))
    rec["fl3"] = s.u8()
    rec["fl3_blobs"] = [span(s, walk_48c5a0) if rec["fl3"] & (1 << bit) else None
                        for bit in range(3)]

    rec["pose_flag"] = s.u8()
    rec["poses"] = None
    if rec["pose_flag"]:
        if depth > 0:
            raise ValueError(f"child '{rec['name']}' has a pose pool")
        pose_count = s.u32()
        rec["poses"] = [read_pose(s) for _ in range(pose_count)]
    rec["post_pose"] = s.u8()

    frame_count = s.u16()
    rec["frames"] = [read_frame(s) for _ in range(frame_count)]

    rec["be"] = s.u16()
    rec["bf"] = s.u16()
    rec["has_c0"] = s.u8()
    rec["c0"] = s.u16() if rec["has_c0"] else None
    rec["tail_fl"] = s.u8()
    rec["b373"] = s.u8()
    rec["d8db"] = s.read(16).hex()

    child_count = s.u32()
    rec["children"] = [read_record(s, depth + 1, max_depth)
                       for _ in range(child_count)]

    rec["labels"] = [s.str8() for _ in range(frame_count)]
    return rec


def decompile(data):
    s = R(data)
    root = read_record(s)
    if s.pos != len(data):
        raise ValueError(f"parse ended at 0x{s.pos:x}, file is 0x{len(data):x}")
    return {"format": FORMAT, "root": root}


# ── compile ──────────────────────────────────────────────────────────────────

def write_shape(w, sh):
    w.u16(sh["total"]); w.u16(sh["cols"]); w.u16(sh["rows"]); w.u16(sh["tiles"])
    w.u8(sh["fl"])
    if sh["fl"] & 4:
        w.u32(sh["extra_pair"][0]); w.u32(sh["extra_pair"][1])
    if sh["fl"] & 0x10:
        bitmap = bytes.fromhex(sh["bitmap"])
        rowbytes = (sh["total"] >> 3) + (1 if sh["total"] & 7 else 0)
        if len(bitmap) != rowbytes:
            raise ValueError(f"bitmap length {len(bitmap)} != ceil(total/8) {rowbytes}")
        w.raw(bitmap)
        if sh["fl"] & 0x20:
            w.raw(struct.pack("<4I", *sh["art"]))
        else:
            for h in sh["inline"]:
                blob = bytes.fromhex(h)
                w.u32(len(blob))
                w.raw(blob)


def write_pose(w, p):
    w.u32(p["hdr"][0]); w.u32(p["hdr"][1])
    w.u8(p["b"])
    blk = bytes.fromhex(p["blk12"])
    if len(blk) % 12:
        raise ValueError("blk12 length not a multiple of 12")
    w.u8(len(blk) // 12)
    w.raw(blk)
    fl8 = 0
    for sh in p["shapes"]:
        fl8 |= 1 << sh["layer"]
    w.u8(fl8)
    for sh in sorted(p["shapes"], key=lambda x: x["layer"]):
        write_shape(w, sh)
    w.raw(struct.pack("<10I", *p["ten"]))
    for key in ("hit", "hurt", "push"):
        w.u16(len(p[key]))
        for box in p[key]:
            w.raw(struct.pack("<4i", *box))


def write_frame(w, f):
    w.u8(f["flags"])
    if f["flags"] & 0xC:
        if f["next"] is None:
            raise ValueError("frame flags request a `next` but none present")
        w.u32(_hashval(f["next"]))
    elif f["next"] is not None:
        raise ValueError("frame has `next` but flags request none")
    w.u8(f["dur"])
    if f["flags"] & 2:
        w.u8(len(f["extra"]))
        for v in f["extra"]:
            w.u32(_hashval(v))
    elif f["extra"]:
        raise ValueError("frame has `extra` but flags bit 1 unset")
    w.u16(len(f["subs"]))
    w.u16(f["link"])

    w.u16(len(f["cels"]))
    for cel in f["cels"]:
        for v in cel["tri"]:
            w.u16(v)
        attr = bytearray(bytes.fromhex(cel["attr"]))
        if cel["dur_at"] is not None:
            struct.pack_into("<H", attr, cel["dur_at"], cel["dur"])
        elif cel["dur"] is not None:
            raise ValueError("cel has dur override but no dur_at patch point "
                             "(adding an override where none existed is not supported)")
        w.raw(bytes(attr))
    w.u8(f["cel_t1"])
    if f["cel_t1"]:
        w.hexblob(f["cel_t1_blob"])
    w.u8(f["cel_t2"])
    if f["cel_t2"]:
        w.hexblob(f["cel_t2_blob"])

    for sub in f["subs"]:
        w.u16(sub["id"])
        w.hexblob(sub["blob"])


def write_record(w, rec, depth=0):
    preamble = bytes.fromhex(rec["preamble"])
    w.u32(len(w.b) + 4 + len(preamble))
    w.raw(preamble)

    w.str8(rec["name"])
    w.u32(rec["dur"])
    w.u8(rec["has_event"])
    if rec["has_event"]:
        w.hexblob(rec["event"])
    w.u8(len(rec["ee"]))
    for v32, v8 in rec["ee"]:
        w.u32(v32); w.u8(v8)
    if len(rec["config"]) != 177:
        raise ValueError("config must have exactly 177 entries")
    w.raw(struct.pack("<177I", *rec["config"]))
    w.u8(rec["fl3"])
    for bit in range(3):
        if rec["fl3"] & (1 << bit):
            w.hexblob(rec["fl3_blobs"][bit])

    w.u8(rec["pose_flag"])
    if rec["pose_flag"]:
        if depth > 0:
            raise ValueError("child records cannot own a pose pool")
        w.u32(len(rec["poses"]))
        for p in rec["poses"]:
            write_pose(w, p)
    w.u8(rec["post_pose"])

    if len(rec["labels"]) != len(rec["frames"]):
        raise ValueError(f"record '{rec['name']}': {len(rec['labels'])} labels "
                         f"for {len(rec['frames'])} frames")
    w.u16(len(rec["frames"]))
    for f in rec["frames"]:
        write_frame(w, f)

    w.u16(rec["be"])
    w.u16(rec["bf"])
    w.u8(rec["has_c0"])
    if rec["has_c0"]:
        w.u16(rec["c0"])
    w.u8(rec["tail_fl"])
    w.u8(rec["b373"])
    w.hexblob(rec["d8db"])

    w.u32(len(rec["children"]))
    for c in rec["children"]:
        write_record(w, c, depth + 1)

    for label in rec["labels"]:
        w.str8(label)


def compile_foit(doc):
    if doc.get("format") != FORMAT:
        raise ValueError(f"unsupported document format: {doc.get('format')!r}")
    w = W()
    write_record(w, doc["root"])
    return bytes(w.b)


# ── CLI ──────────────────────────────────────────────────────────────────────

def cmd_verify(paths):
    ok = bad = 0
    for path in paths:
        name = os.path.basename(path)
        data = open(path, "rb").read()
        try:
            doc = decompile(data)
            out = compile_foit(doc)
        except Exception as e:
            print(f"{name:24s} FAIL: {e}")
            bad += 1
            continue
        if out == data:
            print(f"{name:24s} OK   ({len(data):,} bytes, byte-exact)")
            ok += 1
        else:
            diff = next((i for i, (a, b) in enumerate(zip(out, data)) if a != b),
                        min(len(out), len(data)))
            print(f"{name:24s} MISMATCH at 0x{diff:x} "
                  f"(out {len(out):,} vs src {len(data):,} bytes)")
            bad += 1
    print(f"\n{ok} byte-exact, {bad} failed")
    return 1 if bad else 0


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 2
    cmd = args[0]
    if cmd == "decompile" and len(args) == 3:
        data = open(args[1], "rb").read()
        doc = decompile(data)
        with open(args[2], "w") as f:
            json.dump(doc, f, indent=1)
        print(f"decompiled {args[1]} -> {args[2]}")
        return 0
    if cmd == "compile" and len(args) == 3:
        doc = json.load(open(args[1]))
        out = compile_foit(doc)
        with open(args[2], "wb") as f:
            f.write(out)
        print(f"compiled {args[1]} -> {args[2]} ({len(out):,} bytes)")
        return 0
    if cmd == "verify":
        if len(args) >= 3 and args[1] == "--all":
            paths = sorted(os.path.join(args[2], fn) for fn in os.listdir(args[2])
                           if fn.endswith(".foit"))
        else:
            paths = args[1:]
        if not paths:
            print("verify: no .foit files given")
            return 2
        return cmd_verify(paths)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
