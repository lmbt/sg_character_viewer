#!/usr/bin/env python3
"""artc.py — Skullgirls .art sprite decompiler (and encode-side verifier).

The .art/.art-pt archives are bags of RLE-compressed sprite blobs with no
directory of their own; addressing lives in the .foit pose records. This tool
walks a character's .foit, dedupes every art-backed sprite, and exports each
one as an editable full-resolution index-channel PNG:

    R = lineart / shading luminance
    G = palU (low 5 bits) + anti-alias/coverage code (high 3 bits)
    B = palV (palette material row)

These are palette indices, not colors (see ART_FORMAT.md / ART_ENCODING.md in
sg_character_viewer/). A manifest.json records each sprite's tile grid,
occupancy bitmap, directory entry and which archive its bytes live in, plus
every (record, pose, layer) that references it — everything a compiler needs
to re-encode edited sprites and rewrite the .foit directories.

The format stores luminance (and odd-row palU) at half vertical resolution:
odd image rows are interpolated by the game. Edits to odd rows are therefore
partially lossy — `verify` proves the encode/decode pair is exact for
everything the format can represent.

Archive layout (validated across characters, byte-exact):
    .art     resident pool (bulk-loaded to RAM for offscreen/assist chars):
             sprites concatenated with no gaps, tiling the file exactly.
    .art-pt  point-character streaming pool: each sprite followed by one
             0xBB separator byte; zero padding to a 4 KB-aligned file size.
    A sprite's home file is recovered exactly by walking the .art chain
    (art_off + len0+len1+len2 == next art_off from 0 to EOF); everything
    else is .art-pt. No heuristics.

Usage:
    artc.py export <char.foit> <char.art> <char.art-pt> <outdir>
                   [--limit N] [--shade <palette.dds> --shader-dir <dir>]
    artc.py verify <char.foit> <char.art> <char.art-pt> [--limit N]
    artc.py build  <char.foit> <char.art> <char.art-pt> <editdir> <outdir>

`build` re-packs both archives and rewrites the .foit sprite directories.
<editdir> holds edited sprites as <offset>.png (the export naming); sprites
without an edited PNG are copied verbatim, so an empty <editdir> reproduces
all three inputs byte-identically.
"""
import json
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from foit_anim import parse_foit                    # noqa: E402
from art_sprite import (rle_decode, occupied_tiles, pick_art,   # noqa: E402
                        decode_planes, reconstruct_planes)


# ── RLE encoder (inverse of art_sprite.rle_decode) ──────────────────────────

def _emit_len(out, base, length):
    """base = 0x00 literal / 0x80 fill; append control (+ extended length)."""
    if length <= 125:
        out.append(base | (length - 1))
    elif length <= 0xFF:
        out.append(base | 0x7D)
        out.append(length)
    elif length <= 0xFFFF:
        out.append(base | 0x7E)
        out += struct.pack(">H", length)
    else:
        out.append(base | 0x7F)
        out += struct.pack(">I", length)[1:]


def rle_encode(data):
    """Encode bytes into the .art RLE codec. Any run >= 3 becomes a fill."""
    out = bytearray()
    n = len(data)
    i = 0
    lit = 0                     # start of pending literal range
    while i < n:
        run = 1
        b = data[i]
        while i + run < n and data[i + run] == b and run < 0xFFFFFF:
            run += 1
        if run >= 3:
            j = lit
            while j < i:        # flush pending literals
                chunk = min(i - j, 125)
                _emit_len(out, 0x00, chunk)
                out += data[j:j + chunk]
                j += chunk
            _emit_len(out, 0x80, run)
            out.append(b)
            i += run
            lit = i
        else:
            i += run
    j = lit
    while j < n:
        chunk = min(n - j, 125)
        _emit_len(out, 0x00, chunk)
        out += data[j:j + chunk]
        j += chunk
    return bytes(out)


# ── inverse of reconstruct_planes ───────────────────────────────────────────

