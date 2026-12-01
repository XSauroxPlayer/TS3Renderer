"""Engine against the game's IK nodes (F3F23A79: vtables FC3448 and FC3488), on a version 4 recording.

    python tools/ik.py <file.ts3rec>

Per evaluation of an IK node: its child's output and the IK requests the child left in the pose, through
engine.ik.evaluate, against the node's own output. Worst difference per bone the node may write.
"""
from __future__ import annotations

import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import ik, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import trees  # noqa: E402
import ts3rec  # noqa: E402

VT_IK_SINGLE, VT_IK_LIMBS = 0xFC3448, 0xFC3488
GROUP_OFFSET_QUAT, GROUP_OFFSET_POS = 0x2D0, 0x2E0


def requests(node: ts3rec.Node) -> list[ik.Request]:
    out = []
    for chain in node.ik:
        groups = []
        for g in chain.groups:
            f = np.frombuffer(g.raw, '<f4').astype(float)
            targets = [ik.Target(t[0:4].astype(float), t[4:7].astype(float), g.ids[i], g.slots[i], float(t[12]))
                       for i, t in enumerate(g.targets)]
            groups.append(ik.Group(targets, f[GROUP_OFFSET_POS // 4:][:3], f[GROUP_OFFSET_QUAT // 4:][:4],
                                   g.weight, g.weight_sum))
        out.append(ik.Request(chain.total, groups))
    return out


def resolver(aims: dict, update: int):
    """engine.ik's lookup of another object's slot, from the recorded targets ((update, object, slot) -> Target)."""
    def resolve(object_id: int, slot: int):
        t = aims.get((update, object_id, slot))
        if t is None or (t.comp and not t.has_slot):
            raise SystemExit(f'update {update}: IK target {object_id:X} slot {slot} not recorded')
        return (t.world, t.slot_matrix) if t.comp else None
    return resolve


def weight(node) -> tuple:
    """engine.ik.evaluate's weight and drop for a recorded IK node: the weight only when the node applies it."""
    before = np.frombuffer(node.ctx_before, '<f4')
    w = ik.smooth(struct.unpack_from('<f', node.raw, 0x24)[0], before[0x90 // 4], before[0x50 // 4])
    return (w if node.raw[0x28] else None), before[0x114 // 4]


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    lib = pkg.game()
    rig_of = {p.obj: rec.rigs[p.rig].key[1] for p in rec.poses if p.rig in rec.rigs}
    rigs: dict[int, rigmod.Rig] = {}
    self_ids = {t.object_id for t in rec.targets if t.comp and t.comp == t.self_comp}
    aims = {(t.update, t.object_id, t.slot): t for t in rec.targets}
    worst: dict[tuple[int, str], float] = {}
    count = {VT_IK_SINGLE: 0, VT_IK_LIMBS: 0}
    for nodes in trees.by_update(rec).values():
        for i, node in enumerate(nodes):
            if node.vtable not in count or node.obj not in rig_of:
                continue
            child = nodes[i + 1] if i + 1 < len(nodes) and nodes[i + 1].depth == node.depth + 1 else None
            if child is None:
                continue
            key = rig_of[node.obj]
            if key not in rigs:
                rigs[key] = rigmod.read(lib.get(pkg.RIG, key))
            rig = rigs[key]
            reqs = requests(child)
            ids = {t.object_id for r in reqs for g in r.groups for t in g.targets if t.object_id}
            out = ik.evaluate(rig, child.local, reqs, next(iter(ids & self_ids), 0), node.vtable == VT_IK_SINGLE,
                              resolver(aims, node.update), np.frombuffer(node.ctx_before, '<f4')[0:16], *weight(node))
            d = np.abs(np.nan_to_num(out - node.local))[:, [0, 1, 2, 4, 5, 6, 7]].max(axis=1)
            for b in np.nonzero(d > 0)[0]:
                k = (node.vtable, rig.names[b])
                worst[k] = max(worst.get(k, 0.0), float(d[b]))
            count[node.vtable] += 1
    for vt, label in ((VT_IK_SINGLE, 'one-bone chains (FC3448)'), (VT_IK_LIMBS, 'limb chains (FC3488)')):
        rows = sorted(((v, name) for (k, name), v in worst.items() if k == vt), reverse=True)
        print(f'{label}: {count[vt]} evaluations, worst {rows[0][0] if rows else 0.0:.2e}')
        for v, name in rows[:12]:
            print(f'  {name:24s} {v:.2e}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
