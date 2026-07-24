"""sg_moves.py — abstract move discovery over a parsed .foit state machine.

Works for any character. Movement entries come from the engine's universal
state vocabulary; each chain element is a list of alternative state names
because label conventions drifted across the roster's development history:

  - Filia (oldest): bare `Jump_Start`, `RunFwd`, normals named s.Jab/Short/
    Strong/Fwd/Fierce/RH. No JumpRise_Loop_F/B.
  - Ms. Fortune (old): `SuperJumpRiseLoop_N` (no underscore before Loop),
    `SuperJumpApogee_FN` (combined suffix), per-direction landing states
    (JumpLand_N/F/B + JumpLand_Recovery_N/F/B), dash with a self-looping
    `DashFwd_Loop` (her run-dash).
  - Newer casts (Annie): fully regular *_N/_F/_B with *_Loop everywhere,
    same per-direction landing states.
  - AirDash: `AirDash` (startup, may self-loop) -> `AirDash_ForReal` (the
    dash itself, links into JumpFall_F). Only some characters have one.
  - Character-unique locomotion beyond the shared vocabulary (Painwheel
    flight/crawl, teleport specials, Fortune head play) is intentionally NOT
    in the generic defs — pass it via a per-character chains dict.

Attacks are discovered by pattern (both notations) and grouped by stance.
Blank (0,0,0) frame-table entries are zero-length event markers; per-entry
duration overrides (pose_durs) beat the state's base dur. A state's `link`
names the follow-up state; self-link = loop segment.
"""
import re

MOVEMENT_DEFS = [
    ("Stand", [["Stand"]]),
    ("Crouch", [["Crouch"]]),
    ("WalkFwd", [["WalkFwd"]]),
    ("WalkFwd_Loop", [["WalkFwd_Loop"]]),
    ("WalkBack", [["WalkBack"]]),
    ("WalkBack_Loop", [["WalkBack_Loop"]]),
    ("DashFwd", [["DashFwd"], ["DashFwd_Loop"], ["DashFwd_End"]]),
    ("DashBack", [["DashBack"], ["DashBack_Loop"], ["DashBack_End"]]),
    ("Run", [["SpecialRun", "RunFwd"], ["SpecialRun_Loop", "RunFwd_Loop"],
             ["SpecialRun_End", "RunFwd_End"]]),
    ("Jump", [["Jump_Start_N", "Jump_Start"], ["JumpRise_N", "JumpRise"],
              ["JumpRise_Loop_N", "JumpRise_Loop"], ["JumpApogee_N", "JumpApogee"],
              ["JumpFall"], ["JumpFall_Loop"], ["JumpLand", "JumpLand_N"],
              ["JumpLand_Recovery", "JumpLand_Recovery_N"]]),
    ("JumpFwd", [["Jump_Start_F"], ["JumpRise_F"], ["JumpRise_Loop_F"],
                 ["JumpApogee_F"], ["JumpFall_F"], ["JumpFall_F_Loop"],
                 ["JumpLand", "JumpLand_F"],
                 ["JumpLand_Recovery", "JumpLand_Recovery_F"]]),
    ("JumpBack", [["Jump_Start_B"], ["JumpRise_B"], ["JumpRise_Loop_B"],
                  ["JumpApogee_B"], ["JumpFall_B"], ["JumpFall_B_Loop"],
                  ["JumpLand", "JumpLand_B"],
                  ["JumpLand_Recovery", "JumpLand_Recovery_B"]]),
    ("DoubleJump", [["DoubleJump_ForReal", "DoubleJump_Start"],
                    ["DoubleJumpRise_N", "DoubleJumpRise"],
                    ["DoubleJumpRise_Loop_N"], ["DoubleJumpApogee_N"],
                    ["DoubleJumpFall"], ["JumpFall_Loop"],
                    ["JumpLand", "JumpLand_N"],
                    ["JumpLand_Recovery", "JumpLand_Recovery_N"]]),
    ("SuperJump", [["SuperJump_Start"], ["SuperJumpRise_N"],
                   ["SuperJumpRise_Loop_N", "SuperJumpRiseLoop_N"],
                   ["SuperJumpApogee_N", "SuperJumpApogee_FN"],
                   ["DoubleJumpFall"], ["JumpFall_Loop"],
                   ["JumpLand", "JumpLand_N"],
                   ["JumpLand_Recovery", "JumpLand_Recovery_N"]]),
    ("AirDash", [["AirDash"], ["AirDash_ForReal"]]),
    ("AirBackdash", [["AirBackdash"], ["AirBackdash_ForReal"]]),
]

ATTACK_RE = re.compile(r"^[scj]\.(?:[WMH][PK]|Jab|Short|Strong|Fwd|Fierce|RH)$")
BUTTON_ORDER = ["WP", "MP", "HP", "WK", "MK", "HK",
                "Jab", "Strong", "Fierce", "Short", "Fwd", "RH"]


