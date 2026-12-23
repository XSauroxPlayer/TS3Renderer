"""A recording as a scene's bone matrices (the npz tools/scene.py writes), for tools/animcheck.py and
tools/meshview.py: the game's own poses, not the engine's.

    python tools/rec2npz.py <recording.ts3rec> <out.npz> --objd <OBJD hex> [--package <mod package> ...]
                            [--from <seconds>] [--every <n>]

Per draw of the Sim (the traced object with an outfit mark), its model-space bone matrices with its world matrix
baked in, and the other traced object's (the latest pose up to that draw), so the npz keeps an identity world and
a Sim that walks or turns still lines up with the object. The Sim is drawn from its recorded outfit, the object from
the OBJD's model (`--package` names a mod package that holds it, for its rig). --from skips the first seconds,
--every keeps one draw in n.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ts3rec  # noqa: E402
from engine import bodyshape, objmesh, pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402

SIM_CLASS = 'Sims3.Gameplay.Actors.Sim'


def outfits(rec: ts3rec.Recording) -> dict:
    out = {}
    for _, text in rec.marks:
        if text.startswith('outfit '):
            o = bodyshape.parse_outfit(text)
            out[o.object_id] = o
    return out


class Static:
    """A pose of an object drawn without bones: its rig's rest pose at the place of its obj mark."""
    qpc = 0

    def __init__(self, matrices: np.ndarray, world: np.ndarray):
        self.matrices, self.world = matrices, world


def placed(rec: ts3rec.Recording) -> list:
    """World matrices of the traced objects that are not Sims, from their obj marks ("obj <id> x y z fx fy fz
    <class> <name>"): the facing is the model's +Z, Y up."""
    traced = {m.split()[1] for _, m in rec.marks if m.startswith('trace ')}
    out = []
    for _, m in rec.marks:
        f = m.split()
        if f[0] == 'obj' and f[1] in traced and f[8] != SIM_CLASS:
            x, y, z, fx, _fy, fz = map(float, f[2:8])
            out.append(np.array([[fz, 0, -fx, 0], [0, 1, 0, 0], [fx, 0, fz, 0], [x, y, z, 1]]))
    return out


def is_traced(rec: ts3rec.Recording, tied: dict, o) -> bool:
    """Whether a drawn object is one the recording traced (its trace marks name the scene's objects): a phone in the
    Sim's hand has as few bones as a chair. A recording without trace marks keeps every object."""
    traced = {int(m.split()[1], 16) for _, m in rec.marks if m.startswith('trace ')}
    return not traced or (o in tied and tied[o].object_id in traced)


def draws(poses: list) -> list:
    """One pose per draw: the last one of each qpc."""
    by = {}
    for p in poses:
        by[p.qpc] = p
    return [by[q] for q in sorted(by)]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('rec')
    ap.add_argument('out')
    ap.add_argument('--objd', required=True)
    ap.add_argument('--package', nargs='*', default=[])
    ap.add_argument('--from', dest='start', type=float, default=0.0)
    ap.add_argument('--every', type=int, default=1)
    a = ap.parse_args(argv[1:])
    if a.package:
        pkg.use(a.package)
    rec = ts3rec.read(a.rec)
    tied = ts3rec.identify(rec)
    dressed = outfits(rec)
    by_obj = {o: draws(p) for o, p in ts3rec.poses_by_object(rec).items() if o}
    objd = int(a.objd, 16)
    obj_rig = objmesh.library().rig(objd)
    n_bones = len(rigmod.read(pkg.game().get(pkg.RIG, obj_rig)).names)
    obj_rig_data = rigmod.read(pkg.game().get(pkg.RIG, obj_rig))
    sims = [o for o in by_obj if o in tied and tied[o].object_id in dressed]
    things = [o for o in by_obj if o not in sims and (o not in tied or tied[o].cls != SIM_CLASS)
              and len(by_obj[o][0].matrices) == n_bones and is_traced(rec, tied, o)]
    static = [] if things else placed(rec)
    if not sims or not (things or static):
        raise SystemExit(f'found {len(sims)} Sims with an outfit and {len(things)} other objects')
    if static:
        # an object the game draws without bones (a chair): its rest pose where its obj mark puts it
        rest = pose.matrices(obj_rig_data, pose.rest(obj_rig_data)).astype(np.float64)
        obj_poses = [Static(rest, w) for w in static]

    def gap(s, o):
        """How close the Sim comes to the object: the user is the one that ends up nearest."""
        end = by_obj[s][-1].world[3, :3]
        return min(np.linalg.norm(p.world[3, :3] - end) for p in (by_obj[o] if o is not None else obj_poses))

    sim, thing = min(((s, o) for s in sims for o in (things or [None])), key=lambda so: gap(*so))
    t0 = by_obj[sim][0].qpc
    freq = rec.qpc_frequency
    sim_poses = [p for p in by_obj[sim] if (p.qpc - t0) / freq >= a.start][::a.every]
    if not static:
        obj_poses = by_obj[thing]
    else:
        obj_poses = [min(obj_poses, key=lambda p: np.linalg.norm(p.world[3, :3] - by_obj[sim][-1].world[3, :3]))]

    def at(q):
        best = obj_poses[0]
        for p in obj_poses:
            if p.qpc > q:
                break
            best = p
        return best

    def world(p):
        return p.matrices.astype(np.float64) @ p.world.astype(np.float64)

    rig_of = {p.obj: rec.rigs[p.rig].key[1] for p in rec.poses if p.rig in rec.rigs}
    arrays = {
        'sim.matrices': np.stack([world(p) for p in sim_poses]).astype(np.float32),
        'sim.bones': np.array([str(i) for i in range(len(sim_poses[0].matrices))]),
        'sim.rig': np.uint64(rig_of[sim]),
        'sim.parts': np.array(dressed[tied[sim].object_id].parts, np.uint64),
        'sim.world': np.eye(4, dtype=np.float32),
        'object.matrices': np.stack([world(at(p.qpc)) for p in sim_poses]).astype(np.float32),
        'object.bones': np.array([str(i) for i in range(len(obj_poses[0].matrices))]),
        'object.rig': np.uint64(obj_rig),
        'object.model': np.uint64(objd),
        'object.world': np.eye(4, dtype=np.float32),
        'packages': np.array(a.package, dtype=str),
        'seconds': np.array([(p.qpc - t0) / freq for p in sim_poses]),
    }
    np.savez_compressed(a.out, **arrays)
    print(f'{len(sim_poses)} draws; {a.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
