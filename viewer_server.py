#!/usr/bin/env python3
"""viewer_server.py — live asset viewer: reads Skullgirls game files directly,
renders sprites on demand, and caches results for the next run.

Flow (mirrors a fresh install):
  * client asks /api/characters      -> roster from foits + gfs (fast)
  * player selects a character       -> /api/char/<id>: parse .foit, discover
                                        moves abstractly (sg_moves), ~1s
  * player selects a move            -> /api/char/<id>/move/<name>: if the
                                        cache has it, served instantly; else
                                        missing poses render through the
                                        decode+shader pipeline into
                                        cache/<char>/poses/ (first time only)
  * app closes                       -> cache persists for the next run

Run via viewer.py (see README). Direct invocation for development:
  python3 viewer_server.py --gamedir <data01> [--assets <loose-dir>] [--port 8777]

Asset resolution order per character: loose files under --assets
(foits/characters/<c>.foit, art/characters/<c>.art[-pt], pal_dds/sprites/
<c>_1p.dds), else the game's gfs archives under --gamedir.
"""
import argparse
import json
import os
import re
import struct
import sys
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import unquote

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import numpy as np
from PIL import Image

import sg_moves
from foit_anim import parse_foit
from art_sprite import decode_planes, pick_art
from art_shade import Shader


def render_frame(poses, art_buffers, pose_idx, shader):
    """Composite every art layer of a pose (back-to-front by bit order), each
    decoded from whichever art file (.art / .art-pt) it actually lives in.
    Returns (cropped RGBA array, crop_x, crop_y) or None for empty poses."""
    shapes = [s for s in poses[pose_idx]["shapes"] if s["art"]]
    if not shapes:
        return None
    layers = []
    for shape in shapes:
        buf = pick_art(shape, art_buffers)
        layers.append(shader.color(decode_planes(buf, shape), shape))
    H = max(l.shape[0] for l in layers)
    W = max(l.shape[1] for l in layers)
    comp = np.zeros((H, W, 4), np.uint8)
    for out in layers:
        h, w = out.shape[:2]
        a = out[:, :, 3:4] / 255.0
        comp[:h, :w, :3] = (out[:, :, :3] * a + comp[:h, :w, :3] * (1 - a)).astype(np.uint8)
        comp[:h, :w, 3] = np.maximum(comp[:h, :w, 3], out[:, :, 3])
    ys, xs = np.where(comp[:, :, 3] > 128)
    if len(xs) == 0:
        return None
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    crop = comp[y0:y1 + 1, x0:x1 + 1]
    return crop, int(x0), int(y0)

# ---------------------------------------------------------------- gfs access
def gfs_index(path):
    """-> {entry_path: (offset, length)} for a Reverge .gfs archive."""
    with open(path, "rb") as f:
        def rq():
            return struct.unpack(">Q", f.read(8))[0]
        data_off = struct.unpack(">I", f.read(4))[0]
        ident = f.read(rq()).decode()
        assert ident == "Reverge Package File", ident
        f.read(rq())                              # version
        n = rq()
        entries = []
        for _ in range(n):
            p = f.read(rq()).decode()
            ln = rq()
            align = struct.unpack(">I", f.read(4))[0]
            entries.append((p, ln, align))
        out = {}
        pos = data_off
        for p, ln, align in entries:
            if align > 1:
                pos += (align - (pos % align)) % align
            out[p.replace("\\", "/")] = (pos, ln)
            pos += ln
        return out


def gfs_read(path, off, ln):
    with open(path, "rb") as f:
        f.seek(off)
        return f.read(ln)


