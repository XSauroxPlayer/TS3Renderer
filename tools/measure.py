"""Measurements on .ts3rec recordings, in world space (metres, y up).

    python tools/measure.py <file.ts3rec> dist <obj>:<bone> <obj>:<bone> [--step 0.5]
    python tools/measure.py <file.ts3rec> slide <obj>:<bone> [--below 0.05]
    python tools/measure.py <file.ts3rec> bones <obj>

<obj> is the native object (0x3EDAFC90, as printed by ts3rec.py) or, with a probe manifest, a substring of the name.
<bone> is a bone name (b__R_Hand__) or an index; names are matched by hash, so version 1 files work too.

dist   distance between two bones over time: min, mean, max and one sample every --step seconds. Use it for contact
       checks (hand on a handle, Sim pelvis to seat slot).
slide  horizontal drift of a bone while it is within --below metres of its lowest height: foot sliding during steps.
bones  the object's bones: index, parent, name (or hash when the file has no names).
"""
from __future__ import annotations

import argparse
import sys

import numpy as np

import ts3rec
from view import world_bones


def fnv32(name: str) -> int:
    h = 0x811C9DC5
    for c in name.lower().encode('ascii'):
        h = (h * 0x01000193) & 0xFFFFFFFF
        h ^= c
    return h


class Series:
    """One bone of one object over the recording."""

    def __init__(self, rec: ts3rec.Recording, spec: str):
        obj_spec, _, bone = spec.rpartition(':')
        by_obj = ts3rec.poses_by_object(rec)
        self.obj = find_object(rec, obj_spec, by_obj)
        poses = by_obj[self.obj]
        rig = rec.rigs[poses[0].rig]
        self.bone = int(bone) if bone.isdigit() else rig.hashes.index(fnv32(bone)) if fnv32(bone) in rig.hashes else -1
        if not 0 <= self.bone < len(rig.parents):
            raise SystemExit(f'bone {bone} not in the rig of 0x{self.obj:08X}')
        self.label = spec
        self.t = np.array([(p.qpc - rec.marks[0][0]) / rec.qpc_frequency for p in poses])
        self.pos = np.array([world_bones(p)[self.bone] for p in poses])

    def at(self, t: np.ndarray) -> np.ndarray:
        return np.stack([np.interp(t, self.t, self.pos[:, k]) for k in range(3)], axis=-1)


def find_object(rec: ts3rec.Recording, spec: str, by_obj: dict) -> int:
    if spec.lower().startswith('0x'):
        obj = int(spec, 16)
        if obj in by_obj:
            return obj
        raise SystemExit(f'object {spec} not recorded')
    hits = [obj for obj, m in ts3rec.identify(rec).items() if spec.lower() in m.name.lower()]
    if len(hits) != 1:
        raise SystemExit(f'"{spec}" matches {len(hits)} recorded objects')
    return hits[0]


def dist(rec: ts3rec.Recording, a: str, b: str, step: float) -> None:
    sa, sb = Series(rec, a), Series(rec, b)
    t = sa.t[(sa.t >= sb.t[0]) & (sa.t <= sb.t[-1])]
    d = np.linalg.norm(sa.pos[(sa.t >= sb.t[0]) & (sa.t <= sb.t[-1])] - sb.at(t), axis=1)
    print(f'{a} to {b}: min {d.min():.3f} m at {t[d.argmin()]:.2f} s, mean {d.mean():.3f}, '
          f'max {d.max():.3f} m at {t[d.argmax()]:.2f} s')
    for s in np.arange(t[0], t[-1] + 1e-9, step):
        i = int(np.abs(t - s).argmin())
        print(f'  {t[i]:7.2f} s  {d[i]:.3f} m')


def slide(rec: ts3rec.Recording, spec: str, below: float) -> None:
    s = Series(rec, spec)
    low = s.pos[:, 1] <= s.pos[:, 1].min() + below
    print(f'{spec}: lowest height {s.pos[:, 1].min():.3f} m, down {low.mean() * 100:.0f}% of the time')
    start = None
    for i in range(len(low) + 1):
        if i < len(low) and low[i]:
            start = i if start is None else start
        elif start is not None:
            seg = s.pos[start:i]
            drift = np.linalg.norm(seg[-1, [0, 2]] - seg[0, [0, 2]])
            path = np.linalg.norm(np.diff(seg[:, [0, 2]], axis=0), axis=1).sum()
            print(f'  {s.t[start]:7.2f}-{s.t[i - 1]:7.2f} s  drift {drift * 100:6.1f} cm, path {path * 100:6.1f} cm')
            start = None


def bones(rec: ts3rec.Recording, spec: str) -> None:
    by_obj = ts3rec.poses_by_object(rec)
    obj = find_object(rec, spec, by_obj)
    rig = rec.rigs[by_obj[obj][0].rig]
    for i, (par, h, name) in enumerate(zip(rig.parents, rig.hashes, rig.names)):
        print(f'  {i:3d} parent {par:3d}  {name or f"hash 0x{h:08X}"}')


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('rec')
    ap.add_argument('what', choices=['dist', 'slide', 'bones'])
    ap.add_argument('args', nargs='+')
    ap.add_argument('--step', type=float, default=0.5)
    ap.add_argument('--below', type=float, default=0.05)
    a = ap.parse_args(argv[1:])
    rec = ts3rec.read(a.rec)
    if a.what == 'dist':
        dist(rec, a.args[0], a.args[1], a.step)
    elif a.what == 'slide':
        slide(rec, a.args[0], a.below)
    else:
        bones(rec, a.args[0])
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