def attack_sort(label):
    pre = {"s": 0, "c": 1, "j": 2}[label[0]]
    btn = label.split(".", 1)[1]
    return (pre, BUTTON_ORDER.index(btn) if btn in BUTTON_ORDER else 99)


def discover(labels, extra_chains=None):
    """-> (showcase, chains, groups). extra_chains: {move: [state,...]} for
    character-specific multi-state moves (e.g. Cerebella j.HP glide)."""
    idx = set(labels)
    chains = {}
    for name, defs in MOVEMENT_DEFS:
        chain = []
        for alts in defs:
            st = next((a for a in alts if a in idx), None)
            if st:
                chain.append(st)
        if chain:
            chains[name] = chain
    if extra_chains:
        chains.update(extra_chains)
    if "j.HP_Glide" in idx:
        chains.setdefault("Glide", ["j.HP_Glide"])
    movement = [n for n, _ in MOVEMENT_DEFS if n in chains]
    for extra in (extra_chains or {}):
        if extra not in movement and not ATTACK_RE.match(extra) and "." not in extra:
            movement.append(extra)
    if "Glide" in chains and "Glide" not in movement:
        movement.append("Glide")
    attacks = sorted((l for l in labels if ATTACK_RE.match(l)), key=attack_sort)
    showcase = movement + [a for a in attacks if a not in movement]
    groups = {}
    for m in showcase:
        if m in movement:
            groups[m] = "Movement"
        elif m[:2] in ("s.", "c.", "j."):
            groups[m] = {"s": "Standing", "c": "Crouching", "j": "Aerial"}[m[0]]
        else:
            groups[m] = "Other"
    return showcase, chains, groups


def runs_for(root, idx_map, chain):
    """Flatten chained frame tables -> [[pose_index, duration], ...].
    Blank entries are zero-length markers; per-entry overrides beat base dur;
    consecutive repeats of a pose merge."""
    runs = []
    for st in chain:
        f = root["frames"][idx_map[st]]
        base = f["dur"] or 3
        for tri, dov in zip(f["poses"], f["pose_durs"]):
            pi = next((p - 1 for p in tri if p), None)
            if pi is None or pi == 0:
                # pose 0 is the pool's null/invisible pose: input-dispatch
                # stubs (s.AlphaBlade_L -> _Start) and vanish frames show it.
                # It carries no drawing and often junk boxes — never a frame.
                continue
            dur = dov if dov is not None else base
            if runs and runs[-1][0] == pi:
                runs[-1][1] += dur
                continue
            runs.append([pi, dur])
    return runs


def discover_all(root, labels):
    """Complete moveset: every state with drawn frames becomes an entry, with
    unique continuations followed automatically through the `link` graph.

    Chain rule: from head state s, follow link targets while the target is
    (a) this state's only predecessor's continuation (in-degree 1, self-edges
    excluded), or (b) named as an extension of the head (`<head>_...`). This
    connects WalkFwd->WalkFwd_Loop, DashFwd->DashFwd_End, SuperJump_Start->
    ...->SuperJumpRise_Loop_N, j.HP->j.HP_Branch->j.HP_End automatically.
    Conditional branches whose targets live in input-check data (not `link`),
    like Cerebella's glide, surface as their own adjacent entries
    (j.HP_Glide->j.HP_Fake->j.HP_Fake2). No curated vocabulary needed.

    Returns [(name, chain, group)] in engine label order; states absorbed
    into another entry's chain are not emitted separately."""
    n = len(labels)
    link = [root["frames"][i]["link"] for i in range(n)]
    haspose = [any(any(t) and next(p for p in t if p) != 1
                   for t in root["frames"][i]["poses"]) for i in range(n)]
    indeg = [0] * n
    for i in range(n):
        t = link[i]
        if t < n and t != i:
            indeg[t] += 1

    def follow(i):
        head = labels[i]
        chain = [i]
        cur = i
        for _ in range(12):
            t = link[cur]
            if t >= n or t == cur or t in chain:
                break
            if indeg[t] != 1 and not labels[t].startswith(head + "_"):
                break
            chain.append(t)
            cur = t
        return chain

    tails = set()
    for i in range(n):
        if haspose[i]:
            tails.update(follow(i)[1:])

    def group_of(name):
        if name[:2] == "s.":
            return "Standing"
        if name[:2] == "c.":
            return "Crouching"
        if name[:2] in ("j.",) or name[:3] == "dj.":
            return "Aerial"
        return "General"

    out = []
    for i in range(n):
        if not haspose[i] or i in tails:
            continue
        chain = [labels[k] for k in follow(i)]
        out.append((labels[i], chain, group_of(labels[i])))
    return out
