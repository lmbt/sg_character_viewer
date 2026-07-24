#!/usr/bin/env python3
"""lovebeam.py — turn foolia's LoveDrill (LP/MP/HP Ringlet Spike) into a
full-screen laser BEAM that uses Peacock's laser SPRITE but foolia's OWN
native projectile entity.

THE KEY LESSON (learned the hard way — see LOVEBEAM.md for the full 10-build
journey): you cannot make a projectile hit by *transplanting* another
character's spawned-entity record into this character. A cross-character child
clone renders on screen but the engine never arms its collision (confirmed in
live memory: the boxes load into the clone's frame contents yet never go
"live"), and some donor entities won't even spawn. What DOES work is to reuse
one of THIS character's already-working projectile entities and change only its
cosmetic + numeric data:

  1. Build a wide beam sprite by tiling Peacock's 320px beam-segment sprite
     SEGMENTS times at the RLE-plane level (the stored planes tile cleanly
     left-to-right), append it to foolia's .art (resident pool — preserves the
     gapless chain law, ART_FORMAT.md §1).
  2. Append ONE new pose that draws that wide sprite and carries ONE
     full-length hitbox (`[-22, 90, -3, 2239]`). Hitboxes ride the pose, so the
     box is exactly as wide as the sprite.
  3. Reskin foolia's NATIVE drill child (index 0) — repoint every drawn cel to
     the wide pose. The drill entity keeps all of its own proven machinery: it
     spawns, its collision arms, it deals damage, it expires, and it releases
     the one-live-instance lock so the move is reusable.
  4. Zero the drill's per-connect hitstop (`var52 += 12`) so nothing about the
     single wide entity can drift.
  5. Rewrite LoveDrill's three strength-gated 48c3f0 spawn lists to a single
     node each: spawn the (now beam-shaped) drill child once, at gun height.

Everything here is a pure static-tools edit (foitc + artc + attrspawn +
gfspack). No memory modification is needed to REPRODUCE this — only to have
DISCOVERED the recipe. See LOVEBEAM.md §"Do you need memory modification?".

Usage:
    lovebeam.py <target.foit> <peacock.foit> <target.art> <peacock.art> <outdir>

Outputs <outdir>/<target>.foit and <outdir>/<target>.art. Ship the foit via the
characters-win.gfs shadow and the art by repacking characters-art.gfs
(README.md §4). Byte sizes change ⇒ FULL game restart to load.
"""
import copy
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import artc
import attrspawn
import foitc
from art_sprite import decode_planes

SEGMENTS = 7                         # 320px beam segments tiled into one sprite
SEG_STEP = 320                       # segment/strip width in pixels
BEAM_SRC_POSE_0B = 1648              # Peacock ArgusBigLaser hit pose (20x3 tiles)
BEAM_HIT = [-22, 90, -3, 319]        # one segment's box; extended to full width
DRILL_CHILD = 0                      # foolia's native drill spawnable
LOVEDRILL_STATE, SPAWN_CEL = 146, 9  # state + cel that holds the drill spawn list
SPAWN_XY = (173, -178)               # gun height, in front of foolia


