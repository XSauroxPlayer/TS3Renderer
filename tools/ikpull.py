"""How far the game's IK moved a Sim from its clips' pose, per traced update of a recording: the "deformed" Sim of
an object clip whose hands, feet or root are pulled to targets the clip did not put them at (an object or a Sim
placed elsewhere than the clip was made for, a converted clip's targets).

    python tools/ikpull.py <file.ts3rec> [--min 5] [--json out.json] [--names <mod package> ...]

Each traced update's pose tree holds two IK nodes (docs/albero-pose.md): IK:inner under the look-at node and IK:root
at the top. For each, the pose its child handed it and the pose it returned are both recorded (Node.local); the
bones' model-space frames are computed from those local poses and compared; the larger move of the two nodes
counts. Two measures, in cm, per clip playing at the time (the clip nodes' keys, named with --names):
- body: how far the pelvis moved. EA's own seats and beds slide the whole body into place this way (rootWorld: 54 to
  58 cm on a sofa, about a metre on a bed): no defect by itself;
- each hand and foot in the pelvis' frame: the limb bent to reach a target, the "deformed" Sim. EA's seats and beds
  stay under 9 cm but for a hand on the bed's edge (15).
A clip is flagged (<--) when a limb moved more than --min, with the span of time it lasted.

A pull is what IK mended, not a defect by itself: a converted clip's hands go to the object's slots at runtime
(TS2's slot IK), and where the retargeted arm misses the lever the IK closes the gap. The Counterfeiting Machine's
crank: both hands pulled 18 cm for the whole loop, and in game they hold the crank, the body undeformed
(2026-12-19). Look at the flagged clips in game; a Sim standing elsewhere than its clip's route (rec2npz, the
recording's obj marks) is what makes the pull grow into a deformed body.

A pull that grows while a clip blends in and drops to 0 in one tick when the blend ends is the other kind: the clip
has no IK channels of its own (clipcheck's finding, ikfix's fix), so the outgoing idle's IK holds the feet, root and
hands where the idle had them at full strength, then lets go, and the limbs jump. The Castaway mod's converted clips
(2026-12-19): 50 to 150 cm jumps in game; the same clips through modfix: 1 to 8 cm.

The look-at's own turn of the head is not counted (its node sits between the two IK nodes, not inside either).
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import trees  # noqa: E402
import ts3rec  # noqa: E402

IK_TYPES = {'IK:root', 'IK:inner'}
LIMB_ENDS = ('b__L_Hand__', 'b__R_Hand__', 'b__L_Foot__', 'b__R_Foot__')
PELVIS = 'b__Pelvis__'


def kind(node: ts3rec.Node) -> str:
    type_id = trees.NODE_TYPES.get(node.vtable, node.vtable)
    if node.vtable in (0xFC3488, 0xFC3448):
        return trees.NODE_NAMES[node.vtable]
    return trees.NODE_NAMES.get(type_id, f'{type_id:08X}')


def quat_matrix(q: np.ndarray) -> np.ndarray:
    """(n, 4) xyzw -> (n, 3, 3), row-vector convention (v @ m)."""
    x, y, z, w = q[:, 0], q[:, 1], q[:, 2], q[:, 3]
    m = np.empty((len(q), 3, 3))
    m[:, 0, 0] = 1 - 2 * (y * y + z * z); m[:, 0, 1] = 2 * (x * y + z * w); m[:, 0, 2] = 2 * (x * z - y * w)
    m[:, 1, 0] = 2 * (x * y - z * w); m[:, 1, 1] = 1 - 2 * (x * x + z * z); m[:, 1, 2] = 2 * (y * z + x * w)
    m[:, 2, 0] = 2 * (x * z + y * w); m[:, 2, 1] = 2 * (y * z - x * w); m[:, 2, 2] = 1 - 2 * (x * x + y * y)
    return m


def frames(local: np.ndarray, parents: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """Model-space bone positions (n, 3) and rotations (n, 3, 3) from a local pose (position, pad, quaternion xyzw,
    scale per bone; parents before children). Scale is left out: the game's Sim bones keep 1."""
    rot = quat_matrix(local[:, 4:8].astype(np.float64))
    pos = local[:, 0:3].astype(np.float64)
    wr = np.empty_like(rot)
    wp = np.empty_like(pos)
    for i, p in enumerate(parents):
        if p < 0:
            wr[i], wp[i] = rot[i], pos[i]
        else:
            wr[i] = rot[i] @ wr[p]
            wp[i] = pos[i] @ wr[p] + wp[p]
    return wp, wr


def positions(local: np.ndarray, parents: list[int]) -> np.ndarray:
    return frames(local, parents)[0]


