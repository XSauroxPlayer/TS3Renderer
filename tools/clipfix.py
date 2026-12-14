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
HELPERS = ('noBind', 'slot', 'Target', 'ROOT', 'carry', 'Prop')
TURN, BACK, SPAN = 90.0, 30.0, 3


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.degrees(2 * np.arccos(min(1.0, abs(float(np.dot(a, b)))))))


def despike(rig: rigmod.Rig, c: cm.Clip) -> tuple[dict, list[str]]:
    """Skinned bones that turn more than TURN degrees from one key to the next and come back within BACK degrees
    of where they were in at most SPAN keys (a flipped wrist for a frame or two): those keys get the rotation
    between the two around them, in place in the clip. Returns the curves changed and a line each; turns that do
    not come back are left alone and listed."""
    names = dict(zip(rig.hashes, rig.names))
    changed, lines = {}, []
    for track, kinds in c.tracks.items():
        name = names.get(track, '')
        curve = kinds.get(cm.ORIENTATION)
        if not name.startswith('b__') or any(h in name for h in HELPERS) or curve is None or len(curve.frames) < 3:
            continue
        q = curve.values.astype(np.float64)
        k, fixed_here = 1, []
        while k < len(q):
            if _angle(q[k - 1], q[k]) > TURN:
                back = next((j for j in range(k + 1, min(k + SPAN + 1, len(q))) if _angle(q[k - 1], q[j]) < BACK),
                            None)
                if back is None:
                    lines.append(f'{name}: turns {_angle(q[k - 1], q[k]):.0f}° at frame {int(curve.frames[k])} '
                                 f'and stays (left alone)')
                else:
                    a, b = q[k - 1], q[back] * (1 if np.dot(q[k - 1], q[back]) >= 0 else -1)
                    f0, f1 = curve.frames[k - 1], curve.frames[back]
                    for j in range(k, back):
                        t = (curve.frames[j] - f0) / (f1 - f0)
                        v = (1 - t) * a + t * b
                        q[j] = v / np.linalg.norm(v)
                    fixed_here.append(f'{int(curve.frames[k])}' + (f'-{int(curve.frames[back - 1])}'
                                                                  if back - k > 1 else ''))
                    k = back
            k += 1
        if fixed_here:
            values = curve.values.copy()
            values[:, :4] = q.astype(np.float32)
            new = cm.Curve(cm.ORIENTATION, curve.frames, values, curve.no_blend)
            kinds[cm.ORIENTATION] = new
            changed[(track, cm.ORIENTATION)] = new
            lines.append(f'{name}: spike smoothed at frame {", ".join(fixed_here)}')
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
