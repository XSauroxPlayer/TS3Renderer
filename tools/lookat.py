"""Engine against the game's look-at node (87EB0331, vtable FC23EC), on a version 4 recording.

    python tools/lookat.py <file.ts3rec>

Per evaluation of the node: its child's output, the state the context held before, the node's target and the
matrices the game's lookups returned for it, through engine.lookat.evaluate, against the node's own output and the
state it left in the context. Worst difference per state value and per bone.
"""
from __future__ import annotations

import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import lookat, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import trees  # noqa: E402
import ts3rec  # noqa: E402

VT_LOOKAT = 0xFC23EC
BODY = struct.Struct('<3f4xQi')     # node +0x30: offset, +0x40: target object id, +0x48: slot (-1: none)
STATE = ('target x', 'target y', 'target z', 'weight', 'deviation', 'yaw', 'pitch', 'roll')


def state(ctx: bytes, at: int) -> lookat.State:
    f = np.frombuffer(ctx, '<f4', 9, at)
    return lookat.State(tuple(f[0:3]), f[4], f[5], f[6], f[7], f[8])


def flat(s: lookat.State) -> np.ndarray:
    return np.array([*s.target, s.weight, s.deviation, s.yaw, s.pitch, s.roll], np.float32)


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    lib = pkg.game()
    rig_of = {p.obj: rec.rigs[p.rig].key[1] for p in rec.poses if p.rig in rec.rigs}
    rigs: dict[int, rigmod.Rig] = {}
    aims = {(t.update, t.object_id, t.slot): t for t in rec.targets}
    worst_state = np.zeros(len(STATE))
    worst: dict[str, float] = {}
    count = 0
    for nodes in trees.by_update(rec).values():
        for i, node in enumerate(nodes):
            if node.vtable != VT_LOOKAT or node.obj not in rig_of:
                continue
            child = nodes[i + 1] if i + 1 < len(nodes) and nodes[i + 1].depth == node.depth + 1 else None
            if child is None:
                continue
            key = rig_of[node.obj]
            if key not in rigs:
                rigs[key] = rigmod.read(lib.get(pkg.RIG, key))
            rig = rigs[key]
            *offset, object_id, slot = BODY.unpack_from(node.raw, 0x30)
            aim = None
            if object_id:
                t = aims.get((node.update, object_id, slot))
                if t is None:
                    raise SystemExit(f'update {node.update}: no target record for object {object_id} slot {slot}')
                if slot != -1 and not t.has_slot:
                    raise SystemExit(f'update {node.update}: slot {slot} not found, not handled')
                if t.comp:
                    aim = lookat.Aim(t.world, t.slot_matrix if slot != -1 else None, t.box)
            before = np.frombuffer(node.ctx_before, '<f4')
            out, new = lookat.evaluate(rig, child.local, before[0:16], state(node.ctx_before, 0x60), before[0x14],
                                       aim, offset)
            worst_state = np.maximum(worst_state, np.abs(flat(new) - flat(state(node.ctx, 0xE0))))
            d = np.abs(np.nan_to_num(out - node.local))[:, [0, 1, 2, 4, 5, 6, 7]].max(axis=1)
            for b in np.nonzero(d > 0)[0]:
                worst[rig.names[b]] = max(worst.get(rig.names[b], 0.0), float(d[b]))
            count += 1
    print(f'look-at (FC23EC): {count} evaluations')
    for name, v in zip(STATE, worst_state):
        print(f'  state {name:18s} {v:.2e}')
    rows = sorted(((v, name) for name, v in worst.items()), reverse=True)
    print(f'  bones: worst {rows[0][0] if rows else 0.0:.2e}')
    for v, name in rows[:12]:
        print(f'  {name:24s} {v:.2e}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