def derive_planes(R, G, B, shape, p0_odd=None):
    """Full-res sprite-space index channels -> the three stored strips.

    G and B are stored verbatim (all 16 rows per tile). R is stored as
    vertical DPCM of the even rows only — R's odd rows are interpolated by
    the game at decode time, so edits to them are ignored here. A handful
    of shipped sprites carry stray bytes in plane 0's (unused) odd rows;
    `p0_odd` restores them for byte-exact round-trips.
    """
    import numpy as np
    vc = shape["tiles"]
    cols = shape["cols"]
    W = vc * 16
    p0 = np.zeros((16, W), np.uint8)
    p1 = np.zeros((16, W), np.uint8)
    p2 = np.zeros((16, W), np.uint8)
    for t, k in enumerate(occupied_tiles(shape)):
        ty, tx = divmod(k, cols)
        sl = (slice(ty * 16, ty * 16 + 16), slice(tx * 16, tx * 16 + 16))
        r = R[sl].astype(np.int32)
        g = G[sl]
        p2[:, t * 16:t * 16 + 16] = B[sl]
        # plane0: DPCM of the even rows, seeded by row 0; odd rows stay 0.
        p0[0, t * 16:t * 16 + 16] = r[0]
        for kk in range(1, 8):
            p0[2 * kk, t * 16:t * 16 + 16] = (r[2 * kk] - r[2 * kk - 2]) % 256
        # plane1: verbatim, all 16 rows.
        p1[:, t * 16:t * 16 + 16] = g
    if p0_odd is not None:
        p0[1:16:2] = np.frombuffer(p0_odd, np.uint8).reshape(8, W)
    return [p0.tobytes(), p1.tobytes(), p2.tobytes()]


def reconstruct_for_export(planes, shape):
    """Full-res index channels for the editable PNG. Differs from the
    viewer's reconstruct_planes in one way: G is the STORED bytes verbatim.
    The file keeps real palU content in the odd rows' low 5 bits; the
    viewer/atlas model replaces it with interpolation (which is fine for
    display but lossy for archival/round-trip)."""
    import numpy as np
    R, G, B = reconstruct_planes(planes, shape)
    cols, vc = shape["cols"], shape["tiles"]
    s1 = np.frombuffer(bytes(planes[1]), np.uint8).reshape(16, vc * 16)
    G = np.zeros_like(G)
    for t, k in enumerate(occupied_tiles(shape)):
        ty, tx = divmod(k, cols)
        G[ty * 16:ty * 16 + 16, tx * 16:tx * 16 + 16] = \
            s1[:, t * 16:t * 16 + 16]
    return R, G, B


# ── sprite enumeration ──────────────────────────────────────────────────────

def sprite_name(key):
    """Unambiguous sprite file name. Offset alone can collide (both archives
    start a sprite at offset 0), so the full directory tuple is encoded."""
    return f"{key[0]:08x}-{key[1]:x}-{key[2]:x}-{key[3]:x}"


def collect_sprites(root, poses):
    """Dedupe art-backed shapes by directory tuple. Returns
    {art_tuple: {"shape": shape, "refs": [(pose_idx, layer), ...]}}."""
    sprites = {}
    for pi, pose in enumerate(poses):
        for sh in pose["shapes"]:
            if not sh["art"]:
                continue
            key = tuple(sh["art"])
            ent = sprites.setdefault(key, {"shape": sh, "refs": []})
            ent["refs"].append((pi, sh["layer"]))
    return sprites


# ── PNG output ──────────────────────────────────────────────────────────────

def png_rgb(path, arr):
    """(H, W, 3) uint8 -> RGB PNG without PIL."""
    H, W = arr.shape[:2]
    raw = b"".join(b"\x00" + arr[y].tobytes() for y in range(H))

    def chunk(t, d):
        c = t + d
        return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c))

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


# ── commands ────────────────────────────────────────────────────────────────

