#!/usr/bin/env python3
"""gbsc.py — decode/encode Skullgirls `.gbs` (Reverge "Guilded Binary Spec").

`.gbs` files are compiled GUI layouts (e.g. `ui/Win/Charselect.gbs`, the
character-select screen). Layout:

  header      0x38 bytes: magic 'CSGG', file_size@0x04, version float@0x08,
              type-count fields, and a 4-entry section offset table @0x28..0x34.
  region 0    [0x38 .. sec0):  font chunks (TNFG) — opaque glyph atlases.
  region 1    [sec0 .. sec1):  string / asset-path table — opaque.
  region 2    [sec1 .. sec2):  data table — opaque.
  region 3    [sec2 .. sec3):  the element TREE (this is the editable part).
  trailer     [sec3 .. EOF):   small tail chunk — opaque.

The element tree is a recursive structure identical in spirit to `.foit`:

  node = tag(4) + span(u32) + id(u32) + name(NUL-terminated) + fields + children

`span` is the node's **total byte size including all descendants** (so a leaf's
span == its own size; a container's span covers its subtree). We keep every
node's header+fields as an opaque `prefix` blob (bytes from the node start up to
its first child) plus a list of child nodes; re-encoding recomputes each span
and the header's section offsets + file_size, so an unmodified file round-trips
byte-exact.

Usage:
  gbsc.py verify   <file.gbs>                 # round-trip byte-exact check
  gbsc.py tree     <file.gbs> [--depth N]     # print the element tree
  gbsc.py strings  <file.gbs> [substr]        # region-1 asset paths
"""
import re
import struct
import sys

MAGIC = b"CSGG"
HDR = 0x38
_TAG = re.compile(rb'[A-Z][A-Z0-9]{2}[A-Z0-9]')


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _istag(b, o):
    return bool(_TAG.match(b[o:o + 4])) and 65 <= b[o + 3] <= 90 or (
        _TAG.match(b[o:o + 4]) and b[o + 3] in (0x47,))  # ...G


def is_tag(b, o):
    """A 4-byte element tag: 3 upper-alpha/digit then 'G' (reversed 4CC)."""
    m = b[o:o + 4]
    return len(m) == 4 and m[3] == 0x47 and all(
        48 <= c <= 90 for c in m[:3])


class Node:
    __slots__ = ("prefix", "children")

    def __init__(self, prefix, children):
        self.prefix = prefix        # bytes: tag+span+id+name+fields (pre-children)
        self.children = children    # list[Node]

    @property
    def tag(self):
        return self.prefix[:4].decode("latin1")

    @property
    def id(self):
        return _u32(self.prefix, 8)

    @property
    def name(self):
        e = self.prefix.index(0, 12)
        return self.prefix[12:e].decode("latin1", "replace")

    def span(self):
        return len(self.prefix) + sum(c.span() for c in self.children)

    def encode(self):
        body = self.prefix + b"".join(c.encode() for c in self.children)
        # patch span (u32 @ +4) to the recomputed total
        return body[:4] + struct.pack("<I", len(body)) + body[8:]


def _first_child(b, o, span):
    """Offset of this node's first child tag, or None if it's a leaf.

    Children tile the tail of the node exactly, so the first child is the
    earliest tag position P (after the name) such that every node from P to the
    node end has a valid span that lands exactly on the node end."""
    end = o + span
    name_end = b.index(0, o + 12)
    for p in range(name_end, end - 8):
        if not is_tag(b, p):
            continue
        s = _u32(b, p + 4)
        if s < 0x10 or p + s > end:
            continue
        # walk siblings from p; must land exactly on end
        q = p
        ok = True
        while q < end:
            if not is_tag(b, q):
                ok = False
                break
            qs = _u32(b, q + 4)
            if qs < 0x10 or q + qs > end:
                ok = False
                break
            q += qs
        if ok and q == end:
            return p
    return None


def _parse_node(b, o):
    span = _u32(b, o + 4)
    fc = _first_child(b, o, span)
    if fc is None:
        return Node(b[o:o + span], [])
    children = []
    q = fc
    end = o + span
    while q < end:
        c = _parse_node(b, q)
        children.append(c)
        q += c.span()
    return Node(b[o:fc], children)


