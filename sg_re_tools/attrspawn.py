"""Parse/edit the 48c3f0 spawn lists inside a foitc cel `attr` hex blob.

Mirrors foitc.py's walk_44d1b0 / walk_48c3f0 / walk_48c5a0 walkers, but captures
spawn-list node spans so they can be read and rewritten.

Spawn node: [u16 index][u32 X][u32 Y][u8 fl] (fl&2 -> 48c5a0 chain) [u8 cont]

The 48c5a0 chain attached to a spawn node is NOT a condition — it is an
INITIALIZER PROGRAM applied to the freshly spawned entity (FUN_0049b360 passes
it into FUN_0049af60, which runs it via FUN_00492250 -> FUN_0048cb80 on the new
actor). Each c5a0 node is one statement of a tiny expression VM:

    [u8 codeA][u8 codeB][u8 codeC][u8 fl][u8 OP] [valA][valB][valC]
        =>  slotC  <-  OP(slotA, slotB)          (fl&2 -> another node follows)

Slot codes (operand resolver FUN_0048c850): 0 = literal float; 1/9 = entity
VARIABLE index (u8; float at entity+var*4 — the 177-float config block, so
var57 = spawn-anchor mode, var164/165 = X/Y scale, etc.); &0x20 = property
flag; &2 = global. Ops (FUN_0048cb80): 1 :=A, 2 A+B, 3 A-B, 4 A*B, 5 A/B,
0xb max, 0xc min, 0xe if B!=0 :=A, 0xf if B==0 :=A, 0x23 A==B, 0x24 A!=B,
0x25 A<B, 0x73 lerp. Same VM runs per-cel via the attr-node header chains.
"""
import struct

OPS = {1: ":=A", 2: "A+B", 3: "A-B", 4: "A*B", 5: "A/B", 7: "int(A)",
       0xb: "max", 0xc: "min", 0xe: "if B!=0 :=A", 0xf: "if B==0 :=A",
       0x23: "A==B", 0x24: "A!=B", 0x25: "A<B", 0x73: "lerp"}


class S:
    def __init__(self, b):
        self.b = b
        self.pos = 0

    def u8(self):
        v = self.b[self.pos]; self.pos += 1; return v

    def u16(self):
        v = struct.unpack_from("<H", self.b, self.pos)[0]; self.pos += 2; return v

    def u32(self):
        v = struct.unpack_from("<I", self.b, self.pos)[0]; self.pos += 4; return v

    def read(self, n):
        v = self.b[self.pos:self.pos+n]; self.pos += n; return v


def walk_48c5a0(s, out=None):
    nodes = []
    while True:
        st = s.pos
        a = s.u8(); b = s.u8(); c = s.u8()
        fl = s.u8()
        op = s.u8()
        va = s.read(1 if a & 1 else 4)
        vb = s.read(1 if b & 1 else 4)
        vc = s.read(1 if c & 1 else 4)
        nodes.append(dict(at=st, a=a, b=b, c=c, fl=fl, op=op,
                          va=va.hex(), vb=vb.hex(), vc=vc.hex()))
        if not (fl & 2):
            if out is not None:
                out.extend(nodes)
            return nodes


def walk_46c580(s):
    s.read(3); s.u16()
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
    fb = s.u8(); s.u8()
    for bit in (1, 2, 4, 8):
        if fb & bit:
            walk_48c5a0(s)
    if fb & 0x10:
        s.u16()


def walk_48c3f0(s):
    """Returns list of spawn nodes with byte spans."""
    nodes = []
    while True:
        st = s.pos
        idx = s.u16(); X = s.u32(); Y = s.u32()
        fl = s.u8()
        cond = []
        if fl & 2:
            walk_48c5a0(s, cond)
        cont_at = s.pos
        cont = s.u8()
        nodes.append(dict(start=st, end=s.pos, idx=idx, idx_at=st,
                          X=X, Y=Y, fl=fl, cond=cond, cont_at=cont_at, cont=cont))
        if cont == 0:
            return nodes


def parse_attr(blob_hex):
    """Walk a cel attr blob; return {'spawn_lists': [...]} with node spans."""
    b = bytes.fromhex(blob_hex)
    s = S(b)
    spawn_lists = []
    while True:
        b1 = s.u8(); s.u8(); b3 = s.u8()
        if b3 & 0x80:
            walk_48c5a0(s)
        if b1 & 1:
            s.u16()
        if b3 & 0x40:
            s.u8()
        f = s.u8()
        if f:
            if f & 1:
                walk_4849b0(s)
            if f & 2:
                at = s.pos
                spawn_lists.append(dict(at=at, nodes=walk_48c3f0(s)))
            if f & 4:
                n = s.u8()
                s.read(4 * n)
        if s.u8() == 0:
            assert s.pos == len(b), (s.pos, len(b))
            return spawn_lists
        walk_46db40(s)


