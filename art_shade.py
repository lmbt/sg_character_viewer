#!/usr/bin/env python3
"""
art_shade.py — exact-colour flat sprite shading via the ported Skullgirls
pixel shader + the on-disk .dds palette. Fully offline.

Instead of approximating colour, this runs the game's real ps_3_0 character
shader (tools/sm3.py) per pixel: the sprite's decoded (lineart, palV, palU) are
fed in as if they were the atlas sample (DirectTex overrides sampler s0), and
the shader does its own palette indirection + lighting + line colour against a
palette texture loaded straight from sprites.gfs (<char>_<N>p.dds). Swapping
that one file switches between all ~30 palettes — no game required.

Shader assets (universal across characters) live in sg_character_viewer/shader/:
  char_ps.bin      the 534-instr character pixel shader (ps_3_0 bytecode)
  char_psc.bin     its constant registers (lights, gLineColor, gHueShift, ...)
  char_feature.bin the gShaderFeature (s2) texture, captured live

Usage (library):
    from art_shade import Shader
    sh = Shader("sg_character_viewer/shader", "…/cerebella_1p.dds")
    rgba = sh.color(planes, shape)     # (H,W,4) uint8
"""
import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sm3                                                    # noqa: E402
from art_sprite import decode_planes, occupied_tiles, reconstruct_planes   # noqa: E402


def _dds_palette(path):
    b = open(path, "rb").read()
    h, w = struct.unpack_from("<II", b, 12)
    px = np.frombuffer(b[128:128 + w * h * 4], np.uint8).reshape(h, w, 4)[:, :, [2, 1, 0, 3]]
    full = np.zeros((256, 16, 4), np.uint8)                   # pad to the 16x256 the game uploads
    full[:h, :w] = px
    return sm3.Tex(full)


def _feature_tex(path):
    # The gShaderFeature texture (sampler s2) is an all-zero 16x256 map for the
    # normal character-sprite path — verified across live captures — so it is
    # synthesized rather than shipped. If a real capture is ever dropped in at
    # `path`, it is used instead.
    if path and os.path.isfile(path):
        b = open(path, "rb").read()
        w, h, fmt, pitch = struct.unpack_from("<4I", b, 0)
        data = np.frombuffer(b[16:16 + pitch * h], np.uint8).reshape(h, pitch // 4, 4)[:, :w, [2, 1, 0, 3]]
        return sm3.Tex(data.copy())
    return sm3.Tex(np.zeros((256, 16, 4), np.uint8))


# Neutral pixel-shader constant registers for a clean, flat character render:
# a single soft key light (c8 ambient ~0.44, c9 dir, c19 near-white colour),
# identity ambient/tint (c21-c25), identity hue-shift (c33 = cos1/sin0), and a
# couple of scale constants the shader multiplies UVs by. These are render
# *settings* (light direction, brightness), not game data — tweak to taste, or
# drop a captured `char_psc.bin` into shader/ to override them exactly.
NEUTRAL_PSC = [
    (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0),
    (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0),
    (0.443137, 0.443137, 0.443137, 0), (0, -0.894427, -0.447214, 0),
    (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0),
    (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0),
    (0.992157, 0.992157, 0.992157, 0), (2, 2, -1, -1), (1, 0, 0, 0),
    (1, 1, 1, 0), (1, 1, 1, 0), (1, 1, 1, 0), (1, 1, 1, 0), (0, 0, 0, 0),
    (0.03125, 0.09375, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0),
    (0, 0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0),
]


class Shader:
    def __init__(self, shader_dir, palette_dds):
        # char_ps.bin (compiled TiledSprite_fp.fx) is generated from the user's
        # own game install by make_shader.py — see the README.
        ps_path = os.path.join(shader_dir, "char_ps.bin")
        if not os.path.isfile(ps_path):
            raise FileNotFoundError(
                f"{ps_path} not found — build it from your game install:\n"
                f"    python make_shader.py --game-dir <Skullgirls install>")
        _, self.ins, self.defs = sm3.parse(open(ps_path, "rb").read())
        # Constants: a captured char_psc.bin overrides the neutral defaults.
        psc_path = os.path.join(shader_dir, "char_psc.bin")
        if os.path.isfile(psc_path):
            self.psc = np.frombuffer(open(psc_path, "rb").read(),
                                     np.float32).reshape(-1, 4).astype(np.float64)
        else:
            self.psc = np.array(NEUTRAL_PSC, np.float64)
        self.feat = _feature_tex(os.path.join(shader_dir, "char_feature.bin"))
        self.pal = _dds_palette(palette_dds)

    def set_palette(self, palette_dds):
        self.pal = _dds_palette(palette_dds)

    def color(self, planes, shape):
        """Return (H,W,4) uint8 exact-colour sprite."""
        W, H = shape["cols"] * 16, shape["rows"] * 16
        # Full-res atlas channels rebuilt the way the game builds them (DPCM
        # lineart + muxed palU/AA + verbatim palV) — see
        # art_sprite.reconstruct_planes. Feeding the raw stored planes here is
        # what produced the horizontal banding (plane0 is half vertical res).
        L, V, U = reconstruct_planes(planes, shape)
        # Run the PS on every pixel of every occupied tile and let the
        # shader's own output alpha decide coverage — it resolves to 0.000 on
        # background and ~1 inside the silhouette (with real AA at edges), so
        # no heuristic mask is needed.
        cov = np.zeros((H, W), bool)
        cols = shape["cols"]
        for k in occupied_tiles(shape):
            ty, tx = divmod(k, cols)
            cov[ty * 16:ty * 16 + 16, tx * 16:tx * 16 + 16] = True
        ys, xs = np.where(cov)
        if len(xs) == 0:
            return np.zeros((H, W, 4), np.uint8)
        N = len(xs)
        s0 = np.stack([L[cov], V[cov], U[cov], np.full(N, 255)], 1).astype(np.float64) / 255.0
        samplers = {0: sm3.DirectTex(s0), 1: self.pal, 2: self.feat,
                    3: sm3.Tex(np.zeros((4, 4, 4), np.uint8))}
        it = sm3.Interp(self.ins, self.defs, {i: self.psc[i] for i in range(len(self.psc))},
                        samplers=samplers, N=N)
        for k in range(4):
            it.reg[sm3.R_INPUT][k] = np.zeros((N, 4))
        it.run()
        col = it.reg.get(sm3.R_COLOROUT, {}).get(0)
        out = np.zeros((H, W, 4), np.uint8)
        if col is not None:
            col = np.clip(col, 0, 1)
            out[ys, xs, :3] = (col[:, :3] * 255).round().astype(np.uint8)
            out[ys, xs, 3] = (col[:, 3] * 255).round().astype(np.uint8)
        return out


def main():
    import argparse
    from PIL import Image
    from foit_anim import parse_foit
    ap = argparse.ArgumentParser()
    ap.add_argument("foit"); ap.add_argument("artpt"); ap.add_argument("palette_dds")
    ap.add_argument("pose", type=int); ap.add_argument("out")
    ap.add_argument("--shader", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "shader"))
    a = ap.parse_args()
    _, poses, _ = parse_foit(open(a.foit, "rb").read())
    art = open(a.artpt, "rb").read()
    shape = [s for s in poses[a.pose]["shapes"] if s["art"]][0]
    sh = Shader(a.shader, a.palette_dds)
    out = sh.color(decode_planes(art, shape), shape)
    ys, xs = np.where(out[:, :, 3] > 0)
    Image.fromarray(out[ys.min():ys.max() + 1, xs.min():xs.max() + 1], "RGBA").save(a.out)
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
