"""Checks that the pose trees the drawing side evaluates (NODE records) are the simulation's trees of the same frame
(TREE records), node by node: type, weight and, for clips, key and time. If they are, the engine can evaluate the
simulation's trees itself and the recorded nodes are no longer an input.

    python tools/treematch.py <file.ts3rec> [mismatches to print]
"""
from __future__ import annotations

import struct
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import blend as blendtool
import trees
import ts3rec
from frameblend import trees_of
from engine import tree


VT_FRAME_BLEND, VT_CACHED = 0xFC21F8, 0xFC2554
# Draw-side classes with no node of their own in the simulation's tree; IK root and inner are one IK type there.
TYPE = dict(trees.NODE_TYPES)
TYPE[0xFC3448] = tree.IK_INNER
TYPE[0xFC3488] = tree.IK_ROOT


def drawn(nodes: list[ts3rec.Node], i: int) -> list[tuple]:
    """(type, weight, clip key, clip time, node) of node i's subtree, depth first."""
    n = nodes[i]
    kind = TYPE.get(n.vtable, n.vtable)
    clip = (trees.clip_key(n), trees.clip_time(n)) if kind == tree.CLIP else (None, None)
    out = [(kind, trees.weight(n), *clip, n)]
    for k in blendtool.children(nodes, i):
        out += drawn(nodes, k)
    return out


# The record's fields, as engine/tree.py reads them: offset in the node object -> struct format.
FIELDS = {
    tree.IK: {0x28: 'B', 0x29: 'B', 0x24: 'f'}, tree.IK_ROOT: {0x28: 'B', 0x29: 'B', 0x24: 'f'},
    tree.IK_INNER: {0x28: 'B', 0x29: 'B', 0x24: 'f'},
    tree.LOOK_AT: {0x30: '3f', 0x40: 'Q', 0x48: 'i'},
    tree.HEADING: {0x38: 'f', 0x3C: 'f', 0x54: 'B', 0x4C: 'I', 0x50: 'I', 0x58: 'I'},
    tree.LEAVING: {0x40: '4f', 0x30: '3f'},
    tree.PET_PASS: {0x30: 'I', 0x34: 'I', 0x28: 'Q', 0x38: 'Q', 0x40: '4B'},
    tree.ROOT_BIND: {0x30: 'I', 0x34: 'I', 0x28: 'Q', 0x38: 'Q'},
    tree.BREATHING: {0x30: 'f', 0x34: 'I'},
}
BOOLS = {(tree.HEADING, 0x54), (tree.PET_PASS, 0x40)}     # the readers keep `byte != 0`


def fields_differ(node: tree.Node, raw: bytes) -> list[int]:
    """The offsets whose value in the simulation's record is not, bit for bit, what the drawn node holds there."""
    bad = []
    for at, fmt in FIELDS.get(node.type, {}).items():
        want = node.body[at]
        want = want if isinstance(want, tuple) else (want,)
        if (node.type, at) in BOOLS:
            want = tuple(int(bool(v)) for v in want)
        packed = struct.pack('<' + fmt, *want)
        if raw[at:at + len(packed)] != packed:
            bad.append(at)
    return bad


def masked(node: tree.Node) -> bool:
    """Whether the pose a node returns carries a mask (tools/blend.py Masks.of, on the simulation's tree)."""
    if node.type == tree.CLIP:
        key2 = node.body.get('key2')
        return bool(key2) and any(key2[8:])        # the record's key: type, group, instance
    if node.type == tree.RESET:
        return True
    return any(masked(child) for child in node.children)


def evaluated(layers: list[tree.Node]) -> list[tree.Node]:
    """The mixer's layers it evaluates: down to the first without a mask (FUN_00554ca0)."""
    for i, layer in enumerate(layers):
        if not masked(layer):
            return layers[:i + 1]
    return layers


