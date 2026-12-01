"""Engine against the game's mixer node (93DFFDC3, vtable FC238C), on a version 4 recording.

    python tools/mixer.py <file.ts3rec>

Per evaluation of the node: its children's outputs, their weights (node +0x1C) and masks through
engine.mixer.evaluate, against the node's own output on every bone.
"""
from __future__ import annotations

import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import mixer, pkg  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import blend as blendtool  # noqa: E402
import trees  # noqa: E402
import ts3rec  # noqa: E402

VT_MIXER = 0xFC238C
LAYER_WEIGHT = 0x1C
COLUMNS = blendtool.COLUMNS


def layer_weight(node: ts3rec.Node) -> np.float32:
    return np.float32(struct.unpack_from('<f', node.raw, LAYER_WEIGHT)[0])


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    lib = pkg.game()
    masks = blendtool.Masks()
    rig_of = {p.obj: rec.rigs[p.rig].key[1] for p in rec.poses if p.rig in rec.rigs}
    rigs: dict[int, rigmod.Rig] = {}
    worst: dict[str, float] = {}
    shapes: dict[str, int] = {}
    count = 0
    for nodes in trees.by_update(rec).values():
        for i, node in enumerate(nodes):
            if node.vtable != VT_MIXER or node.obj not in rig_of or not len(node.local):
                continue
            kids = blendtool.children(nodes, i)
            key = rig_of[node.obj]
            if key not in rigs:
                rigs[key] = rigmod.read(lib.get(pkg.RIG, key))
            rig = rigs[key]
            bones = len(node.local)
            layers = [(nodes[k].local, layer_weight(nodes[k]), masks.of(nodes, k, bones)) for k in kids]
            out = mixer.evaluate(rig, layers)
            d = np.abs(out[:, COLUMNS].astype(float) - node.local[:, COLUMNS].astype(float))
            d[np.isnan(d)] = np.inf
            for bone in np.nonzero(d.max(axis=1) > 0)[0]:
                worst[rig.names[bone]] = max(worst.get(rig.names[bone], 0.0), float(d[bone].max()))
            shape = '+'.join(f'{nodes[k].vtable:X}' for k in kids)
            shapes[shape] = shapes.get(shape, 0) + 1
            count += 1
    rows = sorted(((v, name) for name, v in worst.items()), reverse=True)
    print(f'mixer (FC238C): {count} evaluations, worst {rows[0][0] if rows else 0.0:.2e}')
    for shape, n in sorted(shapes.items()):
        print(f'  children {shape}: {n}')
    for v, name in rows[:12]:
        print(f'  {name:24s} {v:.2e}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