class Assets:
    """Resolves per-character files from loose dirs or gfs; memory-caches
    art buffers for the session."""

    def __init__(self, assets_dir, gamedir):
        self.dir = assets_dir
        self.gamedir = gamedir
        self._gfs = {}
        self._art = {}
        self._lock = threading.Lock()

    def _gfs_idx(self, name):
        if name not in self._gfs:
            self._gfs[name] = gfs_index(os.path.join(self.gamedir, name))
        return self._gfs[name]

    def roster(self):
        chars = set()
        loose = os.path.join(self.dir, "foits", "characters")
        if os.path.isdir(loose):
            chars |= {f[:-5] for f in os.listdir(loose)
                      if f.endswith(".foit") and not f.startswith("_")}
        try:
            chars |= {os.path.basename(p)[:-5]
                      for p in self._gfs_idx("characters-foits.gfs")
                      if p.endswith(".foit") and "characters/" in p}
        except (FileNotFoundError, AssertionError):
            pass
        chars.discard("hitspark")
        return sorted(chars)

    def _find(self, rel, gfs_name):
        loose = os.path.join(self.dir, rel)
        if os.path.exists(loose):
            return open(loose, "rb").read()
        idx = self._gfs_idx(gfs_name)
        for p, (off, ln) in idx.items():
            if p.endswith(rel.split("/", 1)[-1]) or p.endswith(rel):
                return gfs_read(os.path.join(self.gamedir, gfs_name), off, ln)
        raise FileNotFoundError(rel)

    def foit(self, char):
        return self._find(f"foits/characters/{char}.foit", "characters-foits.gfs")

    def drop_except(self, char):
        """Free art buffers of every character except `char`."""
        with self._lock:
            for other in [k for k in self._art if k != char]:
                del self._art[other]
                sys.stderr.write(f"unloaded {other} art from memory\n")

    def art(self, char):
        self.drop_except(char)
        with self._lock:
            if char not in self._art:
                self._art[char] = [
                    self._find(f"art/characters/{char}.art-pt", "characters-art-pt.gfs"),
                    self._find(f"art/characters/{char}.art", "characters-art.gfs"),
                ]
            return self._art[char]

    def palette(self, char, variant=1):
        rel = f"pal_dds/sprites/{char}_{variant}p.dds"
        loose = os.path.join(self.dir, rel)
        if os.path.exists(loose):
            return loose
        idx = self._gfs_idx("sprites.gfs")
        for p, (off, ln) in idx.items():
            if p.endswith(f"{char}_{variant}p.dds"):
                tmp = os.path.join(self.cache_tmp, f"{char}_{variant}p.dds")
                os.makedirs(os.path.dirname(tmp), exist_ok=True)
                with open(tmp, "wb") as f:
                    f.write(gfs_read(os.path.join(self.gamedir, "sprites.gfs"), off, ln))
                return tmp
        raise FileNotFoundError(rel)


# ---------------------------------------------------------------- character
class Character:
    def __init__(self, assets, char, shader_dir, cache_dir):
        self.assets = assets
        self.char = char
        self.cache = os.path.join(cache_dir, char)
        root, poses, _ = parse_foit(assets.foit(char))
        self.root, self.poses = root, poses
        self.labels = root["labels"]
        self.idx = {l: i for i, l in enumerate(self.labels)}
        # complete moveset from the link graph — every drawn state, unique
        # continuations auto-chained (sg_moves.discover_all); no curated lists
        discovered = sg_moves.discover_all(root, self.labels)
        self.entries = {name: (chain, group) for name, chain, group in discovered}
        self.order = [name for name, _, _ in discovered]
        self.shader = Shader(shader_dir, assets.palette(char))
        self._render_lock = threading.Lock()

    @staticmethod
    def _safe(mv):
        return mv.replace(".", "_").replace("+", "_").replace("/", "_")

    def move_list(self):
        out = []
        for mv in self.order:
            chain, group = self.entries[mv]
            runs = sg_moves.runs_for(self.root, self.idx, chain)
            if not runs:
                continue
            meta = os.path.join(self.cache, "moves", self._safe(mv) + ".json")
            out.append({"id": mv, "group": group, "frames": len(runs),
                        "chain": chain if len(chain) > 1 else None,
                        "cached": os.path.exists(meta)})
        return out

    def _pose_png(self, pi):
        """Render (or reuse) one pose sprite; poses are shared across moves,
        so the cache is per-pose — states reusing a drawing cost nothing."""
        pdir = os.path.join(self.cache, "poses")
        fp = os.path.join(pdir, f"{pi}.png")
        jp = os.path.join(pdir, f"{pi}.json")
        if os.path.exists(jp):
            return json.load(open(jp))
        res = render_frame(self.poses, self.assets.art(self.char), pi, self.shader)
        if res is None:
            return None
        crop, ox, oy = res
        os.makedirs(pdir, exist_ok=True)
        Image.fromarray(crop, "RGBA").save(fp)
        info = {"img": f"/cache/{self.char}/poses/{pi}.png",
                "w": int(crop.shape[1]), "h": int(crop.shape[0]), "ox": ox, "oy": oy}
        json.dump(info, open(jp, "w"))
        return info

    def move(self, mv):
        """Assemble (rendering any missing poses) one move. Returns meta."""
        mdir = os.path.join(self.cache, "moves")
        meta_path = os.path.join(mdir, self._safe(mv) + ".json")
        if os.path.exists(meta_path):
            return json.load(open(meta_path))
        with self._render_lock:
            if os.path.exists(meta_path):          # raced
                return json.load(open(meta_path))
            chain, _ = self.entries.get(mv, ([mv], None))
            runs = sg_moves.runs_for(self.root, self.idx, chain)
            frames = []
            for pi, dur in runs:
                info = self._pose_png(pi)
                if info is None:
                    continue
                pose = self.poses[pi]
                frames.append({**info, "dur": dur,
                               "hurt": pose["hurt"], "hit": pose["hit"],
                               "push": [pose["push"][0]] if pose["push"] else []})
            meta = {"id": mv, "chain": chain, "frames": frames}
            os.makedirs(mdir, exist_ok=True)
            json.dump(meta, open(meta_path, "w"))
            return meta