def set_spawn_index(blob_hex, list_i, node_i, new_idx):
    """Rewrite one spawn node's u16 child index; returns new hex blob."""
    b = bytearray(bytes.fromhex(blob_hex))
    lists = parse_attr(blob_hex)
    n = lists[list_i]["nodes"][node_i]
    struct.pack_into("<H", b, n["idx_at"], new_idx)
    return bytes(b).hex()


def set_spawn_xy(blob_hex, list_i, node_i, X=None, Y=None):
    b = bytearray(bytes.fromhex(blob_hex))
    lists = parse_attr(blob_hex)
    n = lists[list_i]["nodes"][node_i]
    if X is not None:
        struct.pack_into("<I", b, n["idx_at"] + 2, X & 0xFFFFFFFF)
    if Y is not None:
        struct.pack_into("<I", b, n["idx_at"] + 6, Y & 0xFFFFFFFF)
    return bytes(b).hex()


def fmt_slot(code, vhex):
    if code & 1:
        return f"var{int(vhex,16)}" + ("" if code == 1 else f"(c{code})")
    f = struct.unpack("<f", bytes.fromhex(vhex))[0]
    if code == 0:
        return f"{f:g}"
    if code & 0x20 and code != 0x24:
        return f"flag{int(f)}"
    return f"[{code}]{f:g}"


def fmt_cond(cond):
    """Render a c5a0 chain as `dest <= OP(A, B)` statements."""
    out = []
    for c in cond:
        out.append(f"{fmt_slot(c['c'], c['vc'])} <= "
                   f"{OPS.get(c['op'], hex(c['op']))}"
                   f"({fmt_slot(c['a'], c['va'])}, {fmt_slot(c['b'], c['vb'])})")
    return " ; ".join(out)


def iter_chains(blob_hex):
    """Yield every 48c5a0 chain in a cel attr blob as (tag, nodes) —
    attr-node header chains ('nN.hdr') and 4849b0 on-hit/on-block handler
    chains ('nN.hitA'..'hitD'). Node dicts carry absolute byte offsets (`at`)
    for in-place patching."""
    b = bytes.fromhex(blob_hex)
    s = S(b)
    ni = 0
    out = []
    while True:
        b1 = s.u8(); s.u8(); b3 = s.u8()
        if b3 & 0x80:
            out.append((f"n{ni}.hdr", walk_48c5a0(s)))
        if b1 & 1:
            s.u16()
        if b3 & 0x40:
            s.u8()
        f = s.u8()
        if f:
            if f & 1:
                s.read(27)
                fb = s.u8(); s.u8()
                for bit, nm in ((1, "A"), (2, "B"), (4, "C"), (8, "D")):
                    if fb & bit:
                        out.append((f"n{ni}.hit{nm}", walk_48c5a0(s)))
                if fb & 0x10:
                    s.u16()
            if f & 2:
                walk_48c3f0(s)
            if f & 4:
                n = s.u8()
                s.read(4 * n)
        if s.u8() == 0:
            return out
        walk_46db40(s)
        ni += 1


def cond_bytes(blob_hex, list_i, node_i):
    """Raw initializer-chain bytes of one spawn node (empty if fl&2 unset)."""
    b = bytes.fromhex(blob_hex)
    n = parse_attr(blob_hex)[list_i]["nodes"][node_i]
    return b[n["start"] + 11:n["cont_at"]]


def dump(blob_hex, label=""):
    lists = parse_attr(blob_hex)
    for li, sl in enumerate(lists):
        print(f"  {label} spawn-list[{li}] @0x{sl['at']:x}:")
        for ni, n in enumerate(sl["nodes"]):
            X = n["X"] if n["X"] < 0x80000000 else n["X"] - (1 << 32)
            Y = n["Y"] if n["Y"] < 0x80000000 else n["Y"] - (1 << 32)
            print(f"    node[{ni}] idx={n['idx']} X={X} Y={Y} fl={n['fl']}"
                  + (f"  cond[{fmt_cond(n['cond'])}]" if n["cond"] else ""))
    return lists
