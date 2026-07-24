#!/usr/bin/env python3
"""
foit_anim.py — full structural parser for Skullgirls .foit animation trees (offline).

Faithful Python port of the engine's recursive animation loader (sg.exe
FUN_00493150 + helpers, decompiled via Ghidra). Format spec: FOIT_FORMAT.md.

File layout (single stream, single cursor; every animation record starts with a
u32 file offset the loader seeks to):

    [u32 root_off] ... @root_off: root animation record
    record = name, dur, optional event component, 177*u32 config, optional pose
             pool (root only), frame table (with per-frame 1-based pose indices
             into the root pool), tail fields, u32 childCount, then childCount
             recursively-parsed child records, then per-frame label strings.

This recovers, for EVERY animation (aerials, reactions, movement, supers...):
its name, its frames, and each frame's exact pose indices -> the complete
pose->move-name labelling that foit_extract.py could only do for ~27 clip moves.

Usage:
    python3 tools/foit_anim.py <char.foit> [--json out.json] [--tree]
    python3 tools/foit_anim.py --all <dir-of-foits> --out outdir/
"""
import argparse
import json
import os
import struct
import sys


class Stream:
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
    def i32(self): return struct.unpack("<i", self.read(4))[0]

    def seek(self, off):
        if off > len(self.d):
            raise EOFError(f"seek 0x{off:x} beyond EOF 0x{len(self.d):x}")
        self.pos = off

    def skip(self, n):
        self.seek(self.pos + n)


# ── leaf readers ─────────────────────────────────────────────────────────────

def read_48c5a0(s):
    """FUN_0048c5a0: linked list of 3-value nodes."""
    while True:
        a = s.u8(); b = s.u8(); c = s.u8()
        fl = s.u8()
        s.u8()                                   # +0x20
        s.read(1 if a & 1 else 4)                # v1
        s.read(1 if b & 1 else 4)                # v2
        s.read(1 if c & 1 else 4)                # v3
        if not (fl & 2):
            return


def read_46c580(s):
    """FUN_0046c580: u8*3, u16, u8 flags{&2: 48c5a0}, 15*u8."""
    s.read(3)
    s.u16()
    fl = s.u8()
    if fl & 2:
        read_48c5a0(s)
    s.read(15)


def read_46db40(s):
    """FUN_0046db40: u16,u16,u16 cnt,u8 flags{&2: 46c580}, cnt*46c580."""
    s.u16(); s.u16()
    cnt = s.u16()
    fl = s.u8()
    if fl & 2:
        read_46c580(s)
    for _ in range(cnt):
        read_46c580(s)


def read_4849b0(s):
    """FUN_004849b0: 27 fixed bytes, 2 flag bytes, gated 48c5a0*4 + u16."""
    s.read(2 + 4 + 1 + 2 + 2 + 1 + 4 + 2 + 1 + 4 + 1 + 1 + 1 + 1)  # 27 bytes
    fb = s.u8()
    s.u8()                                       # local_5 (pure flags)
    if fb & 1:  read_48c5a0(s)
    if fb & 2:  read_48c5a0(s)
    if fb & 4:  read_48c5a0(s)
    if fb & 8:  read_48c5a0(s)
    if fb & 0x10:
        s.u16()


def read_48c3f0(s):
    """FUN_0048c3f0: linked list of {u16,u32,u32,u8 fl{&2:48c5a0},u8 cont}."""
    while True:
        s.u16(); s.u32(); s.u32()
        fl = s.u8()
        if fl & 2:
            read_48c5a0(s)
        if s.u8() == 0:
            return


def read_44d1b0(s):
    """FUN_0044d1b0: linked list of render-frame attribute nodes.
    Returns the per-entry duration override (game frames) if present, else
    None — entries without it use the state's base duration."""
    dur = None
    while True:
        b1 = s.u8(); s.u8(); b3 = s.u8()
        if b3 & 0x80:
            read_48c5a0(s)
        if b1 & 1:
            d = s.u16()                          # duration override
            if dur is None:
                dur = d
        if b3 & 0x40:
            s.u8()
        f = s.u8()
        if f:
            if f & 1:
                read_4849b0(s)
            if f & 2:
                read_48c3f0(s)
            if f & 4:
                n = s.u8()
                s.read(4 * n)
        if s.u8() == 0:
            return dur
        read_46db40(s)                           # continuation node prefix


