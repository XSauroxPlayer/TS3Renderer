"""A scene file for tools/scene.py from a stretch of a recording: the objects as the game had them (rig, exact world
matrix, outfit), the Jazz drivers that bind them and every call the scripts made on those drivers, tick by tick. The
scene can then be played, checked against the same recording (tools/scenecheck.py) and changed: another clip, another
object, another Sim.

    python tools/rec2scene.py <recording.ts3rec> <first frame> <last frame> <object id, hex> ... [--out scene.json]
                              [--machine HANDLE=MACHINE ...] [--rig ID=RIG ...] [--outfits other.ts3rec]

Tick 0 is the first frame: its calls, and every earlier call on the same drivers, run before the scene's first
tick. A call the game made before the driver updates of its frame runs after the tick before, as in the game: start
the scene a frame before the first such call. A driver acquired in the recording knows its machine; one acquired before needs --machine (tools/whichmachine.py
finds it), and its state from before the recording is not known: the scene starts it unbound, as a new one.
--choices runs tools/jazzwalk.py on each driver and gives the scene the game's chance and load times. The scripts'
stops of a listed object's tracks come along. A rig
comes from the object's recorded poses, else --rig. An outfit comes from the recording's outfit marks, else from
--outfits (another recording of the same save). Calls on other drivers (a Sim's idle while it is busy, a walk) are
left out unless one of their objects is listed.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ts3rec  # noqa: E402
from engine import bodyshape  # noqa: E402

KEPT = ('SetActor', 'SetParam', 'SetParamString', 'EnterState', 'RequestState')
SIM_CLASS = 'Sims3.Gameplay.Actors.Sim'


def object_id(lo: int, hi: int) -> int:
    return hi << 32 | lo


def handles(rec: ts3rec.Recording, objects: set[int], first: int, last: int) -> dict[int, int | None]:
    """Driver handle -> machine (None when acquired before the recording) of every driver that binds a listed object
    by the last frame."""
    machines, found, waiting = {}, {}, []
    for c in rec.jazz:
        if c.name.startswith('AcquireDriver') and c.result is not None:
            if c.result < 0xFFFFFF00:
                machines[c.result] = object_id(c.args[2], c.args[3])
            else:       # AcquireDriver yields: the handle is the next new one whose first SetActor binds that object
                waiting.append((c.qpc, object_id(c.args[0], c.args[1]), object_id(c.args[2], c.args[3])))
    began, binds = {}, {}           # handle -> qpc of its first call, object of its first SetActor
    for c in rec.jazz:
        if c.args and not c.name.startswith('AcquireDriver'):
            began.setdefault(c.args[0], c.qpc)
            if c.name == 'SetActor':
                binds.setdefault(c.args[0], object_id(c.args[2], c.args[3]))
    for h, qpc in sorted(began.items(), key=lambda kv: kv[1]):
        if h not in machines:
            match = next((w for w in waiting if w[0] < qpc and w[1] == binds.get(h)), None)
            if match:
                waiting.remove(match)
                machines[h] = match[2]
    for c in rec.jazz:
        if c.name == 'SetActor' and c.frame is not None and c.frame <= last \
                and object_id(c.args[2], c.args[3]) in objects:
            found.setdefault(c.args[0], machines.get(c.args[0]))
    return found


def world_at(rec: ts3rec.Recording, native: dict[int, int], target: int, first: int):
    """The object's world matrix at the first frame: its first traced pose from then on, else the first IK or
    look-at lookup of it."""
    poses = [p for p in rec.poses if native.get(p.obj) == target and p.sim_frame is not None and p.sim_frame >= first]
    if poses:
        return min(poses, key=lambda p: p.qpc).world
    frames = {t.update: t.sim_frame for t in rec.trees}
    for t in rec.targets:
        if t.object_id == target and t.comp and frames.get(t.update, -1) >= first:
            return t.world
    return None


def describe(rec: ts3rec.Recording, ids: list[int], first: int, rigs: dict[int, int], outfits: dict) -> list[dict]:
    native = {obj: m.object_id for obj, m in ts3rec.identify(rec).items()}
    manifest = {m.object_id: m for m in ts3rec.manifest(rec)}
    rig_of = {}
    for p in rec.poses:
        if p.rig in rec.rigs and p.obj in native:
            rig_of.setdefault(native[p.obj], rec.rigs[p.rig].key[1])
    out = []
    for i, target in enumerate(ids):
        m = manifest.get(target)
        o = {'name': (m.name if m and m.name else f'{target:016X}').replace(' ', '_'), 'id': f'0x{target:016X}'}
        outfit = outfits.get(target)
        o['kind'] = 'sim' if outfit is not None or (m and m.cls == SIM_CLASS) else 'object'
        rig = rigs.get(target, rig_of.get(target))
        if rig is None:
            raise SystemExit(f'{target:016X}: no recorded pose gives its rig: give --rig {target:016X}=<rig>')
        o['rig'] = f'0x{rig:016X}'
        world = world_at(rec, native, target, first)
        if world is not None:
            o['world'] = [[float(x) for x in row] for row in world]
        elif m is not None:
            o['position'], o['facing'] = [float(x) for x in m.position], [float(x) for x in m.forward]
        if outfit is not None:
            if outfit.age_gender & bodyshape.SPECIES_MASK not in (0, 0x100):
                o['kind'], o['species'] = 'pet', hex(outfit.age_gender & bodyshape.SPECIES_MASK)
            o['outfit'] = {'age_gender': hex(outfit.age_gender), 'shape': [float(x) for x in outfit.shape],
                           'parts': [f'0x{p:016X}' for p in outfit.parts],
                           'blends': [[f'0x{f:016X}', float(a)] for f, a in outfit.blends]}
        out.append(o)
    return out


def script(rec: ts3rec.Recording, names: dict[int, str], drivers: dict[int, str], first: int, last: int) -> list[dict]:
    """The calls on the scene's drivers. A scene runs a tick's calls after its driver updates; a call the game made
    before the first driver update of its frame (version 8 records the updates) goes to the tick before."""
    updates: dict[int, int] = {}
    for i in rec.inside:
        if i.kind == 'driver' and i.frame is not None:
            updates[i.frame] = min(updates.get(i.frame, i.qpc), i.qpc)
    calls = []
    for c in rec.jazz:
        if c.name not in KEPT or not c.args or c.args[0] not in drivers or c.frame is None or c.frame > last:
            continue
        early = c.frame in updates and c.qpc < updates[c.frame]
        tick, d = max(c.frame - first - early, 0), drivers[c.args[0]]
        if c.name == 'SetActor':
            who = object_id(c.args[2], c.args[3])
            if who not in names:
                print(f'warning: {d} binds {who:016X} (actor {c.args[1]:08X}), not in the scene', file=sys.stderr)
                continue
            calls.append({'tick': tick, 'do': 'set_actor', 'driver': d, 'actor': f'0x{c.args[1]:08X}',
                          'object': names[who]})
        elif c.name == 'SetParam':
            calls.append({'tick': tick, 'do': 'set_param', 'driver': d, 'param': f'0x{c.args[1]:08X}',
                          'value': f'0x{c.args[2]:08X}'})
        elif c.name == 'SetParamString':
            calls.append({'tick': tick, 'do': 'set_param_string', 'driver': d, 'param': f'0x{c.args[1]:08X}',
                          'text': c.strings[0] if c.strings else ''})
        elif c.name == 'EnterState':
            calls.append({'tick': tick, 'do': 'enter_state', 'driver': d, 'actor': f'0x{c.args[1]:08X}',
                          'state': f'0x{c.args[2]:08X}'})
        else:
            call = {'tick': tick, 'do': 'request_state', 'driver': d, 'actor': f'0x{c.args[1]:08X}',
                    'state': f'0x{c.args[2]:08X}', 'flags': c.args[3]}
            if len(c.args) > 6 and c.args[5]:
                if c.args[5] in drivers:
                    call['bridge'] = {'driver': drivers[c.args[5]], 'actor': f'0x{c.args[6]:08X}'}
                else:
                    print(f'warning: {d} at {c.frame} bridges driver {c.args[5]:08X}, not in the scene',
                          file=sys.stderr)
            calls.append(call)
    return calls


def stops(rec: ts3rec.Recording, names: dict[int, str], first: int, last: int) -> list[dict]:
    """The scripts' stops of a listed object's tracks (StopAllAnimation when an object is made, for one)."""
    out = []
    for a in rec.anims:
        if a.kind in ('stop_all', 'stop_track') and a.owner_id in names and a.frame is not None \
                and first <= a.frame <= last:
            call = {'tick': a.frame - first, 'do': 'stop', 'object': names[a.owner_id]}
            if a.kind == 'stop_track':
                call['priority'] = a.args[0]
            out.append(call)
    return out


def choices(recording: str, rec: ts3rec.Recording, h: int, machine: int, before: bool) -> list[int] | None:
    """The outcomes tools/jazzwalk.py finds for the driver: its chance and load times as the game had them."""
    who = next((object_id(c.args[2], c.args[3]) for c in rec.jazz if c.name == 'SetActor' and c.args[0] == h), None)
    if who is None:
        return None
    args = [sys.executable, str(Path(__file__).with_name('jazzwalk.py')), recording, f'{who:016X}',
            f'{machine:016X}'] + ([f'{h:08X}'] if before else [])
    out = subprocess.run(args, capture_output=True, text=True).stdout
    found = re.search(r'^driver choices (\[.*\])', out, re.M)
    print(f'jazzwalk {h:08X}: ' + ' | '.join(l for l in out.splitlines() if re.match(r'(plays|turns|updates) ', l)),
          file=sys.stderr)
    return json.loads(found.group(1)) if found else None


def pairs(items: list[str]) -> dict[int, int]:
    out = {}
    for item in items:
        k, v = item.split('=')
        out[int(k, 16)] = int(v, 16)
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('recording')
    ap.add_argument('first', type=int)
    ap.add_argument('last', type=int)
    ap.add_argument('objects', nargs='+')
    ap.add_argument('--out')
    ap.add_argument('--machine', action='append', default=[])
    ap.add_argument('--rig', action='append', default=[])
    ap.add_argument('--outfits')
    ap.add_argument('--choices', action='store_true', help="each driver's chance as tools/jazzwalk.py finds it")
    a = ap.parse_args(argv[1:])
    rec = ts3rec.read(a.recording)
    ids = [int(o, 16) for o in a.objects]
    outfits = {}
    for source in ([ts3rec.read(a.outfits)] if a.outfits else []) + [rec]:
        outfits.update({o.object_id: o for o in (bodyshape.parse_outfit(t) for _, t in source.marks
                                                 if t.startswith('outfit '))})
    objects = describe(rec, ids, a.first, pairs(a.rig), outfits)
    names = {int(o['id'], 16): o['name'] for o in objects}
    given = pairs(a.machine)
    found = handles(rec, set(ids), a.first, a.last)
    drivers, specs = {}, []
    for h, machine in found.items():
        machine = given.get(h, machine)
        if machine is None:
            print(f'warning: driver {h:08X} was acquired before the recording: left out, give --machine '
                  f'{h:08X}=<machine> (tools/whichmachine.py)', file=sys.stderr)
            continue
        drivers[h] = f'd{h:08X}'
        specs.append({'name': drivers[h], 'machine': f'0x{machine:016X}'})
        if a.choices:
            specs[-1]['choices'] = choices(a.recording, rec, h, machine, h in given)
    spec = {'seed': 1, 'ticks': a.last - a.first, 'source': f'{Path(a.recording).name} frames {a.first}-{a.last}',
            'objects': objects, 'drivers': specs,
            'script': stops(rec, names, a.first, a.last) + script(rec, names, drivers, a.first, a.last)}
    text = json.dumps(spec, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding='utf-8')
        print(f'{len(objects)} objects, {len(specs)} drivers, {len(spec["script"])} calls in {a.out}')
    else:
        print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
