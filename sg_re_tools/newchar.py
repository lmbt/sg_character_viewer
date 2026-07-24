#!/usr/bin/env python3
"""newchar.py — clone a Skullgirls character into a new named roster slot.

Duplicates every *name-derived* asset a character needs to load and be
selectable, under a new name, and stages the files per target `.gfs` archive
so `gfspack.py` can inject them. Optionally zeroes collision boxes in the clone.

A Skullgirls character is, mechanically, a **name** plus a set of files whose
paths embed that name (see sg_re_tools/README.md §4 — the roster is
data-driven). The playable-critical, name-derived set:

  package                 internal path                       role
  characters-foits.gfs    characters/_char_foits.txt          roster list
  (→ shadow via -win)     characters/<name>.foit              animation/collision
  characters-win.gfs      characters/<name>.snd-wav           voice
  characters-art.gfs      characters/<name>.art               sprite pixels
  characters-art-pt.gfs   characters/<name>.art-pt            sprite pixels
  sprites.gfs             sprites/<name>_<N>p.dds              palettes
                          sprites/character_select_<name>.*   select sprite
  ui-win.gfs              ui/Win/Textures/charselect/*<name>* select-screen art

Story mode, art gallery, attract mode, stage cameos and VO are cosmetic and
skipped. The clone reuses the source's visuals/audio verbatim; only the name
(and, with --zero-*, the collision) changes.

Usage:
  newchar.py clone <data01_dir> <src> <dst> <out_dir>
                   [--zero-hit] [--zero-hurt] [--zero-push] [--replace NAME]

--replace NAME swaps NAME out of the roster in place of appending <dst>.
IMPORTANT (learned the hard way): the character-select loader stages each
select DDS through a fixed-capacity scratch arena (FUN_004f3a20 returns NULL
when full, unchecked -> memcpy-to-0 crash at sg+0x6CAD2E). Appending a 21st
character or replacing a small-assets character (fukua: 256K select DDS) with
a big-assets clone (filia: 1M) overflows it. Replace a character whose assets
are >= the source's (filia-sized: double, eliza, cerebella, peacock, ...).

Then repack each staged archive (printed at the end), e.g.:
  gfspack.py <data01>/characters-win.gfs <out>/characters-win <out>/characters-win.gfs
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import foitc                                              # noqa: E402

MAGIC = b"Reverge Package File"


# ── minimal gfs reader (entry list + extract) ────────────────────────────────

def gfs_entries(path):
    f = open(path, "rb")
    (data_offset,) = struct.unpack(">I", f.read(4))
    (mlen,) = struct.unpack(">Q", f.read(8))
    if f.read(mlen) != MAGIC:
        raise ValueError(f"{path}: not a GFS archive")
    (vlen,) = struct.unpack(">Q", f.read(8)); f.read(vlen)
    (count,) = struct.unpack(">Q", f.read(8))
    entries = {}
    offset = data_offset
    for _ in range(count):
        (plen,) = struct.unpack(">Q", f.read(8))
        p = f.read(plen).decode("utf-8")
        size, align = struct.unpack(">QI", f.read(12))
        if align and offset % align:
            offset += align - offset % align
        entries[p] = (offset, size)
        offset += size
    return f, entries


def extract(f, entries, internal_path):
    off, size = entries[internal_path]
    f.seek(off)
    return f.read(size)


# ── clone ────────────────────────────────────────────────────────────────────

def rewrite_spr_name(data, src, dst):
    """A .spr.msb embeds its own sprite name as the 2nd pascal string
    (u64 big-endian length + bytes; see SkullMod's SPR parser). A naive
    byte-copy leaves the source's name inside, which crashes the loader when
    the file is opened under a different name. Rewrite that name. All later
    offsets are array indices, not absolute file positions, so changing the
    length is safe.
    """
    def pstr(off):
        (ln,) = struct.unpack_from(">Q", data, off)
        return off + 8, ln
    # pascal1 = version, pascal2 = sprite name
    p, ln1 = pstr(0)
    name_len_off = p + ln1              # start of the 2nd pascal string
    p2, ln2 = pstr(name_len_off)
    name = data[p2:p2 + ln2].decode("latin1")
    want = name.replace(src, dst)
    if want == name:
        return data                    # nothing to change
    enc = want.encode("latin1")
    return (data[:name_len_off] + struct.pack(">Q", len(enc)) + enc
            + data[p2 + ln2:])


def zero_boxes(foit_bytes, zero_hit, zero_hurt, zero_push):
    doc = foitc.decompile(foit_bytes)
    keys = ([("hit",) if zero_hit else ()][0]
            + (("hurt",) if zero_hurt else ())
            + (("push",) if zero_push else ()))
    n = 0
    for pose in doc["root"]["poses"] or []:
        for k in keys:
            for box in pose[k]:
                box[:] = [0, 0, 0, 0]
                n += 1
    return foitc.compile_foit(doc), n


def stage(out_dir, pkg, internal_path, data):
    dst = os.path.join(out_dir, pkg, *internal_path.split("/"))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        f.write(data)


def clone(data01, src, dst, out_dir, zero_hit, zero_hurt, zero_push,
          replace=None):
    def arch(name):
        return os.path.join(data01, name)

    staged = {}   # pkg -> list of internal paths

    def put(pkg, internal_path, data):
        stage(out_dir, pkg, internal_path, data)
        staged.setdefault(pkg, []).append(internal_path)

    # 1. roster list (append dst, or swap --replace NAME -> dst in place)
    #    + foit (+ optional zeroing) + voice
    f, e = gfs_entries(arch("characters-foits.gfs"))
    roster = extract(f, e, "characters/_char_foits.txt").decode("latin1")
    names = [ln.strip() for ln in roster.replace("\r", "\n").split("\n") if ln.strip()]
    if replace:
        if replace not in names:
            raise SystemExit(f"--replace {replace}: not in roster {names}")
        names[names.index(replace)] = dst
    elif dst not in names:
        names.append(dst)
    # preserve the original's no-trailing-newline style
    put("characters-win", "characters/_char_foits.txt",
        "\n".join(names).encode("latin1"))

    foit = extract(f, e, f"characters/{src}.foit")
    if zero_hit or zero_hurt or zero_push:
        foit, nz = zero_boxes(foit, zero_hit, zero_hurt, zero_push)
        print(f"  zeroed {nz} boxes in {dst}.foit")
    put("characters-win", f"characters/{dst}.foit", foit)
    f.close()

    f, e = gfs_entries(arch("characters-win.gfs"))
    if f"characters/{src}.snd-wav" in e:
        put("characters-win", f"characters/{dst}.snd-wav",
            extract(f, e, f"characters/{src}.snd-wav"))
    f.close()

    # 1b. JP voice pack
    jp = arch("characters_jp-win.gfs")
    if os.path.exists(jp):
        f, e = gfs_entries(jp)
        if f"characters/{src}.snd-wav_jpvoice" in e:
            put("characters_jp-win", f"characters/{dst}.snd-wav_jpvoice",
                extract(f, e, f"characters/{src}.snd-wav_jpvoice"))
        f.close()

    # 2. art / art-pt
    for pkg, ext in (("characters-art", "art"), ("characters-art-pt", "art-pt")):
        f, e = gfs_entries(arch(f"{pkg}.gfs"))
        put(pkg, f"characters/{dst}.{ext}",
            extract(f, e, f"characters/{src}.{ext}"))
        f.close()

    # 3. palettes + select sprite (sprites.gfs)
    f, e = gfs_entries(arch("sprites.gfs"))
    for p in list(e):
        base = p.rsplit("/", 1)[-1]
        newp = None
        if base.startswith(f"{src}_") and base.endswith("p.dds"):      # <src>_Np.dds
            newp = p.replace(f"{src}_", f"{dst}_", 1)
        elif base.startswith(f"character_select_{src}."):
            newp = p.replace(f"character_select_{src}.",
                             f"character_select_{dst}.", 1)
        if newp:
            blob = extract(f, e, p)
            if newp.endswith(".spr.msb"):
                blob = rewrite_spr_name(blob, f"character_select_{src}",
                                        f"character_select_{dst}")
            put("sprites", newp, blob)
    f.close()

    # 4. charselect textures + announcer confirm sounds (ui-win.gfs)
    f, e = gfs_entries(arch("ui-win.gfs"))
    for p in list(e):
        newp = None
        if "charselect/" in p and (f"_{src}0" in p or f"_{src}_" in p
                                   or f"_{src}." in p):
            newp = p.replace(f"_{src}", f"_{dst}")
        elif "/UISound/" in p and f"charconfirm.{src}." in p.rsplit("/", 1)[-1]:
            newp = p.replace(f"charconfirm.{src}.", f"charconfirm.{dst}.")
        elif "/UISound/" in p and (p.endswith(f".{src}.txt")
                                   and "charconfirm." in p):
            # charconfirm.a.<name>.txt / charconfirm.b.<name>.txt
            newp = p[: -len(f"{src}.txt")] + f"{dst}.txt"
        if newp:
            put("ui-win", newp, extract(f, e, p))
    f.close()

    # 5. HUD art + pause-menu movelist (live in the SIGNED ui.gfs; the clones
    #    are new file names, so host them in unsigned ui-win — the resolver
    #    searches every mounted package)
    ui = arch("ui.gfs")
    if os.path.exists(ui):
        f, e = gfs_entries(ui)
        srcC, dstC = src.capitalize(), dst.capitalize()
        for p in list(e):
            newp = None
            if p.startswith("ui/palettized_hud_art/") and f"_{src}_" in p:
                newp = p.replace(f"_{src}_", f"_{dst}_")
            elif p.startswith("ui/true_color_hud/") and (
                    f"_{src}." in p or f"_{src}0" in p):
                newp = p.replace(f"_{src}", f"_{dst}")
            elif p == f"ui/config/Options/movelist_{srcC}.ini":
                newp = f"ui/config/Options/movelist_{dstC}.ini"
            if newp:
                put("ui-win", newp, extract(f, e, p))
        f.close()

    return staged


def main():
    a = sys.argv[1:]
    if len(a) < 4 or a[0] != "clone":
        print(__doc__)
        return 2
    data01, src, dst, out_dir = a[1], a[2], a[3], a[4]
    rest = a[5:]
    opts = {x for x in rest if x.startswith("--")}
    replace = rest[rest.index("--replace") + 1] if "--replace" in rest else None
    print(f"cloning {src} -> {dst}"
          + (f" (replacing roster slot {replace})" if replace else " (append)"))
    staged = clone(data01, src, dst, out_dir,
                   "--zero-hit" in opts, "--zero-hurt" in opts,
                   "--zero-push" in opts, replace=replace)
    print("\nstaged files:")
    for pkg, paths in staged.items():
        print(f"  {pkg}: {len(paths)} file(s)")
    print("\nrepack each archive:")
    for pkg in staged:
        print(f"  python3 {os.path.join(HERE,'gfspack.py')} "
              f"\"{os.path.join(data01, pkg + '.gfs')}\" "
              f"{os.path.join(out_dir, pkg)} {os.path.join(out_dir, pkg + '.gfs')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
