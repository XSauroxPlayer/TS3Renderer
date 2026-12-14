"""Writes a copy of a mod's package whose adult Sim clips carry the IK channels the game's own clips carry, so that
they blend in from the Sims' idles without the jump (tools/ikfix.py tells the why and shows it on a scene).

    python tools/clipfix.py <package> <out.package> [--clip name ...] [--no-arms] [--no-poles]
                            [--arm-slot b__ROOT__]

By default every adult clip (its name starts with "a") that moves a Sim (keys b__Pelvis__) and has no rootWorld
chain; --clip picks clips by name. Every other resource is copied as it is. Each written clip is read back: its old
curves must decode as before, its IK table and needed events must be the ones meant; the largest quantization error
of the curves added is printed (positions in cm, orientations as quaternion components).

Before that, unless --keep-spikes: a skinned bone that turns more than 90 degrees in one key and comes back within
30 degrees in at most three (a wrist flipped for a frame) gets the rotation between the keys around it: 21 of 2500
of the game's adult Sim clips have such a spike, 74 of the 416 of TheSims3AspirationSystem's rewards. Turns that
stay are listed, not changed.

Put the copy in place of the original package (keep the original out of Mods: two packages with the same clips
leave it to the load order which one plays).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import clip as cm, clipwrite, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402
import ikfix  # noqa: E402

AURIG = pkg.fnv64('auRig')
HELPERS = ('noBind', 'slot', 'Target', 'carry', 'Prop')    # and b__ROOT__ itself
TURN, BACK, SPAN = 90.0, 30.0, 3
# A smaller turn counts as a spike when it is isolated: it comes back within ISOLATED of its size and the bone moves
# less than that in the key before it and in the key after its return (the reNuYu's upper arm, 71 degrees for one
# key: the hand 60 cm away and back; a shaking hand moves as much in the keys around and is left alone).
LOW, ISOLATED = 45.0, 0.2
# Only for the bones that carry the hands, feet and head: the game's own clips move fingers, eyelids, lips and
# skirts that fast (a grip snapping shut, a blink: 60 of its 3343 adult clips).
LIMBS = ('L_Clavicle', 'R_Clavicle', 'L_UpperArm__', 'R_UpperArm__', 'L_Forearm__', 'R_Forearm__', 'L_Hand__',
         'R_Hand__', 'L_Thigh__', 'R_Thigh__', 'L_Calf__', 'R_Calf__', 'L_Foot__', 'R_Foot__', 'Neck', 'Head__',
         'Spine', 'Pelvis', 'ROOT_bind')


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.degrees(2 * np.arccos(min(1.0, abs(float(np.dot(a, b)))))))


def _spikes(name: str, q: np.ndarray) -> tuple[list[tuple[int, int]], list[str]]:
    """The spikes of one bone's keys: (first key, key it is back at) each, and a line per turn that stays."""
    found, stays = [], []
    k = 1
    while k < len(q):
        turn = _angle(q[k - 1], q[k])
        back = None
        if turn > TURN:
            # the spike may start a key or two before its largest turn (a spin the long way round: 76, 137, 147
            # degrees, back where it was): the earliest start that comes back within SPAN keys of it
            for start in range(max(1, k - SPAN + 1), k + 1):
                back = next((j for j in range(k + 1, min(start + SPAN + 1, len(q)))
                             if _angle(q[start - 1], q[j]) < BACK), None)
                if back is not None:
                    found.append((start, back))
                    break
            if back is None:
                stays.append((k, turn))
            else:
                k = back + 1
                continue
        elif turn > LOW and any(name.startswith(f'b__{x}') for x in LIMBS):
            small = ISOLATED * turn
            back = next((j for j in range(k + 1, min(k + SPAN + 1, len(q))) if _angle(q[k - 1], q[j]) < small), None)
            if back is not None and ((k >= 2 and _angle(q[k - 2], q[k - 1]) >= small) or
                                     (back + 1 < len(q) and _angle(q[back], q[back + 1]) >= small)):
                back = None
        if back is not None:
            found.append((k, back))
            k = back
        k += 1
    return found, stays


