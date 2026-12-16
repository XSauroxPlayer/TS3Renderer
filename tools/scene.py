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

"packages" lists packages read before the Mods folder (paths relative to the scene file): a mod's build not
installed, its state machines, clips, rigs and models. An object may give its "objd" (the OBJD, or OBJK, instance
or name) instead of a "rig": the rig its model names, and tools/meshview.py draws its mesh. "at": the name of an object
placed before it, whose space "position" and "facing" (or "world") are in: a Sim on an object's routing slot.

Names and hashes: a rig, a machine are a 64-bit instance or a name (FNV64); an actor, a state, a parameter and a
value are a 32-bit hash or a name (FNV32). "kind" is sim, pet (then "species": 0x300 cat, 0x400 dog) or object;
"facing" is the object's forward direction on the ground, or "world" its whole world matrix (four rows, translation
in the last, as the game keeps it: a recording's exact placement). A Sim's "outfit" gives its body shape (the bone deltas
the game adds to every pose) and its meshes (tools/meshview.py):

    "outfit": {"age_gender": "0x1120", "shape": [0, 0.527, 0.336, 0],
               "parts": ["0xFB7DEC181FA624CE", ...], "blends": [["0xDEEC5C9A8C462F05", 0.406], ...]}

"life": true (or {"high_lod": ..., "mood": "FacialHappy", "idle_choices": [...], "face_choices": [...]}) gives a Sim
what the game gives every Sim it creates: its first idle and its idle and face drivers ("<name>.idle", "<name>.face",
see life()). A driver's "choices" replays the outcomes tools/jazzwalk.py printed for a recorded driver. A "play" call
starts a clip straight on one of an object's tracks:

    {"tick": 0, "do": "play", "object": "A", "clip": "a_idle_neutral_loop_1", "priority": 10000, "mode": "now",
     "blend_in": -1, "blend_out": -1, "speed": 1.0, "age": "Elder"}

and optionally "interruptible", "hold", "loops" (0: for ever), "mirrored", "mask" (a track mask instance),
"backwards", "length" and "start" (seconds), as a recorded request has them.

A "look_at" call ({"object", "target", "slot", "offset"}) says what a Sim looks at: a bone of the target, or
with slot -1 the whole target (it needs "box", its bounding box in its own space: [[min x, y, z, w], [max ...]]), or a
point "offset" in the target's space; no target: nothing. An object of kind "still" is only looked at: "world" or
"position" and "box", no rig. A "cut" call ({"object"}) draws the object's next tree alone, without blending from the one
before, as the game does when the scripts move an object at once. A "carry" call ({"object", "floats": {"0x..": value}, "look": [9 values]}) gives an object the states its
pose context had before the scene (tools/rec2scene.py --before reads them from a recording). A "stop" call stops one
track of an object ("priority") or all of them. A call at tick t runs after tick t (tick 0:
before the first).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import bodyshape, objmesh, pkg, simtree  # noqa: E402
from engine import clip as clipmod  # noqa: E402
from engine import sequence as sq  # noqa: E402
from engine import scene as sc  # noqa: E402

KINDS = {'sim': simtree.SIM, 'pet': simtree.PET, 'object': simtree.OBJECT}
MODES = {'queue': sq.QUEUE, 'next': sq.NEXT, 'now': sq.NOW}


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
    if spec.get('packages'):
        pkg.use(spec['packages'])
    s = sc.Scene(seed=spec.get('seed', 0))
    ids = {}
    bonds = None
    for i, o in enumerate(spec['objects']):
        object_id = hash64(o['id']) if 'id' in o else i + 1
        ids[o['name']] = object_id
        if 'rig' not in o and 'objd' in o:      # the rig its model names
            o['rig'] = hex(objmesh.library().rig(hash64(o['objd'])))
        shape = None
        if 'outfit' in o:                       # the body shape the game adds to every pose of the Sim
            bonds = bonds or bodyshape.Library()
            shape = bodyshape.build(bonds, s.assets.rig(hash64(o['rig'])), outfit(o['outfit']))
        placed = np.array(o['world'], np.float32) if 'world' in o else world(o.get('position'), o.get('facing'))
        if 'at' in o:                           # placed in another object's space
            placed = (placed.astype(np.float64) @ s.things[ids[o['at']]].world.astype(np.float64)).astype(np.float32)
        box = np.array(o['box'], np.float32) if 'box' in o else None
        if o.get('kind') == 'still':            # only looked at: no rig, never drawn
            s.place(object_id, placed, box)
            continue
        s.add(object_id, hash64(o['rig']), KINDS[o.get('kind', 'sim')], placed,
              body_shape=shape, species=hash32(o.get('species', 0)), box=box)
    drivers = {d['name']: s.acquire(hash64(d['machine']), d.get('choices')) for d in spec.get('drivers', [])}
    return s, drivers, ids


