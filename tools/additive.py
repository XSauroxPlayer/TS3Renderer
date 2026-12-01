"""Engine against the game's additive node (F40282A6), on a version 4 recording with a traced object.

    python tools/additive.py <file.ts3rec>

Per evaluation of the node: its child's output plus the additive buffer the game used (ADD chunk), through
pose.add_deltas, against the node's own output. Positions, quaternions and scales of every bone; NaN bones skipped.
"""
from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import pose  # noqa: E402

import trees  # noqa: E402
import ts3rec  # noqa: E402

VT_ADDITIVE = 0xFC2174


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    buffers = {a.index: a for a in rec.additives}
    worst, count, missing = np.zeros(3), 0, 0
    worst_bone = ''
    for nodes in trees.by_update(rec).values():
        for i, node in enumerate(nodes):
            if node.vtable != VT_ADDITIVE:
                continue
            child = nodes[i + 1] if i + 1 < len(nodes) and nodes[i + 1].depth == node.depth + 1 else None
            if child is None or node.additive not in buffers:
                missing += 1
                continue
            out = pose.add_deltas(child.local, buffers[node.additive].local)
            d = np.abs(out - node.local)
            d[np.isnan(d)] = 0
            per = np.array([d[:, 0:3].max(), d[:, 4:8].max(), d[:, 8:11].max()])
            names = next((r.names for r in rec.rigs.values() if len(r.names) == len(d)), None)
            if per.max() > worst.max() and names:
                worst_bone = names[int(d[:, [0, 1, 2, 4, 5, 6, 7, 8, 9, 10]].max(axis=1).argmax())]
            worst = np.maximum(worst, per)
            count += 1
    print(f'additive: {count} evaluations ({missing} without child or buffer), {len(rec.additives)} buffers; worst '
          f'position {worst[0]:.2e}, quaternion {worst[1]:.2e}, scale {worst[2]:.2e} ({worst_bone})')
    for a in rec.additives:
        moved = np.abs(np.nan_to_num(a.local[:, [0, 1, 2, 4, 5, 6, 7, 8, 9, 10]])).max(axis=1) > 0
        print(f'  buffer {a.index}: first at update {a.update}, 0x{a.buffer:08X}, {len(a.local)} bones, '
              f'{int(moved.sum())} with a delta')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
