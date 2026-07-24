#!/usr/bin/env python3
"""
art_sprite.py — pure-offline Skullgirls sprite decoder (.foit + .art/.art-pt).

The .art files have no directory of their own; the addressing lives in the
.foit POSE records. Each pose carries up to 8 "shape" descriptors
(FUN_00463ca0, the engine's "lightweight compressed image" / CmpImg):

    u16 total_tiles          == cols * rows
    u16 cols, u16 rows       16x16-px tile grid of the sprite's bounding box
    u16 occupied             == popcount(bitmap)
    bitmap                   ceil(total/8) bytes, LSB-first, row-major over the
                             grid: which tiles have pixels
    u32 art_off, len0..len2  three RLE planes at art_off in <char>.art OR
                             <char>.art-pt (same offset value in both; only one
                             decodes cleanly — pick_art picks by alignment)

Each plane RLE-decodes (rle_decode) to exactly occupied*256 bytes, laid out as a
strip 16 rows tall by occupied*16 px wide (occupied tiles side by side); tile t
pixel (x,y) = plane[y*W + t*16 + x], W = occupied*16.

The three planes are an ENCODING, not raw pixels — decoding the strip and
showing it directly produces horizontal banding. reconstruct_planes expands them
to the full-resolution atlas channels the game builds (validated byte-exact vs a
live GPU atlas capture):

    plane 0 -> R  lineart / shading luminance, stored as vertical DPCM at half
                  vertical resolution (tile row 0 = absolute seed; even rows
                  accumulate signed deltas; odd rows interpolated)
    plane 1 -> G  palette index (low 5 bits) + anti-alias/coverage code (high 3)
    plane 2 -> B  palette material row, verbatim

These channels are palette indices, not colours. Exact colour = run the game's
own character pixel shader over them against the on-disk <char>_<N>p.dds palette;
that is art_shade.Shader.color, which also uses the shader's own output alpha as
the coverage mask. Full plane-encoding spec: ART_FORMAT.md +
ART_ENCODING.md; container/animation side: FOIT_FORMAT.md.

Usage:
    python3 art_sprite.py <char.foit> <char.art[-pt]> <pose_index> [out_prefix]
        -> writes the decoded plane PNGs (needs PIL + numpy)
"""
import struct
import sys


def rle_decode(buf, p0, budget, npx):
    """The validated .art RLE codec (FUN_00464fb0 family)."""
    out = bytearray(npx)
    p = p0
    i = 0
    while p - p0 < budget and i < npx:
        c = buf[p]; p += 1
        fill = c & 0x80
        v = c & 0x7f
        if v < 0x7d:
            length = v + 1
        elif v == 0x7d:
            length = buf[p]; p += 1
        elif v == 0x7e:
            length = buf[p] * 0x100 + buf[p + 1]; p += 2
        else:
            length = ((buf[p] << 8) + buf[p + 1]) * 0x100 + buf[p + 2]; p += 3
        length = max(length, 1)
        if fill:
            out[i:i + length] = bytes([buf[p]]) * length; p += 1
        else:
            out[i:i + length] = buf[p:p + length]; p += length
        i += length
    return out


def occupied_tiles(shape):
    bm = bytes.fromhex(shape["bitmap"])
    return [k for k in range(shape["cols"] * shape["rows"])
            if (bm[k >> 3] >> (k & 7)) & 1]


def _plane_consumed(buf, off, budget, npx):
    """Bytes the RLE actually reads to emit npx pixels (or -1 on overrun)."""
    p = off
    i = 0
    n = len(buf)
    while i < npx and p - off < budget + 64:
        if p >= n:
            return -1
        c = buf[p]; p += 1
        v = c & 0x7f
        try:
            if v < 0x7d:
                length = v + 1
            elif v == 0x7d:
                length = buf[p]; p += 1
            elif v == 0x7e:
                length = buf[p] * 0x100 + buf[p + 1]; p += 2
            else:
                length = ((buf[p] << 8) + buf[p + 1]) * 0x100 + buf[p + 2]; p += 3
        except IndexError:
            return -1
        p += 1 if (c & 0x80) else max(length, 1)
        i += max(length, 1)
    return p - off


def pick_art(shape, art_buffers):
    """Skullgirls splits a character's sprites across <char>.art and
    <char>.art-pt; the .foit directory offset is the same but only one file
    decodes cleanly. Return the buffer whose first plane self-terminates at the
    stored length (attacks tend to live in .art-pt, idle/movement in .art)."""
    off, l0, l1, l2 = shape["art"]
    npx = shape["tiles"] * 256
    for buf in art_buffers:
        if _plane_consumed(buf, off, l0, npx) == l0:
            return buf
    return art_buffers[0]


