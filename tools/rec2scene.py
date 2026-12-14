"""A scene file for tools/scene.py from a stretch of a recording: the objects as the game had them (rig, exact world
matrix, outfit), the Jazz drivers that bind them and every call the scripts made on those drivers, tick by tick. The
scene can then be played, checked against the same recording (tools/scenecheck.py) and changed: another clip, another
object, another Sim.

    python tools/rec2scene.py <recording.ts3rec> <first frame> <last frame> <object id, hex> ... [--out scene.json]
                              [--machine HANDLE=MACHINE ...] [--rig ID=RIG ...] [--outfits other.ts3rec]
                              [--choices] [--looks] [--others] [--before]

Tick 0 is the first frame: its calls, and every earlier call on the same drivers, run before the scene's first
tick. A call the game made before the driver updates of its frame runs after the tick before, as in the game: start
the scene a frame before the first such call. A driver acquired in the recording knows its machine; one acquired
before needs --machine (tools/whichmachine.py finds it), and its state from before the recording is not known: the
scene starts it unbound, as a new one. A driver from before the stretch that frees one of the scene's (a bridge) is
reported: the scene's would wait for ever. The scripts' stops of a listed object's tracks come along. A rig comes
from the object's recorded poses, else --rig. An outfit comes from the recording's outfit marks, else from
--outfits (another recording of the same save). Calls on other drivers (a Sim's idle while it is busy, a walk) are
left out unless one of their objects is listed.

--choices runs tools/jazzwalk.py on each driver and gives the scene the game's chance and load times.
--looks: what the listed Sims looked at (the scripts' LookAtManager), from their pose trees, with the objects looked
  at that the scene lacks as still objects (world matrix and bounding box as the game's lookup returned them); and
  the frames the game drew an object's tree alone (a cut: the carton put in Pablo's hand at `fridge_get`).
--others: the requests to a listed object's tracks that came from elsewhere than the scene's drivers (an idle the
  game queues after a walk), as "play" calls with what the recording holds of each. Routing's controllers are not
  clips and are left out (counted).
--before: what the listed objects' tracks held at the first frame, as held plays that end where the recording shows
  them end, and the states their pose context carried (the look-at's smoothing, the IK weight).
"""
from __future__ import annotations

import argparse
import bisect
import json
import re
import struct
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jazzwalk  # noqa: E402
import sequence as seqtool  # noqa: E402
import timeline  # noqa: E402
import ts3rec  # noqa: E402
from engine import bodyshape, jazz, pkg, poser, tree  # noqa: E402
from engine import sequence as sq  # noqa: E402

STATE_FLOATS = (poser.IK_WEIGHT, poser.HEADING_ANGLE, poser.SIDE_ANGLE, poser.BREATH_PHASE)
LOOK_AT = 0x60          # the look-at's state in the pose context: target x, y, z, (unused), weight, ..., roll
MODE_NAMES = {0: 'queue', 1: 'next', 2: 'now'}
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
        if c.name == 'RequestState' and c.frame is not None and first <= c.frame <= last and c.args[0] not in drivers \
                and len(c.args) > 6 and c.args[5] in drivers:
            # A driver from before the stretch frees one of the scene's: the scene's will wait for ever.
            print(f'warning: driver {c.args[0]:08X}, acquired before frame {first}, bridges {drivers[c.args[5]]} '
                  f'(actor {c.args[6]:08X}) at {c.frame}: start the stretch before it is acquired, or write a driver '
                  f'that does it', file=sys.stderr)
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


