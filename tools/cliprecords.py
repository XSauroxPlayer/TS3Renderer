"""Checks engine/iktargets.clip_records against a .ts3rec file (version 4 or later): every distinct IK record set the
simulation side gave a clip node, against the records the engine makes from the clip's IK table and the Jazz actors
the scripts bound (SetActor) to some driver, or, for a clip played outside Jazz (routing), with every actor the Sim
itself.

    python tools/cliprecords.py <file.ts3rec>

What the recording cannot tell is counted apart: an actor bound before the recording started, the rig of an object
the recording never draws posed (a sofa).
"""
from __future__ import annotations

import os
import struct
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import clip as clipmod  # noqa: E402
from engine import iktargets, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import iktargets as iktool  # noqa: E402
import trees  # noqa: E402
import ts3rec  # noqa: E402


class Everyone(dict):
    """Every actor name bound to one object."""

    def __init__(self, object_id: int) -> None:
        super().__init__()
        self.object_id = object_id

    def get(self, key, default=None):
        return self.object_id


def check(rec: ts3rec.Recording) -> tuple[Counter, list[str]]:
    lib = pkg.game()
    tied = ts3rec.identify(rec)
    rigs: dict[int, rigmod.Rig] = {}
    for p in rec.poses:
        if p.rig in rec.rigs and p.obj in tied and tied[p.obj].object_id not in rigs:
            rigs[tied[p.obj].object_id] = rigmod.read(lib.get(pkg.RIG, rec.rigs[p.rig].key[1]))
    bindings: dict[int, dict[int, int]] = {}
    for j in rec.jazz:
        if j.name == 'SetActor':
            bindings.setdefault(j.args[0], {})[j.args[1]] = j.args[2] | j.args[3] << 32
    counts, notes, seen = Counter(), [], set()
    for node in rec.nodes:
        if node.vtable != trees.VT_CLIP or node.obj not in rec.objs:
            continue
        key = trees.clip_key(node)
        records = iktool.records(node, iktargets.CHAINS - 1)
        if (key, str(records)) in seen:
            continue
        seen.add((key, str(records)))
        data = lib.get(pkg.CLIP, struct.unpack_from('<Q', key)[0])
        table = clipmod.ik_table(data) if data else []
        if not any(table):
            counts['no IK table'] += 1
            continue
        want = [chain[:len(table[c]) if c < len(table) else 0] for c, chain in enumerate(records)]
        own = ts3rec.object_id(rec.objs[node.obj])
        made = lambda actors: iktargets.clip_records(table, actors, rigs, len(records))
        if any(made(b) == want for b in bindings.values()):
            counts['equal, Jazz actors'] += 1
            continue
        if made(Everyone(own)) == want:
            counts['equal, outside Jazz: every actor the Sim'] += 1
            continue
        # What the recording does not have: the actor's object, or the object's rig.
        unknown = set()
        for c, (got, w) in enumerate(zip(made({}), want)):
            for (_, _, _), (object_id, slot, _), (_, actor, name) in zip(got, w, table[c]):
                if object_id not in rigs:
                    unknown.add(f'rig of {object_id:016X}')
                if object_id != own and not any(b.get(pkg.fnv32(actor)) == object_id for b in bindings.values()):
                    unknown.add(f'actor {actor} bound before the recording')
        if not rec.jazz:
            unknown.add('no Jazz calls in this recording format')
        if unknown:
            counts['unknown'] += 1
            notes.append(f'{clipmod.read(data).name}: ' + ', '.join(sorted(unknown)))
        else:
            counts['different'] += 1
            notes.append(f'{clipmod.read(data).name}: different, records {want}')
    return counts, notes


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    counts, notes = check(ts3rec.read(argv[1]))
    for line in sorted(set(notes)):
        print('  ' + line)
    print(', '.join(f'{k} {v}' for k, v in sorted(counts.items())))
    return 1 if counts['different'] else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