def read_44ce60(s, out_poses, out_durs=None):
    """FUN_0044ce60: frame render data. Appends (p1,p2,p3) 1-based pose index
    triplets (0 = none) to out_poses; per-entry duration overrides (or None)
    to out_durs when given."""
    cnt = s.u16()
    for _ in range(cnt):
        tri = (s.u16(), s.u16(), s.u16())
        out_poses.append(tri)
        d = read_44d1b0(s)
        if out_durs is not None:
            out_durs.append(d)
    if s.u8():
        read_46db40(s)
        read_44d1b0(s)
    if s.u8():
        read_48c5a0(s)


def read_shape(s):
    """FUN_00463ca0: sprite-image descriptor ("CmpImg"). The tile grid + occupancy
    bitmap + .art-pt directory entry (see tools/art_sprite.py). Returns a dict:
    cols/rows (16px tiles), tiles (=popcount of bitmap), bitmap (LSB-first bit per
    grid cell, row-major), art = (offset, lenPlane0, lenPlane1, lenPlane2) into
    <char>.art-pt (None if 0xFFFFFFFF / inline-blob variant)."""
    total = s.u16()
    cols = s.u16()
    rows = s.u16()
    tiles = s.u16()
    fl = s.u8()
    if fl & 4:
        s.u32(); s.u32()
    bitmap = b""
    art = None
    if fl & 0x10:
        rowbytes = (total >> 3) + (1 if total & 7 else 0)
        bitmap = s.read(rowbytes)
        if fl & 0x20:
            art = struct.unpack("<4I", s.read(16))
            if art[0] == 0xFFFFFFFF:
                art = None
        else:
            for _ in range(3):
                n = s.u32()
                s.read(n)
    return {"cols": cols, "rows": rows, "tiles": tiles,
            "bitmap": bitmap.hex(), "art": list(art) if art else None}


def read_pose(s):
    """FUN_0044c2f0: one collision pose. Returns {hit,hurt,push} box lists plus
    the sprite shape descriptors (see read_shape)."""
    s.u32(); s.u32()
    s.u8()
    cnt = s.u8()
    s.read(12 * cnt)
    fl8 = s.u8()
    shapes = []
    for bit in range(8):
        if fl8 & (1 << bit):
            sh = read_shape(s)
            sh["layer"] = bit
            shapes.append(sh)
    s.read(4 * 10)
    lists = []
    for _ in range(3):
        n = s.u16()
        boxes = [list(struct.unpack("<4i", s.read(16))) for _ in range(n)]
        lists.append(boxes)
    return {"hit": lists[0], "hurt": lists[1], "push": lists[2],
            "shapes": shapes}


def read_48b9f0(s):
    """FUN_0048b9f0 (event component header). Returns sum of entry counts."""
    total = 0
    n = s.u8()
    for _ in range(n):
        total += s.u8()                          # per-entry count
        s.u8(); s.u8()
        ln = s.u8()
        s.read(ln)
    m = s.u8()
    for _ in range(m):
        s.u32(); s.u32()
    return total


def read_485a50(s):
    """FUN_00485a50: the big per-animation event/sound component."""
    count = s.u16()
    nsum = read_48b9f0(s)
    for _ in range(count):
        s.read(4 * nsum)                         # nsum u32s
        s.read(8)                                # 2 u32s
        s.u8(); s.u8()
        for _ in range(s.u8()):
            s.u8()
        for _ in range(s.u8()):                  # 0x2c entries
            s.u32(); s.u32(); s.u8()
            if s.u8():
                read_48c5a0(s)
                s.skip(s.u32())                  # relative skip
                s.u8()
        for _ in range(s.u8()):                  # 0x78 entries
            ln = s.u32()
            s.read(ln)
            s.u32()
            s.read(s.u8())
            s.u8(); s.u8(); s.read(4); s.u8()
            s.u32(); s.u32(); s.u32()
            s.skip(s.u32())                      # relative skip
            if s.u8():
                read_48c5a0(s)
                s.skip(s.u32())
                s.u8()
        s.u32()
        for _ in range(s.u8()):                  # 0x28 entries
            s.u32()
            read_48c5a0(s)
            s.skip(s.u32())
            s.u8()
        for _ in range(s.u8()):                  # u16 list
            s.u16()
        for _ in range(s.u8()):                  # 0x24 entries
            s.u32(); s.u32()
            read_48c5a0(s)
            s.skip(s.u32())


