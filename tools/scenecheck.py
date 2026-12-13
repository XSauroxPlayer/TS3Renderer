"""A scene of tools/scene.py against a recording of the same situation: the scene is drawn when and as the game drew
(each traced update's frame, interpolation and dt), and every object's bone matrices are compared with the game's.

    python tools/scenecheck.py <scene.json> <recording.ts3rec> <game frame of tick 0> [first tick to compare]
                               [--last tick] [--steps] [--plays]

The scene's objects need the game's ids ("id"). The game's frame numbering is the TREE record's: the scene's tick T
is game frame `start + T`, and a draw of that frame blends ticks T - 1 and T. Before the first compared tick the
scene still draws as the game did, so the states the poser carries (blends, smoothing, look-at) build up alike.

Prints, per draw, the largest difference of any element of any bone matrix of the object and the bone (0 everywhere:
the bone shown is the first), then each object's worst.

A draw of an object that the game traced but did not draw (out of view: no pose in the recording) leaves that
object's slots where its last draw left them, as in the game.

--last: the last tick compared (say, before the game routes the Sim away).
--steps: the scene's objects make the animation steps the game made in each frame (none, or a long one after a
hitch), not one of a tick.
--plays: compares, per object, the requests that reached its tracks from the first compared tick on: tick,
priority, mode and clip of each play, and each stop. Objects the game did not trace (passers-by) count too.
"""
from __future__ import annotations

import argparse
import struct
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ts3rec  # noqa: E402
import scene as scenetool  # noqa: E402
from sequence import OWNER_ID_AT  # noqa: E402


def owner(a: ts3rec.Anim) -> int:
    return struct.unpack_from('<Q', a.raw, OWNER_ID_AT)[0] if len(a.raw) >= OWNER_ID_AT + 8 else 0


def recorded_steps(rec: ts3rec.Recording, objects: set[int]) -> dict[tuple[int, int], list[float]]:
    """(object id, frame) -> the dt of each step the game made of that object's tracks, for objects whose
    component is known (it received a request)."""
    comps = {a.self: owner(a) for a in rec.anims if owner(a) in objects}
    out: dict[tuple[int, int], list[float]] = defaultdict(list)
    for s in rec.steps:
        if s.comp in comps and s.frame is not None:
            out[(comps[s.comp], s.frame)].append(s.dt)
    return out