def load(foit_path, art_path, artpt_path):
    _, poses, _ = parse_foit(open(foit_path, "rb").read())
    root, _, _ = parse_foit(open(foit_path, "rb").read())
    arts = [open(art_path, "rb").read(), open(artpt_path, "rb").read()]
    return root, poses, arts


def cmd_export(foit_path, art_path, artpt_path, outdir, limit=None,
               shade=None, shader_dir=None):
    import numpy as np
    root, poses, arts = load(foit_path, art_path, artpt_path)
    sprites = collect_sprites(root, poses)
    os.makedirs(outdir, exist_ok=True)

    shader = None
    if shade:
        from art_shade import Shader
        shader = Shader(shader_dir, shade)

    manifest = {"format": "sg-art v1",
                "character": os.path.splitext(os.path.basename(foit_path))[0],
                "sprites": {}}
    items = sorted(sprites.items())
    if limit:
        items = items[:limit]
    for n, (key, ent) in enumerate(items):
        sh = ent["shape"]
        name = sprite_name(key)
        buf = pick_art(sh, arts)
        src = "art" if buf is arts[0] else "art-pt"
        planes = decode_planes(buf, sh)
        R, G, B = reconstruct_for_export(planes, sh)
        img = np.stack([R, G, B], axis=-1)
        png_rgb(os.path.join(outdir, f"{name}.png"), img)
        if shader is not None:
            from PIL import Image
            rgba = shader.color(planes, sh)
            Image.fromarray(rgba, "RGBA").save(
                os.path.join(outdir, f"{name}_preview.png"))
        ment = {
            "art": list(key), "src": src,
            "cols": sh["cols"], "rows": sh["rows"], "tiles": sh["tiles"],
            "bitmap": sh["bitmap"],
            "refs": [{"pose": pi, "layer": ly} for pi, ly in ent["refs"]],
        }
        s0 = np.frombuffer(bytes(planes[0]), np.uint8).reshape(16, sh["tiles"] * 16)
        if s0[1:16:2].any():
            ment["p0_odd"] = s0[1:16:2].tobytes().hex()
        manifest["sprites"][name] = ment
        if (n + 1) % 200 == 0:
            print(f"  {n + 1}/{len(items)} sprites...")
    with open(os.path.join(outdir, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)
    print(f"exported {len(items)} sprites -> {outdir} "
          f"({'with' if shader else 'no'} shaded previews)")


def cmd_verify(foit_path, art_path, artpt_path, limit=None):
    import numpy as np
    root, poses, arts = load(foit_path, art_path, artpt_path)
    sprites = collect_sprites(root, poses)
    items = sorted(sprites.items())
    if limit:
        items = items[:limit]

    n_exact = n_p0odd = n_p1low5 = n_rle_bigger = n_rle_identical = 0
    n_fail = 0
    rle_orig = rle_new = 0
    for key, ent in items:
        sh = ent["shape"]
        off, l0, l1, l2 = key
        buf = pick_art(sh, arts)
        planes = decode_planes(buf, sh)
        vc = sh["tiles"]
        W = vc * 16

        # invariants of the stored form
        s0 = np.frombuffer(bytes(planes[0]), np.uint8).reshape(16, W)
        s1 = np.frombuffer(bytes(planes[1]), np.uint8).reshape(16, W)
        if s0[1:16:2].any():
            n_p0odd += 1
        if (s1[1:16:2] & 0x1F).any():
            n_p1low5 += 1

        # reconstruct -> derive -> compare (encode/decode invertibility)
        R, G, B = reconstruct_for_export(planes, sh)
        p0_odd = s0[1:16:2].tobytes() if s0[1:16:2].any() else None
        derived = derive_planes(R, G, B, sh, p0_odd=p0_odd)
        if all(bytes(planes[k]) == derived[k] for k in range(3)):
            n_exact += 1
        else:
            n_fail += 1
            if n_fail <= 5:
                bad = [k for k in range(3)
                       if bytes(planes[k]) != derived[k]]
                print(f"  INVERT MISMATCH sprite {off:08x} planes {bad}")

        # RLE re-encode: decoded content must round-trip; compare the token
        # stream against the original bytes (byte-identical = our encoder
        # matches the game's) and track size delta.
        npx = vc * 256
        plane_off = off
        for k, orig_len in enumerate((l0, l1, l2)):
            enc = rle_encode(bytes(planes[k]))
            dec = rle_decode(enc, 0, len(enc), npx)
            if bytes(dec) != bytes(planes[k]):
                print(f"  RLE MISMATCH sprite {off:08x} plane {k}")
                n_fail += 1
            if enc == buf[plane_off:plane_off + orig_len]:
                n_rle_identical += 1
            rle_orig += orig_len
            rle_new += len(enc)
            if len(enc) > orig_len:
                n_rle_bigger += 1
            plane_off += orig_len

    total = len(items)
    print(f"\nsprites checked:            {total}")
    print(f"plane invert byte-exact:    {n_exact}/{total}")
    print(f"stored p0 odd rows nonzero: {n_p0odd}")
    print(f"stored p1 odd low5 nonzero: {n_p1low5}")
    print(f"RLE re-encode: size {rle_new:,} vs original {rle_orig:,} "
          f"({100.0 * rle_new / max(rle_orig, 1):.1f}%), "
          f"{n_rle_bigger} planes grew, "
          f"{n_rle_identical}/{3 * total} token streams byte-identical")
    print("PASS" if n_fail == 0 else f"FAIL ({n_fail} problems)")
    return 1 if n_fail else 0


def split_membership(sprites, art_len):
    """Exact home-file assignment: walk the .art chain from 0 to EOF; every
    sprite consumed belongs to .art, the rest to .art-pt."""
    art_keys = []
    pt_keys = []
    chain = 0
    for key in sorted(sprites):
        if key[0] == chain:
            art_keys.append(key)
            chain += key[1] + key[2] + key[3]
        else:
            pt_keys.append(key)
    if chain != art_len:
        raise ValueError(f".art chain ends at {chain:#x}, file is {art_len:#x}")
    return art_keys, pt_keys


def read_png_rgb(path):
    from PIL import Image
    import numpy as np
    return np.array(Image.open(path).convert("RGB"))


def cmd_build(foit_path, art_path, artpt_path, editdir, outdir, keep_foit=False):
    import numpy as np
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import foitc

    foit_data = open(foit_path, "rb").read()
    root, poses, arts = load(foit_path, art_path, artpt_path)
    sprites = collect_sprites(root, poses)
    shapes = {k: e["shape"] for k, e in sprites.items()}
    art_keys, pt_keys = split_membership(sprites, len(arts[0]))

    edits = {}
    if os.path.isdir(editdir):
        for fn in os.listdir(editdir):
            if fn.endswith(".png") and not fn.endswith("_preview.png"):
                edits[fn[:-4]] = os.path.join(editdir, fn)

    manifest_extra = {}
    mpath = os.path.join(editdir, "manifest.json")
    if os.path.isfile(mpath):
        m = json.load(open(mpath))
        for name, ent in m.get("sprites", {}).items():
            if "p0_odd" in ent:
                manifest_extra[name] = bytes.fromhex(ent["p0_odd"])

    def sprite_bytes(key, src_buf):
        off, l0, l1, l2 = key
        name = sprite_name(key)
        if name not in edits:
            return src_buf[off:off + l0 + l1 + l2], (l0, l1, l2)
        sh = shapes[key]
        img = read_png_rgb(edits[name])
        H, W = sh["rows"] * 16, sh["cols"] * 16
        if img.shape[:2] != (H, W):
            raise ValueError(f"{edits[name]}: image is {img.shape[1]}x{img.shape[0]}, "
                             f"sprite grid needs {W}x{H}")
        planes = derive_planes(img[:, :, 0], img[:, :, 1], img[:, :, 2], sh,
                               p0_odd=manifest_extra.get(name))
        encs = [rle_encode(p) for p in planes]
        if keep_foit:
            # Pad each plane's RLE to its exact original length so the .foit
            # directory (art_off, len0..2) is unchanged — the signed foits
            # package never has to be touched. The decoder stops at npx pixels
            # before reaching the trailing filler, so any padding bytes are
            # inert.
            orig = (l0, l1, l2)
            padded = []
            for e, target in zip(encs, orig):
                if len(e) > target:
                    raise ValueError(
                        f"{name}: edited plane re-encodes to {len(e)}B > "
                        f"original {target}B; too complex for --keep-foit. "
                        f"Simplify the edit or rebuild without --keep-foit.")
                padded.append(e + bytes(target - len(e)))
            return b"".join(padded), orig
        return b"".join(encs), tuple(len(e) for e in encs)

    remap = {}          # old key -> new (off, l0, l1, l2)
    out_art = bytearray()
    for key in art_keys:
        blob, lens = sprite_bytes(key, arts[0])
        remap[key] = (len(out_art), *lens)
        out_art += blob
    out_pt = bytearray()
    for key in pt_keys:
        blob, lens = sprite_bytes(key, arts[1])
        remap[key] = (len(out_pt), *lens)
        out_pt += blob
        out_pt.append(0xBB)
    if len(out_pt) % 0x1000:
        out_pt += bytes(0x1000 - len(out_pt) % 0x1000)

    # rewrite every shape directory in the .foit
    doc = foitc.decompile(foit_data)

    def patch_record(rec):
        if rec["poses"]:
            for pose in rec["poses"]:
                for sh in pose["shapes"]:
                    if sh["art"] and sh["art"][0] != 0xFFFFFFFF:
                        key = tuple(sh["art"])
                        if key in remap:
                            sh["art"] = list(remap[key])
        for c in rec["children"]:
            patch_record(c)

    patch_record(doc["root"])
    out_foit = foitc.compile_foit(doc)

    if keep_foit and out_foit != foit_data:
        raise AssertionError("--keep-foit produced a changed .foit — bug")

    os.makedirs(outdir, exist_ok=True)
    base = os.path.splitext(os.path.basename(foit_path))[0]
    outputs = [(f"{base}.art", out_art), (f"{base}.art-pt", out_pt)]
    if not keep_foit:
        outputs.insert(0, (f"{base}.foit", out_foit))
    for name, data in outputs:
        with open(os.path.join(outdir, name), "wb") as f:
            f.write(data)
    same = (bytes(out_art) == arts[0] and bytes(out_pt) == arts[1]
            and out_foit == foit_data)
    note = ("  [.foit UNTOUCHED — art-only, no signed package]" if keep_foit
            else "  [byte-identical to inputs]" if same else "")
    print(f"built {base}: {len(edits)} sprite(s) edited, "
          f".art {len(out_art):,}B  .art-pt {len(out_pt):,}B"
          + ("" if keep_foit else f"  .foit {len(out_foit):,}B") + note)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opts = dict(a[2:].split("=", 1) if "=" in a else (a[2:], "1")
                for a in sys.argv[1:] if a.startswith("--"))
    if not args:
        print(__doc__)
        return 2
    limit = int(opts["limit"]) if "limit" in opts else None
    if args[0] == "export" and len(args) == 5:
        cmd_export(args[1], args[2], args[3], args[4], limit=limit,
                   shade=opts.get("shade"),
                   shader_dir=opts.get("shader-dir"))
        return 0
    if args[0] == "verify" and len(args) == 4:
        return cmd_verify(args[1], args[2], args[3], limit=limit)
    if args[0] == "build" and len(args) == 6:
        cmd_build(args[1], args[2], args[3], args[4], args[5],
                  keep_foit="keep-foit" in opts)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
