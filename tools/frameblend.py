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
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import trees  # noqa: E402
import ts3rec  # noqa: E402

VT_FRAME_BLEND = 0xFC21F8


def blend(a: np.ndarray, wa: float, b: np.ndarray, wb: float) -> tuple[np.ndarray, np.ndarray]:
    """Positions and quaternions of two local poses (n, 12) blended as the frame blend node does."""
    pos = a[:, 0:3] * wa + b[:, 0:3] * wb
    sign = np.where((a[:, 4:8] * b[:, 4:8]).sum(axis=1) < 0, -1.0, 1.0)[:, None]
    rot = a[:, 4:8] * wa + sign * b[:, 4:8] * wb
    return pos, rot / np.linalg.norm(rot, axis=1)[:, None]


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    lib = pkg.game()
    poses = {(p.obj, p.update): p for p in rec.poses if p.update is not None}
    rigs: dict[int, rigmod.Rig] = {}
    worst_blend, worst_matrix, blends, matrices = (0.0, ''), (0.0, ''), 0, 0
    for update, nodes in trees.by_update(rec).items():
        root = nodes[0]
        p = poses.get((root.obj, update))
        if root.vtable != VT_FRAME_BLEND or p is None or p.rig not in rec.rigs:
            continue
        instance = rec.rigs[p.rig].key[1]
        if instance not in rigs:
            rigs[instance] = rigmod.read(lib.get(pkg.RIG, instance))
        rig = rigs[instance]
        local = root.local.astype(float)
        defined = ~np.isnan(local).any(axis=1)
        kids = [n for n in nodes[1:] if n.depth == root.depth + 1]
        if len(kids) == 2:
            pos, rot = blend(kids[0].local.astype(float), trees.weight(kids[0]),
                             kids[1].local.astype(float), trees.weight(kids[1]))
            d = np.maximum(np.abs(pos - local[:, 0:3]).max(axis=1),
                           np.minimum(np.abs(rot - local[:, 4:8]).max(axis=1), np.abs(rot + local[:, 4:8]).max(axis=1)))
            d[~defined | np.isnan(d)] = 0
            worst_blend = max(worst_blend, (float(d.max()), rig.names[int(d.argmax())]))
            blends += 1
        clean = np.nan_to_num(local)
        m = pose.model_matrices(rig, clean[:, 0:3], clean[:, 4:8], np.where(defined[:, None], local[:, 8:11], 1.0))
        d = np.abs(m - p.matrices).reshape(len(m), -1).max(axis=1)
        d[~defined | np.isnan(d)] = 0
        worst_matrix = max(worst_matrix, (float(d.max()), rig.names[int(d.argmax())]))
        matrices += 1
    print(f'frame blend: {blends} updates, worst {worst_blend[0]:.2e} ({worst_blend[1]})')
    print(f'matrices: {matrices} updates, worst {worst_matrix[0]:.2e} ({worst_matrix[1]})')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
