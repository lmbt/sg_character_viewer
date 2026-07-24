#!/usr/bin/env python3
"""make_shader.py — build shader/char_ps.bin from your own Skullgirls install.

The viewer colours sprites by running the game's character pixel shader on the
CPU. That shader is the game's own `core/shaders/TiledSprite_fp.fx` (HLSL), which
the game compiles to Direct3D `ps_3_0` bytecode at load time. This script does
the same thing offline: it reads the .fx out of your install and compiles the
character pixel-shader entry with **d3dcompiler**, writing the result to
`shader/char_ps.bin`. No proprietary game file is redistributed — the shader is
built from the copy already on your disk.

Requirements: `d3dcompiler_47.dll` / `_43.dll` (ships with Windows and the
DirectX runtime), or `fxc.exe` from the Windows SDK on PATH. Windows only
(or Wine with the DLL present).

Usage:
    python make_shader.py --game-dir "C:\\...\\Steam\\steamapps\\common\\Skullgirls"
"""
import argparse
import ctypes
import os
import shutil
import struct
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from viewer_server import gfs_index, gfs_read          # noqa: E402
import sm3                                             # noqa: E402

FX_ENTRY = "core/shaders/TiledSprite_fp.fx"
# The character sprite shader lives in one of these entry functions (name varies
# only by sprite-size variant); the right one is auto-selected by signature.
CANDIDATE_ENTRIES = ["PaletteGradient", "PaletteGradientBigCharacters"]

# Signature of the validated shader (from the reference capture): the character
# shader samples all four textures (diffuse/palette/feature/chowder) and is
# ~534 instructions. A candidate whose compiled bytecode matches is the one.
REF_SAMPLERS = {0, 1, 2, 3}
REF_INSTR = 534


def _signature(bytecode):
    try:
        _, ins, _ = sm3.parse(bytecode)
    except Exception:
        return None
    samp = {i.srcs[-1].num for i in ins
            if i.op == "texld" and i.srcs and i.srcs[-1].rtype == 10}
    return samp, len(ins)


# ---- d3dcompiler backends ---------------------------------------------------
def _compile_dll(src, entry):
    """Compile via d3dcompiler_*.dll (ctypes). Returns bytecode or raises."""
    dll = None
    for name in ("d3dcompiler_47.dll", "d3dcompiler_43.dll"):
        try:
            dll = ctypes.WinDLL(name)
            break
        except OSError:
            continue
    if dll is None:
        raise RuntimeError("no d3dcompiler DLL")
    D3DCompile = dll.D3DCompile
    D3DCompile.restype = ctypes.c_long
    D3DCompile.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_char_p,
                           ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p,
                           ctypes.c_char_p, ctypes.c_uint, ctypes.c_uint,
                           ctypes.POINTER(ctypes.c_void_p),
                           ctypes.POINTER(ctypes.c_void_p)]
    code = ctypes.c_void_p()
    errs = ctypes.c_void_p()
    D3DCOMPILE_OPTIMIZATION_LEVEL3 = 1 << 15
    hr = D3DCompile(src, len(src), b"TiledSprite_fp.fx", None, None,
                    entry.encode(), b"ps_3_0", D3DCOMPILE_OPTIMIZATION_LEVEL3, 0,
                    ctypes.byref(code), ctypes.byref(errs))

    def blob_bytes(blob):
        vtbl = ctypes.cast(blob, ctypes.POINTER(ctypes.c_void_p))[0]
        fns = ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))
        get_ptr = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)(fns[3])
        get_size = ctypes.CFUNCTYPE(ctypes.c_size_t, ctypes.c_void_p)(fns[4])
        release = ctypes.CFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(fns[2])
        data = ctypes.string_at(get_ptr(blob), get_size(blob))
        release(blob)
        return data

    if hr < 0:
        msg = blob_bytes(errs).decode("latin1", "replace") if errs else f"hr={hr:#x}"
        raise RuntimeError(f"D3DCompile({entry}) failed: {msg}")
    return blob_bytes(code)


def _compile_fxc(src, entry):
    """Compile via fxc.exe on PATH. Returns bytecode or raises."""
    fxc = shutil.which("fxc") or shutil.which("fxc.exe")
    if not fxc:
        raise RuntimeError("fxc.exe not on PATH")
    with tempfile.TemporaryDirectory() as td:
        fx = os.path.join(td, "TiledSprite_fp.fx")
        out = os.path.join(td, "out.bin")
        open(fx, "wb").write(src)
        r = subprocess.run([fxc, "/T", "ps_3_0", "/E", entry, "/Fo", out, fx],
                           capture_output=True, text=True)
        if r.returncode != 0 or not os.path.isfile(out):
            raise RuntimeError(f"fxc({entry}) failed: {r.stderr.strip()}")
        return open(out, "rb").read()


def compile_entry(src, entry):
    last = None
    for backend in (_compile_dll, _compile_fxc):
        try:
            return backend(src, entry)
        except Exception as e:
            last = e
    raise RuntimeError(str(last))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game-dir", required=True,
                    help="Skullgirls install dir (containing data01/)")
    ap.add_argument("--entry", help="force a specific pixel-shader entry function")
    ap.add_argument("--out", default=os.path.join(_HERE, "shader", "char_ps.bin"))
    args = ap.parse_args()

    gamedir = args.game_dir
    if os.path.isdir(os.path.join(gamedir, "data01")):
        gamedir = os.path.join(gamedir, "data01")
    core = os.path.join(gamedir, "core.gfs")
    if not os.path.isfile(core):
        sys.exit(f"error: core.gfs not found under {gamedir}")

    print(f"reading {FX_ENTRY} from core.gfs …")
    idx = gfs_index(core)
    if FX_ENTRY not in idx:
        sys.exit(f"error: {FX_ENTRY} not present in core.gfs")
    src = gfs_read(core, *idx[FX_ENTRY])

    entries = [args.entry] if args.entry else CANDIDATE_ENTRIES
    matches = []
    for entry in entries:
        try:
            code = compile_entry(src, entry)
        except RuntimeError as e:
            print(f"  {entry}: {e}")
            continue
        sig = _signature(code)
        if sig is None:
            print(f"  {entry}: compiled but not parseable as ps_3_0")
            continue
        samp, ninstr = sig
        ok = samp == REF_SAMPLERS and abs(ninstr - REF_INSTR) <= REF_INSTR // 5
        print(f"  {entry}: {ninstr} instr, samplers {sorted(samp)}"
              f"{'  <- matches character shader' if ok else ''}")
        if ok:
            matches.append((abs(ninstr - REF_INSTR), entry, code))

    # pick the candidate whose instruction count is closest to the reference
    # (the character shader), regardless of the order they were tried in
    best = min(matches, default=None)
    best = best[1:] if best else None

    if best is None:
        sys.exit("error: no candidate entry matched the character-shader "
                 "signature (samplers {0,1,2,3}, ~534 instr). Try --entry <name>, "
                 "or check that d3dcompiler is available.")
    entry, code = best
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    open(args.out, "wb").write(code)
    print(f"wrote {args.out} ({len(code)} bytes) from entry '{entry}'")


if __name__ == "__main__":
    main()
