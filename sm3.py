#!/usr/bin/env python3
"""
sm3.py — a small, vectorized Shader Model 3 (vs_3_0 / ps_3_0) interpreter.

Enough of D3D9 SM3 to run Skullgirls' character vertex + pixel shaders offline
and reproduce the game's render from captured bytecode + constants + textures
(see SPRITE_PIPELINE.md). Registers are numpy arrays of shape (N,4) so
one call shades N vertices / fragments at once.

Not a general/complete SM3 implementation — it covers the opcodes and modifiers
these shaders actually use, validated against a live capture.
"""
import struct
import numpy as np

# register file types (5-bit, split across the token)
R_TEMP, R_INPUT, R_CONST, R_ADDR, R_TEXTURE = 0, 1, 2, 3, 3
R_RASTOUT, R_ATTROUT, R_OUTPUT, R_CONSTINT = 4, 5, 6, 7
R_COLOROUT, R_DEPTHOUT, R_SAMPLER, R_CONSTBOOL = 8, 9, 10, 11
R_LOOP, R_MISCTYPE, R_LABEL, R_PREDICATE = 15, 17, 18, 19

OPC = {
    0x00: "nop", 0x01: "mov", 0x02: "add", 0x03: "sub", 0x04: "mad",
    0x05: "mul", 0x06: "rcp", 0x07: "rsq", 0x08: "dp3", 0x09: "dp4",
    0x0a: "min", 0x0b: "max", 0x0c: "slt", 0x0d: "sge", 0x0e: "exp",
    0x0f: "log", 0x10: "lit", 0x11: "dst", 0x12: "lrp", 0x13: "frc",
    0x18: "cnd", 0x1f: "dcl", 0x20: "pow", 0x23: "abs", 0x24: "nrm",
    0x25: "sincos", 0x2e: "mova", 0x40: "texcoord", 0x42: "texld", 0x51: "def",
    0x58: "cmp", 0x5a: "dp2add", 0x5c: "dsx", 0x5d: "dsy", 0x5f: "texldl",
}


def _rtype(tok):
    return ((tok >> 28) & 0x7) | ((tok >> 8) & 0x18)


class Src:
    __slots__ = ("rtype", "num", "swz", "mod", "rel", "relswz")

    def __init__(self, tok, rel=None):
        self.rtype = _rtype(tok)
        self.num = tok & 0x7ff
        self.swz = (tok >> 16) & 0xff
        self.mod = (tok >> 24) & 0xf
        self.rel = (tok & 0x2000) != 0           # relative-address flag (bit 13)
        self.relswz = None
        if rel is not None:
            self.relswz = (rel >> 16) & 3         # a0 component used for indexing


class Dst:
    __slots__ = ("rtype", "num", "mask", "sat")

    def __init__(self, tok):
        self.rtype = _rtype(tok)
        self.num = tok & 0x7ff
        self.mask = (tok >> 16) & 0xf
        self.sat = (tok >> 20) & 0x1


class Ins:
    __slots__ = ("op", "dst", "srcs", "extra")

    def __init__(self, op):
        self.op = op
        self.dst = None
        self.srcs = []
        self.extra = None


def parse(bytecode):
    """Parse SM3 bytecode -> (version_str, [Ins], {const_num: (4,) float})."""
    ver = struct.unpack_from("<I", bytecode, 0)[0]
    kind = "ps" if (ver >> 16) == 0xffff else "vs"
    vs = f"{kind}_{(ver >> 8) & 0xff}_{ver & 0xff}"
    ins, defs = [], {}
    i = 4
    n = len(bytecode)
    while i + 4 <= n:
        tok = struct.unpack_from("<I", bytecode, i)[0]
        op = tok & 0xffff
        if op == 0xffff:
            break
        if op == 0xfffe:                       # comment
            i += 4 + ((tok >> 16) & 0x7fff) * 4
            continue
        length = (tok >> 24) & 0xf
        name = OPC.get(op, f"op{op:x}")
        if op == 0x51:                         # def cN, f,f,f,f
            reg = struct.unpack_from("<I", bytecode, i + 4)[0] & 0x7ff
            defs[reg] = np.array(struct.unpack_from("<4f", bytecode, i + 8), np.float64)
            i += 4 + 5 * 4
            continue
        if op == 0x1f:                         # dcl usage, reg
            usage = struct.unpack_from("<I", bytecode, i + 4)[0]
            reg = struct.unpack_from("<I", bytecode, i + 8)[0]
            it = Ins("dcl")
            it.dst = Dst(reg)
            it.extra = usage
            ins.append(it)
            i += 4 + 2 * 4
            continue
        # generic: [dst][srcs...], where a src with the relative bit is followed
        # by an extra address-operand token (matrix-palette skinning in the VS).
        args = [struct.unpack_from("<I", bytecode, i + 4 + k * 4)[0]
                for k in range(length)]
        it = Ins(name)
        if args:
            it.dst = Dst(args[0])
            j = 1
            while j < len(args):
                stok = args[j]
                if stok & 0x2000 and j + 1 < len(args):     # relative addressing
                    it.srcs.append(Src(stok, args[j + 1])); j += 2
                else:
                    it.srcs.append(Src(stok)); j += 1
        ins.append(it)
        i += 4 + length * 4
    return vs, ins, defs


