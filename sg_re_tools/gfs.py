#!/usr/bin/env python3
"""Skullgirls .gfs (Reverge Package File) reader/extractor.

Independent Python implementation of the Reverge Package File container. The
.gfs format was originally reverse-engineered and documented by the SkullMod
project (the canonical open-source Skullgirls .gfs pack/unpack tool); this
reader implements that format from scratch — no SkullMod code is used — and is
verified byte-exact against the shipped archives. Companion packer: gfspack.py.
See README.md "Credits" for full attribution.

Format (all integers big-endian), verified against data01/ui.gfs:
  u32  data_offset            absolute offset where file data begins
  u64  magic_len (=20)        + b"Reverge Package File"
  u64  version_len (=3)       + b"1.1"
  u64  file_count
  file_count records of:
      u64  path_len + path bytes (utf-8, forward slashes)
      u64  file_size
      u32  alignment
  File data is stored sequentially from data_offset; each file's start is
  aligned up to its alignment value.

Usage:
  gfs.py list <archive.gfs> [glob]
  gfs.py extract <archive.gfs> <outdir> [glob]
"""
import fnmatch
import signal
import struct
import sys

signal.signal(signal.SIGPIPE, signal.SIG_DFL)
from pathlib import Path

MAGIC = b"Reverge Package File"


def read_entries(f):
    header = f.read(4)
    (data_offset,) = struct.unpack(">I", header)
    (magic_len,) = struct.unpack(">Q", f.read(8))
    magic = f.read(magic_len)
    if magic != MAGIC:
        raise ValueError(f"not a GFS archive (magic={magic!r})")
    (ver_len,) = struct.unpack(">Q", f.read(8))
    f.read(ver_len)
    (count,) = struct.unpack(">Q", f.read(8))

    entries = []
    offset = data_offset
    for _ in range(count):
        (path_len,) = struct.unpack(">Q", f.read(8))
        path = f.read(path_len).decode("utf-8")
        size, align = struct.unpack(">QI", f.read(12))
        if align and offset % align:
            offset += align - offset % align
        entries.append((path, offset, size))
        offset += size
    return entries


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    cmd, archive = sys.argv[1], sys.argv[2]
    with open(archive, "rb") as f:
        entries = read_entries(f)

        if cmd == "list":
            pattern = sys.argv[3] if len(sys.argv) > 3 else "*"
            for path, _, size in entries:
                if fnmatch.fnmatch(path, pattern):
                    print(f"{size:>12}  {path}")
            return 0

        if cmd == "extract":
            outdir = Path(sys.argv[3])
            pattern = sys.argv[4] if len(sys.argv) > 4 else "*"
            n = 0
            for path, offset, size in entries:
                if not fnmatch.fnmatch(path, pattern):
                    continue
                dest = outdir / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                f.seek(offset)
                dest.write_bytes(f.read(size))
                n += 1
            print(f"extracted {n} files to {outdir}")
            return 0

    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