def look_ats(rec: ts3rec.Recording, names: dict[int, str], first: int, last: int) -> tuple[list[dict], list[dict]]:
    """What each listed object looked at, from its recorded pose trees (the scripts' LookAtManager chose it): a
    "look_at" call wherever the target changes, before the tick whose tree has it; and the targets the scene does
    not hold, as still objects with the world matrix and bounding box the game's lookup of them returned."""
    native = {obj: m.object_id for obj, m in ts3rec.identify(rec).items()}
    calls, last_seen, needed = [], {}, {}
    for (obj, frame), root in timeline.frames(rec).items():
        who = native.get(obj)
        if who not in names or root is None or not first < frame <= last:
            continue
        look = next((n for n in root.walk() if n.type == tree.LOOK_AT), None)
        if look is None:
            continue
        aim = (look.body[0x40], look.body[0x48], tuple(float(v) for v in look.body[0x30]))
        if last_seen.get(who, (0, -1, (0.0, 0.0, 0.0))) == aim:
            continue
        last_seen[who] = aim
        # The scene's tree of tick T is the game's tree of frame first + T + 1 (a TREE record's frames are the two
        # its draws blend), and calls of tick T come before the update that makes tree T + 1.
        call = {'tick': max(frame - first - 2, 0), 'do': 'look_at', 'object': names[who]}
        if aim[0]:
            call.update(target=names.get(aim[0], f'{aim[0]:016X}'), slot=aim[1])
            if any(aim[2]):
                call['offset'] = list(aim[2])
            if aim[0] not in names:
                needed.setdefault(aim[0], frame)
        calls.append(call)
    stills = []
    for target, frame in needed.items():
        seen = [t for t in rec.targets if t.object_id == target and t.comp]
        if not seen:
            print(f'warning: {target:016X}, looked at from {frame}, was never found by the game', file=sys.stderr)
            continue
        t = seen[0]
        o = {'name': f'{target:016X}', 'id': f'0x{target:016X}', 'kind': 'still',
             'world': [[float(x) for x in row] for row in t.world]}
        if t.box is not None:
            o['box'] = [[float(x) for x in row] for row in t.box]
        stills.append(o)
    return calls, stills