# ── animation record (FUN_00492600 -> FUN_00493150) ─────────────────────────

def read_anim(s, base, poses, depth=0, max_depth=64):
    """Parse one animation record; recurse into children. `poses` is the shared
    root pose pool (list); filled by the root, referenced by everyone."""
    if depth > max_depth:
        raise RecursionError("animation tree too deep")
    off = s.u32()
    s.seek(base + off)
    rec_off = s.pos

    name = s.read(s.u8()).decode("latin1")
    dur = s.u32()
    if s.u8():                                   # event component
        read_485a50(s)
    n = s.u8()                                   # [0xee] vector
    for _ in range(n):
        s.u32(); s.u8()
    config = list(struct.unpack("<177I", s.read(4 * 177)))
    fl3 = s.u8()
    for bit in range(3):
        if fl3 & (1 << bit):
            read_48c5a0(s)

    poseflag = s.u8()
    if poseflag:
        if depth > 0:
            raise ValueError(f"child '{name}' has pose pool (flag {poseflag})")
        pose_count = s.u32()
        for _ in range(pose_count):
            poses.append(read_pose(s))
    s.u8()                                       # consumed, unused

    frame_count = s.u16()
    frames = []
    for _ in range(frame_count):
        fl = s.u8()
        nxt = None
        if fl & 4:
            nxt = s.u32()
        elif fl & 8:
            nxt = s.u32()
        fdur = s.u8()
        extra = []
        if fl & 2:
            for _ in range(s.u8()):
                extra.append(s.u32())
        n_sub = s.u16()
        link = s.u16()
        tris = []
        tri_durs = []
        read_44ce60(s, tris, tri_durs)
        subs = []
        for _ in range(n_sub):
            subs.append(s.u16())
            read_46db40(s)
        frames.append({
            "flags": fl, "dur": fdur, "next": nxt, "link": link,
            "extra": extra, "subs": subs, "poses": tris,
            "pose_durs": tri_durs,
        })

    s.u16(); s.u16()                             # [0xbe],[0xbf] frame refs
    if s.u8():
        s.u16()                                  # [0xc0]
    s.u8()                                       # 3 flag bits
    s.u8()                                       # +0x373
    s.read(16)                                   # [0xd8..0xdb]
    child_count = s.u32()

    children = []
    for _ in range(child_count):
        children.append(read_anim(s, base, poses, depth + 1, max_depth))

    labels = []
    for _ in range(frame_count):
        ln = s.u8()
        labels.append(s.read(ln).decode("latin1") if ln else "")

    return {
        "name": name, "off": rec_off, "dur": dur, "config0": config[0],
        "frames": frames, "labels": labels, "children": children,
    }


def parse_foit(data):
    s = Stream(data)
    poses = []
    root = read_anim(s, 0, poses)
    return root, poses, s.pos


# ── reporting ────────────────────────────────────────────────────────────────

def walk(anim, depth=0):
    yield anim, depth
    for c in anim["children"]:
        yield from walk(c, depth + 1)


def anim_pose_indices(anim):
    """Ordered 0-based pose indices referenced by this animation's frames."""
    out = []
    for f in anim["frames"]:
        for tri in f["poses"]:
            for p in tri:
                if p:
                    out.append(p - 1)
    return out


