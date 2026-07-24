# Effects, spawned entities, custom mechanics & supers — how they differ

Research findings (Skullgirls 2nd Encore, build 34085) on the parts of a
character that are **not** ordinary normals/movement: visual effects, projectiles
and summons, unique character mechanics (Ms. Fortune's head, Beowulf's chair),
and blockbusters (supers). Derived by analysing all 20 shipped `.foit` files with
`foitc.py`; complements `FOIT_FORMAT.md` (structure) and `STATE_MACHINE_TIMING.md`
(timing).

The short version: **a normal move is a *state* in the root's table. Everything
else is one of three other things** — a *child record* (spawned entity), an
*anonymous child leaf* (visual FX), or a *tagged state* (super). They differ in
where they live in the tree and what metadata they carry, not in the basic
cel/box/`link` machinery, which is uniform everywhere.

---

## 1. The four kinds of "behaviour" in a `.foit`

| kind | where it lives | example | how it's distinguished |
|---|---|---|---|
| **Normal move / movement** | a **root state** (frame in `root.frames`) | `s.MP`, `WalkFwd`, `Jump_Start_N` | draws cels, has boxes, `link`s back to `Stand` |
| **Spawned entity** (projectile / summon / weapon) | a named **child record** | `FortuneHead`, `PeacockLv3Bomb`, `TheChair`, `RoboLaserBeamM` | own state machine + own hitboxes, ≥ several states |
| **Visual effect (FX)** | an **anonymous child leaf** (empty `name`) | hit sparks, dust, flashes, super-flash | 1–2 states, draws from the pool, usually no hitboxes |
| **Super / blockbuster** | a root state **+** dedicated `SUPER_*` child FX | `s.Fenrir_Drive`, `SUPER_SaganBeam_*` | carries super-only `extra` property tags (§4) |

Everything below is the evidence and the byte-level detail behind that table.

---

## 2. Spawned entities = **child records** (the big structural difference)

A `.foit` is a tree: the **root record** is the character; **child records** hang
off it (`rec["children"]`). Children are the game's *attached / spawned objects*.
They have their own full state table (`frames` + `labels`) but **do not own a pose
pool** — they index into the root's shared pool (confirmed: a child declaring a
pose pool is a parse error). Counts per character range from 14 (Filia,
Cerebella — simple zoners/grapplers) to 95 (Squigly) descendant records.

Naming taxonomy across the roster (1101 descendant records total):

```
empty (anonymous FX)  875     hit sparks / dust / flashes
named "other"         126     STAND_WK_Sagan, Annie_CrescentCut, ReEntry_VFX …
"_FX"                  77     WALKBACK_Sagan_FX, SNAPBACK_FX, HK_FX …
"SUPER_*"              12     SUPER_SaganBeam_Beam, BLACKDAHLIA_SUPER_BOMB …
"Proxy"                 5     GROUNDTECH_PROXY, Intro_RunIn_Proxy …
"Star" / "Bomb" / "Beam" 8    StarPower_Star, PeacockLv3Bomb, RoboLaserBeamM …
```

**A projectile/summon is a mini-character.** It has its own `link` graph, its own
timing, and — crucially — **its own collision**. The engine spawns it, then runs
it independently; it can hit, be hit, travel, and expire on its own timeline.

### The clearest case: it carries independent hitboxes

Ms. Fortune's `FortuneHead` child: **92 states**, referencing 123 poses that hold
**68 hitboxes and 238 hurtboxes of their own.** It is functionally a second
character (see §3). Peacock's bombs, Robo-Fortune's beam, Beowulf's chair
(`TheChair`, 21 states) are the same pattern at smaller scale.

---

## 3. Custom mechanics — Ms. Fortune's head is the archetype

Two things make the head a "mechanic" rather than just a projectile:

**(a) It's a full independent entity.** `FortuneHead` has states for every mode a
detached head needs: `Attached`, `Attaching`, `Detaching`, `Detach_Branch`,
`Spike_Float`, `Spike_Hit`, `Roll_Bowled`, `Roll_Loop`, `Roll_Bounce`, `Idle`,
`Idle_Near_Corner`, `TurnAround`, `Fall`, `FallLoop_F/B/N`, `Land`, `TagIn_*`… It
walks, rolls, falls, gets knocked around, and attacks — its own little state
machine, spawned once and persistent.

