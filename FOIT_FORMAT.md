# The `.foit` format - Skullgirls character animation & collision data

Complete description of the `.foit` file format, reverse-engineered from the
Skullgirls 2nd Encore executable (32-bit, build 34085) and validated by a
byte-exact Python parser (`foit_anim.py` in this directory) that reproduces
every one of the game's 20 character files to their exact end offset.

One `.foit` per character lives in `characters-foits.gfs` as
`foits/characters/<char>.foit`. It is the character's **entire animation
brain**: every state the character can be in (idle, walk, each normal/special/
super, every hit reaction, blocks, throws, win poses...), the drawings each state
plays and for how long, the transitions between states, and the collision boxes
(hurt/hit/push) for every frame. It does *not* contain pixels - those live in
`<char>.art` / `<char>.art-pt` (see `ART_ENCODING.md`); `.foit` only points at
them.

---

## 1. Mental model

A `.foit` is a **recursive tree of "animation records"** serialized into one
byte stream:

- The **root record** is the character itself. It owns a flat **pose pool** - a
  numbered array of every distinct collision/sprite "pose" the character uses -
  and a **state table** (the game calls its entries "frames") that is really the
  character's state machine.
- **Child records** hang off the root (recursively). These are attached
  entities: projectiles, FX, summoned objects (Ms. Fortune's head, Peacock's
  bombs, etc.). Children have their own state tables but **do not** own a pose
  pool - they index into the root's shared pool.

The engine's loader is a recursive descent. It walks the tree depth-first,
and - crucially - **every
record begins with a `u32` absolute file offset that the loader `seek`s to
before parsing the record body.** So the stream is not read strictly
front-to-back; it is a single cursor that jumps to each record's offset, reads
it, and (for children) recurses. The Python port mirrors this exactly with one
`Stream` object and a shared `pos` cursor.

Endianness is **little-endian** throughout. Strings are **length-prefixed**:
one `u8` count followed by that many `latin1` bytes (no terminator).

---

## 2. Top-level layout

```
offset 0:  u32  root_off          ; loader seeks here for the root record
@root_off: <animation record>     ; the character (owns the pose pool)
```

Everything else is reached by recursion and by the per-record offset seeks.

---

## 3. Animation record

The body of every record (root and children) has this shape. Field names in
parentheses are the decompiled struct offsets where known.

```
u32   record_off                  ; (the u32 the parent stored; loader seeks to base+off)
u8    name_len,  name[name_len]    ; state/entity name, latin1
u32   dur                         ; record-level default duration (game-frames)
u8    has_event                   ; if !=0, an event/sound component follows (§6)
u8    ee_count                    ; [0xee] vector
      ee_count x { u32; u8 }
u32   config[177]                 ; fixed 177-entry config block (movement, gravity,
                                  ;   hurtbox defaults, cancel flags, ...; mostly opaque)
u8    fl3                         ; 3 flag bits -> up to 3 optional event-node lists (§6)
      (bit0/1/2 each: one linked list of 3-value event nodes)

u8    pose_flag                   ; ROOT ONLY: nonzero => a pose pool follows
      if pose_flag:               ;   (children must have pose_flag == 0)
         u32 pose_count
         pose_count x <pose record>   ; §4 - fills the shared pool
u8    (unused)

u16   frame_count                 ; number of state-table entries
      frame_count x <frame entry> ; §6 - the state machine

u16   [0xbe]                      ; two frame-reference indices
u16   [0xbf]
u8    has_c0; if has_c0: u16 [0xc0]
u8    (3 flag bits)
u8    [+0x373]
u32 x 4  [0xd8..0xdb]             ; four opaque words (16 bytes)

u32   child_count
      child_count x <animation record>   ; recurse (depth+1)

frame_count x { u8 len, label[len] }      ; per-state NAME strings, in frame order
```

Two subtleties that make the format tractable:

- **The pose pool is root-only.** A child record that tried to declare a pose
  pool is a parse error - confirming the "shared pool, indexed by everyone"
  model.
- **State names come at the very end**, after the children, as one
  length-prefixed string per state-table entry. Matching them up by index gives
  every state its engine name (`Stand`, `c.MK`, `j.HP_Glide`, `Hit_Crumple...`).
  This is what makes the whole moveset self-describing.

---

## 4. Pose record (`read_pose` in `foit_anim.py`)

A "pose" is one frame's worth of collision + which sprite layers to draw. The
pool holds every distinct pose; the state table references them by index.

