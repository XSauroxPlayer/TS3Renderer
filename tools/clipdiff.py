"""Compares the Sim clips of two versions of a mod (before and after a re-conversion, a re-export or modfix): what got
better and what got worse, with no scene and no game.

    python tools/clipdiff.py <old package or folder> <new package or folder> [--turn 15] [--step 5] [--json out.json]

Packages pair by file name (a folder against a folder) and clips by instance. A folder of loose .clip files (a
converter's clips folder, before they go into a package) is read as one set of clips. Per clip that moves a Sim (it keys
b__Pelvis__), each of the arms' (the wrist roll bones too), legs', pelvis' and head's bones gives its worst one-frame
change: how far it turns in the world (degrees) and how far it moves (cm). A clip whose worst turn changed by more
than --turn degrees, or whose worst step by more than --step cm, is listed with the bone and frame on each side; the
rest count as the same.
A fix that helps one clip can make others worse: the converter's two-bone IK, made a hinge everywhere to stop one
forearm twisting half a turn about itself, made 9 of the Love Tub's 176 clips worse (2026-12-20).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402

from engine import clip as cm, pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402
import clipcheck  # noqa: E402
import clipfix  # noqa: E402

BONES = ('b__L_UpperArm__', 'b__L_Forearm__', 'b__L_Wrist__', 'b__L_Hand__',
         'b__R_UpperArm__', 'b__R_Forearm__', 'b__R_Wrist__', 'b__R_Hand__',
         'b__L_Thigh__', 'b__L_Calf__', 'b__L_Foot__', 'b__R_Thigh__', 'b__R_Calf__', 'b__R_Foot__',
         'b__Pelvis__', 'b__Head__')


def jumps(rotations: np.ndarray, positions: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(worst turn per bone in degrees, its frame, worst step per bone in the positions' unit, its frame) of
    rotations (frames, bones, 3, 3) and positions (frames, bones, 3); frame k is the change from k-1 to k."""
    if len(rotations) < 2:
        zero = np.zeros(rotations.shape[1])
        return zero, zero.astype(int), zero, zero.astype(int)
    rel = np.einsum('fbji,fbjk->fbik', rotations[:-1], rotations[1:])
    cos = np.clip((np.trace(rel, axis1=2, axis2=3) - 1) / 2, -1, 1)
    turn = np.degrees(np.arccos(cos))
    step = np.linalg.norm(positions[1:] - positions[:-1], axis=2)
    return turn.max(0), turn.argmax(0) + 1, step.max(0), step.argmax(0) + 1


def _rotation(m: np.ndarray) -> np.ndarray:
    u, _s, vt = np.linalg.svd(m[:3, :3])
    return u @ vt


def worst(rig: rigmod.Rig, c: cm.Clip) -> dict:
    """{'turn', 'turn_frame', 'step' (cm), 'step_frame'} per bone of BONES of clip c, sampled at its keys."""
    ix = [rig.names.index(b) for b in BONES]
    rots, poss = [], []
    for f in range(c.frame_count):
        w = pose.matrices(rig, pose.sample(rig, c, f * c.frame_duration))
        rots.append([_rotation(w[i]) for i in ix])
        poss.append([w[i][3, :3] for i in ix])
    turn, tf, step, sf = jumps(np.array(rots), np.array(poss) * 100)
    return {b: {'turn': float(turn[k]), 'turn_frame': int(tf[k]), 'step': float(step[k]), 'step_frame': int(sf[k])}
            for k, b in enumerate(BONES)}


def verdict(old: dict, new: dict, turn: float, step: float) -> str:
    """'better', 'worse' or 'same' from the worst bone on each side (worse wins over better)."""
    dt = max(v['turn'] for v in new.values()) - max(v['turn'] for v in old.values())
    ds = max(v['step'] for v in new.values()) - max(v['step'] for v in old.values())
    if dt > turn or ds > step:
        return 'worse'
    if dt < -turn or ds < -step:
        return 'better'
    return 'same'


def _top(found: dict, key: str) -> str:
    bone = max(found, key=lambda b: found[b][key])
    unit = ' deg' if key == 'turn' else ' cm'
    return f'{found[bone][key]:.1f}{unit} {bone[3:-2]} at {found[bone][key + "_frame"]}'


def _loose(path: Path) -> list[Path]:
    return sorted(path.glob('*.clip')) if path.is_dir() else []


def sim_clips(path: Path) -> dict[int, cm.Clip]:
    """{instance: clip} of the Sim clips of a package or of a folder of loose .clip files."""
    if path.is_dir():
        found = ((pkg.clip_instance(p.stem), p.read_bytes) for p in _loose(path))
    else:
        found = ((e.instance, lambda e=e: pkg.read(e)) for e in pkg.read_index(str(path)) if e.type == pkg.CLIP)
    out = {}
    for instance, data in found:
        try:
            c = cm.read(data())
        except Exception:               # a clip the reader does not know: not compared
            continue
        if pkg.fnv32('b__pelvis__') in c.tracks and clipfix.actor(c.name) not in clipfix.PETS:
            out[instance] = c
    return out


def pairs(old: str, new: str) -> list[tuple[Path, Path]]:
    a, b = Path(old), Path(new)
    if (a.is_file() and b.is_file()) or (_loose(a) and _loose(b)):
        return [(a, b)]
    olds = {p.name: p for p in clipcheck.packages([old])}
    return [(olds[p.name], p) for p in clipcheck.packages([new]) if p.name in olds]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('old')
    ap.add_argument('new')
    ap.add_argument('--turn', type=float, default=15.0)
    ap.add_argument('--step', type=float, default=5.0)
    ap.add_argument('--json')
    a = ap.parse_args(argv[1:])
    rig = rigmod.read(pkg.game().get(pkg.RIG, clipcheck.AURIG))
    counts = {'better': 0, 'worse': 0, 'same': 0, 'only old': 0, 'only new': 0}
    report = {}
    for po, pn in pairs(a.old, a.new):
        old, new = sim_clips(po), sim_clips(pn)
        counts['only old'] += len(old.keys() - new.keys())
        counts['only new'] += len(new.keys() - old.keys())
        lines = {}
        for inst in sorted(old.keys() & new.keys()):
            wo, wn = worst(rig, old[inst]), worst(rig, new[inst])
            v = verdict(wo, wn, a.turn, a.step)
            counts[v] += 1
            if v != 'same':
                lines[new[inst].name] = {'verdict': v, 'old': wo, 'new': wn}
                print(f'{pn.name}  {new[inst].name}: {v}\n    turn {_top(wo, "turn")} -> {_top(wn, "turn")}'
                      f'\n    step {_top(wo, "step")} -> {_top(wn, "step")}')
        if lines:
            report[pn.name] = lines
    print(', '.join(f'{k} {n}' for k, n in counts.items()))
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1), encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