def build_wide_pose(pk_root, pk_art, out_art):
    """Tile Peacock's beam segment SEGMENTS×; append sprite bytes to out_art;
    return a new pose dict drawing it with one full-width hitbox."""
    src = pk_root["poses"][BEAM_SRC_POSE_0B]
    sh = src["shapes"][0]
    assert (sh["cols"], sh["rows"], sh["tiles"]) == (20, 3, 60), sh
    W = sh["tiles"] * 16
    tiled = []
    for pl in decode_planes(pk_art, sh):            # 3 stored RLE strips, 16 rows
        rows = bytearray()
        for y in range(16):
            row = pl[y * W:(y + 1) * W]
            for r in range(sh["rows"]):             # each tile-row repeats ×SEGMENTS
                rows += row[r * SEG_STEP:(r + 1) * SEG_STEP] * SEGMENTS
        tiled.append(bytes(rows))
    encs = [artc.rle_encode(p) for p in tiled]
    art_key = [len(out_art), *map(len, encs)]
    out_art += b"".join(encs)

    pose = copy.deepcopy(src)
    s0 = pose["shapes"][0]
    ntiles = sh["tiles"] * SEGMENTS
    s0["cols"] = sh["cols"] * SEGMENTS
    s0["total"] = s0["tiles"] = ntiles
    s0["bitmap"] = (b"\xff" * (ntiles // 8)
                    + (bytes([(1 << (ntiles % 8)) - 1]) if ntiles % 8 else b"")).hex()
    s0["art"] = art_key
    pose["hit"] = [[BEAM_HIT[0], BEAM_HIT[1], BEAM_HIT[2],
                    BEAM_HIT[3] + (SEGMENTS - 1) * SEG_STEP]]
    return pose, sum(map(len, encs))


def main(target_foit, peacock_foit, target_art, peacock_art, outdir):
    tgt = foitc.decompile(open(target_foit, "rb").read())
    pk = foitc.decompile(open(peacock_foit, "rb").read())
    tgt_root, pk_root = tgt["root"], pk["root"]
    pk_art = open(peacock_art, "rb").read()
    out_art = bytearray(open(target_art, "rb").read())

    # 1-2. wide beam sprite + pose
    pose, nbytes = build_wide_pose(pk_root, pk_art, out_art)
    tgt_root["poses"].append(pose)
    wide_1b = len(tgt_root["poses"])                # 1-based pose index
    print(f"wide beam pose {wide_1b}: {pose['shapes'][0]['cols']*16}px wide, "
          f"hit {pose['hit'][0]}, sprite {nbytes}B")

    # 3. reskin foolia's native drill child to the wide pose. Keep the cel
    # triplet SLOT structure — the drill draws from slot 1 and leaves several
    # cels intentionally empty (its invisible pre-eruption frames). Writing a
    # pose into the empty cels' slot 0 crashed the match (null pose deref).
    drill = tgt_root["children"][DRILL_CHILD]
    for cel in drill["frames"][0]["cels"]:
        cel["tri"] = [wide_1b if t else 0 for t in cel["tri"]]
    print(f"drill child {DRILL_CHILD} cels retargeted to pose {wide_1b}")

    # 4. zero the per-connect attacker hitstop (`var52 += 12` / `:= 12`) so the
    # single wide entity cannot linger; the final-hit launcher accent (55/28)
    # is left intact. var52 = attacker hitstop frames (property VM, attrspawn).
    TWELVE = struct.pack("<f", 12.0)
    for cel in drill["frames"][0]["cels"]:
        b = bytearray(bytes.fromhex(cel["attr"]))
        for tag, nodes in attrspawn.iter_chains(cel["attr"]):
            if not tag.endswith(("hitA", "hitB")):
                continue
            for nd in nodes:
                if not (nd["c"] & 1 and int(nd["vc"], 16) == 52
                        and nd["op"] in (1, 2)):        # := or +=
                    continue
                vals = nd["at"] + 5
                if nd["a"] == 0 and bytes.fromhex(nd["va"]) == TWELVE:
                    b[vals:vals + 4] = bytes(4)
                alen = 1 if nd["a"] & 1 else 4
                if nd["b"] == 0 and bytes.fromhex(nd["vb"]) == TWELVE:
                    b[vals + alen:vals + alen + 4] = bytes(4)
        cel["attr"] = bytes(b).hex()
    print("per-connect hitstop (var52 += 12) zeroed")

    # 5. rewrite LoveDrill cel[9]'s three strength-gated 48c3f0 lists to one
    # node each: spawn the drill child once at gun height. Keep the drill's own
    # spawn-node initializer chain (var57:=0 = the working anchor mode; live
    # SkullBall confirmed a hitting Filia projectile spawns with var57=0, not
    # Peacock's var57:=1 which anchors to a parent point foolia never sets).
    init_chain = attrspawn.cond_bytes(
        tgt_root["frames"][LOVEDRILL_STATE]["cels"][SPAWN_CEL]["attr"], 0, 0)

    def node(child, xy, chain, cont):
        return (struct.pack("<H", child) + struct.pack("<i", xy[0])
                + struct.pack("<i", xy[1]) + bytes([2]) + chain + bytes([cont]))

    cel = tgt_root["frames"][LOVEDRILL_STATE]["cels"][SPAWN_CEL]
    blob = bytes.fromhex(cel["attr"])
    out, pos = bytearray(), 0
    for sl in attrspawn.parse_attr(cel["attr"]):
        out += blob[pos:sl["at"]]
        out += node(DRILL_CHILD, SPAWN_XY, init_chain, cont=0)
        pos = sl["nodes"][-1]["end"]                # drop the old drill nodes
    out += blob[pos:]
    cel["attr"] = bytes(out).hex()
    attrspawn.dump(cel["attr"], "LoveDrill c9")

    os.makedirs(outdir, exist_ok=True)
    base = os.path.splitext(os.path.basename(target_foit))[0]
    open(os.path.join(outdir, f"{base}.foit"), "wb").write(foitc.compile_foit(tgt))
    open(os.path.join(outdir, f"{base}.art"), "wb").write(out_art)
    print(f"wrote {outdir}/{base}.foit + .art")


if __name__ == "__main__":
    if len(sys.argv) != 6:
        sys.exit(__doc__)
    main(*sys.argv[1:])
