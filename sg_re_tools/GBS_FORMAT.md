# `.gbs` — Reverge "Guilded Binary Spec" (compiled GUI layouts)

Skullgirls' UI screens are compiled `.gbs` files under `ui/Win/` in `ui-win.gfs`
(e.g. `Charselect.gbs`, `Main.gbs`, `Options.gbs`). `gbsc.py` decodes/encodes
them **byte-exact** (18/23 shipped files, including `Charselect.gbs`).

Reverse-engineered from build 34085. This is the file that gates **net roster
growth** — a genuinely new (non-replacement) character needs its layout entries
added here (see `MODDING.md` §Breakthrough 4 and the FOOLIA notes).

## File layout

```
0x00  magic 'CSGG'
0x04  u32 file_size (total bytes)
0x08  f32 version (0.95)
0x0c..0x27  type-count fields (e.g. 0x10 = font count = 22)
0x28  u32 sec0  ── region 0 end / region 1 start
0x2c  u32 sec1  ── region 1 end / region 2 start
0x30  u32 sec2  ── region 2 end / TREE start
0x34  u32 sec3  ── NOT a region end: pointer to the `TLBL` trailer chunk,
                   which lives *inside* the last tree node
0x38  ── region 0: font chunks (TNFG), opaque glyph atlases
sec0  ── region 1: string table — charselect texture paths, opaque-ish
sec1  ── region 2: data table — UISound paths + misc, opaque
sec2  ── region 3: the ELEMENT TREE (the editable GUI scene graph)
EOF-4 ── u32 footer magic 0x12344321
```

Section offsets of `0` are a sentinel for "absent" in a few tiny files
(`Multiplayer`, `OtterIsStupid`, …); `gbsc.py` only fully handles the standard
4-region layout that `Charselect.gbs` uses.

## The element tree

A recursive tree (like `.foit`). Each node:

```
tag(4)          reversed 4CC ending 'G': WVGG=window/screen, PRGG=group,
                RPSG=sprite, LBLG=label, LAGG=list, CAGG=cell, NAGG=named,
                TLPG/MRFK/TLPS/RFCM/ADNS=sub-records
span(u32)       TOTAL byte size of this node *including all descendants*
[id(u32)]       present on some tags (WVGG: 0xffffffff/link); ABSENT on others
                (NAGG: the name starts right after span)
name            NUL-terminated ASCII (padded)
fields…         type-specific
children…       concatenated child nodes, filling the remainder of `span`
```

`gbsc.py` stores each node as an opaque `prefix` (bytes from node start up to
its first child) plus a `children` list; re-encoding recomputes every `span`
(and the header section offsets + `file_size`), so an unmodified file
round-trips byte-exact. Because the header layout varies per tag, the tool
never re-serialises fields — it preserves the prefix verbatim.

### The 16 screens (WVGG roots of `Charselect.gbs`)

`CharSelectTeamSizeP1/P2`, `CharSelectPickFighterP1/P2`, **`CharSelectFighters`**
(the roster grid), `CharSelectPickAssistP1/P2`, `CharSelectPickColorP1/P2`,
`CharSelectDemoAnimationP1/P2`, `Fade`, `CharSelectStage`,
`CharSelectBackground_NEW`, `DynamicAssetsToPreload`, `FlyingText`.

## Per-character footprint (what a new roster character needs added)

For a source character (`annie` shown), the GBS carries:

| where | count | content |
|---|---|---|
| region 1 strings | 8 | `Textures/charselect/…_<name>…png` — charcoin (+glow), 3 select_icons, data_charcoin, portrait_name, pedestal_name, portraits |
| region 2 strings | 6 | `UISound/charconfirm.a/b.<name>.txt`, `charconfirm.<name>.p1/p2.wav`, … |
| tree nodes | 2 | `NAGG "CharSelectSnd_<name>_1/2"` (announcer bindings; also a `SelectSnd_<name>_1/2` set under `CharSelectFighters`→`LAGG`) |
| preload | ~8 | `RPSG` sprites under `DynamicAssetsToPreload` referencing the 8 textures |

The grid itself (`CharSelectFighters` → `LAGG`) has **67 fixed `CAGG` cells** —
capacity is not the limit (67 ≫ 21). The append crash (icon builder
`FUN_005eca20` @sg+0x5ED589, garbage coin pointer) comes from the new name
having **no layout/asset entry** here: the coin/texture lookup resolves to null.
The engine formats per-character GBS lookups at runtime, e.g.
`"CharSelectSnd_%s_%d"` (used in `FUN_005f0900`/`FUN_005f9040`).

Nodes reference the region strings **not by absolute offset** (0 refs to the
computed offsets) — via index/sub-records (`ADNS`/`RFCM` inner chunks carry
small ids like `0x0b`, `0x75` tagged with the `0x…04ed` marker also seen in
`.foit`). Cloning therefore = append renamed strings + clone the renamed nodes +
fix those inner index references. **This is implemented** as `gbsc.py clone`
(`clone_char`) and is a required step in a net-new roster character — see
`MODDING.md` Breakthrough 4 and `ROSTER_SCALING.md` §4. Confirmed in-game via
the FOOLIA slot (produced a valid `Charselect_foolia.gbs`).

## Tool usage

```
gbsc.py verify  <file.gbs>                      # byte-exact round-trip check
gbsc.py tree    <file.gbs> [--depth N]          # print the element tree
gbsc.py strings <file.gbs> [substr]             # region-1 asset paths
gbsc.py clone   <file.gbs> <src> <dst> <out.gbs> # duplicate a char's layout block
```