FOOTER_LEN = 4          # trailing magic 0x12344321


def decode(data):
    if data[:4] != MAGIC:
        raise ValueError("not a CSGG/.gbs file")
    secs = [_u32(data, 0x28), _u32(data, 0x2c), _u32(data, 0x30), _u32(data, 0x34)]
    # sec0/1/2 are region starts (fonts|strings|data|tree). sec3 (@0x34) is NOT
    # the tree end — it points to a `TLBL` trailer chunk that lives inside the
    # last tree node. The tree runs [sec2, EOF-footer); a 4-byte magic ends it.
    tree_end = len(data) - FOOTER_LEN
    doc = {
        "header": bytearray(data[:HDR]),
        "region0": data[HDR:secs[0]],                 # fonts (opaque)
        "region1": bytearray(data[secs[0]:secs[1]]),  # string table (editable)
        "region2": data[secs[1]:secs[2]],             # data (opaque)
        "footer": data[tree_end:],                    # end magic
        "sec3_rel": secs[3] - secs[2],                # TLBL offset within tree
        "tree_pad": b"",
        "roots": [],
    }
    o = secs[2]
    start = o
    while o < tree_end and data[o] == 0:
        o += 1
    doc["tree_pad"] = data[start:o]
    while o < tree_end:
        if not is_tag(data, o):
            break
        n = _parse_node(data, o)
        doc["roots"].append(n)
        o += n.span()
    doc["tree_tail"] = data[o:tree_end]     # bytes after last root (usually 0)
    return doc


def encode(doc):
    tree = doc["tree_pad"] + b"".join(r.encode() for r in doc["roots"]) \
        + doc.get("tree_tail", b"")
    sec0 = HDR + len(doc["region0"])
    sec1 = sec0 + len(doc["region1"])
    sec2 = sec1 + len(doc["region2"])
    sec3 = sec2 + doc["sec3_rel"]           # keep TLBL pointer relative to tree
    total = sec2 + len(tree) + len(doc["footer"])
    hdr = bytearray(doc["header"])
    struct.pack_into("<I", hdr, 0x04, total)
    struct.pack_into("<I", hdr, 0x28, sec0)
    struct.pack_into("<I", hdr, 0x2c, sec1)
    struct.pack_into("<I", hdr, 0x30, sec2)
    struct.pack_into("<I", hdr, 0x34, sec3)
    return (bytes(hdr) + doc["region0"] + bytes(doc["region1"])
            + doc["region2"] + tree + doc["footer"])


# ── cloning ──────────────────────────────────────────────────────────────────

def _name_off(prefix):
    """Offset of the node's name: right after span (+8) unless there's an
    id/link word there, in which case +12. Names are printable ASCII."""
    if 0x20 <= prefix[8] < 0x7f:
        return 8
    return 12


def node_name(n):
    off = _name_off(n.prefix)
    e = n.prefix.index(0, off)
    return n.prefix[off:e].decode("latin1", "replace")


def _rename_prefix(prefix, src, dst):
    """Rename the src token to dst inside a node's fixed-size name area,
    keeping the node's total byte length unchanged (trim/pad the padding NULs
    that follow the name). Returns a new bytes, or None if src not in name."""
    off = _name_off(prefix)
    e = prefix.index(0, off)
    old = prefix[off:e]
    if src.encode() not in old:
        return None
    new = old.replace(src.encode(), dst.encode())
    delta = len(new) - len(old)
    head, tail = prefix[:off], prefix[e:]        # tail = NUL + padding + fields
    if delta > 0:                                # trim `delta` padding NULs
        k = 0
        while k < delta and tail[k:k + 1] == b"\0":
            k += 1
        if k < delta:
            raise ValueError(f"no room to rename {old!r}->{new!r}")
        tail = tail[delta:]
    elif delta < 0:                              # add NULs back
        tail = b"\0" * (-delta) + tail
    return head + new + tail


def _clone_node(n, src, dst):
    """Deep-copy a node subtree, renaming src->dst in every node name."""
    pref = _rename_prefix(n.prefix, src, dst)
    if pref is None:
        pref = bytes(n.prefix)
    return Node(pref, [_clone_node(c, src, dst) for c in n.children])


