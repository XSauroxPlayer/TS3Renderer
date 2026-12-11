"""Checks engine/slots.py against a .ts3rec file (version 4 or later): every target an IK or look-at node aimed at a
slot of another object, with the world and slot matrices the game's component answered (`TGT `), against the
engine's scene: the object's last drawn pose before the node's update or, for an object not drawn with a pose yet (a
sofa nobody animates, a chair before it moves), its rig's rest pose.

    python tools/slots.py <file.ts3rec> [<object id, hex>=<rig instance, hex> ...]

The rig of an object without poses is not in the recording: give it, or it is searched among the game's rigs (every
rig whose rest pose has the slots as recorded; slow, about a minute).
"""
from __future__ import annotations

import bisect
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import pkg, slots  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import ts3rec  # noqa: E402


def find_rest_rig(lib: pkg.Library, want: dict[int, np.ndarray]) -> int | None:
    """A rig whose rest pose has these slot matrices to the bit ({slot: matrix})."""
    for (rtype, instance) in lib.by_key:
        if rtype != pkg.RIG:
            continue
        try:
            rig = rigmod.read(lib.get(rtype, instance))
        except (ValueError, IndexError, KeyError):
            continue
        if len(rig.names) <= max(want):
            continue
        model = slots.rest_matrices(rig)
        if all(np.array_equal(model[s], m) for s, m in want.items()):
            return instance
    return None


def check(rec: ts3rec.Recording, rigs: dict[int, int]) -> dict[tuple[int, int], list[int]]:
    """(object id, slot) -> [targets equal, different, unknown: objects the engine has no pose for, or that may have
    been animating before the recording]."""
    lib = pkg.game()
    native = {m.object_id: obj for obj, m in ts3rec.identify(rec).items()}
    start: dict[int, int] = {}
    for n in rec.nodes:
        start[n.update] = min(start.get(n.update, n.qpc), n.qpc)
    poses: dict[int, list[ts3rec.Pose]] = {}
    for p in rec.poses:
        poses.setdefault(p.obj, []).append(p)
    for ps in poses.values():
        ps.sort(key=lambda p: p.qpc)
    aimed = [t for t in rec.targets if t.comp and t.comp != t.self_comp and t.slot != -1]
    rest: dict[int, np.ndarray] = {}
    for object_id in {t.object_id for t in aimed}:
        ps = poses.get(native.get(object_id))
        instance = rec.rigs[ps[0].rig].key[1] if ps and ps[0].rig in rec.rigs else rigs.get(object_id)
        if instance is None:
            instance = find_rest_rig(lib, {t.slot: t.slot_matrix for t in aimed if t.object_id == object_id})
            print(f'{object_id:016X}: rest rig {instance:016X}' if instance else f'{object_id:016X}: no rest rig')
        if instance is not None:
            rest[object_id] = slots.rest_matrices(rigmod.read(lib.get(pkg.RIG, instance)))
    first_update = min(start, default=None)
    out: dict[tuple[int, int], list[int]] = {}
    for t in aimed:
        tally = out.setdefault((t.object_id, t.slot), [0, 0, 0])
        scene = slots.Scene()
        ps = poses.get(native.get(t.object_id), [])
        at = bisect.bisect_left([p.qpc for p in ps], start[t.update]) - 1
        if at >= 0:
            scene.drawn(t.object_id, ps[at].world, ps[at].matrices)
        elif t.update == first_update and ps:
            # An object drawn posed later may have been animating before the recording: its pose then is unknown
            # (Samuel's b__Glasses_slot in the first update of `20261204-102424_hug`).
            tally[2] += 1
            continue
        elif t.object_id in rest:
            # Not drawn posed yet: its rest pose, and its world is the game's.
            scene.drawn(t.object_id, t.world, rest[t.object_id])
        got = scene.resolve(t.object_id, t.slot)
        if got is None:
            tally[2] += 1
            continue
        equal = np.array_equal(got[1], t.slot_matrix) and (at < 0 or np.array_equal(got[0], t.world))
        tally[0 if equal and t.has_slot else 1] += 1
    return out


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    rigs = {int(a.split('=')[0], 16): int(a.split('=')[1], 16) for a in argv[2:]}
    results = check(ts3rec.read(argv[1]), rigs)
    bad = 0
    for (object_id, slot), (equal, different, missing) in sorted(results.items()):
        print(f'{object_id:016X} slot {slot:#x}: equal {equal}, different {different}, unknown {missing}')
        bad += different
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