def calls(s: sc.Scene, drivers: dict, ids: dict, spec: dict, tick: int) -> None:
    """The script's calls of a tick (they run after it: tick 0 before the first)."""
    for c in spec.get('script', []):
        if c['tick'] == tick:
            call(s, drivers, ids, c)


# The game's calls when a Sim is created (a passer-by born at frame 11348 of 20261211-180409_child, the same for every
# Sim born in a recording): its idle driver, then its face driver, in that tick; two ticks later the idle is asked
# for standing_idle. Later the scripts ask the face driver for the mood's face (FacialNone, FacialHappy, ... flags
# 0x46) and set x:InBadMood again about every 45 ticks.
IDLE, FACE = 0xE9A2077ED45629FF, 0xF145720134D0738E
JAZZ_AGES = {0x01: 'Baby', 0x02: 'todler', 0x04: 'Child', 0x08: 'Teen', 0x10: 'Adult', 0x20: 'Adult', 0x40: 'Elder'}
JAZZ_SEXES = {0x1000: 'Male', 0x2000: 'Female'}


def life(o: dict) -> tuple[list[dict], list[dict]]:
    """The drivers and calls that give a Sim of the scene ("life": true, or {"high_lod": true, "mood": "FacialHappy",
    "mood_tick": 2, "idle_choices": [...], "face_choices": [...]}) the idle and face drivers every Sim has. Age and
    sex come from the outfit's CASAgeGenderFlags (adult male without one). Measured: adult, child and elder,
    male and female, every one with x:InBadMood, IsFairy and HighLOD "No"; a young adult as Adult, baby, toddler and
    teen are the names whose clip variants the game knows (engine/jazz.py AGE_MASKS), not seen."""
    opts = o['life'] if isinstance(o['life'], dict) else {}
    flags = hash32(o.get('outfit', {}).get('age_gender', 0x1120))
    if flags & 0xF00 not in (0, 0x100):
        raise SystemExit(f'{o["name"]}: "life" is for humans (pets have other drivers)')
    idle, face = f'{o["name"]}.idle', f'{o["name"]}.face'
    drivers = [{'name': idle, 'machine': hex(IDLE), 'choices': opts.get('idle_choices')},
               {'name': face, 'machine': hex(FACE), 'choices': opts.get('face_choices')}]
    traits = [('x:Age', JAZZ_AGES[flags & 0x7F]), ('x:InBadMood', 'No'), ('x:Sex', JAZZ_SEXES[flags & 0x3000]),
              ('x:Species', 'Human'), ('x:ScriptPosture', 'Standing')]
    # Before its drivers, the game starts the Sim's first idle on its body track, through the controller that scales
    # time (speed 1): a_idle_neutral_loop_1, now, the track's own blends, interruptible, holding its last pose
    # (every Sim born in a recording from 4 December on, 13 of 13; before, the inner clip was not recorded).
    calls = [{'tick': 0, 'do': 'play', 'object': o['name'], 'clip': 'a_idle_neutral_loop_1', 'mode': 'now',
              'speed': 1.0, 'age': traits[0][1]}]
    calls += [{'tick': 0, 'do': 'set_param', 'driver': idle, 'param': k, 'value': v} for k, v in traits]
    calls += [{'tick': 0, 'do': 'set_actor', 'driver': idle, 'actor': 'x', 'object': o['name']},
              {'tick': 0, 'do': 'enter_state', 'driver': idle, 'actor': 'x', 'state': 'Standing'},
              {'tick': 0, 'do': 'set_param', 'driver': idle, 'param': 'IsFairy', 'value': 'No'},
              {'tick': 0, 'do': 'set_param', 'driver': idle, 'param': 'HighLOD',
               'value': 'Yes' if opts.get('high_lod') else 'No'},
              {'tick': 0, 'do': 'set_param', 'driver': face, 'param': 'Mirrored', 'value': 'No'}]
    calls += [{'tick': 0, 'do': 'set_param', 'driver': face, 'param': k, 'value': v} for k, v in traits]
    calls += [{'tick': 0, 'do': 'set_actor', 'driver': face, 'actor': 'x', 'object': o['name']},
              {'tick': 0, 'do': 'enter_state', 'driver': face, 'actor': 'x', 'state': 'Enter'},
              {'tick': 2, 'do': 'request_state', 'driver': idle, 'actor': 'x', 'state': 'standing_idle',
               'flags': 0x1C0}]
    if opts.get('mood'):
        calls.append({'tick': opts.get('mood_tick', 2), 'do': 'request_state', 'driver': face, 'actor': 'x',
                      'state': opts['mood'], 'flags': 0x46})
    return drivers, calls