**(b) The root moveset *forks* on the mechanic's state.** Ms. Fortune's root has
**paired states selected by whether the head is attached**:

```
s.MP_NoHead   / s.MP_WithHead
s.HK_Headless / s.HK_Headed
s.HP_Headless_Assist   c.HP_Headless_Assist
BBX_End_NoHead
WinPose_HeadBat_WithHead / _NoHead
```

An ordinary character has one state per input. Ms. Fortune has **two**, and the
engine picks based on the runtime head flag. That fork — *same input, different
state depending on a persistent entity's status* — is what a "unique mechanic"
looks like in the data. (Beowulf's chair does the same: with-chair vs no-chair
move variants around the `TheChair` / `SeparateChair` children.)

There is no special opcode for "head mechanic." It is built entirely from parts
the format already has: **a persistent child entity + forked root states**. That
means a *new* mechanic of this class is authorable in principle (add a child
record + paired states) — the blocker is authoring the child's event/spawn
triggers, not the structure.

---

## 4. Supers (blockbusters) — normal states wearing extra metadata

A super is **still a root state** with the ordinary cel/box/`link` machinery. What
marks it as a super is metadata, in two places:

### (a) Per-state property tags — the `extra` words (NOW READABLE)

When a frame's `flags & 2` is set it carries a list of `extra` u32 values. These
are **hashes of UPPERCASED property-name strings** under djb2-xor
(`h = 5381; h = h*33 ^ c`), the same algorithm used for `next` IDs and the code-36
references below. Cracked by matching the property-name string table in the exe
(`sg_re_tools/foithash.py`, ~72% of occurrences named; forward hashing is exact,
so any property is settable by name). What the earlier draft called
super-exclusive "unknown" tags are now plain:

```
0x52369e06 = SuperJump      0x0dd099a4 = Super         0x3e4be3f1 = KeepUndizzy
0x0d847d13 = THROW          0xcfe94269 = HasProjectileArmor
0xa71ebbcc = ReflectProjectiles          0x06aa24a9 = ThrowTech
```

So a state is tagged with a readable property set — `Attack`, `Special`, `Super`,
`Crouching`, `Falling`, `HITSTUN`, `Blockstun`, `OTG`, `Reversal`, `Parry`,
`Pushblock`, `AlphaCounter`, `HasArmor`/`HasHyperArmor`/`HasProjectileArmor`,
`KeepUndizzy`/`NoUndizzyEver`, `SuperIfShadowsOn`, plus the move's own name (`s.MP`,
`j.HK`) and category (`NORMAL`/`Special`/`Super`). The difference between a normal
and a super at the state level is **which named tags are attached** — now editable
by name via `foitc` (`extra: ["Super", "HasProjectileArmor"]` compiles to hashes).

### (b) Dedicated `SUPER_*` child FX

Supers pull in their own spawned entities — beams, pillars, swords, flashes — as
`SUPER_*` child records (Annie: `SUPER_SaganBeam_Beam`, `SUPER_PillarOfCreation_*`,
`SUPER_StarPower_Manager`; Black Dahlia: `BLACKDAHLIA_SUPER_BARREL/BOMB`). The
super state triggers these the same way any move triggers an effect (§5).

### (c) DHC stubs