```
u32 ; u32                         ; (opaque header, 2 words)
u8                                ; opaque
u8  cnt ;  cnt x 12 bytes         ; a count-prefixed block of 12-byte records
u8  layer_flags                   ; bitmask: which of 8 sprite layers are present
    for bit in 0..7:
        if layer_flags & (1<<bit): <shape descriptor>   ; §5 (read_shape)
u32 x 10                          ; ten words (layer anchors / offsets - see note)
u16 n_hit  ;  n_hit  x int32[4]   ; hitboxes
u16 n_hurt ;  n_hurt x int32[4]   ; hurtboxes
u16 n_push ;  n_push x int32[4]   ; pushboxes
```

### Box format

Each box is four `int32`: **`[x1, x2, y1, y2]`** - the x-pair then the y-pair,
in engine units, with **y pointing down**. Boxes are character-relative around
the origin. (The viewer plots them mapping `(x,y) -> (y,x)` to match the in-game
display orientation; that is a rendering choice, not part of the file.)

Box *roles* are fixed by list order: hit, hurt, push. Push is normally a single
box.

### The 10-word block

The `u32 x 10` between the shapes and the boxes holds per-layer anchor/offset
data (where secondary sprite layers attach). `ten[6]`/`ten[7]` look like a
tile-coordinate attach point for the second layer, but the full meaning is not
nailed down; the viewer composites layers at a shared origin, which is correct
for the common cases (idle = layers 0+1+6, attacks often 0+6).

---

## 5. Sprite shape descriptor (the "CmpImg" record - `read_shape` in `foit_anim.py`)

Each present layer of a pose carries one of these. It is the bridge from `.foit`
to the pixel archives: it describes a tile grid and points into `<char>.art` /
`.art-pt`.

```
u16 total                         ; total grid cells (cols*rows)
u16 cols                          ; grid width  in 16px tiles
u16 rows                          ; grid height in 16px tiles
u16 tiles                         ; occupied-tile count (= popcount of the bitmap)
u8  fl
    if fl & 0x04:  u32; u32        ; optional extra pair
    if fl & 0x10:
        bitmap[ceil(total/8)]      ; LSB-first, row-major occupancy: 1 bit per grid
                                   ;   cell, set = a drawn 16x16 tile
        if fl & 0x20:
            u32 art_off, len0, len1, len2   ; directory into <char>.art[-pt]
                                            ;   (art_off == 0xFFFFFFFF => none)
        else:
            3 x { u32 n; byte data[n] }     ; inline-blob variant (rare)
```

`(art_off, len0, len1, len2)` is the address and the three RLE-plane lengths of
this sprite's pixel data. The **same `art_off` value appears in both `.art` and
`.art-pt`**; only one decodes cleanly (pick by decode-alignment - see
`ART_ENCODING.md`). The occupancy bitmap *is* the mesh: each set bit is a drawn
16x16 tile at that grid cell.

---

## 6. State-table entry ("frame") (`read_44ce60` + helpers in `foit_anim.py`)

