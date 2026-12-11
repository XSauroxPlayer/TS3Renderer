"""A scene of tools/scene.py against a recording of the same situation: the scene is drawn when and as the game drew
(each traced update's frame, interpolation and dt), and every object's bone matrices are compared with the game's.

    python tools/scenecheck.py <scene.json> <recording.ts3rec> <game frame of tick 0> [first tick to compare]

The scene's objects need the game's ids ("id"). The game's frame numbering is the TREE record's: the scene's tick T
is game frame `start + T`, and a draw of that frame blends ticks T - 1 and T. Before the first compared tick the
scene still draws as the game did, so the states the poser carries (blends, smoothing, look-at) build up alike.

Prints, per draw, the largest difference of any element of any bone matrix of the object and the bone (0 everywhere:
the bone shown is the first), then each object's worst.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ts3rec  # noqa: E402
import scene as scenetool  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) < 4:
        print(__doc__)
        return 2
    spec = json.loads(Path(argv[1]).read_text(encoding='utf-8'))
    rec = ts3rec.read(argv[2])
    start, first = int(argv[3]), int(argv[4]) if len(argv) > 4 else 0
    ids = {o: m.object_id for o, m in ts3rec.identify(rec).items()}
    names = {scenetool.hash64(o['id']): o['name'] for o in spec['objects'] if 'id' in o}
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

    worst: dict[str, tuple] = {}
    s, drivers, ids_of = scenetool.setup(spec)
    for tick in range(spec.get('ticks', 60)):
        scenetool.calls(s, drivers, ids_of, spec, tick)
        s.tick()
        line = []
        for update, obj, interp, step in draws.get(start + s.frame, []):
            object_id = ids[obj]
            drawn = s.draw(interp, step if step is not None else 1 / 60, [object_id])[object_id]
            p = poses.get((obj, update))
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
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
