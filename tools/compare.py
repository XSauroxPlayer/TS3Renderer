"""Engine against game: a recorded object playing a clip, compared bone by bone with the clip sampled offline.
Each recorded pose is matched to the clip time that fits its body bones best, so pose fidelity is measured apart
from timing (game hitches stall the animation clock, then jump it).

    python tools/compare.py <file.ts3rec> <obj> <clip name> [--mode hold|linear|step]

<obj> as in measure.py (0xPTR or part of the manifest name). The clip's span comes from the probe marks
"clip begin <name>" / "clip end <name>" (ts3r_clips). The marks reach the recorder through a file the ASI polls
every 100 ms, so the clip start is fitted: the offset that best matches the recorded poses, searched around the mark.
Compared in model space (bone matrices before the object's world matrix). Fidelity thresholds of the design: 1 cm,
2 degrees.
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import clip as clipmod  # noqa: E402
from engine import pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import ts3rec  # noqa: E402
from measure import find_object  # noqa: E402


def mark_time(rec: ts3rec.Recording, prefix: str) -> float | None:
    for q, text in rec.marks:
        if text.startswith(prefix) or (' ' + prefix) in text:
            return (q - rec.marks[0][0]) / rec.qpc_frequency
    return None


def angle_deg(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Angle between rotation parts of (n, 4, 4) matrices, degrees."""
    r = np.einsum('nij,nkj->nik', a[:, :3, :3], b[:, :3, :3])
    c = (np.trace(r, axis1=1, axis2=2) - 1) / 2
    return np.degrees(np.arccos(np.clip(c, -1, 1)))


class Comparison:
    def __init__(self, rec: ts3rec.Recording, obj_spec: str, clip_name: str, mode: str = 'hold',
                 library: pkg.Library | None = None):
        lib = library or pkg.game()
        by_obj = ts3rec.poses_by_object(rec)
        self.obj = find_object(rec, obj_spec, by_obj)
        poses = by_obj[self.obj]
        rig_inst = rec.rigs[poses[0].rig].key[1]
        self.rig = rigmod.read(lib.get(pkg.RIG, rig_inst))
        data = lib.get(pkg.CLIP, pkg.clip_instance(clip_name))
        if data is None:
            raise SystemExit(f'clip {clip_name} not found')
        self.clip = clipmod.read(data)
        self.mode = mode
        begin = mark_time(rec, f'clip begin {clip_name}')
        end = mark_time(rec, f'clip end {clip_name}')
        if begin is None:
            raise SystemExit(f'no "clip begin {clip_name}" mark')
        self.begin, self.end = begin, end if end is not None else begin + self.clip.duration
        t = np.array([(p.qpc - rec.marks[0][0]) / rec.qpc_frequency for p in poses])
        keep = (t >= self.begin) & (t <= self.end)
        self.t = t[keep]
        self.game = np.array([p.matrices for p, k in zip(poses, keep) if k], dtype=np.float64)
        self.tracked = [i for i, h in enumerate(self.rig.hashes) if h in self.clip.tracks]


def subtree(rig: rigmod.Rig, name: str) -> set[int]:
    out = {rig.index(name)}
    for i, p in enumerate(rig.parents):
        if p in out:
            out.add(i)
    return out


def groups(rig: rigmod.Rig) -> dict[str, list[int]]:
    """Bone groups reported apart. 'body': the skinned skeleton the clip drives. 'fingers': may carry a hand-pose
    layer. 'head+face': the neck subtree, which game layers move on top of the clip (look-at, expressions).
    'slots': slot, target and helper bones; most have a zero rest pose in the rig and take per-Sim values in game
    (constant for a Sim, different between Sims: the body shape), a few (slotOffset, Info) are driven at run time."""
    head = subtree(rig, 'b__Neck__')
    slots = {i for i, n in enumerate(rig.names) if not n.startswith('b__') or 'slot' in n or 'Target' in n} - head
    fingers = {i for i, n in enumerate(rig.names)
               if any(f in n for f in ('Thumb', 'Index', 'Mid', 'Ring', 'Pinky'))} - head - slots
    body = set(range(len(rig.names))) - head - slots - fingers
    return {'body': sorted(body), 'fingers': sorted(fingers), 'head+face': sorted(head), 'slots': sorted(slots)}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('rec')
    ap.add_argument('obj')
    ap.add_argument('clip')
    ap.add_argument('--mode', default='hold', choices=['hold', 'linear', 'step'])
    a = ap.parse_args(argv[1:])
    cmp = Comparison(ts3rec.read(a.rec), a.obj, a.clip, a.mode)
    grp = groups(cmp.rig)
    sel = range(len(cmp.t))
    print(f'{a.clip}: {cmp.clip.frame_count} frames ({cmp.clip.duration:.2f} s), mode {a.mode}; '
          f'{len(cmp.t)} recorded poses between the marks ({cmp.begin:.3f}-{cmp.end:.3f} s)')
    # Each pose matched on its own clip time: game hitches stall and then jump the animation clock, so pose
    # fidelity is measured apart from timing.
    last = cmp.clip.frame_count - 1
    body = grp['body']
    frames, dpos, drot = [], [], []
    for k in sel:
        g = cmp.game[k]

        def at(f: float) -> np.ndarray:
            p, q = pose.locals_at(cmp.rig, cmp.clip, f * cmp.clip.frame_duration, a.mode)
            return pose.model_matrices(cmp.rig, p, q)

        def err(f: float) -> float:
            return float(np.linalg.norm(at(f)[body, 3, :3] - g[body, 3, :3], axis=1).mean())

        f = min(np.arange(0, last + 1e-9, 0.5), key=err)
        f = min(np.arange(max(f - 0.5, 0), min(f + 0.5, last) + 1e-9, 0.05), key=err)
        e = at(f)
        frames.append(f)
        dpos.append(np.linalg.norm(e[:, 3, :3] - g[:, 3, :3], axis=1) * 100)
        drot.append(angle_deg(e, g))
    frames, dpos, drot = np.array(frames), np.array(dpos), np.array(drot)
    core = dpos[:, body].mean(axis=1) < 1.0
    fit = np.polyfit(cmp.t[core], frames[core], 1)
    print(f'clip time against recording time: {fit[0] * cmp.clip.frame_duration:.2f}x (game speed); '
          f'{int(core.sum())} poses match a clip time within 1 cm on average (the rest: blends at the ends, hitches)')
    for name, bones in grp.items():
        P, R = dpos[core][:, bones], drot[core][:, bones]
        worst = bones[int(P.max(axis=0).argmax())]
        print(f'  {name:9s} {len(bones):3d} bones  position mean {P.mean():5.2f} cm  p95 {np.percentile(P, 95):5.2f}  '
              f'max {P.max():5.2f} ({cmp.rig.names[worst]})  rotation mean {R.mean():5.2f} deg  '
              f'p95 {np.percentile(R, 95):5.2f}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