Every character has `DHC1_ToSuper` / `DHC2_ToSuper` / `DHC3_ToSuper` — zero-cel,
no-box logic states that are the entry points for Delayed Hyper Combo cancels
(one super cancelled into a teammate's). Pure routing states.

---

## 5. Effect *generation* — how a state fires an FX/spawn (DECODED)

**Correction to the earlier draft:** `walk_485a50` (the `has_event` block, one per
character, always the root) is **not** the sound/spawn system — its header is the
**palette channel-name table** (`"hair"`, `"skin"`, `"samson eyes"`, Peacock's
`"8bomb main"`/`"avery beak"`/`"beam"`). It defines the character's recolorable
material regions, not events. That was a mislabel.

The real per-cel behaviour lives in the **`48c5a0` tagged-slot property node**,
reached from each cel's attribute list (`walk_44d1b0`). Every node is a run of
typed slots `(code, value)`; **value width follows code parity** — odd code = a
1-byte flag, even code = a 4-byte float (parameter) or a djb2-xor **name-hash**.
Measured slot-code roles:

```
code 1,9,17,25,65,129,145   u8     flags / small enums
code 0                      mixed  the generic value payload (float or int)
code 32,34,40,96,160,176    float  numeric params (position / scale / velocity)
code 36 (0x24)              HASH   a NAMED REFERENCE (see below)
```

**Code 36 is a named reference** — value = a name-hash — used for **state/property
references** and for **activating a *persistent, pre-attached* entity** (Ms. Fortune's
head, Beowulf's chair). It is **not** how fresh projectiles spawn (a code-36 spawn of a
fresh clone crashes — it skips actor init). Inspect refs with
**`foitfx.py refs|codes <char.foit>`**.

### Fresh entity spawns — the `48c3f0` list (VERIFIED, see ENTITY_SPAWNING.md)

Standard projectiles/summons/FX (Filia's drill, Valentine's scalpels, Peacock's
lasers) spawn from the **`48c3f0` block** in a cel's event data. **That block is the
spawn list**; each node is `{u16 index, u32 X, u32 Y}` = spawn child-template `index`
at offset (X,Y). The runtime walks the list and spawns **every** node; each list is
gated by a `c5a0` condition (attack strength). Multiple nodes → multiple entities.

This is the authorable spawn primitive — confirmed in-game (added spawn nodes to
Filia's `LoveDrill` and got extra drills, one strength only). Full byte format,
runtime call chain, and worked example in **`sg_re_tools/ENTITY_SPAWNING.md`**.

- **Per-state `subs`** (`walk_46db40`) are the keyframed collision/event track,
  **not** spawns.

---

## 6. Movement & physics — the `config[177]` float block

"Movement" (the user's other axis) is not state logic at all — it's the per-record
**`config[177]` block, which is floats.** Only **19 of 177 entries vary** across
characters; the rest are shared engine defaults. The varying ones are the physics
tuning:

```
cfg[54] = 1.833   cfg[55] = 1.5     (walk / dash scalars)
cfg[64] = 14300.0                   (a large threshold — gravity/jump apex)
cfg[69] = 1.35                      cfg[128]=6.0  cfg[129]=15.0
cfg[124]/[162]/[163] = 1.0          (weight / friction unit scalars)
```

(Values shown are Big Band's; e.g. `1069547520` = `0x3FC00000` = `1.5f`.) These
are **safe to edit** with `foitc` — they change walk speed, jump arc, weight, etc.
without touching any state. This is the cleanest "author a new behaviour" lever in
the whole format: pure numbers, no opaque blobs.

---

## 7. Practical implications for modding

| you want to… | difficulty | how |
|---|---|---|
| Retune movement/gravity/weight | **easy** | edit `config[177]` floats (`foitc`) |
| Resize an effect/projectile's hitboxes | **easy** | it's a child record → edit its poses' boxes (`foitc`) |
| Change a super's timing/damage windows | **easy–med** | edit the super state's cels/boxes/`link` like any move |
| Copy a whole mechanic/super to a clone | **works** | `newchar` copies the whole tree |
| Set/add a super/state property by name | **easy** | `foitc` `extra: ["Super", "HasProjectileArmor", …]` → hashed on compile (§4a) |
| Spawn a projectile/effect (incl. multiple, positioned, condition-gated) | **works** | add `{index,X,Y}` nodes to a cel's `48c3f0` list — see `ENTITY_SPAWNING.md` |
| Author a brand-new entity | **works** | clone a child record + spawn it by index + position via its poses — see `ENTITY_SPAWNING.md` |

**Bottom line:** effects, summons, mechanics and supers are all built from the
same cel/box/`link`/child primitives as normals — they differ by *tree position*
(child vs root), *named metadata tags* (`extra`), and *named references* (code-36).
Both former walls are down and the **fresh-entity spawn format is fully cracked**:
the hash vocabulary via `foithash.py`, and the spawn command via the `48c3f0`
`{index,X,Y}` list (`ENTITY_SPAWNING.md`). Custom projectiles/effects — cloned,
positioned, and spawned (single or many, per-strength) — are authorable entirely
from data with no exe patch. Confirmed in-game.