def emit_extract(name, root, poses):
    """Produce foit_extract.py-compatible JSON, with EVERY state named from the
    state machine (replaces the old heuristic clip-table labelling)."""
    moves = {}
    used = set()

    def add_state(prefix, label, frame):
        entries = []
        for k, tri in enumerate(frame["poses"]):
            for p in tri:
                if not p:
                    continue
                pi = p - 1
                pose = poses[pi]
                used.add(pi)
                entries.append({
                    "frame": k, "sprite": pi, "pose": pi, "dur": frame["dur"],
                    "hit": pose["hit"], "hurt": pose["hurt"],
                    "push": pose["push"][0] if pose["push"] else [],
                })
        if not entries:
            return
        key = f"{prefix}{label}" if label else f"{prefix}state"
        base, n = key, 2
        while key in moves:
            key = f"{base}_{n}"
            n += 1
        sprites = [e["sprite"] for e in entries]
        moves[key] = {"sprite_range": [min(sprites), max(sprites)],
                      "frames": entries}

    for i, f in enumerate(root["frames"]):
        add_state("", root["labels"][i] or f"state_{i}", f)
    fxn = 0
    for c in root["children"]:
        fxn += 1
        prefix = (c["name"] + ".") if c["name"] else f"fx{fxn}."
        for i, f in enumerate(c["frames"]):
            add_state(prefix, c["labels"][i] or f"state_{i}", f)
        for g, _ in walk(c):
            if g is c:
                continue
            fxn += 1
            p2 = (g["name"] + ".") if g["name"] else f"fx{fxn}."
            for i, f in enumerate(g["frames"]):
                add_state(p2, g["labels"][i] or f"state_{i}", f)

    unlabeled = []
    for i, p in enumerate(poses):
        if i in used:
            continue
        if not (p["hit"] or p["hurt"] or p["push"]):
            continue
        unlabeled.append({
            "pose": i, "file_off": None,
            "hit": p["hit"], "hurt": p["hurt"],
            "push": p["push"][0] if p["push"] else [],
        })

    return {
        "character": name,
        "K": 0,
        "pose_count": len(poses),
        "labelled_moves": len(moves),
        "labelled_poses": len(used),
        "unlabeled_pose_count": len(unlabeled),
        "moves": moves,
        "unlabeled_poses": unlabeled,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("foit", nargs="?", help="a .foit file")
    ap.add_argument("--all", help="directory of .foit files")
    ap.add_argument("--out", help="output dir (with --all) or json path")
    ap.add_argument("--tree", action="store_true", help="print animation tree")
    ap.add_argument("--extract", metavar="DIR",
                    help="write foit_extract-format JSON (fully named) to DIR")
    args = ap.parse_args()

    targets = []
    if args.all:
        for fn in sorted(os.listdir(args.all)):
            if fn.endswith(".foit"):
                targets.append(os.path.join(args.all, fn))
    elif args.foit:
        targets.append(args.foit)
    else:
        ap.error("give a .foit file or --all DIR")

    for path in targets:
        name = os.path.splitext(os.path.basename(path))[0]
        data = open(path, "rb").read()
        try:
            root, poses, endpos = parse_foit(data)
        except Exception as e:
            print(f"{name:14s} FAILED: {e}")
            continue
        anims = list(walk(root))
        labelled = set()
        for a, _ in anims:
            labelled.update(anim_pose_indices(a))
        print(f"{name:14s} poses={len(poses):4d}  anims={len(anims):4d}  "
              f"pose-refs cover {len(labelled):4d}  end=0x{endpos:x}/0x{len(data):x}")
        if args.extract:
            os.makedirs(args.extract, exist_ok=True)
            rec = emit_extract(name, root, poses)
            with open(os.path.join(args.extract, f"{name}.json"), "w") as f:
                json.dump(rec, f)
            print(f"  extract: {rec['labelled_moves']} moves, "
                  f"{rec['labelled_poses']} poses named, "
                  f"{rec['unlabeled_pose_count']} unlabeled")
        if args.tree:
            for a, d in anims:
                pi = anim_pose_indices(a)
                rng = f" poses {min(pi)}..{max(pi)}" if pi else ""
                print(f"  {'  ' * d}{a['name']}  [{len(a['frames'])}f]{rng}")
        if args.out:
            outp = (os.path.join(args.out, f"{name}.json") if args.all
                    else args.out)
            os.makedirs(os.path.dirname(outp) or ".", exist_ok=True)
            slim = []
            for a, d in anims:
                slim.append({
                    "name": a["name"], "depth": d, "dur": a["dur"],
                    "labels": a["labels"],
                    "frames": [{"dur": f["dur"], "poses": f["poses"]}
                               for f in a["frames"]],
                })
            with open(outp, "w") as f:
                json.dump({"character": name, "pose_count": len(poses),
                           "poses": poses, "animations": slim}, f)


if __name__ == "__main__":
    main()