def listen(scene, made: dict[int, list]) -> None:
    """Logs every request that reaches a scene object's tracks: (tick, 'play', priority, mode, clip instance) or
    (tick, 'stop', priority)."""
    for object_id, thing in scene.things.items():
        tracks, log = thing.tracks, made[object_id]

        def play(priority, mode, controller, *args, _play=tracks.play, _log=log, **how):
            clip = getattr(getattr(controller, 'inner', controller), 'key', None)
            _log.append((scene.frame, 'play', priority, mode, clip[2] if clip else None))
            return _play(priority, mode, controller, *args, **how)

        def stop(priority=None, _stop=tracks.stop, _log=log):
            _log.append((scene.frame, 'stop', priority))
            return _stop(priority)
        tracks.play, tracks.stop = play, stop


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('scene')
    ap.add_argument('recording')
    ap.add_argument('start', type=int)
    ap.add_argument('first', type=int, nargs='?', default=0)
    ap.add_argument('--last', type=int)
    ap.add_argument('--steps', action='store_true')
    ap.add_argument('--plays', action='store_true')
    a = ap.parse_args(argv[1:])
    spec = scenetool.load(a.scene)
    rec = ts3rec.read(a.recording)
    start, first = a.start, a.first
    ids = {o: m.object_id for o, m in ts3rec.identify(rec).items()}
    names = {scenetool.hash64(o['id']): o['name'] for o in spec['objects'] if 'id' in o and o.get('kind') != 'still'}
    # The game's draws of the scene's objects: per frame, the updates in order, each with its interp and dt.
    dt = {}
    for n in rec.nodes:
        if n.ctx_before and (n.obj, n.update) not in dt:
            dt[(n.obj, n.update)] = float(np.frombuffer(n.ctx_before, '<f4')[0x50 // 4])
    draws: dict[int, list] = defaultdict(list)
    for t in sorted(rec.trees, key=lambda t: t.qpc):
        if ids.get(t.obj) in names:
            draws[t.sim_frame].append((t.update, t.obj, t.interp, dt.get((t.obj, t.update))))
    poses = {(p.obj, p.update): p for p in rec.poses if p.update is not None}
    steps = recorded_steps(rec, set(names)) if a.steps else None
    stepped = {o for o, _ in steps} if steps is not None else set()

    worst: dict[str, tuple] = {}
    s, drivers, ids_of = scenetool.setup(spec)
    made: dict[int, list] = defaultdict(list)
    if a.plays:
        listen(s, made)
    # What the tracks held before the scene (tools/rec2scene.py --before) is no request of the scene's.
    before = {(ids_of[c['object']], int(c['clip'], 16)) for c in spec.get('script', []) if c.get('before')}
    ticks = spec.get('ticks', 60) if a.last is None else min(spec.get('ticks', 60), a.last)
    for tick in range(ticks):
        scenetool.calls(s, drivers, ids_of, spec, tick)
        frame = start + s.frame + 1
        s.tick({o: steps.get((o, frame), []) for o in stepped} if steps is not None else None)
        line = []
        for update, obj, interp, step in draws.get(start + s.frame, []):
            object_id = ids[obj]
            p = poses.get((obj, update))
            # A traced update without a pose is one the game did not draw (out of view): its slots stay.
            drawn = s.draw(interp, step if step is not None else 1 / 60, [object_id],
                           frozenset() if p is not None else frozenset([object_id]))[object_id]
            if p is None or s.frame < first:
                continue
            name = names[object_id]
            d = np.abs(drawn - p.matrices).reshape(len(drawn), -1).max(1)
            i = int(d.argmax())
            bone = s.things[object_id].rig.names[i]
            line.append(f'{name} {d[i]:.4f} {bone}')
            if d[i] > worst.get(name, (-1,))[0]:
                worst[name] = (float(d[i]), bone, s.frame)
        if line:
            print(f'tick {s.frame}: ' + ', '.join(line))
    for name, (d, bone, tick) in worst.items():
        print(f'{name}: worst {d:.4f} at {bone}, tick {tick}')
    if a.plays:
        for object_id, log in made.items():
            log[:] = [m for m in log if not (m[0] == 0 and m[1] == 'play' and (object_id, m[4]) in before)]
        return compare_plays(rec, names, made, start, first, s.frame)
    return 0


def compare_plays(rec: ts3rec.Recording, names: dict[int, str], made: dict[int, list], start: int, first: int,
                  last: int) -> int:
    differ = 0
    for object_id, name in names.items():
        game = []
        for a in rec.anims:
            if owner(a) == object_id and a.frame is not None and first <= a.frame - start <= last:
                if a.kind == 'play':
                    game.append((a.frame - start, 'play', a.args[0], a.args[2], a.clip[2] if a.clip else None))
                elif a.kind in ('stop', 'stop_all'):
                    game.append((a.frame - start, 'stop', a.args[0] if a.kind == 'stop' else None))
        ours = [m for m in made[object_id] if m[0] >= first]
        same = ours == game
        differ += not same
        print(f'{name}: {len(ours)} requests, {len(game)} in the game, ' + ('equal' if same else 'DIFFERENT'))
        if not same:
            for i in range(max(len(ours), len(game))):
                mine = ours[i] if i < len(ours) else None
                theirs = game[i] if i < len(game) else None
                if mine != theirs:
                    print(f'   scene {fmt(mine)}   game {fmt(theirs)}')
    return 1 if differ else 0


def fmt(m) -> str:
    if m is None:
        return '-'
    return ' '.join(f'{x:016X}' if isinstance(x, int) and x > 0xFFFFFFFF else str(x) for x in m)


if __name__ == '__main__':
    sys.exit(main(sys.argv))