def before(rec: ts3rec.Recording, names: dict[int, str], first: int) -> list[dict]:
    """What the listed objects' tracks held when the scene starts, from their recorded trees at `first`: on each
    track the heaviest clip, at its time, as a held play that ends where the later trees stop showing it. The game's
    controller may be another (routing's blend of walks and turns): it is the pose and the busy track a queued
    request finds that matter (the fridge's door at 3949 waits for Pablo's held turn)."""
    native = {obj: m.object_id for obj, m in ts3rec.identify(rec).items()}
    frames = timeline.frames(rec)
    out = []
    for (obj, frame), root in frames.items():
        who = native.get(obj)
        if frame != first or who not in names or root is None:
            continue
        for priority, layer in layers(root):
            c = heaviest(layer)
            if c is None:
                continue
            key = struct.unpack('<IIQ', c.body['key'])
            time = end = float(c.body['time'])
            # It plays on while later trees show that clip on that track, not yet held.
            later = first + 1
            while (obj, later) in frames and frames[obj, later] is not None:
                n = dict(layers(frames[obj, later])).get(priority)
                h = heaviest(n) if n is not None and n.type != tree.LEAVING else None
                if h is None or h.body['key'] != c.body['key'] or float(h.body['time']) < end:
                    break
                end, later = float(h.body['time']), later + 1
            call = {'tick': 0, 'do': 'play', 'object': names[who], 'clip': f'0x{key[2]:016X}', 'priority': priority,
                    'mode': 'now', 'blend_in': 0.0, 'interruptible': True, 'hold': True,
                    'mirrored': bool(c.body['flags'] & tree.MIRRORED), 'start': time, 'length': end,
                    'before': True}
            out.append(call)
    # The pose context's states as the first draw of the scene's first frame found them.
    entered: dict[int, ts3rec.Node] = {}
    first_update = {}
    for t in sorted(rec.trees, key=lambda t: t.update):
        if t.sim_frame > first and native.get(t.obj) in names:
            first_update.setdefault(t.obj, t.update)
    for n in rec.nodes:
        if first_update.get(n.obj) == n.update and n.ctx_before and (n.obj not in entered or n.enter < entered[n.obj].enter):
            entered[n.obj] = n
    for obj, n in entered.items():
        f = np.frombuffer(n.ctx_before, '<f4')
        look = f[LOOK_AT // 4:LOOK_AT // 4 + 9]
        out.append({'tick': 0, 'do': 'carry', 'object': names[native[obj]],
                    'floats': {f'0x{at:X}': float(f[at // 4]) for at in STATE_FLOATS},
                    'look': [float(v) for i, v in enumerate(look) if i != 3]})
    return out


def layers(root: tree.Node) -> list[tuple[int, tree.Node]]:
    """(priority, node) of each track in a tree's mixer."""
    mixer = next((n for n in root.walk() if n.type == tree.MIXER), None)
    return list(zip(mixer.priorities, mixer.children)) if mixer is not None else []


def heaviest(layer: tree.Node) -> tree.Node | None:
    """The clip of a track's node with the largest weight."""
    found = list(weights(layer))
    return max(found, key=lambda f: f[1])[0] if found else None


def weights(n, w: float = 1.0):
    """(clip node, its weight in the layer) for each clip below `n`."""
    w *= n.weight
    if n.type == tree.CLIP:
        yield n, w
    for c in n.children:
        yield from weights(c, w)


def cuts(rec: ts3rec.Recording, names: dict[int, str], first: int, last: int) -> list[dict]:
    """The frames the game drew a listed object's tree alone (record bit 2), as "cut" calls."""
    native = {obj: m.object_id for obj, m in ts3rec.identify(rec).items()}
    out, seen = [], set()
    for t in rec.trees:
        who = native.get(t.obj)
        for frame, record in ((t.sim_frame, t.cur), (t.sim_frame + 1, t.prev)):
            if who in names and first + 1 < frame <= last and len(record) >= 8 and (who, frame) not in seen \
                    and struct.unpack_from('<I', record, 4)[0] & poser.ALONE:
                seen.add((who, frame))
                out.append({'tick': frame - first - 2, 'do': 'cut', 'object': names[who]})
    return sorted(out, key=lambda c: c['tick'])


def mask_index() -> dict[int, Counter]:
    """Clip instance -> the track masks the machines' Play nodes give it: a recorded request holds a pointer to its
    mask, not the key."""
    out: dict[int, Counter] = {}
    for (rtype, _), entry in pkg.jazz().by_key.items():
        if rtype == pkg.STATE_MACHINE:
            try:
                chunks = jazz.read(pkg.read(entry)).chunks
            except (UnicodeDecodeError, struct.error, KeyError) as ex:    # a mod's machine the reader cannot read
                print(f'note: state machine {entry.instance:016X} of {Path(entry.path).name} not read: {ex!r}'[:200])
                continue
            for c in chunks:
                if c.kind == 'Play' and c.mask[2]:
                    out.setdefault(c.clip[2], Counter())[c.mask[2]] += 1
    return out


def others(rec: ts3rec.Recording, names: dict[int, str], machines: dict[int, int], first: int, last: int) -> list:
    """The requests that reached a listed object's tracks from elsewhere than the scene's drivers (drivers left
    out of the scene, the game's own code), as "play" calls with what the recording holds of each: (qpc, call).
    A request the game made before the object's animation step of its frame goes to the tick before. Controllers
    that are not clips (routing's) cannot be replayed: they are counted."""
    calls = [j for j in rec.jazz if j.frame is not None]
    ours = {jazzwalk.game_drivers(rec, calls).get(h) for h in machines} - {None}
    clips = set()
    for machine in machines.values():
        clips |= {c.clip for c in jazz.read(pkg.jazz().get(pkg.STATE_MACHINE, machine)).chunks if c.kind == 'Play'}
    updates = sorted((i.qpc, i.self) for i in rec.inside if i.kind == 'driver')
    stepped: dict[tuple[int, int], int] = {}
    for st in rec.steps:
        if st.frame is not None:
            stepped.setdefault((st.comp, st.frame), st.qpc)
    masks = mask_index()
    out, foreign = [], 0
    for a in rec.anims:
        if a.kind != 'play' or a.owner_id not in names or a.frame is None or not first <= a.frame <= last:
            continue
        at = bisect.bisect_right(updates, (a.qpc, 1 << 64))
        by = updates[at - 1][1] if at else None
        # Since version 8 a driver plays only in its updates; before, a play of one of the machines' clips is
        # taken for theirs.
        if by in ours if by is not None else a.clip is not None and jazzwalk.adult(a.clip, clips) in clips:
            continue
        controller = seqtool.controller(a)
        inner = getattr(controller, 'inner', controller)
        if not isinstance(inner, sq.Clip):
            foreign += 1
            continue
        early = (a.self, a.frame) in stepped and a.qpc < stepped[(a.self, a.frame)]
        f = a.floats()
        call = {'tick': max(a.frame - first - early, 0), 'do': 'play', 'object': names[a.owner_id],
                'clip': f'0x{inner.key[2]:016X}', 'priority': a.args[0], 'mode': MODE_NAMES[a.args[2]],
                'blend_in': f[3], 'blend_out': f[4], 'interruptible': bool(a.args[5]), 'hold': bool(a.args[8]),
                'loops': inner.loops, 'mirrored': inner.mirrored, 'backwards': inner.backwards,
                'length': float(inner.duration)}
        if inner.mask is not None:
            found = masks.get(jazzwalk.adult(inner.key, set())[2], masks.get(inner.key[2]))
            if found:
                call['mask'] = f'0x{found.most_common(1)[0][0]:016X}'
            else:
                print(f'warning: no machine gives the mask of {inner.key[2]:016X} at {a.frame}', file=sys.stderr)
        if hasattr(controller, 'speed'):
            call['speed'] = float(controller.speed)
        if a.args[7] == 1:
            print(f'warning: {inner.key[2]:016X} at {a.frame} waited for a sync master: played as asked',
                  file=sys.stderr)
        out.append((a.qpc, call))
    if foreign:
        print(f'{foreign} requests of controllers that are not clips (routing) left out', file=sys.stderr)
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


def merge(calls: list[dict], more: list[tuple[int, dict]]) -> list[dict]:
    """The other requests among the calls: each after the calls of its tick, in the game's order among themselves
    (the scripts' calls of a tick come after the game's driver updates and steps; they are the scene's calls)."""
    out = list(calls)
    for _, call in sorted(more, key=lambda m: m[0]):
        at = max((i + 1 for i, c in enumerate(out) if c['tick'] <= call['tick']), default=0)
        out.insert(at, call)
    return out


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
    ap.add_argument('--before', action='store_true',
                    help="what the listed objects' tracks held at the first frame, as held plays")
    ap.add_argument('--looks', action='store_true',
                    help='what the listed objects looked at, and where they were drawn alone, from their trees')
    ap.add_argument('--others', action='store_true',
                    help="the listed objects' track requests from elsewhere than the scene's drivers, as plays")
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
    calls = stops(rec, names, a.first, a.last) + script(rec, names, drivers, a.first, a.last)
    if a.before:
        calls = before(rec, names, a.first) + calls
    if a.looks:
        looks, stills = look_ats(rec, names, a.first, a.last)
        objects += stills
        calls = merge(calls, [(0, c) for c in looks + cuts(rec, names, a.first, a.last)])
    if a.others:
        more = others(rec, names, {h: given.get(h, m) for h, m in found.items() if h in drivers}, a.first, a.last)
        calls = merge(calls, more)
    spec = {'seed': 1, 'ticks': a.last - a.first, 'source': f'{Path(a.recording).name} frames {a.first}-{a.last}',
            'objects': objects, 'drivers': specs, 'script': calls}
    text = json.dumps(spec, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding='utf-8')
        print(f'{len(objects)} objects, {len(specs)} drivers, {len(spec["script"])} calls in {a.out}')
    else:
        print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