# ---------------------------------------------------------------- http
class App:
    def __init__(self, args):
        self.assets = Assets(args.assets, args.gamedir)
        self.assets.cache_tmp = os.path.join(args.cache, "_tmp")
        self.cache = args.cache
        self.shader_dir = args.shader
        self.html = open(args.html).read()
        self._chars = {}
        self._lock = threading.Lock()

    def char(self, c):
        with self._lock:
            if c not in self._chars:
                # single-character residency: drop the previously selected
                # character's parsed data before loading the new one
                for other in [k for k in self._chars if k != c]:
                    del self._chars[other]
                self.assets.drop_except(c)
                self._chars[c] = Character(self.assets, c, self.shader_dir,
                                           self.cache)
            return self._chars[c]


class Handler(BaseHTTPRequestHandler):
    app: App = None

    def _send(self, code, body, ctype="application/json", cache=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if cache:   # rendered poses never change once written
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *a):
        sys.stderr.write("%s\n" % (fmt % a))

    def do_GET(self):
        app = self.app
        path = unquote(self.path.split("?", 1)[0])
        try:
            if path in ("/", "/index.html"):
                return self._send(200, app.html, "text/html; charset=utf-8")
            if path == "/api/characters":
                cached = lambda c: os.path.isdir(os.path.join(app.cache, c))
                return self._send(200, [{"id": c, "cached": cached(c)}
                                        for c in app.assets.roster()])
            m = re.match(r"^/api/char/([\w-]+)$", path)
            if m:
                return self._send(200, {"character": m.group(1),
                                        "moves": app.char(m.group(1)).move_list()})
            m = re.match(r"^/api/char/([\w-]+)/move/(.+)$", path)
            if m:
                return self._send(200, app.char(m.group(1)).move(m.group(2)))
            m = re.match(r"^/cache/(.+)$", path)
            if m:
                # resolve inside the cache dir and reject anything that escapes
                # it (absolute paths, .., symlinks) — this serves local files
                base = os.path.realpath(app.cache)
                fp = os.path.realpath(os.path.join(base, m.group(1).lstrip("/")))
                if (fp == base or fp.startswith(base + os.sep)) and os.path.isfile(fp):
                    return self._send(200, open(fp, "rb").read(), "image/png", cache=True)
            self._send(404, {"error": "not found"})
        except FileNotFoundError as e:
            self._send(404, {"error": f"asset missing: {e}"})
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send(500, {"error": str(e)})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gamedir", required=True, help="Skullgirls data01 dir (gfs archives)")
    ap.add_argument("--assets", default=os.path.join(_HERE, "_no_loose_assets"),
                    help="optional dir with loose foits/ art/ pal_dds/ (checked first)")
    ap.add_argument("--cache", default=os.path.join(_HERE, "viewer_cache"))
    ap.add_argument("--shader", default=os.path.join(_HERE, "shader"))
    ap.add_argument("--html", default=os.path.join(_HERE, "live.html"))
    ap.add_argument("--port", type=int, default=8777)
    args = ap.parse_args()
    os.makedirs(args.cache, exist_ok=True)
    Handler.app = App(args)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"viewer server: http://127.0.0.1:{args.port}/  (cache: {args.cache})")
    srv.serve_forever()


if __name__ == "__main__":
    main()
