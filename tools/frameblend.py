"""Engine against the top of the game's pose tree, on a version 3 recording with a traced object.

    python tools/frameblend.py <file.ts3rec>

Two checks per traced update, both fed with the game's own node outputs:
- frame blend: the root node (D4E4CCF8) output against its two children blended by their weights
  (positions lerp, quaternions short-arc nlerp);
- matrices: the recorded bone matrices against pose.model_matrices of the root node's local pose (scale included).
Bones the game leaves undefined (NaN) are skipped.
"""
from __future__ import annotations

import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import blend, pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import trees  # noqa: E402
import ts3rec  # noqa: E402

VT_FRAME_BLEND = 0xFC21F8


COLUMNS = [0, 1, 2, 4, 5, 6, 7, 8, 9, 10]      # the fourth float of position and scale is not data
CHILD_WEIGHT = 0x20


def trees_of(nodes: list[ts3rec.Node]) -> list[list[ts3rec.Node]]:
    """An update's records split per tree: an object can be evaluated more than once in an update."""
    out: list[list[ts3rec.Node]] = []
    for node in nodes:
        if node.depth == 0:
            out.append([])
        out[-1].append(node)
    return out


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    lib = pkg.game()
    poses = {(p.obj, p.update): p for p in rec.poses if p.update is not None}
    rigs: dict[int, rigmod.Rig] = {}
    worst_blend, worst_matrix, blends, matrices = (0.0, ''), (0.0, ''), 0, 0
    for update, records in trees.by_update(rec).items():
        for last, nodes in enumerate(trees_of(records)):
            root = nodes[0]
            p = poses.get((root.obj, update))
            if p is None or p.rig not in rec.rigs:
                continue
            defined = ~np.isnan(root.local[:, COLUMNS]).any(axis=1)
            if root.vtable == VT_FRAME_BLEND:
                kids = [n for n in nodes[1:] if n.depth == 1]
                if len(kids) == 2:
                    weight = struct.unpack_from('<f', kids[1].raw, CHILD_WEIGHT)[0]
                    out = blend.frame_blend(kids[0].local, kids[1].local, weight)
                    d = np.abs(out - root.local)[:, COLUMNS].max(axis=1)
                    d[~defined | np.isnan(d)] = 0
                    worst_blend = max(worst_blend, (float(d.max()), rec.rigs[p.rig].names[int(d.argmax())]))
                    blends += 1
            if last != len(trees_of(records)) - 1:
                continue        # the recorded matrices are those of the update's last evaluation
            instance = rec.rigs[p.rig].key[1]
            if instance not in rigs:
                rigs[instance] = rigmod.read(lib.get(pkg.RIG, instance))
            rig = rigs[instance]
            m = pose.matrices(rig, root.local)
            d = np.abs(m - p.matrices).reshape(len(m), -1).max(axis=1)
            d[~defined | np.isnan(d)] = 0
            worst_matrix = max(worst_matrix, (float(d.max()), rig.names[int(d.argmax())]))
            matrices += 1
    print(f'frame blend: {blends} updates, worst {worst_blend[0]:.2e} ({worst_blend[1]})')
    print(f'matrices: {matrices} updates, worst {worst_matrix[0]:.2e} ({worst_matrix[1]})')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
