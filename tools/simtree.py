"""Checks engine/simtree.py against a .ts3rec file (version 7 or later): in every frame where the replayed tracks
give the recorded mixer layers (tools/sequence.py), the whole tree the engine builds must be the TREE record's, every
node, weight and field bit for bit, the clips' IK records included.

    python tools/simtree.py <file.ts3rec> <object id, hex> [differences to print] [tree=<tree owner, hex>]

Taken from the recording, the chain's inputs: the IK nodes' wish weight and byte +0x28 (routing), the look-at's
target and slot (the script's LookAtManager), the pet's species. A clip's IK records come from the clip's IK table
and the Jazz actors the scripts bound (SetActor), or every actor the object itself for a clip played outside Jazz.
"""
from __future__ import annotations

import struct
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sequence  # noqa: E402
import ts3rec  # noqa: E402
from engine import clip as clipmod  # noqa: E402
from engine import iktargets, pkg, simtree, tree  # noqa: E402
from engine import rig as rigmod  # noqa: E402


def differences(a: tree.Node, b: tree.Node, unknown: set, path: str = 'root') -> list[str]:
    """Where the built tree a differs from the recorded b. A clip's IK records made with actors the recording does
    not bind (the instances in `unknown`) differ as 'unknown actors'."""
    if a.type != b.type:
        return [f'{path}: type {a.type:08X}, game {b.type:08X}']
    out = []
    if np.float32(a.weight).tobytes() != np.float32(b.weight).tobytes():
        out.append(f'{path}: weight {a.weight}, game {b.weight}')
    for k in set(a.body) | set(b.body):
        x, y = a.body.get(k), b.body.get(k)
        if isinstance(y, float) or (isinstance(y, tuple) and y and isinstance(y[0], float)):
            same = np.float32(x).tobytes() == np.float32(y).tobytes()
        else:
            same = x == y
        if not same and k == 'ik' and int.from_bytes(a.body['key'][8:16], 'little') in unknown:
            out.append('unknown actors or rigs')
        elif not same:
            out.append(f'{path} {a.type:08X} {k if isinstance(k, str) else hex(k)}: {x}, game {y}')
    if a.priorities != b.priorities or len(a.children) != len(b.children):
        return out + [f'{path}: children {a.priorities or len(a.children)}, game {b.priorities or len(b.children)}']
    for i, (x, y) in enumerate(zip(a.children, b.children)):
        out += differences(x, y, unknown, f'{path}/{i}')
    return out


class Records:
    """A clip's IK records from its IK table and the Jazz actors bound by the scripts."""
    def __init__(self, rec: ts3rec.Recording, own: int) -> None:
        self.lib = pkg.game()
        self.own = own
        tied = ts3rec.identify(rec)
        self.rigs: dict[int, rigmod.Rig] = {}
        for p in rec.poses:
            if p.rig in rec.rigs and p.obj in tied and tied[p.obj].object_id not in self.rigs:
                self.rigs[tied[p.obj].object_id] = rigmod.read(self.lib.get(pkg.RIG, rec.rigs[p.rig].key[1]))
        # Driver handle -> {actor name: object}, and the frame of its last SetActor.
        self.calls = sorted((j for j in rec.jazz if j.name == 'SetActor'), key=lambda j: j.qpc)
        self.frame = 0
        self.tables: dict[int, list] = {}
        self.unknown: set[int] = set()     # clips whose actors were not all bound in the recording
        self.why: dict[int, tuple] = {}

    def __call__(self, out) -> list | None:
        instance = out.key[2]
        if instance not in self.tables:
            data = self.lib.get(pkg.CLIP, instance)
            self.tables[instance] = clipmod.ik_table(data) if data else []
        table = self.tables[instance]
        if not any(table):
            return None
        table_names = {pkg.fnv32(actor): actor for chain in table for _, actor, _ in chain}
        names = set(table_names)
        # The driver that plays it binds every actor its IK table names; outside Jazz every actor is the object.
        # Without a binding of them all, the best one, the rest the object: an actor may be bound before the
        # recording.
        bindings: dict[int, tuple[int, dict[int, int]]] = {}
        for j in self.calls:
            if j.frame is not None and j.frame > self.frame:
                break
            last, bound = bindings.get(j.args[0], (0, {}))
            bindings[j.args[0]] = (j.frame or 0, {**bound, j.args[1]: j.args[2] | j.args[3] << 32})
        # The driver bound last, among those that bind the most of the table's actors (in a hug two social
        # drivers bind x and y the other way round).
        # A clip plays on the tracks of the object its driver binds to the Play node's actor: only a driver that
        # binds one of the table's actors to this object may have played it.
        playing = [fb for fb in bindings.values() if any(fb[1].get(n) == self.own for n in names)]
        actors = max(playing, key=lambda fb: (len(names & set(fb[1])), fb[0]), default=(0, {}))[1]
        if not names <= set(actors):
            self.unknown.add(instance)
            self.why[instance] = ('unbound', tuple(sorted(table_names[n] for n in names - set(actors))))
            actors = {name: actors.get(name, self.own) for name in names}
        if any(actors[name] not in self.rigs for name in names):     # an object never drawn posed (a sofa)
            self.unknown.add(instance)
            self.why[instance] = ('no rig', tuple(f'{actors[n]:X}' for n in names if actors[n] not in self.rigs))
        return iktargets.clip_records(table, actors, self.rigs, len(table))