def despike(rig: rigmod.Rig, c: cm.Clip) -> tuple[dict, list[str]]:
    """Skinned bones that turn more than TURN degrees from one key to the next and come back within BACK degrees
    of where they were in at most SPAN keys (a flipped wrist for a frame or two), or a limb bone's smaller isolated
    turn (LOW, ISOLATED): those keys get the rotation between the two around them, in place in the clip, and so do
    the bone's descendants (a body flipped with its pelvis keeps its legs on it). Returns the curves changed and a
    line each; turns that do not come back are left alone and listed."""
    names = dict(zip(rig.hashes, rig.names))
    curves = {}
    for track, kinds in c.tracks.items():
        name = names.get(track, '')
        curve = kinds.get(cm.ORIENTATION)
        if not name.startswith('b__') or name == 'b__ROOT__' or any(h in name for h in HELPERS) or curve is None \
                or len(curve.frames) < 3:
            continue
        curves[track] = (name, curve, curve.values.astype(np.float64)[:, :4].copy())
    lines, ranges = [], {}
    for track, (name, curve, q) in curves.items():
        found, stays = _spikes(name, q)
        for k, turn in stays:
            lines.append(f'{name}: turns {turn:.0f}° at frame {int(curve.frames[k])} and stays (left alone)')
        for k, back in found:
            ranges.setdefault(rig.names.index(name), []).append((int(curve.frames[k - 1]), int(curve.frames[back])))
    # each range smooths its bone and the bone's descendants over the same frames
    children = {}
    for i, parent in enumerate(rig.parents):
        children.setdefault(int(parent), []).append(i)

    def below(i):
        out, todo = [], [i]
        while todo:
            j = todo.pop()
            out.append(j)
            todo += children.get(j, [])
        return out
    done = {}
    for bone, spans in ranges.items():
        for f0, f1 in spans:
            for j in below(bone):
                if rig.hashes[j] not in curves:
                    continue
                name, curve, q = curves[rig.hashes[j]]
                frames = [int(f) for f in curve.frames]
                if f0 not in frames or f1 not in frames:
                    continue
                k0, k1 = frames.index(f0), frames.index(f1)
                a, b = q[k0], q[k1] * (1 if np.dot(q[k0], q[k1]) >= 0 else -1)
                for k in range(k0 + 1, k1):
                    t = (frames[k] - f0) / (f1 - f0)
                    v = (1 - t) * a + t * b
                    q[k] = v / np.linalg.norm(v)
                if k1 - k0 > 1:
                    done.setdefault(name, set()).add((f0 + 1, f1 - 1, j == bone))
    changed = {}
    for track, (name, curve, q) in curves.items():
        if name not in done:
            continue
        values = curve.values.copy()
        values[:, :4] = q.astype(np.float32)
        new = cm.Curve(cm.ORIENTATION, curve.frames, values, curve.no_blend)
        c.tracks[track][cm.ORIENTATION] = new
        changed[(track, cm.ORIENTATION)] = new
        own = sorted((a, b) for a, b, mine in done[name] if mine)
        if own:
            lines.append(f'{name}: spike smoothed at frame ' + ', '.join(f'{a}' if a == b else f'{a}-{b}' for a, b in own))
    return changed, lines


def wanted(c: cm.Clip, table: list, names: set[str]) -> bool:
    if names:
        return c.name in names
    slots = {s for chain in table for _, _, s in chain}
    return c.name.lower().startswith('a') and pkg.fnv32('b__pelvis__') in c.tracks and 'rootWorld' not in slots


def fixed(rig: rigmod.Rig, data: bytes, arms: bool, poles: bool, arm_slot: str,
          spikes: bool = True) -> tuple[bytes, str, list[str]]:
    """The clip with its spikes smoothed and the IK channels written, a line on its check and the spike lines."""
    before = cm.read(data)
    c = cm.read(data)
    smoothed, notes = despike(rig, c) if spikes else ({}, [])
    table, added = ikfix.fix(rig, c, arms, poles, arm_slot, cm.ik_table(data))
    out = clipwrite.write(data, {**smoothed, **added}, table)
    after = cm.read(out)
    for track, kinds in before.tracks.items():
        for kind, curve in kinds.items():
            if (track, kind) in added or (track, kind) in smoothed:
                continue
            again = after.tracks[track][kind]
            if not (np.array_equal(curve.values, again.values) and np.array_equal(curve.frames, again.frames)):
                raise AssertionError(f'{before.name}: curve {track:08X}/{kind} changed')
    if [list(t) for t in cm.ik_table(out)] != [list(t) for t in table]:
        raise AssertionError(f'{before.name}: IK table not as meant')
    if cm.last_needed_event(out) != cm.last_needed_event(data):
        raise AssertionError(f'{before.name}: events changed')
    pos = max((np.abs(after.tracks[t][k].values[:, :3] - v[:, :3]).max() for (t, k), v in added.items()
               if k == cm.POSITION), default=0.0)
    rot = max((np.abs(after.tracks[t][k].values - v).max() for (t, k), v in added.items()
               if k == cm.ORIENTATION), default=0.0)
    return out, f'{len(added)} curves, IK {[len(t) for t in table]}, error {pos * 100:.3f} cm / {rot:.5f}', notes


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('package')
    ap.add_argument('out')
    ap.add_argument('--clip', nargs='*', default=[])
    ap.add_argument('--no-arms', action='store_true')
    ap.add_argument('--no-poles', action='store_true')
    ap.add_argument('--arm-slot', default='b__ROOT__')
    ap.add_argument('--keep-spikes', action='store_true')
    a = ap.parse_args(argv[1:])
    if Path(a.out).resolve() == Path(a.package).resolve():
        raise SystemExit('write to another file: the original is read while the copy is written')
    rig = rigmod.read(pkg.game().get(pkg.RIG, AURIG))
    replace = {}
    for e in pkg.read_index(a.package):
        if e.type != pkg.CLIP:
            continue
        data = pkg.read(e)
        try:
            c = cm.read(data)
        except Exception as ex:     # a clip the reader does not know is copied as it is
            print(f'{e.instance:016X}: not read ({ex!r}), copied')
            continue
        if not wanted(c, cm.ik_table(data), set(a.clip)):
            continue
        out, line, notes = fixed(rig, data, not a.no_arms, not a.no_poles, a.arm_slot, not a.keep_spikes)
        replace[(e.type, e.group, e.instance)] = out
        print(f'{c.name}: {line}')
        for note in notes:
            print(f'    {note}')
    pkg.copy_package(a.package, a.out, replace)
    print(f'{len(replace)} clips fixed; {a.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
