#!/usr/bin/env python3
"""arenapatch.py — resize Skullgirls' point-char / character-select sprite arena.

The character-select screen loads every roster character's select mini-sprite
into a single fixed buffer (the in-match "point char sprites / temp storage"
arena, `VirtualAlloc`'d once in FUN_005a5360). It ships at 16 MiB, of which the
20-character roster already uses ~14.6 MiB — leaving only ~1.4 MiB for custom
characters. That's the one hard ceiling on roster growth (everything else in the
character pipeline is data-driven). See sg_re_tools/ROSTER_SCALING.md.

This tool enlarges that buffer by rewriting the hardcoded size constant
(0x1001000 = 16 MiB + one 4 KB page) at the three instructions that reference it,
plus the two cosmetic debug-log bytes. It locates them by unique byte patterns
(not fixed offsets), so it also works on an already-patched exe, and validates
that all sites agree before touching anything. A .bak backup is written on apply.

The size constant always has the form (MiB << 20) | 0x1000.

Usage:
  arenapatch.py status <SkullGirls.exe>
  arenapatch.py apply  <SkullGirls.exe> [MiB]     # default 64
  arenapatch.py revert <SkullGirls.exe>           # from .bak, else reset to 16
"""
import os
import struct
import sys

PAGE = 0x1000                        # the "+ 4 KB" that rides with every value


def arena_form(v):
    """True if v looks like a valid arena size: (MiB << 20) | 0x1000."""
    return (v & 0xFFFFF) == PAGE and 1 <= (v >> 20) <= 4096


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _find_all(b, needle):
    out, i = [], b.find(needle)
    while i >= 0:
        out.append(i)
        i = b.find(needle, i + 1)
    return out


def _find_unique(b, needle, what):
    hits = _find_all(b, needle)
    if not hits:
        raise SystemExit(f"! could not locate {what} "
                         f"(pattern {needle.hex()}) — wrong exe/build?")
    if len(hits) > 1:
        raise SystemExit(f"! {what} pattern is not unique ({len(hits)} hits) "
                         f"— aborting")
    return hits[0]


def locate(b):
    """Return the file offsets of the size immediates. Every site is keyed off
    the value read at the VirtualAlloc site, so the full patterns stay unique
    whether the exe is stock or already patched."""
    # 1) VirtualAlloc dwSize: MOV EAX,[0x7331a0] ; PUSH imm32.  The MOV alone can
    #    repeat, so pick the occurrence followed by PUSH <arena-form imm>.
    size_off = None
    for i in _find_all(b, b"\xA1\xA0\x31\x73\x00"):
        if b[i + 5] == 0x68 and arena_form(_u32(b, i + 6)):
            if size_off is not None:
                raise SystemExit("! multiple VirtualAlloc-size candidates — aborting")
            size_off = i + 6
    if size_off is None:
        raise SystemExit("! could not locate VirtualAlloc size — wrong exe/build?")
    val = _u32(b, size_off)
    vb = struct.pack("<I", val)

    # 2-3) critical sites — unique once the known value is appended
    cap_off = _find_unique(b, b"\xC7\x87\x28\x06\x00\x00" + vb, "capacity store") + 6
    end_off = _find_unique(b, b"\x8D\x88" + vb, "end-pointer LEA") + 2

    # 4) cosmetic debug-log: PUSH imm32 ; PUSH <MiB>  (68 <val> 6A <mb>).
    #    Best-effort — skip (don't abort) if it can't be pinned uniquely.
    log_off = mb_off = None
    log_hits = _find_all(b, b"\x68" + vb + b"\x6A" + bytes([val >> 20]))
    if len(log_hits) == 1:
        log_off, mb_off = log_hits[0] + 1, log_hits[0] + 6

    return {"size": size_off, "capacity": cap_off, "end": end_off,
            "log": log_off, "log_mb": mb_off, "value": val}


def status(path):
    b = open(path, "rb").read()
    s = locate(b)
    mib = s["value"] >> 20
    print(f"{path}")
    print(f"  arena size constant: 0x{s['value']:08X}  = {mib} MiB")
    print(f"  critical sites (immediate file offsets): "
          f"size@0x{s['size']:X} capacity@0x{s['capacity']:X} end@0x{s['end']:X}")
    print(f"  cosmetic log: " + (f"bytes@0x{s['log']:X} MiB@0x{s['log_mb']:X}"
                                 if s["log"] is not None else "not pinned (skipped)"))
    print(f"  state: {'STOCK (16 MiB)' if mib == 16 else f'PATCHED ({mib} MiB)'}")
    bak = path + ".bak"
    print(f"  backup: {'present ('+bak+')' if os.path.exists(bak) else 'none'}")
    return s


def _write_size(b, s, mib):
    nv = (mib << 20) | PAGE
    for off in (s["size"], s["capacity"], s["end"]):
        struct.pack_into("<I", b, off, nv)
    if s["log"] is not None:                 # cosmetic, only if pinned
        struct.pack_into("<I", b, s["log"], nv)
        b[s["log_mb"]] = mib
    return nv


def apply(path, mib):
    if not (16 <= mib <= 4096):
        raise SystemExit("! MiB must be between 16 and 4096")
    data = bytearray(open(path, "rb").read())
    s = locate(data)
    cur = s["value"] >> 20
    bak = path + ".bak"
    if not os.path.exists(bak):
        with open(bak, "wb") as f:
            f.write(data)
        print(f"  backup written -> {bak}")
    else:
        print(f"  backup already exists ({bak}) — left as-is")
    nv = _write_size(data, s, mib)
    open(path, "wb").write(data)
    print(f"  patched arena {cur} MiB -> {mib} MiB (0x{nv:08X}) at 4 sites")
    print("  done. (re-apply after any Steam update; back up saves too)")


def revert(path):
    bak = path + ".bak"
    if os.path.exists(bak):
        data = open(bak, "rb").read()
        open(path, "wb").write(data)
        print(f"  restored {path} from {bak}")
        return
    print("  no .bak found — resetting the size constant to stock 16 MiB")
    data = bytearray(open(path, "rb").read())
    s = locate(data)
    _write_size(data, s, 16)
    open(path, "wb").write(data)
    print("  reset to 16 MiB")


def main():
    a = sys.argv[1:]
    if len(a) < 2:
        print(__doc__)
        return 2
    cmd, path = a[0], a[1]
    if not os.path.exists(path):
        raise SystemExit(f"! no such file: {path}")
    if cmd == "status":
        status(path)
    elif cmd == "apply":
        apply(path, int(a[2]) if len(a) > 2 else 64)
    elif cmd == "revert":
        revert(path)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
