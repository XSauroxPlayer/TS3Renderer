"""Checks engine/iktargets.py against a .ts3rec file (version 4 or later): for every clip node evaluation, the groups
the engine makes from the node's records and its recorded local pose against the pose's IK target table after the
node (weights, mask, offset, and each target's rotation, position, object, slot, Info bone and weight), bit for bit.

    python tools/iktargets.py <file.ts3rec> [differences to print]
"""
from __future__ import annotations

import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import iktargets, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import blend as blendtool  # noqa: E402
import trees  # noqa: E402
import ts3rec  # noqa: E402

RECORDS_AT, CHAIN_BYTES, RECORD_BYTES = 0x28, 0xB0, 0x10
GROUP_OFFSET_QUAT, GROUP_OFFSET_POS = 0x2D0, 0x2E0
TARGET_INFO = 11        # in a recorded target (16 floats): the Info bone, as an int


def records(node: ts3rec.Node, chains: int) -> list[list[tuple[int, int, int]]]:
    out = []
    for c in range(chains):
        chain = []
        for k in range(iktargets.RECORDS):
            lo, hi, slot, n = struct.unpack_from('<IIiI', node.raw, RECORDS_AT + c * CHAIN_BYTES + k * RECORD_BYTES)
            chain.append((lo | hi << 32, slot, n))
        out.append(chain)
    return out


def bits(*values) -> bytes:
    return np.asarray(values, np.float32).tobytes()


def differences(made, table: list[ts3rec.IkChain]) -> list[str]:
    out = []
    for c, chain in enumerate(table):
        want = chain.groups
        got = [made[c]] if c in made else []
        if len(got) != len(want):
            out.append(f'chain {c}: {len(got)} groups, game {len(want)}')
            continue
        for g, w in zip(got, want):
            raw = np.frombuffer(w.raw, '<f4')
            if bits(g.weight, g.weight_sum) != bits(w.weight, w.weight_sum) or g.mask != w.mask:
                out.append(f'chain {c}: weight {g.weight}/{g.weight_sum} mask {g.mask}, '
                           f'game {w.weight}/{w.weight_sum} mask {w.mask}')
            if bits(*g.offset_quat) != raw[GROUP_OFFSET_QUAT // 4:][:4].tobytes() \
                    or bits(*g.offset_pos) != raw[GROUP_OFFSET_POS // 4:][:3].tobytes():
                out.append(f'chain {c}: offset differs')
            if len(g.targets) != len(w.targets):
                out.append(f'chain {c}: {len(g.targets)} targets, game {len(w.targets)}')
                continue
            for k, t in enumerate(g.targets):
                r = w.targets[k]
                info = int(np.frombuffer(r[TARGET_INFO].tobytes(), '<i4')[0])
                if bits(*t.quat, *t.pos, t.weight) != bits(*r[0:7], r[12]) or (t.object_id, t.slot, t.info) != (
                        w.ids[k], w.slots[k], info):
                    out.append(f'chain {c} target {k}: {t.quat} {t.pos} {t.weight} {t.object_id:X} {t.slot} '
                               f'{t.info}, game {r[0:7]} {r[12]} {w.ids[k]:X} {w.slots[k]} {info}')
    return out


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    prints = int(argv[2]) if len(argv) > 2 else 5
    rec = ts3rec.read(argv[1])
    lib = pkg.game()
    masks = blendtool.Masks()
    rig_of = {p.obj: rec.rigs[p.rig].key[1] for p in rec.poses if p.rig in rec.rigs}
    rigs: dict[int, rigmod.Rig] = {}
    additives = {a.index: a for a in rec.additives}
    equal = different = 0
    for records_of_update in trees.by_update(rec).values():
        for i, node in enumerate(records_of_update):
            if node.vtable != trees.VT_CLIP or not node.ik or node.obj not in rig_of:
                continue
            key = rig_of[node.obj]
            rig = rigs.setdefault(key, rigmod.read(lib.get(pkg.RIG, key))) if key not in rigs else rigs[key]
            mask = masks.of(records_of_update, i, len(node.local))
            raw = rec.objs.get(node.obj)
            own = ts3rec.object_id(raw) if raw else 0
            additive = additives[node.additive].local if node.additive is not None else None
            made = iktargets.clip_groups(rig, node.local, records(node, len(rig.chains)), own, additive, mask=mask)
            found = differences(made, node.ik)
            if not found:
                equal += 1
                continue
            different += 1
            if different <= prints:
                print(f'update {node.update} node {node.node:X} {trees.clip_name(node) if hasattr(trees, "clip_name") else ""}')
                for line in found[:6]:
                    print('  ', line)
    print('equal', equal, 'different', different)
    return 1 if different else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