def decode_planes(art, shape):
    """-> [plane0, plane1, plane2] raw RLE strips (occupied*256 bytes each).
    These are the stored encoding, not display pixels — see reconstruct_planes
    for what each plane means and how the game expands them."""
    off, l0, l1, l2 = shape["art"]
    npx = shape["tiles"] * 256
    return [rle_decode(art, off, l0, npx),
            rle_decode(art, off + l0, l1, npx),
            rle_decode(art, off + l0 + l1, l2, npx)]


def place(plane, shape, drop_guard_row=True):
    """LEGACY (CLI plane dumps only) — scatter a raw decoded strip to its grid
    cells as a grayscale image, W=cols*16 H=rows*16.

    This shows the stored strip directly and is NOT how the game builds a frame:
    the planes are an encoding (see reconstruct_planes / ART_ENCODING.md),
    so a direct display bands. `drop_guard_row` copies tile row 1 over row 0 to
    hide the worst of it — a cosmetic patch that predates reconstruct_planes.
    Kept for quick single-plane inspection via __main__; the viewer path uses
    reconstruct_planes + art_shade instead."""
    cols, rows, vc = shape["cols"], shape["rows"], shape["tiles"]
    SW = vc * 16
    W, H = cols * 16, rows * 16
    img = bytearray(W * H)
    for t, k in enumerate(occupied_tiles(shape)):
        ty, tx = divmod(k, cols)
        for y in range(16):
            src_y = 1 if (drop_guard_row and y == 0) else y
            dst = (ty * 16 + y) * W + tx * 16
            img[dst:dst + 16] = plane[src_y * SW + t * 16: src_y * SW + t * 16 + 16]
    return img, W, H


