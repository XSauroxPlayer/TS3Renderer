"""Plays a scene with one clip given the IK channels the game's own Sim clips carry, computed from the clip's own
pose, without writing the clip: what a converter's fix would give, to check with tools/animcheck.py before
building it.

    python tools/ikfix.py <scene.json> <clip name or 0xinstance> <out.npz> [--no-arms] [--no-poles]
                          [--arm-slot b__ROOT__]

Why: 793 of 800 of the game's adult a2o clips carry IK chains for the feet and the root (L/R_footWorld,
rootWorld), 711 also for the hands (the thigh target slots); clips converted from other games carry none. The IK
node weighs a chain's groups against each other (engine/ik.py target_frame), so while a clip blends in, the
outgoing idle's groups alone hold the feet, the root and the hands where the idle had them, at full strength; when
the blend ends they are gone in one tick and the body jumps (the Smart Milk in game: 5 to 11 cm, a hand 50 to 90).

What the clip gets, per frame of its own (FK) pose:
- rootWorld, L_footWorld, R_footWorld: where its ROOT_bind and feet are (as the game's clips bake them); IK table
  chains 2-4 on them (actor x);
- unless --no-arms, both arms: <side>_Info1 = (0, 0, 1) and <side>_slotOffset = the hand relative to --arm-slot,
  IK table chains 0-1 on that bone of actor x. The default slot, b__ROOT__, does not move with the body shape (the
  thigh target slots do, by up to 7 cm on a fat Sim), so the hand target is the clip's own hand on every Sim;
- unless --no-poles, the four export poles in the plane of each limb's own bend, or the 3-bone IK turns the elbows
  and knees to the rest pole's plane (the game's clips key them too).

After the blend the IK puts every limb back where the clip has it (Smart Milk: 0.09 cm on average); during the blend
the idle's targets and the clip's are weighed against each other, so nothing jumps.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import clip as cm, ik, pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402
import scene as scenetool  # noqa: E402

WORLD = {'rootWorld': 'b__ROOT_bind__', 'L_footWorld': 'b__L_Foot__', 'R_footWorld': 'b__R_Foot__'}
POLE_DISTANCE = 0.5


def _conj(q):
    return (-q[0], -q[1], -q[2], q[3])


def _rotate(q, v):
    return ik._qmul(ik._qmul(q, (v[0], v[1], v[2], 0.0)), _conj(q))[:3]


def _poses(rig: rigmod.Rig, c: cm.Clip) -> tuple[list[np.ndarray], list[list]]:
    """The local pose and the model frames of every bone at each frame of the clip, alone."""
    locals_, models = [], []
    for f in range(c.frame_count):
        local = pose.sample(rig, c, ik.F(f) * ik.F(c.frame_duration))
        frames = [[ik.F(v) for v in row] for row in local]
        model = [None] * len(frames)
        ik.rebuild(rig, frames, model, range(len(frames)))
        locals_.append(local)
        models.append(model)
    return locals_, models


def _track(c: cm.Clip, added: dict, name: str, kind: int, values) -> None:
    v = np.array(values, np.float32)
    c.tracks.setdefault(pkg.fnv32(name.lower()), {})[kind] = cm.Curve(kind, np.arange(len(v)), v)
    added[(pkg.fnv32(name.lower()), kind)] = v


def live(targets: list[tuple[int, str, str]], info: list[int], locals_: list[np.ndarray]) -> list[tuple[int, str, str]]:
    """A chain's targets without those whose Info bone (its weight, position z) is never above 0 in the clip."""
    return [t for t in targets if not 0 <= t[0] < len(info) or any(float(local[info[t[0]], 2]) > 0.0 for local in locals_)]


