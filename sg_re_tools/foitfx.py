#!/usr/bin/env python3
"""foitfx.py — read the per-cel behaviour bytecode (spawns, params, refs).

Beyond drawings/boxes/timing, each animation cel carries an attribute-node list
(`walk_44d1b0` in foitc) whose leaves are **property nodes** — the engine's
`48c5a0` tagged-slot format. Every node is a run of typed slots:

    [codeA][codeB][codeC][fl][pad] [valA][valB][valC] ...(fl&2 => another node)

Each slot is `(code, value)`. **Value width follows code parity**: odd code =>
1-byte value (a flag / small enum); even code => 4-byte value (a float parameter
or a djb2-xor NAME-HASH, see foithash.py). Slot semantics by code (measured):

    code  1,9,17,25,65,129,145  u8    flags / small indices
    code  0                     mixed the generic value payload (float or int)
    code  32,34,40,96,160,176   float numeric parameters (position/scale/vel)
    code  36 (0x24)             NAMED REFERENCE — value is a name-hash:
                                a child entity to SPAWN (Cossack_Chair,
                                PeacockLv3Bomb, FortuneHead) or a state/anim
                                to reference (s.HK_Landing, Wallbounce_Fly).

So *effect/spawn generation* = a code-36 slot naming the target entity, with
sibling float slots giving its offset/scale. This tool surfaces those code-36
named references per state so you can see (and, by editing the attr blob +
foithash, retarget) what each move spawns or points at. Read-only.

Usage:
    foitfx.py refs   <char.foit>          # every code-36 named reference, by state
    foitfx.py spawns <char.foit>          # only refs that resolve to a child entity
    foitfx.py codes  <char.foit>          # slot-code histogram for this character
"""
import struct
import sys

import foitc
import foithash

_MASK = 0xFFFFFFFF


class _R:
    def __init__(self, d): self.d = d; self.p = 0
    def u8(self): v = self.d[self.p]; self.p += 1; return v
    def u16(self): v = struct.unpack_from("<H", self.d, self.p)[0]; self.p += 2; return v
    def u32(self): v = struct.unpack_from("<I", self.d, self.p)[0]; self.p += 4; return v
    def rd(self, n): v = self.d[self.p:self.p + n]; self.p += n; return v


def _slots_48c5a0(s, out):
    while True:
        a, b, c, fl = s.u8(), s.u8(), s.u8(), s.u8(); s.u8()
        for code in (a, b, c):
            w = 1 if code & 1 else 4
            out.append((code, s.rd(w)))
        if not fl & 2:
            return


def _walk_4849b0(s, out):
    s.rd(27); fb = s.u8(); s.u8()
    for bit in (1, 2, 4, 8):
        if fb & bit:
            _slots_48c5a0(s, out)
    if fb & 0x10:
        s.u16()


def _walk_48c3f0(s, out):
    while True:
        s.u16(); s.u32(); s.u32(); fl = s.u8()
        if fl & 2:
            _slots_48c5a0(s, out)
        if s.u8() == 0:
            return


def _walk_46db40(s, out):
    s.u16(); s.u16(); cnt = s.u16(); fl = s.u8()

    def c580():
        s.rd(3); s.u16(); f2 = s.u8()
        if f2 & 2:
            _slots_48c5a0(s, out)
        s.rd(15)
    if fl & 2:
        c580()
    for _ in range(cnt):
        c580()


def _walk_44d1b0(s, out):
    while True:
        b1 = s.u8(); s.u8(); b3 = s.u8()
        if b3 & 0x80:
            _slots_48c5a0(s, out)
        if b1 & 1:
            s.u16()
        if b3 & 0x40:
            s.u8()
        ff = s.u8()
        if ff:
            if ff & 1:
                _walk_4849b0(s, out)
            if ff & 2:
                _walk_48c3f0(s, out)
            if ff & 4:
                n = s.u8(); s.rd(4 * n)
        if s.u8() == 0:
            return
        _walk_46db40(s, out)


def cel_slots(attr_hex):
    """All (code, value_bytes) property slots in one cel's attribute blob."""
    out = []
    try:
        _walk_44d1b0(_R(bytes.fromhex(attr_hex)), out)
    except Exception:
        pass
    return out


def _entities(doc):
    ents = {}

    def collect(r):
        if r["name"]:
            ents[foithash.name_hash(r["name"])] = r["name"]
        for c in r["children"]:
            collect(c)
    collect(doc["root"])
    return ents


def _iter_named_refs(doc):
    """Yield (record_name, state_label, ref_name_or_hash, is_child_entity)."""
    ents = _entities(doc)
    # also let states of this file name their own hashes (labels are local names)
    local = dict(ents)
    for r in [doc["root"], *_all_children(doc["root"])]:
        for lbl in r["labels"]:
            local.setdefault(foithash.name_hash(lbl), lbl)

    def walk(r):
        for fr, lbl in zip(r["frames"], r["labels"]):
            for cel in fr["cels"]:
                for code, vb in cel_slots(cel["attr"]):
                    if code == 36 and len(vb) == 4:
                        v = struct.unpack("<I", vb)[0] & _MASK
                        name = foithash.hash_name(v) or local.get(v)
                        yield (r["name"], lbl, name or f"{v:#010x}", v in ents)
        for c in r["children"]:
            walk(c)
    yield from walk(doc["root"])


def _all_children(rec):
    for c in rec["children"]:
        yield c
        yield from _all_children(c)


def cmd_refs(path, spawns_only=False):
    doc = foitc.decompile(open(path, "rb").read())
    n = 0
    for rec, lbl, ref, is_ent in _iter_named_refs(doc):
        if spawns_only and not is_ent:
            continue
        tag = " [SPAWN entity]" if is_ent else ""
        loc = f"{rec}/{lbl}" if rec else lbl
        print(f"  {loc:44s} -> {ref}{tag}")
        n += 1
    print(f"\n{n} code-36 named reference(s)"
          + (" resolving to a child entity" if spawns_only else ""))


def cmd_codes(path):
    from collections import Counter
    doc = foitc.decompile(open(path, "rb").read())
    hist = Counter()

    def walk(r):
        for fr in r["frames"]:
            for cel in fr["cels"]:
                for code, _ in cel_slots(cel["attr"]):
                    hist[code] += 1
        for c in r["children"]:
            walk(c)
    walk(doc["root"])
    for code, cnt in hist.most_common():
        kind = "u8/flag" if code & 1 else "float/hash(4B)"
        print(f"  code {code:3d} ({code:#04x}) {kind:16s} {cnt}")


def main():
    a = sys.argv[1:]
    if len(a) != 2:
        print(__doc__); return 2
    cmd, path = a
    if cmd == "refs":
        cmd_refs(path)
    elif cmd == "spawns":
        cmd_refs(path, spawns_only=True)
    elif cmd == "codes":
        cmd_codes(path)
    else:
        print(__doc__); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
