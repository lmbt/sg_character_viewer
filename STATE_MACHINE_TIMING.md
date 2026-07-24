# .foit State Machine: transitions, timing, and roster naming survey (2026-07-22)

How animations actually play, decoded from the `.foit` state records and
validated against wiki frame data. Parser support:
`foit_anim.py` (`pose_durs`, `link`); consumers:
`sg_moves.py` (move discovery) and
`viewer_server.py`. (Format background: `FOIT_FORMAT.md`.)

## Transitions: the `link` field

Each state's `link` (u16 state index) names the state entered when its frame
table is exhausted. This is the entire looping/chaining mechanism:

```
Stand.link         -> Stand                         idle self-loops
WalkFwd.link       -> WalkFwd_Loop                  intro plays once
WalkFwd_Loop.link  -> WalkFwd_Loop                  the cycle self-loops
WalkFwd_End.link   -> Stand                         played on stick release
s.WP.link          -> Stand                         normals recover to stand
j.HP.link          -> j.HP_Branch -> j.HP_End       multi-part move chains via link
```

Self-link = loop segment. **`link` only carries the *default* continuation.**
Conditional continuations (which state you reach depending on input) live in the
event/config data, NOT in `link`, so they surface as their own separate states:
e.g. Cerebella's glide is `j.HP_Glide -> j.HP_Fake -> j.HP_Fake2`, a distinct
chain reached by holding the button — it is **not** in `j.HP`'s link chain
(which is just `j.HP -> j.HP_Branch -> j.HP_End`). `*_2nd`, `*_2`, `*_3`,
`*_RapidFire` are press-again followups (separate moves, not part of the base
animation).

## Timing: three rules (all validated)

1. Each frame-table entry may carry a **per-entry duration override** (u16 in
   its attribute node, `foit_anim.read_44d1b0` — surfaced as `pose_durs`);
   otherwise the state's base `dur` applies.
2. **Blank `(0,0,0)` entries are zero-length event markers**, not holds.
3. Consecutive repeats of the same pose merge (accumulate duration).

Validation vs wiki startup+active+recovery totals (Cerebella): c.MK 37 ✓,
c.HK 36 ✓, s.MK 36 ✓, s.HK 62 ✓ (includes its two-hit 20f gap), j.MK 33 ✓
(14+11+8), j.HK 39 ✓ (13+10+16). Before rule 1/2, c.HK measured 24 (played
visibly too fast). Note: state tables can *skip* shipped drawings (Cerebella
c.WK uses 6 of the 7 authored frames; j.MK 9 of 10) — dump-folder counts also
include followup-state drawings (s_WP folder = s.WP + s.WP_2nd).

## The null pose (index 0)

Pool index 0 is the engine's null / invisible pose: no drawing, often
placeholder boxes. Pure-logic states show only it — input-dispatch stubs (e.g.
Valentine `s.ItemToss_L`/`s.AlphaBlade_L`, 1-entry states that immediately
`link` into the real `..._Start`/`..._Decision` animation) and the invisible
frames of vanish/teleport moves. A renderer must treat "draws only pose 0" as
"has no frames of its own" and skip it, or the move list fills with empty
1-frame stubs (Valentine: 361 raw states -> 259 real entries once filtered).
`sg_moves.runs_for` drops `pi == 0`; `discover_all`'s `haspose` test ignores it.

## Move discovery: two modes

- **Complete list (current viewer — `sg_moves.discover_all`):** every state
  with a real drawn pose becomes an entry, in engine order, under its internal
  name; unique `link` continuations are auto-chained by graph rule (sole
  predecessor, or name-extends-the-head). No curated vocabulary — Fortune's
  headless moves, Painwheel flight, etc. all just appear. Conditional branches
  surface as adjacent entries (the `j.HP_Glide` case above).
- **Curated showcase (legacy — `sg_moves.discover` + `MOVEMENT_DEFS`):** a
  hand-listed movement vocabulary + attack regex, grouped
  Movement/Standing/Crouching/Aerial, optionally extended with hand-written
  per-character move chains. Needs the naming fallbacks below because label
  conventions drifted across the roster. Kept in `sg_moves.py` for external
  static-build tooling; the live viewer no longer uses it.

## Roster naming survey (why the curated path needs fallbacks)

Label conventions drifted over the roster's development history. This survey is
why the legacy curated vocabulary needs per-name fallbacks; `discover_all` sees
past it entirely (names are just display labels). Outliers found by structural
survey (Ms. Fortune = old, Annie = new, plus roster scan):

Conventions that genuinely track roster age (old names predate the current
scheme):

| convention | old (Filia / Ms. Fortune) | new (Annie / most) |
|---|---|---|
| normals | `s.Jab/Short/Strong/Fwd/Fierce/RH` (Filia only) | `s.WP/WK/MP/MK/HP/HK` |
| neutral prejump | `Jump_Start` (Filia) | `Jump_Start_N/_F/_B` |
| superjump rise loop | `SuperJumpRiseLoop_N` (Fortune — no underscore) | `SuperJumpRise_Loop_N` |
| superjump apogee | `SuperJumpApogee_FN` (Fortune — combined suffix) | `SuperJumpApogee_N/_F/_B` |

Conventions that vary per character but do **not** track age (both variants
appear in old and new characters — they reflect how each character moves, not
when they were built):

| convention | one variant | the other |
|---|---|---|
| landing | single `JumpLand`/`JumpLand_Recovery` (Cerebella) | per-direction `JumpLand_N/F/B` + `JumpLand_Recovery_N/F/B` (Fortune, Annie) |
| ground dash | fixed-length `DashFwd -> DashFwd_End` (Cerebella) | run-type `DashFwd -> DashFwd_Loop (self) -> DashFwd_End` (Fortune, Annie) |
| air dash | absent | `AirDash` (startup, may self-loop) `-> AirDash_ForReal -> JumpFall_F`; `AirBackdash` same |
| directional rise loops | absent (Filia, Fortune) | `JumpRise_Loop_F/B`, `DoubleJumpRise_Loop_N/F/B` (Annie) |

Character-unique locomotion (NOT in the generic vocabulary — the legacy
curated path would need hand-written per-character chains for these;
`discover_all` picks them all up automatically):

- **Cerebella**: the hold-`HP` glide off `j.HP` — the conditional chain
  `j.HP_Glide -> j.HP_Fake -> j.HP_Fake2` described above (the base link
  chain stays `j.HP -> j.HP_Branch -> j.HP_End`); `SpecialRun` (command run).
- **Filia**: `RunFwd` (her dash is a run).
- **Ms. Fortune**: headless variants of half the cast list (`s.MP_NoHead`,
  `s.HK_Headless`, ... — the head is a separate gameplay system).
- **Painwheel**: `Fly_Frame_1` flight, `s.Crawl`/`Crawl_Loop`/`Crawl_End`.
- **Parasoul/Umbrella**: `j.MK_Float*` (float normals).
- **Peacock/Double/Black Dahlia/RoboFortune**: `Teleport*` specials.
- **RoboFortune**: `Intro_FloatDown*`, `s.HeadControl_ForReal`, multi-head c.HK.
- **Peacock**: no `j.MK` label matches the normal pattern (her j.MK state is
  named differently — unresolved, worth a look when she's rendered).

The survey's fallbacks are encoded in `sg_moves.py::MOVEMENT_DEFS` for the
legacy `discover` path, which the live viewer does not use.
