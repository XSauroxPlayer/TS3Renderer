"""Plays a scene with the engine alone (engine/scene.py): objects, the Jazz drivers the scripts would acquire, and
the scripts' calls tick by tick. Writes every object's bone matrices per tick and lists the clips each driver plays.

    python tools/scene.py <scene.json> [out.npz]

The scene file:

    {
      "seed": 1,
      "ticks": 130,
      "objects": [
        {"name": "A", "id": "0xD43300F42DCF7BD0", "rig": "auRig", "kind": "sim",
         "position": [830.2, 16.25, 1713.3], "facing": [0.6027, 0, -0.798]}
      ],
      "drivers": [{"name": "social", "machine": "0x559FB38B089A635E"}],
      "script": [
        {"tick": 0, "do": "set_actor", "driver": "social", "actor": "x", "object": "A"},
        {"tick": 0, "do": "set_param", "driver": "social", "param": "0xA4B47A06", "value": 1},
        {"tick": 0, "do": "set_param_string", "driver": "social", "param": "0x44DC48DE", "text": "a2a_..."},
        {"tick": 0, "do": "enter_state", "driver": "social", "actor": "x", "state": "0x8D31B469"},
        {"tick": 0, "do": "request_state", "driver": "social", "actor": "x", "state": "0x5EC025C8", "flags": 64},
        {"tick": 0, "do": "request_state", "driver": "idle", "actor": "x", "state": "0xA0482D0D", "flags": 2117,
         "bridge": {"driver": "social", "actor": "y"}},
        {"tick": 19, "do": "unbridge", "driver": "social", "actor": "y"},
        {"tick": 0, "do": "look_at", "object": "A", "target": "B", "slot": 107}
      ]
    }

Names and hashes: a rig, a machine are a 64-bit instance or a name (FNV64); an actor, a state, a parameter and a
value are a 32-bit hash or a name (FNV32). "kind" is sim, pet (then "species": 0x300 cat, 0x400 dog) or object;
"facing" is the object's forward direction on the ground, or "world" its whole world matrix (four rows, translation
in the last, as the game keeps it: a recording's exact placement). A Sim's "outfit" gives its body shape (the bone deltas
the game adds to every pose) and its meshes (tools/meshview.py):

    "outfit": {"age_gender": "0x1120", "shape": [0, 0.527, 0.336, 0],
               "parts": ["0xFB7DEC181FA624CE", ...], "blends": [["0xDEEC5C9A8C462F05", 0.406], ...]}
 A call at tick t runs after tick t (tick 0: before the
first).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import bodyshape, pkg, simtree  # noqa: E402
from engine import scene as sc  # noqa: E402

KINDS = {'sim': simtree.SIM, 'pet': simtree.PET, 'object': simtree.OBJECT}


def hash64(v) -> int:
    return int(v, 16) if isinstance(v, str) and v.lower().startswith('0x') else v if isinstance(v, int) else pkg.fnv64(v)


def hash32(v) -> int:
    return int(v, 16) if isinstance(v, str) and v.lower().startswith('0x') else v if isinstance(v, int) else pkg.fnv32(v)


def world(position, facing) -> np.ndarray:
    """The world matrix the game keeps (row vectors, translation in the last row) of an object standing upright."""
    m = np.eye(4, dtype=np.float32)
    if facing is not None:
        z = np.array(facing, np.float64)
        z[1] = 0
        z /= np.linalg.norm(z)
        x = np.cross([0.0, 1.0, 0.0], z)
        m[0, :3], m[2, :3] = x, z
    if position is not None:
        m[3, :3] = position
    return m


def outfit(o: dict) -> bodyshape.Outfit:
    """A Sim's outfit from the scene: CASAgeGenderFlags, the four body shape weights, the parts' CASP instances
    and the face modifiers (FACE instance, amount)."""
    return bodyshape.Outfit(0, hash32(o.get('age_gender', 0)), tuple(o.get('shape', (0.0, 0.0, 0.0, 0.0))),
                            [hash64(p) for p in o.get('parts', [])],
                            [(hash64(face), float(amount)) for face, amount in o.get('blends', [])])


def setup(spec: dict) -> tuple[sc.Scene, dict, dict]:
    """The scene's objects and drivers: the scene, drivers by name, object ids by name."""
    s = sc.Scene(seed=spec.get('seed', 0))
    ids = {}
    bonds = None
    for i, o in enumerate(spec['objects']):
        object_id = hash64(o['id']) if 'id' in o else i + 1
        ids[o['name']] = object_id
        shape = None
        if 'outfit' in o:                       # the body shape the game adds to every pose of the Sim
            bonds = bonds or bodyshape.Library()
            shape = bodyshape.build(bonds, s.assets.rig(hash64(o['rig'])), outfit(o['outfit']))
        placed = np.array(o['world'], np.float32) if 'world' in o else world(o.get('position'), o.get('facing'))
        s.add(object_id, hash64(o['rig']), KINDS[o.get('kind', 'sim')], placed,
              body_shape=shape, species=hash32(o.get('species', 0)))
    drivers = {d['name']: s.acquire(hash64(d['machine'])) for d in spec.get('drivers', [])}
    return s, drivers, ids