def expand(spec: dict) -> dict:
    """The scene with each "life" Sim's drivers and calls added: the drivers before the scene's own, the calls of
    a tick before the scene's calls of that tick (the Sim exists before anything is asked of it)."""
    drivers, calls = [], []
    for o in spec['objects']:
        if o.get('life'):
            more = life(o)
            drivers += more[0]
            calls += more[1]
    if not drivers:
        return spec
    return {**spec, 'drivers': drivers + spec.get('drivers', []), 'script': calls + spec.get('script', [])}


def load(path: str | Path) -> dict:
    """A scene file, with its "life" Sims' drivers and calls added and its packages' paths made absolute (they
    are relative to the scene file's folder)."""
    spec = json.loads(Path(path).read_text(encoding='utf-8'))
    if spec.get('packages'):
        spec['packages'] = [str((Path(path).parent / p).resolve()) for p in spec['packages']]
    return expand(spec)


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
    if do == 'cut':
        s.cut(ids[c['object']])
        return
    if do == 'carry':
        s.carry(ids[c['object']], {int(k, 16): v for k, v in c.get('floats', {}).items()}, c.get('look'))
        return
    if do == 'look_at':
        s.look_at(ids[c['object']], ids[c['target']] if c.get('target') else 0, c.get('slot', -1),
                  c.get('offset', (0.0, 0.0, 0.0)))
        return
    if do == 'play':
        clip = c['clip']
        s.play(ids[c['object']], int(clip, 16) if clip.lower().startswith('0x') else pkg.clip_instance(clip),
               c.get('priority', 10000), MODES[c.get('mode', 'now')], c.get('blend_in', -1.0), c.get('blend_out', -1.0),
               c.get('interruptible', True), c.get('hold', True), c.get('speed'), hash32(c['age']) if 'age' in c else None,
               c.get('loops', 1), c.get('mirrored', False), hash64(c['mask']) if c.get('mask') else None,
               c.get('backwards', False), c.get('length'), c.get('start', 0.0),
               {hash32(a): ids[o] for a, o in c['actors'].items()} if c.get('actors') else None)
        return
    if do == 'stop':
        s.stop(ids[c['object']], c.get('priority'))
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


def clip_name(s: sc.Scene, key: tuple) -> str:
    data = s.assets.lib.get(key[0], key[2])
    return clipmod.read(data).name if data else f'{key[2]:016X}'


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    spec = load(argv[1])
    s, drivers, frames = run(spec)
    for name, d in drivers.items():
        for frame, what, x in d.log:
            if what == 'play':
                print(f'tick {frame}: {name} plays {clip_name(s, x[0].clip)} on track {x[0].priority}')
    out = Path(argv[2]) if len(argv) > 2 else Path(argv[1]).with_suffix('.npz')
    save(spec, s, frames, out)
    print(f'{spec.get("ticks", 60)} ticks; bone matrices in {out}')
    return 0


def save(spec: dict, s: sc.Scene, frames: dict, out: Path) -> None:
    """The scene's bone matrices per tick, with what tools/meshview.py and tools/animcheck.py need to draw them."""
    arrays = {}
    for o in spec['objects']:
        if o.get('kind') == 'still':
            continue
        thing = s.things[hash64(o['id']) if 'id' in o else spec['objects'].index(o) + 1]
        arrays[f'{o["name"]}.matrices'] = np.stack(frames[thing.object_id])
        arrays[f'{o["name"]}.bones'] = np.array(thing.rig.names)
        arrays[f'{o["name"]}.parents'] = np.array(thing.rig.parents)
        arrays[f'{o["name"]}.rig'] = np.uint64(hash64(o['rig']))
        if 'outfit' in o:
            arrays[f'{o["name"]}.parts'] = np.array([hash64(p) for p in o['outfit'].get('parts', [])], np.uint64)
        arrays[f'{o["name"]}.world'] = thing.world
        if 'objd' in o:
            arrays[f'{o["name"]}.model'] = np.uint64(hash64(o['objd']))
    arrays['packages'] = np.array(spec.get('packages', []), dtype=str)
    np.savez_compressed(out, **arrays)


if __name__ == '__main__':
    sys.exit(main(sys.argv))