def fix(rig: rigmod.Rig, c: cm.Clip, arms: bool = True, poles: bool = True, arm_slot: str = 'b__ROOT__',
        table: list[list[tuple[int, str, str]]] | None = None) -> tuple[list, dict]:
    """Adds the channels to the clip in place; returns its new IK table (engine.clip.ik_table's form) and the
    curves added ({(track hash, kind): values a frame}, for engine/clipwrite.py). A chain
    that already has targets in `table` (the clip's own: a hand on an object) keeps them where they weigh in full, the
    clip's own hand elsewhere, and a blend of the two while theirs ramp in or out; channels the clip already keys
    (world bones, poles) are kept."""
    table = [list(t) for t in (table or [])] + [[] for _ in range(5 - len(table or []))]
    locals_, models = _poses(rig, c)
    added: dict = {}
    for w, bone in WORLD.items():
        if table[2 + ['L_footWorld', 'R_footWorld', 'rootWorld'].index(w)] or pkg.fnv32(w.lower()) in c.tracks:
            continue
        i = rig.names.index(bone)
        _track(c, added, w, cm.POSITION, [[*m[i][0:3], 0.0] for m in models])
        _track(c, added, w, cm.ORIENTATION, [m[i][4:8] for m in models])
        table[2 + ['L_footWorld', 'R_footWorld', 'rootWorld'].index(w)] = [(0, 'x', w)]
    if arms:
        slot = rig.names.index(arm_slot)
        for k, side in enumerate('LR'):
            chain = rig.chains[k]
            # A target of the clip's own that weighs nothing in any frame is dropped and ours takes its place: Open
            # for Business's shopping-bag clips name b__L_ThighTarget_slot for the left hand and never key its Info
            # bone, so the chain had no room for ours, the game kept the clip before's target over the whole blend
            # in (it normalises a group's targets) and the hand jumped 33 cm when the blend ended.
            table[k] = live(table[k], chain.info, locals_)
            # The clip's own targets (a grip on an object) where they weigh; ours, the next index, elsewhere.
            own = [n for n, _, _ in table[k]]
            mine = max(own) + 1 if own else 0
            if mine >= len(chain.info) - 1:
                continue
            hand, offset = chain.bones[-1], chain.slot_offset
            # Per frame: the weight of the clip's own targets, and their frame, where the clip's offset puts its own
            # hand (the IK normalises a group's targets, so where they weigh at all they take the hand there).
            theirs, frames = [], []
            for local, m in zip(locals_, models):
                w = sum(max(float(local[chain.info[n], 2]), 0.0) for n in own if 0 <= n < len(chain.info))
                theirs.append(min(w, 1.0))
                if w > 0.0:
                    tq = ik._unit4(ik._qmul(tuple(m[hand][4:8]), _conj(tuple(local[offset, 4:8]))))
                    frames.append((tq, np.array(m[hand][0:3], np.float64) - np.array(_rotate(tq, local[offset, 0:3]))))
                else:
                    frames.append(None)
            near = [f for f in range(len(frames)) if frames[f] is not None]
            pos, rot, weight, turn = [], [], [], []
            for f, (local, m) in enumerate(zip(locals_, models)):
                sq, sp = tuple(m[slot][4:8]), np.array(m[slot][0:3], np.float64)
                hq, hp = tuple(m[hand][4:8]), np.array(m[hand][0:3], np.float64)
                # Our target turned as theirs (the nearest frame they weigh in): where the game blends the two, within a
                # ramp or between a key with theirs and one without, the offset (one for both) then turns alike for
                # both and the hand goes straight from the one to the other; turned as b__ROOT__, the 1.5 m from it
                # to the hand swung 50 to 80 cm off in game.
                q = frames[min(near, key=lambda g: abs(g - f))][0] if near else sq
                turn.append(ik._unit4(ik._qmul(_conj(sq), q)))
                if theirs[f] >= 1.0:
                    pos.append([*local[offset, 0:3], 0.0])
                    rot.append(tuple(local[offset, 4:8]))
                    weight.append([0.0, 0.0, 0.0, 0.0])
                    continue
                bq, bt = q, sp
                if theirs[f] > 0.0:
                    # Theirs ramp in (or out): ours takes the weight they lack, as in the game's own clips, and the
                    # offset is the hand relative to the blend of the two frames.
                    tq, tp = frames[f]
                    bq = ik._unit4(ik._blend(ik._blend((0.0, 0.0, 0.0, 0.0), tq, theirs[f]), q, 1.0 - theirs[f]))
                    bt = tp * theirs[f] + sp * (1.0 - theirs[f])
                pos.append([*_rotate(_conj(bq), hp - bt), 0.0])
                rot.append(ik._unit4(ik._qmul(_conj(bq), hq)))
                weight.append([0.0, 0.0, 1.0 - theirs[f], 0.0])
            _track(c, added, rig.names[offset], cm.POSITION, pos)
            _track(c, added, rig.names[offset], cm.ORIENTATION, rot)
            _track(c, added, rig.names[chain.info[mine]], cm.POSITION, weight)
            if near:
                _track(c, added, rig.names[chain.info[mine]], cm.ORIENTATION, turn)
            table[k] = table[k] + [(mine, 'x', arm_slot)]
    if poles:
        for chain in rig.chains:
            if chain.pole < 0 or len(chain.bones) != 3 or rig.hashes[chain.pole] in c.tracks:
                continue
            a, b, e = chain.bones
            parent, pos, last = rig.parents[chain.pole], [], None
            for m in models:
                pa, pb, pe = (np.array(m[i][0:3], np.float64) for i in (a, b, e))
                line = pe - pa
                bend = pb - (pa + line * (np.dot(pb - pa, line) / np.dot(line, line)))
                n = np.linalg.norm(bend)
                if n >= 1e-4:
                    last = bend / n
                p = pb + (last if last is not None else np.zeros(3)) * POLE_DISTANCE
                pm = m[parent]
                pos.append([*_rotate(_conj(tuple(pm[4:8])), tuple(p - np.array(pm[0:3], np.float64))), 0.0])
            _track(c, added, rig.names[chain.pole], cm.POSITION, pos)
    return table, added


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('scene')
    ap.add_argument('clip')
    ap.add_argument('out')
    ap.add_argument('--no-arms', action='store_true')
    ap.add_argument('--no-poles', action='store_true')
    ap.add_argument('--arm-slot', default='b__ROOT__')
    a = ap.parse_args(argv[1:])
    instance = int(a.clip, 16) if a.clip.lower().startswith('0x') else pkg.clip_instance(a.clip)
    spec = scenetool.load(a.scene)
    s, drivers, ids = scenetool.setup(spec)
    sims = [t for t in s.things.values() if len(t.rig.chains) >= 5]
    if not sims:
        raise SystemExit('no Sim in the scene')
    c = s.assets.clip(instance)
    if c is None:
        raise SystemExit(f'clip {instance:016X} not found')
    data = s.assets.lib.get(pkg.CLIP, instance)
    own = cm.ik_table(data) if data else []
    if any(own):
        print('the clip\'s own IK chains, kept:', {k: t for k, t in enumerate(own) if t})
    s._tables[instance], _ = fix(sims[0].rig, c, not a.no_arms, not a.no_poles, a.arm_slot, own)
    frames = {object_id: [] for object_id in ids.values()}
    for tick in range(spec.get('ticks', 60)):
        scenetool.calls(s, drivers, ids, spec, tick)
        s.tick()
        for object_id, matrices in s.draw().items():
            frames[object_id].append(matrices)
    scenetool.save(spec, s, frames, Path(a.out))
    print(f'{c.name}: IK channels added; {spec.get("ticks", 60)} ticks in {a.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
