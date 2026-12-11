"""Checks engine/iktargets.py against a .ts3rec file (version 4 or later): every pose tree's IK target table built by
the engine from the leaves up, against the table the game left after each node, bit for bit: the groups of a clip
node (from its records and its recorded local pose), the copies of the mixer and of the two-clip blend, and the
nodes that hand their child's table on. Compared: each chain's total, each group's weights, mask and offset, and each
target's rotation, position, object, slot, Info bone and weight.

    python tools/iktargets.py <file.ts3rec> [differences to print]
"""
from __future__ import annotations

import os
import struct
import sys
from collections import Counter

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import ik, iktargets, mixer, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import blend as blendtool  # noqa: E402
import mixer as mixertool  # noqa: E402
import trees  # noqa: E402
import ts3rec  # noqa: E402

RECORDS_AT, CHAIN_BYTES, RECORD_BYTES = 0x28, 0xB0, 0x10
GROUP_OFFSET_QUAT, GROUP_OFFSET_POS = 0x2D0, 0x2E0
TARGET_INFO = 11        # in a recorded target (16 floats): the Info bone, as an int
VT_MIXER, VT_BLEND = mixertool.VT_MIXER, blendtool.VT_BLEND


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


def differences(made: list[ik.Request], recorded: list[ts3rec.IkChain]) -> list[str]:
    out = []
    for c, chain in enumerate(recorded):
        got, want = made[c].groups, chain.groups
        if len(got) != len(want) or bits(made[c].total) != bits(chain.total):
            out.append(f'chain {c}: {len(got)} groups, total {made[c].total}; game {len(want)}, {chain.total}')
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


class Check:
    def __init__(self, rec: ts3rec.Recording) -> None:
        self.rec = rec
        self.lib = pkg.game()
        self.masks = blendtool.Masks()
        self.rig_of = {p.obj: rec.rigs[p.rig].key[1] for p in rec.poses if p.rig in rec.rigs}
        self.rigs: dict[int, rigmod.Rig] = {}
        self.additives = {a.index: a for a in rec.additives}
        self.counts: Counter = Counter()
        self.shown: list[str] = []

    def rig(self, obj: int) -> rigmod.Rig:
        key = self.rig_of[obj]
        if key not in self.rigs:
            self.rigs[key] = rigmod.read(self.lib.get(pkg.RIG, key))
        return self.rigs[key]

    def table(self, nodes: list[ts3rec.Node], i: int) -> list[ik.Request]:
        """The engine's table after node i, from its children's engine tables; compared with the game's."""
        node, below = nodes[i], blendtool.children(nodes, i)
        kids = [self.table(nodes, k) for k in below]
        rig = self.rig(node.obj)
        bones = len(node.local)
        if node.vtable == trees.VT_CLIP:
            raw = self.rec.objs.get(node.obj)
            own = ts3rec.object_id(raw) if raw else 0
            additive = self.additives[node.additive].local if node.additive is not None else None
            made = iktargets.clip_table(iktargets.clip_groups(rig, node.local, records(node, len(rig.chains)), own,
                                                              additive, mask=self.masks.of(nodes, i, bones)))
        elif node.vtable == VT_MIXER:
            made = iktargets.table()
            remaining = np.ones(bones, np.float32)
            blended = (np.array(rig.flags, np.uint32) & mixer.BLENDED) != 0
            for k, kid in zip(below, kids):
                mask, weight = self.masks.of(nodes, k, bones), mixertool.layer_weight(nodes[k])
                iktargets.mix_in(made, kid, weight, remaining, mask)
                for b in np.nonzero(blended)[0]:     # what this layer takes (engine/mixer.py)
                    w = weight * remaining[b]
                    if mask is not None:
                        w = mask[b] * w
                    if w > mixer.ZERO:
                        remaining[b] = remaining[b] - w
                if mask is None:
                    break
        elif node.vtable == VT_BLEND and len(kids) == 2:
            made = iktargets.table()
            for k, kid in zip(below, kids):
                iktargets.blend_in(made, kid, blendtool.child_weight(nodes[k]))
        elif len(kids) == 1:
            made = kids[0]
        else:
            made = iktargets.table()
        if node.ik:
            kind = trees.NODE_NAMES.get(trees.NODE_TYPES.get(node.vtable), '') or f'{node.vtable:X}'
            found = differences(made, node.ik)
            self.counts[(kind, not found)] += 1
            if found and len(self.shown) < self.prints:
                self.shown.append(f'update {node.update} {kind} node {node.node:X}: ' + '; '.join(found[:3]))
        return made


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    check = Check(ts3rec.read(argv[1]))
    check.prints = int(argv[2]) if len(argv) > 2 else 5
    for nodes in trees.by_update(check.rec).values():
        roots = [i for i, n in enumerate(nodes) if n.depth == min(m.depth for m in nodes)]
        for i in roots:
            if nodes[i].obj in check.rig_of:
                check.table(nodes, i)
    for line in check.shown:
        print(line)
    kinds = sorted({k for k, _ in check.counts})
    for kind in kinds:
        print(f'{kind}: equal {check.counts[(kind, True)]}, different {check.counts[(kind, False)]}')
    return 1 if any(not ok and n for (_, ok), n in check.counts.items()) else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
