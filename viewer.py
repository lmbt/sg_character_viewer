#!/usr/bin/env python3
"""Skullgirls asset viewer — entry point.

Usage:
    python3 viewer.py --game-dir="/path/to/Steam/steamapps/common/Skullgirls"

Then open http://127.0.0.1:8080/ in your browser. Everything is read live
from the game's data01 archives; rendered sprites are cached under
sg_character_viewer/viewer_cache for the next run. See README.md here for details.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))       # sg_character_viewer/
sys.path.insert(0, HERE)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--game-dir", required=True,
                    help="Skullgirls install dir (the one containing data01/)")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--cache", default=os.path.join(HERE, "viewer_cache"))
    args = ap.parse_args()

    gamedir = args.game_dir
    if os.path.isdir(os.path.join(gamedir, "data01")):
        gamedir = os.path.join(gamedir, "data01")

    # fail fast, with one message per missing requirement
    problems = []
    if not os.path.isdir(gamedir):
        problems.append(f"game dir not found: {gamedir}")
    else:
        for gfs in ("characters-foits.gfs", "characters-art.gfs",
                    "characters-art-pt.gfs", "sprites.gfs"):
            if not os.path.isfile(os.path.join(gamedir, gfs)):
                problems.append(f"missing game archive: {os.path.join(gamedir, gfs)}")
    if not os.path.isfile(os.path.join(HERE, "live.html")):
        problems.append("missing package file: sg_character_viewer/live.html (incomplete checkout?)")
    if not os.path.isfile(os.path.join(HERE, "shader", "char_ps.bin")):
        problems.append(
            "missing shader/char_ps.bin — build it from your game install:\n"
            "        python sg_character_viewer/make_shader.py --game-dir "
            + repr(args.game_dir))
    try:
        import numpy, PIL  # noqa: F401
    except ImportError as e:
        problems.append(f"missing python dependency: {e.name} (run: uv sync)")
    if problems:
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        sys.exit(1)

    import viewer_server
    from http.server import ThreadingHTTPServer

    srv_args = argparse.Namespace(
        assets=os.path.join(args.cache, "_no_loose_assets"),   # gfs only
        gamedir=gamedir, cache=args.cache,
        shader=os.path.join(HERE, "shader"),
        html=os.path.join(HERE, "live.html"),
        port=args.port)
    os.makedirs(args.cache, exist_ok=True)
    viewer_server.Handler.app = viewer_server.App(srv_args)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), viewer_server.Handler)
    print(f"Skullgirls viewer: http://127.0.0.1:{args.port}/")
    print(f"  game data: {gamedir}")
    print(f"  cache:     {args.cache}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