def moves(before: tuple, after: tuple, ends: list[int], pelvis: int) -> np.ndarray:
    """cm: the pelvis' move, then each end bone's move in the pelvis' frame."""
    (bp, br), (ap, ar) = before, after
    out = [np.linalg.norm(ap[pelvis] - bp[pelvis])]
    for j in ends:
        out.append(np.linalg.norm((ap[j] - ap[pelvis]) @ ar[pelvis].T - (bp[j] - bp[pelvis]) @ br[pelvis].T))
    return np.array(out) * 100


def children(nodes: list[ts3rec.Node], i: int) -> list[int]:
    d = nodes[i].depth
    out = []
    for j in range(i + 1, len(nodes)):
        if nodes[j].depth <= d:
            break
        if nodes[j].depth == d + 1:
            out.append(j)
    return out


def clip_names(packages: list[str]) -> dict[bytes, str]:
    """{clip instance (8 bytes LE): name} from the Sim clips of mod packages' ts2clips manifests."""
    import re
    from engine import pkg
    out = {}
    for path in packages:
        for e in pkg.read_index(path):
            if e.type == 0x0333406C:
                text = pkg.read(e).decode('utf-8', 'replace')
                for m in re.finditer(r'<simclip name="([^"]+)" instance="([0-9A-Fa-f]{16})"', text):
                    out[struct.pack('<Q', int(m.group(2), 16))] = m.group(1)
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('rec')
    ap.add_argument('--min', type=float, default=5.0, help='cm under which a move is not reported')
    ap.add_argument('--json')
    ap.add_argument('--names', nargs='*', default=[], help='mod packages whose manifests name their Sim clips')
    args = ap.parse_args(argv)
    names = clip_names(args.names)
    rec = ts3rec.read(args.rec)
    rig_of = {}
    for p in rec.poses:
        rig_of.setdefault(p.obj, p.rig)
    by_update = trees.by_update(rec)
    freq = rec.qpc_frequency or 1
    t0 = min((n.qpc for n in rec.nodes), default=0)
    # per object: per clip name: per bone: [max cm, seconds above min, first t, last t]
    report: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: [0.0, 0, None, None])))
    for update, nodes in sorted(by_update.items()):
        obj = nodes[0].obj
        rig = rec.rigs.get(rig_of.get(obj))
        if rig is None or not rig.names:
            continue
        parents = rig.parents
        index = {n: i for i, n in enumerate(rig.names)}
        ends = [(b, index[b]) for b in LIMB_ENDS if b in index]
        if not ends or PELVIS not in index:
            continue
        columns = ['body'] + [b[3:-2] for b, _j in ends]
        playing = [names.get(trees.clip_key(n)[:8], struct.unpack_from('<Q', trees.clip_key(n))[0].__format__('016X'))
                   for n in nodes if n.vtable == trees.VT_CLIP and trees.weight(n) > 0.01]
        moved = np.zeros(len(ends) + 1)
        for i, n in enumerate(nodes):
            if kind(n) not in IK_TYPES:
                continue
            kids = children(nodes, i)
            if len(kids) != 1 or nodes[kids[0]].local.shape != n.local.shape:
                continue
            # the larger of the two nodes' moves, not their sum: IK:root can take back what IK:inner did
            moved = np.maximum(moved, moves(frames(nodes[kids[0]].local, parents), frames(n.local, parents),
                                            [j for _b, j in ends], index[PELVIS]))
        t = (nodes[0].qpc - t0) / freq
        for name in set(playing) or {'(none)'}:
            for column, cm in zip(columns, moved):
                r = report[obj][name][column]
                r[0] = max(r[0], float(cm))
                if cm >= args.min and column != 'body':
                    r[1] += 1
                    r[2] = t if r[2] is None else r[2]
                    r[3] = t
    out = {}
    for obj, clips in report.items():
        out[f'{obj:X}'] = {}
        for name, bones in sorted(clips.items()):
            worst = max(v[0] for b, v in bones.items() if b != 'body')
            out[f'{obj:X}'][name] = {b: {'max_cm': round(v[0], 1), 'updates_over': v[1],
                                         'from_s': None if v[2] is None else round(v[2], 2),
                                         'to_s': None if v[3] is None else round(v[3], 2)} for b, v in bones.items()}
            flag = '  <--' if worst >= args.min else ''
            short = ' '.join(f'{b}={v[0]:.1f}' for b, v in bones.items())
            print(f'{obj:X} {name[:60]:60s} {short}{flag}')
    if args.json:
        Path(args.json).write_text(json.dumps(out, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