This is the heart of the runtime. Each entry is one **state** in the machine
(the game's "frame" is a state, not a single drawing).

```
u8  flags
    if flags & 0x04: u32 next      ; explicit next-state offset
    elif flags & 0x08: u32 next
u8  dur                            ; this state's base per-cel duration (game-frames)
    if flags & 0x02:  u8 k; k x u32   ; extra event words
u16 n_sub
u16 link                           ; INDEX of the state entered when this one ends
<render-frame data>                ; the cel list (`read_44ce60`), see below
n_sub x { u16; <sub-entry node> }  ; attached spawns / hitbox events (`read_46db40`)
```

### The cel list (render-frame data)

```
u16 cnt
cnt x {
    u16 p1, u16 p2, u16 p3         ; a triplet of 1-BASED pose indices (0 = none)
    <attribute node list>          ; `read_44d1b0`; may carry a per-cel
}                                  ;   DURATION OVERRIDE (u16)
u8 ; (optional sub-entry + attribute node lists)
u8 ; (optional event-node list)
```

Each triplet is one cel of the animation. The engine takes the **first nonzero**
index of the triplet, subtracts 1, and that is the pose-pool index to draw
(`pose = pool[p - 1]`). The other two slots of the triplet are for layered/paired
draws; in practice the first drives the frame.

The optional attribute-node list after each triplet can contain a **per-cel
duration override** (a `u16`). When present it wins over the state's base `dur`;
otherwise the base `dur` applies.

### The root "event" component is actually the PALETTE CHANNEL MAP

`has_event` (set on exactly one record per character — always the root) precedes
the block walked by `read_485a50`. Despite the historical name, this is **not** a
sound/spawn timeline: its header (`read_48b9f0`) is a table of length-prefixed
**palette channel names** — the character's recolorable material regions
(`"hair"`, `"skin"`, `"samson eyes"`, Peacock's `"8bomb main"`/`"avery beak"`).
It is the palette/material definition, not per-state events. (See
`EFFECTS_MECHANICS_SUPERS.md` for the evidence and the corrected picture.)

### Where per-cel behaviour (spawns, params, refs) really lives

The engine's per-cel behaviour bytecode is the **`48c5a0` tagged-slot property
node**, reached from each cel's attribute list (`read_44d1b0`). Each node is a
run of typed slots `(code, value)` where **value width follows code parity**
(odd code → 1-byte flag; even code → 4-byte float or **djb2-xor name-hash**).
Notably **code 36 (0x24) is a named reference** — the value is the name-hash of a
child entity to spawn (Ms. Fortune's `FortuneHead`, Beowulf's chair) or of a
state/property to point at. All names in the format (`extra` tags, `next` IDs,
these refs) are djb2-xor hashes of the UPPERCASED string — reversible via
`sg_re_tools/foithash.py`; inspect the spawns/refs with `sg_re_tools/foitfx.py`.

---

## 7. How the game runs it (runtime interpretation)

Once loaded, playing an animation is:

1. **Enter a state** (a state-table entry, addressed by index).
2. **Walk its cel list.** Hold each cel for its duration (per-cel override, else
   the state's base `dur`) - measured in **game-frames at a fixed 60 ticks/sec**.
   A cel held 5 game-frames stays on screen 5 ticks (~83 ms). Every fighting-game
   frame-data number ("startup 11, active 2, recovery 24") is a count of these
   ticks; summing a move's cel durations reproduces the wiki numbers exactly
   (validated: Cerebella c.MK = 37, c.HK = 36, s.HK = 62 incl. its two-hit gap).
3. **When the cel list is exhausted, follow `link`** to the next state's index.
   `link` *is* the transition mechanism:
   - `Stand.link -> Stand` (idle self-loops),
   - `WalkFwd.link -> WalkFwd_Loop`, `WalkFwd_Loop.link -> itself` (a walk plays
     its intro once then loops its cycle),
   - a normal's `link -> Stand` (recover to idle),
   - multi-part moves chain: `j.HP -> j.HP_Branch -> j.HP_End`.
   A self-link marks the loop segment. Conditional branches (which state you go
   to depending on input) are chosen from the event data and the config
   block, not from `link`; those alternate targets appear in the file as their
   own adjacent states (e.g. Cerebella's `j.HP_Glide`, `j.HP_Fake`).

### The null pose (index 0)

Pool index 0 is the engine's **null / invisible pose**. Pure-logic states
(input-dispatch stubs like `s.AlphaBlade_L` that immediately `link` into
`s.AlphaBlade_Start`, and "character is invisible" frames of vanish/teleport
moves) show only pose 0. It carries no drawing and often placeholder boxes, so a
renderer should treat "draws only pose 0" as "has no frames of its own."

### Naming conventions drift across the roster

Because the game was built over years, state names aren't perfectly uniform:
Filia (oldest) uses `s.Jab/Short/Strong/Fwd/Fierce/RH` and bare `Jump_Start`;
newer characters use `s.WP..HK` and `Jump_Start_N/_F/_B`. Ms. Fortune has
oddities like `SuperJumpRiseLoop_N` (no underscore) and `SuperJumpApogee_FN`
(combined suffix). See `STATE_MACHINE_TIMING.md` for the full survey; the point
for a parser is that names are *labels to display*, and the structure (pose
indices, `link`, `dur`) is uniform and is what you interpret.

---

## 8. Summary of what a parser recovers

From one `.foit`, byte-exactly:

- every **state name** (the complete moveset, self-describing),
- for each state: its **cel list** -> ordered pose indices, and each cel's
  **duration** in 60ths of a second,
- each pose's **hurt/hit/push boxes** (engine units, y-down),
- each pose's **sprite directory** into `.art`/`.art-pt` (grid + occupancy
  bitmap + `(art_off, len0, len1, len2)`),
- the **transition graph** via `link` (looping and multi-part-move chaining),
- the **attached-entity tree** (projectiles/FX as child records).

Reference implementation: `foit_anim.py`
(`parse_foit(data) -> (root, poses, end_offset)`), which parses all 20 shipped
characters to their exact EOF. Companion docs: `ART_ENCODING.md` (the pixel
side), `STATE_MACHINE_TIMING.md` (transitions/timing/roster naming survey).
