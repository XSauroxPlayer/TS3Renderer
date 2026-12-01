"""Engine against the game's two-children blend node (D3DFC020, vtable FC21CC), on a version 4 recording.

    python tools/blend.py <file.ts3rec>

Per evaluation of the node with two children: the children's outputs, the second child's weight and the mask
(from the clips' track masks, walked down the subtree) through engine.blend.evaluate, against the node's own
output on the bones the node writes. The bones it does not write are counted, not compared: they hold what the
pose buffer held before.
"""
from __future__ import annotations

import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import blend, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import trees  # noqa: E402
import ts3rec  # noqa: E402

VT_BLEND, VT_RESET, VT_OUTGOING = 0xFC21CC, 0xFC21A0, 0xFC2604
VT_HEADING = 0xFC2678
CHILD_WEIGHT = 0x20
COLUMNS = [0, 1, 2, 4, 5, 6, 7, 8, 9, 10]      # the fourth float of position and scale is not data


def children(nodes: list[ts3rec.Node], i: int) -> list[int]:
    out = []
    for j in range(i + 1, len(nodes)):
        if nodes[j].depth <= nodes[i].depth:
            break
        if nodes[j].depth == nodes[i].depth + 1:
            out.append(j)
    return out


def child_weight(node: ts3rec.Node) -> np.float32:
    return np.float32(struct.unpack_from('<f', node.raw, CHILD_WEIGHT)[0])


class Masks:
    def __init__(self) -> None:
        self.lib = pkg.jazz()
        self.cache: dict[int, np.ndarray] = {}

    def resource(self, instance: int) -> np.ndarray:
        if instance not in self.cache:
            data = self.lib.get(pkg.TRACK_MASK, instance)
            if data is None:
                raise SystemExit(f'track mask {instance:016X} not found')
            self.cache[instance] = blend.read_mask(data)
        return self.cache[instance]

    def of(self, nodes: list[ts3rec.Node], i: int, bones: int) -> np.ndarray | None:
        """The mask of the pose node i returns."""
        node = nodes[i]
        if node.vtable == trees.VT_CLIP:
            instance, rtype = struct.unpack_from('<QI', trees.clip_key(node, trees.CLIP_KEY2))
            if not instance:
                return None
            if rtype != pkg.TRACK_MASK or node.raw[trees.CLIP_FLAGS]:
                raise SystemExit(f'update {node.update}: clip mask of type {rtype:08X} or mirrored, not handled')
            return blend.clip_mask(self.resource(instance), bones)
        if node.vtable == VT_RESET:
            return np.zeros(bones, np.float32)
        kids = children(nodes, i)
        if node.vtable == VT_BLEND and len(kids) == 2:
            a, b = kids
            return blend.merge_masks(self.of(nodes, a, bones), child_weight(nodes[a]),
                                     self.of(nodes, b, bones), child_weight(nodes[b]), bones)
        if node.vtable in (VT_BLEND, VT_OUTGOING, VT_HEADING) and len(kids) == 1:
            return self.of(nodes, kids[0], bones)
        raise SystemExit(f'update {node.update}: mask of node {node.vtable:X} under a blend, not handled')


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    lib = pkg.game()
    masks = Masks()
    rig_of = {p.obj: rec.rigs[p.rig].key[1] for p in rec.poses if p.rig in rec.rigs}
    rigs: dict[int, rigmod.Rig] = {}
    worst: dict[str, float] = {}
    shapes: dict[str, int] = {}
    count = bones_written = bones_left = 0
    for nodes in trees.by_update(rec).values():
        for i, node in enumerate(nodes):
            if node.vtable != VT_BLEND or node.obj not in rig_of:
                continue
            kids = children(nodes, i)
            if len(kids) != 2:
                continue
            key = rig_of[node.obj]
            if key not in rigs:
                rigs[key] = rigmod.read(lib.get(pkg.RIG, key))
            rig = rigs[key]
            a, b = nodes[kids[0]], nodes[kids[1]]
            mask = masks.of(nodes, i, len(node.local))
            out, rows = blend.evaluate(rig, a.local, b.local, child_weight(b), mask)
            d = np.abs(np.nan_to_num(out[rows] - node.local[rows]))[:, COLUMNS].max(axis=1)
            for bone, v in zip(np.nonzero(rows)[0], d):
                if v > 0:
                    worst[rig.names[bone]] = max(worst.get(rig.names[bone], 0.0), float(v))
            shape = f'{a.vtable:X}+{b.vtable:X}' + (' masked' if mask is not None else '')
            shapes[shape] = shapes.get(shape, 0) + 1
            bones_written += int(rows.sum())
            bones_left += int((~rows).sum())
            count += 1
    print(f'blend (FC21CC): {count} evaluations, {bones_written} bones written, {bones_left} left untouched')
    for shape, n in sorted(shapes.items()):
        print(f'  children {shape}: {n}')
    rows_ = sorted(((v, name) for name, v in worst.items()), reverse=True)
    print(f'  bones: worst {rows_[0][0] if rows_ else 0.0:.2e}')
    for v, name in rows_[:12]:
        print(f'  {name:24s} {v:.2e}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
