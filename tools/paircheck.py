"""Checks each Sim clip of a package against its object's clip (a2o_x against o2a_x), with no scene and no game.

    python tools/paircheck.py <package or folder> ... [--clip name ...] [--spot x z fx fz] [--json out.json]

Where a Sim clip's IK holds a hand on an object slot at full weight, the game puts the hand on the slot as the
object's clip moves it, times the clip's offset; a converter makes that offset from the clip's own hand, so the two
meet (0.1 cm in every pair of TheSims3AspirationSystem's rewards). A frame where they do not is a frame where the IK
pulls the hand off the clip's own arm: a bad key in the object's clip (the counterfeiting machine's crank turned 148
degrees for a frame), or a Sim clip changed without its object (an arm smoothed by itself).

The Sim stands at a spot of the object's space (x, z, facing fx, fz) that the mod's routing gives; without --spot
the spot that brings the hands nearest is fitted (a turn and a move on the floor), which finds the mod's own to the
millimetre. Reported per pair: the frames with a hand held at full weight, the median and largest distance at a
shift of 0 (both clips started together, as the mod's interactions do) and the shift of the object's clip (-20..20
frames) that fits best, with the spot.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402

from engine import clip as cm, ik, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402
import clipcheck  # noqa: E402
import clipfix  # noqa: E402
import ikfix  # noqa: E402

FULL = 0.999        # the target's weight
SHIFTS = range(-20, 21)
PAIR = 3.0          # cm: a frame farther than this is reported
# The held hand leaving the line between the frames around it by more than JUMP cm for one frame, that line shorter
# than JUMP_LINE times that: the object's slot jumping (the crank: 17 cm at frame 41 of counterfeit_stop, the line
# 6.6), which the clip's own hand may follow too (the converter took it from there).
JUMP, JUMP_LINE = 10.0, 0.5


def _frames(rig: rigmod.Rig, c: cm.Clip) -> tuple[list, list[np.ndarray]]:
    locals_, models = ikfix._poses(rig, c)
    return locals_, [np.array([[float(v) for v in row] for row in m]) for m in models]


def _held(sim_rig, locals_, models, table, obj_rig, obj_models, shift):
    """(frame, FK hand in the Sim's space, aim in the object's space, chain) for each frame where a hand's IK weighs
    only on an object slot, in full."""
    out = []
    for k, entries in enumerate(table[:2]):
        if k >= len(sim_rig.chains) or not any(a != 'x' for _, a, _ in entries):
            continue
        chain = sim_rig.chains[k]
        hand = chain.bones[-1]
        for f, (local, m) in enumerate(zip(locals_, models)):
            w = [max(float(local[chain.info[n], 2]), 0.0) if 0 <= n < len(chain.info) else 0.0 for n, _, _ in entries]
            j = next((j for j, (n, a, s) in enumerate(entries) if a != 'x' and w[j] >= FULL and sum(w) - w[j] < 1e-3),
                     None)
            if j is None:
                continue
            n, _, slot = entries[j]
            si = obj_rig.bone_index(slot)
            if si < 0:
                continue
            s = obj_models[min(max(f + shift, 0), len(obj_models) - 1)][si]
            q = ik._unit4(ik._qmul(tuple(s[4:8]), tuple(local[chain.info[n], 4:8])))
            out.append((f, m[hand][0:3], s[0:3] + np.array(ikfix._rotate(q, local[chain.slot_offset, 0:3])), k))
    return out


def to_object(p, spot) -> np.ndarray:
    """A point of the Sim's space in the object's, the Sim at spot (x, z, fx, fz): its +z is (fx, fz) there."""
    x, z, fx, fz = spot
    return np.array([x + p[0] * fz + p[2] * fx, p[1], z - p[0] * fx + p[2] * fz])


def fit(hands, aims) -> tuple[float, float, float, float]:
    """The spot that puts the hands (Sim space) nearest their aims (object space): a turn about y and a move on the
    floor (2D Kabsch), heights as they are."""
    h, a = np.array(hands)[:, [0, 2]], np.array(aims)[:, [0, 2]]
    hc, ac = h.mean(0), a.mean(0)
    u = ((h - hc) * (a - ac)).sum()
    v = ((h - hc)[:, 0] * (a - ac)[:, 1] - (h - hc)[:, 1] * (a - ac)[:, 0]).sum()
    th = np.arctan2(v, u)
    c, s = np.cos(th), np.sin(th)
    t = ac - np.array([c * hc[0] - s * hc[1], s * hc[0] + c * hc[1]])
    return float(t[0]), float(t[1]), float(-s), float(c)


def check(path: str, names: set[str] = frozenset(), spot=None) -> list[dict]:
    """The pairs of one package: per a2o clip with an object target and its o2a, the result (see the module's text)."""
    ix = pkg.read_index(path)
    clips = {}
    for e in ix:
        if e.type == pkg.CLIP:
            data = pkg.read(e)
            try:
                c = cm.read(data)
            except Exception:
                continue
            clips[c.name.lower()] = (c, data)
    rigs = []
    for e in ix:
        if e.type == pkg.RIG:
            try:
                rigs.append(rigmod.read(pkg.read(e)))
            except Exception:       # a Granny2 rig (some store objects'): not read, its pairs get "no rig"
                pass
    sim_rig = rigmod.read(pkg.game().get(pkg.RIG, clipfix.AURIG))
    out = []
    for name, (c, data) in sorted(clips.items()):
        if not name.startswith('a2o_') or (names and name not in names):
            continue
        table = cm.ik_table(data)
        slots = {s for t in table[:2] for _, a, s in t if a != 'x'}
        pair = clips.get('o2a_' + name[4:])
        if not slots or pair is None:
            continue
        obj_rig = next((r for r in rigs if all(r.bone_index(s) >= 0 for s in slots)), None)
        if obj_rig is None:
            out.append({'clip': c.name, 'note': f'no rig in the package with {sorted(slots)}'})
            continue
        locals_, models = _frames(sim_rig, c)
        _, obj_models = _frames(obj_rig, pair[0])
        rows = {s: _held(sim_rig, locals_, models, table, obj_rig, obj_models, s) for s in SHIFTS}
        if not rows[0]:
            continue
        where = spot or fit([r[1] for r in rows[0]], [r[2] for r in rows[0]])

        def dist(r):
            return np.array([100 * np.linalg.norm(to_object(h, where) - a) for _, h, a, _ in r])
        d0 = dist(rows[0])
        best = min(SHIFTS, key=lambda s: float(np.median(dist(rows[s]))) if rows[s] else 1e9)
        far = [int(rows[0][i][0]) for i in np.flatnonzero(d0 > PAIR)]
        aims = {(k, f): a for f, _, a, k in rows[0]}
        jumps = set()
        for k, f in aims:
            if (k, f - 1) in aims and (k, f + 1) in aims:
                off = 100 * np.linalg.norm(aims[k, f] - (aims[k, f - 1] + aims[k, f + 1]) / 2)
                if off > JUMP and 100 * np.linalg.norm(aims[k, f + 1] - aims[k, f - 1]) < JUMP_LINE * off:
                    jumps.add((f, round(float(off), 1)))
        jumps = sorted(jumps)
        out.append({'clip': c.name, 'frames': len(d0), 'median': round(float(np.median(d0)), 2),
                    'max': round(float(d0.max()), 2), 'max_frame': int(rows[0][int(d0.argmax())][0]),
                    'far_frames': sorted(set(far)), 'jumps': jumps, 'best_shift': best,
                    'best_median': round(float(np.median(dist(rows[best]))), 2),
                    'spot': [round(v, 3) for v in where]})
    return out


def lines(result: dict) -> list[str]:
    """The findings of one pair, for a report: frames where the IK pulls the hand off the clip's own arm."""
    if 'note' in result:
        return [f"pair: {result['note']}"]
    out = []
    if result['far_frames']:
        f = result['far_frames']
        out.append(f"pair: the hand held on the object is up to {result['max']:.0f} cm off the clip's own hand at "
                   f"frame {result['max_frame']} ({len(f)} frames over {PAIR:.0f} cm: {f[:8]}{' ...' if len(f) > 8 else ''})")
    for f, off in result['jumps']:
        out.append(f"pair: the slot the hand is held on jumps {off:.0f} cm off its path at frame {f} and back (a bad "
                   f"key of the object's clip: tools/clipfix.py smooths it)")
    if result['best_shift'] != 0 and result['best_median'] + PAIR < result['median']:
        out.append(f"pair: the object's clip fits {result['best_shift']:+d} frames off (median {result['median']:.1f} "
                   f"-> {result['best_median']:.1f} cm)")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('paths', nargs='+')
    ap.add_argument('--clip', nargs='*', default=[])
    ap.add_argument('--spot', nargs=4, type=float)
    ap.add_argument('--json')
    a = ap.parse_args(argv[1:])
    report = {}
    for path in clipcheck.packages(a.paths):
        results = check(str(path), {n.lower() for n in a.clip}, tuple(a.spot) if a.spot else None)
        if results:
            report[path.name] = results
            print(path.name)
        for r in results:
            if 'note' in r:
                print(f"  {r['clip']}: {r['note']}")
                continue
            print(f"  {r['clip']:55s} {r['frames']:4d} frames held  median {r['median']:5.1f}  max {r['max']:5.1f} cm "
                  f"(frame {r['max_frame']})  best shift {r['best_shift']:+d}  spot {r['spot']}")
            for line in lines(r):
                print(f'      {line}')
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