def simulated(node: tree.Node) -> list[tuple]:
    # The record keeps a clip's key as type, group, instance; the node object as instance, type, group.
    key = node.body.get('key')
    clip = (key[8:] + key[:8] if key else None, node.body['time']) if node.type == tree.CLIP else (None, None)
    out = [(node.type, node.weight, *clip, node)]
    for child in evaluated(node.children) if node.type == tree.MIXER else node.children:
        out += simulated(child)
    return out


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    show = int(argv[2]) if len(argv) > 2 else 5
    sim: dict[tuple[int, int], tree.Node] = {}
    for t in rec.trees:
        # A record of simulation frame F carries the trees of F - 1 and F (the drawing side's numbering).
        for frame, data in ((t.sim_frame - 1, t.cur), (t.sim_frame, t.prev)):
            root = tree.read(data)
            if root is not None:
                sim[(t.obj, frame)] = root
    frame_of = {(t.obj, t.update): t.sim_frame for t in rec.trees}
    alone: dict[tuple[int, int], list[int]] = {}
    for n in sorted(rec.nodes, key=lambda n: n.enter):
        if n.depth == 0 and n.vtable != VT_FRAME_BLEND:
            alone.setdefault((n.obj, n.update), []).append(n.enter)

    result: Counter = Counter()
    shares: Counter = Counter()
    field_differs: Counter = Counter()
    fields_checked: Counter = Counter()
    interp = {(t.obj, t.update): t.interp for t in rec.trees}

    def want_share(nodes, k):
        return interp[(nodes[0].obj, nodes[0].update)]

    for update, records in trees.by_update(rec).items():
        for nodes in trees_of(records):
            key = (nodes[0].obj, nodes[0].update)
            if key not in frame_of:
                result['no TREE record for the update'] += 1
                continue
            f = frame_of[key]
            if nodes[0].vtable == VT_FRAME_BLEND:
                subtrees = [(f - 1 + j, k) for j, k in enumerate(blendtool.children(nodes, 0))]
            else:
                subtrees = [(f - (len(alone[key]) - 1) + alone[key].index(nodes[0].enter), 0)]
            for frame, k in subtrees:
                if nodes[k].vtable == VT_CACHED:
                    result['cached'] += 1
                    continue
                want = sim.get((nodes[0].obj, frame))
                if want is None:
                    result['frame not recorded'] += 1
                    continue
                a, b = drawn(nodes, k), simulated(want)
                for x, y in zip(a, b):
                    if x[0] == y[0] and y[0] != tree.CLIP:
                        for at in fields_differ(y[4], x[4].raw):
                            field_differs[(y[0], at)] += 1
                        fields_checked[y[0]] += 1
                a = [x[:4] for x in a]
                b = [y[:4] for y in b]
                if k:   # a frame blend's child: its root weight is the frame's share of the blend
                    share = np.float32(want_share(nodes, k))
                    shares[a[0][1] == ((np.float32(1) - share) if k == blendtool.children(nodes, 0)[0] else share)] += 1
                    a[0] = (a[0][0], b[0][1], *a[0][2:])
                if [x[0] for x in a] != [x[0] for x in b]:
                    what = 'types differ'
                elif any(x[1] != y[1] for x, y in zip(a, b)):
                    what = 'weights differ'
                elif any(x[2:] != y[2:] for x, y in zip(a, b)):
                    what = 'clips differ'
                else:
                    what = 'equal'
                result[what] += 1
                if what != 'equal' and result[what] <= show:
                    print(f'update {update} frame {frame}: {what}')
                    for x, y in zip(a, b):
                        if x != y:
                            print(f'   drawn {x[0]:08X} {x[1]} {x[3]}   sim {y[0]:08X} {y[1]} {y[3]}')
                    if len(a) != len(b):
                        print(f'   {len(a)} drawn nodes, {len(b)} in the simulation tree')
    print(f'frame blend shares equal to the interpolation: {shares[True]}, different: {shares[False]}')
    print('node fields checked: ' + ', '.join(f'{t:08X} {n}' for t, n in sorted(fields_checked.items())))
    for (t, at), n in sorted(field_differs.items()):
        print(f'  field differs: type {t:08X} +{at:#x}: {n}')
    for what, count in sorted(result.items()):
        print(f'{what}: {count}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
