"""Engine against the game's clip nodes: every traced clip node evaluation of a version 3 recording, compared with
the same clip sampled offline at the node's own clip time (read from the node, not fitted).

    python tools/clipnodes.py <file.ts3rec> [--mode hold|linear|step]

Compared in local space (position and quaternion per bone, as the node leaves them in the pose), on the bones the
clip has tracks for. One line per clip: number of evaluations, worst and median absolute difference.
"""
from __future__ import annotations

import argparse
import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import clip as clipmod  # noqa: E402
from engine import pkg, pose  # noqa: E402
from engine import rig as rigmod  # noqa: E402

import trees  # noqa: E402
import ts3rec  # noqa: E402


def differences(rig: rigmod.Rig, clip: clipmod.Clip, node: ts3rec.Node, mode: str = 'hold'):
    """(tracked bone indices, position difference per bone, quaternion difference per bone) of one clip node."""
    pos, rot = pose.locals_at(rig, clip, trees.clip_time(node), mode)
    game_pos, game_rot = node.local[:, 0:3].astype(float), node.local[:, 4:8].astype(float)
    tracked = [i for i, h in enumerate(rig.hashes) if h in clip.tracks]
    dp = np.abs(pos - game_pos).max(axis=1)
    dq = np.minimum(np.abs(rot - game_rot).max(axis=1), np.abs(rot + game_rot).max(axis=1))
    return tracked, dp, dq


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('file')
    ap.add_argument('--mode', default='hold', choices=['hold', 'linear', 'step'])
    args = ap.parse_args(argv[1:])
    rec = ts3rec.read(args.file)
    lib = pkg.game()
    rig_of = {p.obj: rec.rigs[p.rig].key[1] for p in rec.poses if p.rig in rec.rigs}
    rigs: dict[int, rigmod.Rig] = {}
    clips: dict[int, clipmod.Clip | None] = {}
    rows: dict[str, list] = {}
    for node in rec.nodes:
        if node.vtable != trees.VT_CLIP or node.obj not in rig_of or not len(node.local):
            continue
        instance, = struct.unpack_from('<Q', trees.clip_key(node))
        if instance not in clips:
            data = lib.get(pkg.CLIP, instance)
            clips[instance] = clipmod.read(data) if data else None
        clip = clips[instance]
        if clip is None:
            continue
        rig_instance = rig_of[node.obj]
        if rig_instance not in rigs:
            rigs[rig_instance] = rigmod.read(lib.get(pkg.RIG, rig_instance))
        rig = rigs[rig_instance]
        tracked, dp, dq = differences(rig, clip, node, args.mode)
        if not tracked:
            continue
        ip, iq = max(tracked, key=lambda i: dp[i]), max(tracked, key=lambda i: dq[i])
        row = rows.setdefault(clip.name, [0, (0.0, ''), (0.0, ''), []])
        row[0] += 1
        row[1] = max(row[1], (float(dp[ip]), rig.names[ip]))
        row[2] = max(row[2], (float(dq[iq]), rig.names[iq]))
        row[3].append((np.median(dp[tracked]), np.median(dq[tracked])))
    for name, (count, worst_pos, worst_rot, medians) in sorted(rows.items()):
        med = np.median(np.array(medians), axis=0)
        print(f'{name}: {count} evaluations; position worst {worst_pos[0]:.2e} ({worst_pos[1]}) median {med[0]:.1e}; '
              f'quaternion worst {worst_rot[0]:.2e} ({worst_rot[1]}) median {med[1]:.1e}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
