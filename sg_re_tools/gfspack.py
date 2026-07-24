#!/usr/bin/env python3
"""gfspack.py — repack a Skullgirls .gfs archive with replacement/added files.

Takes the ORIGINAL archive as the template (entry order, internal paths and
per-entry alignment are preserved exactly) and swaps in replacement content
from a directory tree that mirrors the internal paths. Entries without a
replacement are copied verbatim — so a repack with no replacements produces
a byte-identical archive.

Files present under <replace_dir> whose internal path is NOT already in the
archive are APPENDED as new entries (alignment 1). This is what enables the
"shadow" override route: the engine's asset resolver searches mounted
packages last-mounted-first, so a modified characters/<char>.foit added to
an unsigned package that mounts AFTER the signed characters-foits (e.g.
characters-win.gfs) is found first — no signature forge, no exe patch.

Usage:
    gfspack.py <original.gfs> <replace_dir> <out.gfs>

Example (replace, same package): put a modified characters/cerebella.foit
under <replace_dir> and repack characters-foits.gfs.
Example (shadow, add): put characters/cerebella.foit under <replace_dir> and
repack characters-win.gfs — the .foit is appended and shadows the signed one.
"""
import os
import struct
import sys

MAGIC = b"Reverge Package File"


def read_dir(f):
    (data_offset,) = struct.unpack(">I", f.read(4))
    (mlen,) = struct.unpack(">Q", f.read(8))
    if f.read(mlen) != MAGIC:
        raise ValueError("not a GFS archive")
    (vlen,) = struct.unpack(">Q", f.read(8))
    version = f.read(vlen)
    (count,) = struct.unpack(">Q", f.read(8))
    entries = []
    offset = data_offset
    for _ in range(count):
        (plen,) = struct.unpack(">Q", f.read(8))
        path = f.read(plen).decode("utf-8")
        size, align = struct.unpack(">QI", f.read(12))
        if align and offset % align:
            offset += align - offset % align
        entries.append([path, offset, size, align])
        offset += size
    return version, entries


def main():
    if len(sys.argv) != 4:
        print(__doc__)
        return 2
    orig_path, repl_dir, out_path = sys.argv[1:]
    f = open(orig_path, "rb")
    version, entries = read_dir(f)

    contents = []
    replaced = 0
    existing = set()
    for path, offset, size, align in entries:
        existing.add(path)
        rp = os.path.join(repl_dir, path)
        if os.path.isfile(rp):
            contents.append(open(rp, "rb").read())
            replaced += 1
        else:
            f.seek(offset)
            contents.append(f.read(size))

    # Append any replace_dir files whose internal path isn't already present.
    added = 0
    for root, _, files in os.walk(repl_dir):
        for fn in files:
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, repl_dir).replace(os.sep, "/")
            if rel in existing:
                continue
            data = open(full, "rb").read()
            entries.append([rel, None, len(data), 1])
            contents.append(data)
            existing.add(rel)
            added += 1

    # directory size is independent of content sizes (u64 sizes, fixed layout)
    dir_size = 4 + 8 + len(MAGIC) + 8 + len(version) + 8
    for path, _, _, _ in entries:
        dir_size += 8 + len(path.encode("utf-8")) + 12

    out = bytearray()
    out += struct.pack(">I", dir_size)
    out += struct.pack(">Q", len(MAGIC)) + MAGIC
    out += struct.pack(">Q", len(version)) + version
    out += struct.pack(">Q", len(entries))
    offset = dir_size
    for (path, _, _, align), data in zip(entries, contents):
        enc = path.encode("utf-8")
        out += struct.pack(">Q", len(enc)) + enc
        out += struct.pack(">QI", len(data), align)
        if align and offset % align:
            offset += align - offset % align
        offset += len(data)
    for (path, _, _, align), data in zip(entries, contents):
        if align and len(out) % align:
            out += bytes(align - len(out) % align)
        out += data

    with open(out_path, "wb") as o:
        o.write(out)
    print(f"packed {out_path}: {len(entries)} entries, {replaced} replaced, "
          f"{added} added, {len(out):,} bytes")


if __name__ == "__main__":
    sys.exit(main() or 0)