def calls(s: sc.Scene, drivers: dict, ids: dict, spec: dict, tick: int) -> None:
    """The script's calls of a tick (they run after it: tick 0 before the first)."""
    for c in spec.get('script', []):
        if c['tick'] == tick:
            call(s, drivers, ids, c)


def run(spec: dict) -> tuple[sc.Scene, dict, dict]:
    """Plays the scene, drawing once after each tick: the scene, its drivers, each object's matrices per tick."""
    s, drivers, ids = setup(spec)
    frames = {object_id: [] for object_id in ids.values()}
    for tick in range(spec.get('ticks', 60)):
        calls(s, drivers, ids, spec, tick)
        s.tick()
        for object_id, matrices in s.draw().items():
            frames[object_id].append(matrices)
    return s, drivers, frames


def call(s: sc.Scene, drivers: dict, ids: dict, c: dict) -> None:
    do = c['do']
    if do == 'look_at':
        s.look_at(ids[c['object']], ids[c['target']] if c.get('target') else 0, c.get('slot', -1))
        return
    d = drivers[c['driver']]
    if do == 'set_actor':
        s.set_actor(d, hash32(c['actor']), ids[c['object']])
    elif do == 'set_param':
        s.set_param(d, hash32(c['param']), hash32(c['value']))
    elif do == 'set_param_string':
        s.set_param_string(d, hash32(c['param']), c['text'])
    elif do == 'enter_state':
        s.enter_state(d, hash32(c['actor']), hash32(c['state']))
    elif do == 'request_state':
        bridge = c.get('bridge')            # {"driver": ..., "actor": ...}: freed when this actor is there
        s.request_state(d, hash32(c['actor']), hash32(c['state']), c.get('flags', 0),
                        (drivers[bridge['driver']], hash32(bridge['actor'])) if bridge else None)
    elif do == 'unbridge':
        s.unbridge(d, hash32(c['actor']))
    else:
        raise SystemExit(f'unknown call {do}')


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    spec = json.loads(Path(argv[1]).read_text(encoding='utf-8'))
    s, drivers, frames = run(spec)
    for name, d in drivers.items():
        for frame, what, x in d.log:
            if what == 'play':
                print(f'tick {frame}: {name} plays {x[0].clip[2]:016X} on track {x[0].priority}')
    out = Path(argv[2]) if len(argv) > 2 else Path(argv[1]).with_suffix('.npz')
    arrays = {}
    for o in spec['objects']:
        thing = s.things[hash64(o['id']) if 'id' in o else spec['objects'].index(o) + 1]
        arrays[f'{o["name"]}.matrices'] = np.stack(frames[thing.object_id])
        arrays[f'{o["name"]}.bones'] = np.array(thing.rig.names)
        arrays[f'{o["name"]}.parents'] = np.array(thing.rig.parents)
        arrays[f'{o["name"]}.rig'] = np.uint64(hash64(o['rig']))
        if 'outfit' in o:
            arrays[f'{o["name"]}.parts'] = np.array([hash64(p) for p in o['outfit'].get('parts', [])], np.uint64)
        arrays[f'{o["name"]}.world'] = thing.world
    np.savez_compressed(out, **arrays)
    print(f'{spec.get("ticks", 60)} ticks; bone matrices in {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