def reconstruct_planes(planes, shape):
    """Rebuild the full-resolution atlas channels the game constructs from the
    stored planes. Reverse-engineered against a live-captured tile atlas
    (byte-exact tile correspondence, Cerebella idle pose 4, 259/259 tiles):

      B (palV)    = plane2 rows, verbatim (full 16 rows/tile).       [100% exact]
      R (lineart) = vertical DPCM at half res: tile row 0 is the absolute
                    guard/seed value; even rows 2k accumulate the signed byte
                    of plane0 row k; odd rows are the floor-average of their
                    even neighbours (the game interpolates them).    [99.3%]
      G (palU+AA) = even rows verbatim from plane1's even rows; odd rows
                    multiplex plane1's odd rows: the high 3 bits are a
                    quantized AA/line code (the char PS decodes G with
                    floor(G*8)/7) and the low 5 bits are interpolated from
                    the neighbouring even rows.                      [92.9%]

    Residual mismatches vs the capture sit on tile borders and come from the
    atlas being a cross-frame tile cache (stale neighbours), not from these
    rules. Odd rows of plane0 are structurally zero in the file (half vertical
    resolution); decoding them as content is what caused the horizontal
    banding this replaces.

    Returns [R, G, B] as (H, W) numpy uint8 arrays in sprite space.
    """
    import numpy as np
    cols, rows, vc = shape["cols"], shape["rows"], shape["tiles"]
    W, H = cols * 16, rows * 16
    P = [np.frombuffer(bytes(p), np.uint8).reshape(16, vc * 16).astype(np.int32)
         for p in planes]
    R = np.zeros((H, W), np.int32)
    G = np.zeros((H, W), np.int32)
    B = np.zeros((H, W), np.int32)
    occ = np.zeros((H, W), bool)
    i8 = lambda a: ((a + 128) % 256) - 128
    for t, k in enumerate(occupied_tiles(shape)):
        ty, tx = divmod(k, cols)
        sl = (slice(ty * 16, ty * 16 + 16), slice(tx * 16, tx * 16 + 16))
        t0 = P[0][:, t * 16:t * 16 + 16]
        t1 = P[1][:, t * 16:t * 16 + 16]
        t2 = P[2][:, t * 16:t * 16 + 16]
        occ[sl] = True
        B[sl] = t2
        # R: DPCM down the tile column, seeded by the absolute guard row.
        r = np.zeros((16, 16), np.int32)
        r[0] = t0[0]
        for kk in range(1, 8):
            r[2 * kk] = r[2 * kk - 2] + i8(t0[2 * kk])
        R[sl] = r % 256
        # G: even rows raw; odd rows filled below.
        g = np.zeros((16, 16), np.int32)
        g[0:16:2] = t1[0:16:2]
        g[1:16:2] = t1[1:16:2]          # keep the coded odd bytes for the mux
        G[sl] = g
    # Odd rows, computed in sprite space so tile edges stitch correctly.
    up = np.roll(R, 1, 0); dn = np.roll(R, -1, 0)
    dn[-1] = up[-1]                     # bottom edge: clamp
    oddrow = (np.arange(H) % 2) == 1
    R[oddrow] = ((up + dn) // 2)[oddrow]
    gu = np.roll(G, 1, 0); gd = np.roll(G, -1, 0)
    gd[-1] = gu[-1]
    G[oddrow] = ((G // 32) * 32 + ((gu % 32) + (gd % 32)) // 2)[oddrow]
    out = []
    for ch in (R, G, B):
        ch = np.where(occ, ch, 0)
        out.append(np.clip(ch, 0, 255).astype(np.uint8))
    return out


def png_gray(path, img, W, H):
    import zlib
    raw = b"".join(b"\x00" + bytes(img[y * W:(y + 1) * W]) for y in range(H))
    def chunk(t, d):
        c = t + d
        return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 0, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def colorize(planes, shape, lut_npz):
    """LEGACY empirical colouriser — maps (palU,palV)->RGBA via a table recovered
    from shipped frame dumps (tools/art_recover_palette.py). Superseded by
    art_shade.Shader.color, which runs the game's actual pixel shader for
    exact colour; kept only for the offline CLI. Returns (H,W,4) uint8."""
    import numpy as np
    d = np.load(lut_npz)
    keys, rgba = d["keys"].astype(np.int32), d["rgba"]
    W, H = shape["cols"] * 16, shape["rows"] * 16
    L = np.frombuffer(bytes(place(planes[0], shape)[0]), np.uint8).reshape(H, W)
    V = np.frombuffer(bytes(place(planes[1], shape)[0]), np.uint8).reshape(H, W)
    U = np.frombuffer(bytes(place(planes[2], shape)[0]), np.uint8).reshape(H, W)
    # Per-pixel coverage. The .art stores no alpha, and index (0,0,0) is BOTH the
    # background and dark interior materials — so "any plane nonzero" alone
    # under-covers dark regions. Background is the (0,0,0) run connected to the
    # outside; dark interior is (0,0,0) enclosed by sprite. Flood-filling the
    # holes of the any-nonzero mask separates them (IoU ~0.97 vs authored art).
    anynz = (L > 6) | (V > 6) | (U > 6)
    try:
        from scipy import ndimage as nd
        cov = nd.binary_fill_holes(anynz)
    except ImportError:
        cov = anynz
    # exact-match table, nearest-(U,V) fallback for unseen index pairs
    table = {(int(u), int(v)): rgba[i] for i, (u, v) in enumerate(keys)}
    out = np.zeros((H, W, 4), np.uint8)
    cache = {}
    for iy, ix in zip(*np.where(cov)):
        key = (int(U[iy, ix]), int(V[iy, ix]))
        c = cache.get(key)
        if c is None:
            c = table.get(key)
            if c is None:
                dd = (keys[:, 0] - key[0]) ** 2 + (keys[:, 1] - key[1]) ** 2
                c = rgba[dd.argmin()]
            cache[key] = c
        out[iy, ix, :3] = c[:3]
        out[iy, ix, 3] = 255
    return out


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return
    argv = [a for a in sys.argv[1:] if not a.startswith("--")]
    lut = next((a.split("=", 1)[1] for a in sys.argv[1:]
                if a.startswith("--lut=")), None)
    foit_path, art_path, pose_idx = argv[0], argv[1], int(argv[2])
    prefix = argv[3] if len(argv) > 3 else f"pose{pose_idx}"

    sys.path.insert(0, __file__.rsplit("/", 1)[0])
    from foit_anim import parse_foit
    _, poses, _ = parse_foit(open(foit_path, "rb").read())
    pose = poses[pose_idx]
    shapes = [s for s in pose["shapes"] if s["art"]]
    if not shapes:
        sys.exit(f"pose {pose_idx} has no art-backed shape")
    shape = shapes[0]
    art = open(art_path, "rb").read()

    planes = decode_planes(art, shape)
    names = ["lineart", "palV", "palU"]
    imgs = []
    for plane, name in zip(planes, names):
        img, W, H = place(plane, shape)
        imgs.append(img)
        png_gray(f"{prefix}_{name}.png", img, W, H)
        print(f"wrote {prefix}_{name}.png ({W}x{H})")

    if lut:
        from PIL import Image
        out = colorize(planes, shape, lut)
        Image.fromarray(out, "RGBA").save(f"{prefix}_color.png")
        print(f"wrote {prefix}_color.png (recovered palette {lut})")


if __name__ == "__main__":
    main()