def from_record(o, n: tree.Node, counts: Counter) -> None:
    """What the replay of the recorded requests does not know is taken from the recorded node in the same place: a
    clip's mask key (the requests have a pointer; the Jazz driver gives the key), and the node of a controller the
    model does not replicate (routing's heading)."""
    if o.kind == 'clip' and isinstance(o.mask, int):
        o.mask = struct.unpack('<IIQ', n.body['key2'])
        counts['mask keys taken from the record'] += 1
    if o.kind not in ('clip', 'blend', 'leaving', 'reset'):
        o.recorded = n
        counts['routing nodes taken from the record'] += 1
    for a, b in zip(o.children, n.children):
        from_record(a, b, counts)


def recorded(o) -> tree.Node:
    return o.recorded


def inputs(root: tree.Node, own: int) -> tuple[str, simtree.Chain]:
    """The kind of object and the chain's inputs, read from a recorded tree."""
    nodes = list(root.walk())
    if root.type == tree.MIXER:
        return simtree.OBJECT, simtree.Chain(own)
    ik = root.body
    look = next(n for n in nodes if n.type == tree.LOOK_AT).body
    pet = next((n for n in nodes if n.type == tree.PET_PASS), None)
    breathing = next((n for n in nodes if n.type == tree.BREATHING), None)
    chain = simtree.Chain(own, ik[0x24], bool(ik[0x28]), look[0x40], look[0x48],
                          pet.body[0x34] if pet else 0, breathing.body[0x30] if breathing else 1.0)
    return (simtree.PET if pet else simtree.SIM), chain


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    rec = ts3rec.read(argv[1])
    obj = int(argv[2], 16)
    numbers = [int(a) for a in argv[3:] if not a.startswith('tree=')]
    owner = next((int(a[5:], 16) for a in argv[3:] if a.startswith('tree=')), None)
    prints = numbers[0] if numbers else 5
    records = Records(rec, obj)
    counts: Counter = Counter()
    shown = 0
    for frame, got, root in sequence.replay(rec, obj, owner):
        mixer = next((n for n in root.walk() if n.type == tree.MIXER), None)
        want = dict(zip(mixer.priorities, mixer.children)) if mixer else {}
        if not (set(got) == set(want) and all(sequence.same(got[p], want[p]) for p in got)):
            counts['layers differ (tools/sequence.py)'] += 1
            continue
        for p in got:
            from_record(got[p], want[p], counts)
        records.frame = frame
        kind, chain = inputs(root, obj)
        try:
            built = simtree.wrap(kind, simtree.mixer(got, records, recorded), chain)
        except NotImplementedError as e:
            counts[f'not built: {e}'] += 1
            continue
        found = differences(built, root, records.unknown)
        if found and all(f == 'unknown actors or rigs' for f in found):
            counts['equal but for actors bound before the recording or rigs never drawn'] += 1
            continue
        counts['equal' if not found else 'different'] += 1
        if found and shown < prints:
            shown += 1
            print(f'frame {frame}: ' + '; '.join(found[:4]))
    for k, n in sorted(counts.items()):
        print(f'{k}: {n}')
    for why in sorted(set(records.why.values())):
        print(f'  unknown: {why[0]} {", ".join(why[1])}')
    return 1 if counts['different'] else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