# ── execution ────────────────────────────────────────────────────────────────

_CHAN = {0: 0, 1: 1, 2: 2, 3: 3}


def _swizzle(v, swz):
    a = swz & 3, (swz >> 2) & 3, (swz >> 4) & 3, (swz >> 6) & 3
    return v[:, list(a)]


def _srcmod(v, mod):
    if mod == 0:      return v
    if mod == 1:      return -v                      # negate
    if mod == 0xb:    return np.abs(v)               # abs
    if mod == 0xc:    return -np.abs(v)              # abs-negate
    if mod == 2:      return v - 0.5                 # bias
    if mod == 4:      return 2 * v - 1               # sign(_bx2)
    if mod == 5:      return -(2 * v - 1)
    if mod == 7:      return 2 * v                   # x2
    if mod == 8:      return -2 * v
    raise NotImplementedError(f"src mod {mod}")


class Interp:
    def __init__(self, ins, defs, consts, samplers=None, N=1):
        self.ins = ins
        self.N = N
        self.reg = {R_TEMP: {}, R_INPUT: {}, R_OUTPUT: {}, R_COLOROUT: {},
                    R_RASTOUT: {}, R_ATTROUT: {}, R_PREDICATE: {}}
        self.const = {}
        # app-set constants first, then def'd constants OVERRIDE them: a `def`
        # register is immutable in D3D — SetShaderConstantF can't change it, and
        # a capture reads garbage/0 for those slots. Defs must win.
        for k, v in consts.items():
            self.const[k] = np.tile(np.asarray(v, np.float64), (N, 1))
        for k, v in defs.items():
            self.const[k] = np.tile(v, (N, 1))
        # contiguous const array for relative-addressed gather (c[a0+n])
        self._cmax = max(self.const) if self.const else 0
        self._carr = np.zeros((self._cmax + 1, 4))
        for k, v in self.const.items():
            self._carr[k] = v[0]
        self.samplers = samplers or {}

    def _get(self, s: Src):
        if s.rtype == R_CONST:
            if s.rel:                              # c[num + a0.<comp>], per-vertex
                a0 = self.reg.get(R_ADDR, {}).get(0, np.zeros((self.N, 4)))
                idx = s.num + a0[:, s.relswz or 0].astype(int)
                idx = np.clip(idx, 0, self._cmax)
                base = self._carr[idx]
            else:
                base = self.const.get(s.num)
                if base is None:
                    base = np.zeros((self.N, 4))
        elif s.rtype == R_TEMP:
            base = self.reg[R_TEMP].get(s.num, np.zeros((self.N, 4)))
        elif s.rtype == R_INPUT:
            base = self.reg[R_INPUT].get(s.num, np.zeros((self.N, 4)))
        else:
            base = self.reg.get(s.rtype, {}).get(s.num, np.zeros((self.N, 4)))
        return _srcmod(_swizzle(base, s.swz), s.mod)

    def _put(self, d: Dst, val):
        if d.sat:
            val = np.clip(val, 0.0, 1.0)
        bank = self.reg.setdefault(d.rtype, {})
        cur = bank.get(d.num)
        if cur is None:
            cur = np.zeros((self.N, 4))
        for ch in range(4):
            if d.mask & (1 << ch):
                cur[:, ch] = val[:, ch]
        bank[d.num] = cur

    def run(self):
        for it in self.ins:
            op = it.op
            if op == "dcl" or op == "nop":
                continue
            s = [self._get(x) for x in it.srcs]
            if op == "mov":       r = s[0]
            elif op == "mova":
                self.reg.setdefault(R_ADDR, {})[it.dst.num] = np.round(s[0])
                continue
            elif op == "add":     r = s[0] + s[1]
            elif op == "sub":     r = s[0] - s[1]
            elif op == "mul":     r = s[0] * s[1]
            elif op == "mad":     r = s[0] * s[1] + s[2]
            elif op == "min":     r = np.minimum(s[0], s[1])
            elif op == "max":     r = np.maximum(s[0], s[1])
            elif op == "frc":     r = s[0] - np.floor(s[0])
            elif op == "rcp":
                r = np.where(s[0] != 0, 1.0 / np.where(s[0] == 0, 1, s[0]), 0.0)
            elif op == "rsq":
                a = np.abs(s[0]); r = np.where(a != 0, 1.0/np.sqrt(np.where(a == 0, 1, a)), 0.0)
            elif op == "dp3":
                d = np.sum(s[0][:, :3] * s[1][:, :3], 1, keepdims=True); r = np.tile(d, (1, 4))
            elif op == "dp4":
                d = np.sum(s[0] * s[1], 1, keepdims=True); r = np.tile(d, (1, 4))
            elif op == "dp2add":
                d = (s[0][:, :2] * s[1][:, :2]).sum(1, keepdims=True) + s[2][:, :1]
                r = np.tile(d, (1, 4))
            elif op == "slt":     r = (s[0] < s[1]).astype(np.float64)
            elif op == "sge":     r = (s[0] >= s[1]).astype(np.float64)
            elif op == "cmp":     r = np.where(s[0] >= 0, s[1], s[2])
            elif op == "cnd":     r = np.where(s[0] > 0.5, s[1], s[2])
            elif op == "lrp":     r = s[0] * (s[1] - s[2]) + s[2]
            elif op == "abs":     r = np.abs(s[0])
            elif op == "exp":     r = np.exp2(s[0])
            elif op == "log":
                r = np.where(s[0] != 0, np.log2(np.abs(np.where(s[0] == 0, 1, s[0]))), -np.inf)
            elif op == "pow":
                r = np.tile(np.power(np.abs(s[0][:, :1]), s[1][:, :1]), (1, 4))
            elif op == "nrm":
                l = np.sqrt(np.sum(s[0][:, :3]**2, 1, keepdims=True))
                r = np.zeros_like(s[0]); r[:, :3] = s[0][:, :3] / np.where(l == 0, 1, l)
            elif op == "texld":
                r = self._texld(it, s)
            else:
                raise NotImplementedError(f"opcode {op}")
            self._put(it.dst, r)
        return self.reg

    def _texld(self, it, s):
        coord = s[0]
        samp = it.srcs[1].num
        tex = self.samplers.get(samp)
        if tex is None:
            return np.zeros((self.N, 4))
        return tex.sample(coord[:, 0], coord[:, 1])


