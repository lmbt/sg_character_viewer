#!/usr/bin/env python3
"""foithash.py — the .foit name-hash vocabulary.

Skullgirls does NOT store property/state/entity names in a .foit. It stores
32-bit hashes of them. The `extra` words on a state (frame `flags & 2`), the
`next` transition IDs, and the root `ee` vector entries are all hashes of
UPPERCASED name strings under this algorithm:

    djb2-xor:  h = 5381;  for each byte c of name.upper():  h = (h*33) ^ c
               (mod 2**32, no NUL terminator)

Reversed by matching against the property-name string table in the executable
(build 34085); confirmed by hits on unmistakable names — THROW, AirDash,
GroundTech, HasProjectileArmor, ReflectProjectiles, KeepUndizzy, SuperJump…

For AUTHORING you only need `name_hash(name)` (name -> u32): it is exact and
lets you set any property/tag by name. `hash_name(h)` (u32 -> name) is a lookup
into the recovered dictionary (`foit_hashnames.json`, ~72% of occurrences) and
returns None for hashes whose source string isn't in the exe.

Usage:
    import foithash
    foithash.name_hash("HasProjectileArmor")   # -> 0xcfe94269
    foithash.hash_name(0x3e4be3f1)              # -> "KeepUndizzy"
    foithash.name_hash("Super") == 0x0dd099a4   # True

    foithash.py hash <Name>          # name -> 0xXXXXXXXX
    foithash.py name <0xXXXXXXXX>    # hash -> name (if known)
    foithash.py dump                 # print the whole dictionary
"""
import json
import os
import sys

_MASK = 0xFFFFFFFF
_DICT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "foit_hashnames.json")


def name_hash(name):
    """djb2-xor hash of name.upper() — the exact value the engine stores."""
    h = 5381
    for b in name.upper().encode("latin1", "ignore"):
        h = ((h * 33) ^ b) & _MASK
    return h


_REV = None


def _rev():
    global _REV
    if _REV is None:
        try:
            _REV = {int(k, 16): v for k, v in json.load(open(_DICT_PATH)).items()}
        except FileNotFoundError:
            _REV = {}
    return _REV


def hash_name(h):
    """Recovered name for a stored hash, or None if unknown."""
    return _rev().get(h & _MASK)


def annotate(h):
    """'0xXXXXXXXX (Name)' or '0xXXXXXXXX' — for readable dumps."""
    nm = hash_name(h)
    return f"{h:#010x} ({nm})" if nm else f"{h:#010x}"


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__); return 2
    if a[0] == "hash" and len(a) == 2:
        print(f"{name_hash(a[1]):#010x}")
    elif a[0] == "name" and len(a) == 2:
        print(hash_name(int(a[1], 0)) or "(unknown)")
    elif a[0] == "dump":
        for h, n in sorted(_rev().items(), key=lambda kv: kv[1].lower()):
            print(f"{h:#010x}  {n}")
    else:
        print(__doc__); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