def _clone_children(node, src, dst):
    """Insert a renamed clone after each direct child whose name holds src.
    Recurses so nodes at any depth are covered. Returns count cloned."""
    count = 0
    newkids = []
    for c in node.children:
        newkids.append(c)
        if src in node_name(c):
            newkids.append(_clone_node(c, src, dst))
            count += 1
        else:
            count += _clone_children(c, src, dst)
    node.children = newkids
    return count


def _clone_strings(region, src, dst):
    """Append a renamed duplicate of every NUL-terminated string that contains
    `src`. The block is byte data addressed by index/offset elsewhere; appending
    leaves existing entries put. Returns (new_region, count)."""
    out = bytearray(region)
    added = 0
    for m in re.finditer(rb'[\x20-\x7e]{3,}', bytes(region)):
        s = m.group()
        if src.encode() in s:
            # only whole path strings (NUL-terminated in place)
            end = m.end()
            if end < len(region) and region[end] == 0:
                out += s.replace(src.encode(), dst.encode()) + b"\0"
                added += 1
    return bytes(out), added


def clone_char(doc, src, dst):
    """Clone every per-character element of `src` under `dst`."""
    nodes = sum(_clone_children(r, src, dst) for r in doc["roots"])
    doc["region1"], s1 = _clone_strings(doc["region1"], src, dst)
    doc["region2"], s2 = _clone_strings(doc["region2"], src, dst)
    return {"nodes": nodes, "region1_strings": s1, "region2_strings": s2}


# ── CLI ──────────────────────────────────────────────────────────────────────

def _iter(nodes, depth=0):
    for n in nodes:
        yield depth, n
        yield from _iter(n.children, depth + 1)


def main():
    a = sys.argv[1:]
    if len(a) < 2:
        print(__doc__)
        return 2
    cmd, path = a[0], a[1]
    data = open(path, "rb").read()
    doc = decode(data)
    if cmd == "verify":
        out = encode(doc)
        ok = out == data
        nodes = sum(1 for _ in _iter(doc["roots"]))
        print(f"{path}: {len(doc['roots'])} roots, {nodes} nodes, "
              f"region0={len(doc['region0'])} region1={len(doc['region1'])} "
              f"region2={len(doc['region2'])}")
        print("ROUND-TRIP:", "BYTE-EXACT ✓" if ok else "MISMATCH ✗")
        if not ok:
            for i in range(min(len(out), len(data))):
                if out[i] != data[i]:
                    print(f"  first diff @0x{i:x}: {data[i]:02x} -> {out[i]:02x}")
                    break
            print(f"  len {len(data)} -> {len(out)}")
        return 0 if ok else 1
    if cmd == "tree":
        depth_lim = int(a[a.index("--depth") + 1]) if "--depth" in a else 4
        for depth, n in _iter(doc["roots"]):
            if depth <= depth_lim:
                print("  " * depth + f"{n.tag} span={n.span():#x} "
                      f"id={n.id:#x} {n.name!r}")
        return 0
    if cmd == "strings":
        sub = a[2] if len(a) > 2 else ""
        r1 = bytes(doc["region1"])
        for m in re.finditer(rb'[\x20-\x7e]{4,}', r1):
            s = m.group().decode("latin1")
            if sub in s:
                print(f"  +0x{m.start():06x}  {s}")
        return 0
    if cmd == "clone":
        # clone <file.gbs> <src> <dst> <out.gbs>
        src, dst, out = a[2], a[3], a[4]
        stats = clone_char(doc, src, dst)
        print(f"cloned {src} -> {dst}: {stats}")
        blob = encode(doc)
        open(out, "wb").write(blob)
        # sanity: re-decode
        doc2 = decode(blob)
        got = [node_name(n) for r in doc2["roots"] for n in _iter_nodes(r)
               if dst in node_name(n)]
        print(f"wrote {out} ({len(blob)} bytes); {len(got)} {dst!r} nodes present")
        return 0
    print(__doc__)
    return 2


def _iter_nodes(n):
    yield n
    for c in n.children:
        yield from _iter_nodes(c)


if __name__ == "__main__":
    sys.exit(main())