class Tex:
    """A 2D texture with bilinear filtering + clamp addressing (matches the
    game's captured sampler state: mag/min LINEAR, address CLAMP)."""
    def __init__(self, rgba, linear=True):
        self.img = rgba.astype(np.float64) / 255.0   # (H,W,4) in 0..1
        self.h, self.w = rgba.shape[:2]
        self.linear = linear

    def sample(self, u, v):
        x = np.clip(u, 0, 1) * self.w - 0.5
        y = np.clip(v, 0, 1) * self.h - 0.5
        if not self.linear:
            xi = np.clip(np.round(x).astype(int), 0, self.w - 1)
            yi = np.clip(np.round(y).astype(int), 0, self.h - 1)
            return self.img[yi, xi]
        x0 = np.floor(x); y0 = np.floor(y)
        fx = (x - x0)[:, None]; fy = (y - y0)[:, None]
        x0i = np.clip(x0.astype(int), 0, self.w - 1)
        x1i = np.clip(x0.astype(int) + 1, 0, self.w - 1)
        y0i = np.clip(y0.astype(int), 0, self.h - 1)
        y1i = np.clip(y0.astype(int) + 1, 0, self.h - 1)
        a = self.img[y0i, x0i]; b = self.img[y0i, x1i]
        c = self.img[y1i, x0i]; d = self.img[y1i, x1i]
        return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


class DirectTex:
    """A 'sampler' that ignores coordinates and returns a fixed per-fragment
    RGBA — used to feed the pixel shader a flat sprite's own (lineart, palV,
    palU) as if it were the atlas sample, so the real shader colour path runs
    per pixel without any geometry."""
    def __init__(self, rgba01):
        self.v = rgba01                      # (N,4) float 0..1

    def sample(self, u, v):
        return self.v


if __name__ == "__main__":
    import sys
    v, ins, defs = parse(open(sys.argv[1], "rb").read())
    print(f"{v}: {len(ins)} instructions, {len(defs)} defs")
    from collections import Counter
    print(Counter(i.op for i in ins).most_common())
