#!/usr/bin/env python3
"""salpatch.py — let Skullgirls load an edited permission file (Salmon/*.sal).

Character availability on the select screen is gated by a "PermissionMgr":
`Salmon/FULL_MODE.sal` is a plain-text list of available character names (plus
per-DLC `.sal` files). The DLC-lock ("DownloadContentAvailable" — the coin shows
"Download Content Available!" and can't be picked) fires when a character's foit
root name isn't in that list. Custom characters aren't listed → locked.

The fix is data: add the custom names to `FULL_MODE.sal`. But the loader
verifies the file's crypto signature (`FUN_0045b4e0`) and refuses an edited file.
This tool flips the one branch that acts on that result — `JNZ` (0x75) → `JMP`
(0xEB) right after the signature call in the permission-file loader
(`FUN_0045c0c0`) — so an edited `.sal` loads. It's contained to permission files;
it does NOT touch the `.gfs` signature path. Located by a unique byte pattern
(works stock or already-patched), with a .bak backup.

After patching, add your custom character names (matching each foit's root name,
e.g. `Foolia`) to `Salmon/FULL_MODE.sal`.

Usage:
  salpatch.py status <SkullGirls.exe>
  salpatch.py apply  <SkullGirls.exe>
  salpatch.py revert <SkullGirls.exe>
"""
import os
import sys

# CALL FUN_0045b4e0 ; TEST AL,AL ; J?? +0x1f   (the J?? byte is what we flip)
PREFIX = bytes.fromhex("e8eef3ffff84c0")     # ...CALL rel32; TEST AL,AL
JNZ, JMP = 0x75, 0xEB


def _locate(b):
    i = b.find(PREFIX)
    if i < 0:
        raise SystemExit("! signature-check pattern not found — wrong exe/build?")
    if b.find(PREFIX, i + 1) >= 0:
        raise SystemExit("! pattern not unique — aborting")
    off = i + len(PREFIX)                     # the J?? opcode byte
    if b[off] not in (JNZ, JMP):
        raise SystemExit(f"! unexpected opcode 0x{b[off]:02X} @0x{off:X} — aborting")
    return off


def status(path):
    b = open(path, "rb").read()
    off = _locate(b)
    state = "STOCK (signature enforced)" if b[off] == JNZ else "PATCHED (signature bypassed)"
    print(f"{path}")
    print(f"  permission-file sig branch @0x{off:X}: 0x{b[off]:02X} -> {state}")
    print(f"  backup: {'present' if os.path.exists(path + '.salbak') else 'none'}")
    return off


def apply(path):
    b = bytearray(open(path, "rb").read())
    off = _locate(b)
    if b[off] == JMP:
        print("  already patched — no change")
        return
    bak = path + ".salbak"
    if not os.path.exists(bak):
        open(bak, "wb").write(b)
        print(f"  backup -> {bak}")
    b[off] = JMP
    open(path, "wb").write(b)
    print(f"  patched @0x{off:X}: JNZ(0x75) -> JMP(0xEB) — edited .sal will now load")


def revert(path):
    bak = path + ".salbak"
    if os.path.exists(bak):
        open(path, "wb").write(open(bak, "rb").read())
        print(f"  restored from {bak}")
        return
    b = bytearray(open(path, "rb").read())
    off = _locate(b)
    b[off] = JNZ
    open(path, "wb").write(b)
    print("  reset signature-check branch to stock (0x75)")


def main():
    a = sys.argv[1:]
    if len(a) < 2:
        print(__doc__)
        return 2
    cmd, path = a[0], a[1]
    if not os.path.exists(path):
        raise SystemExit(f"! no such file: {path}")
    {"status": status, "apply": apply, "revert": revert}.get(
        cmd, lambda p: print(__doc__))(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
