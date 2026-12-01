"""Prints the pose tree of traced updates in a version 3 .ts3rec file (TREE and NODE chunks).

    python tools/trees.py <file.ts3rec> [first update] [count]

One line per node evaluation, in entry order, indented by depth: node class, weight, and for clip nodes the clip key
and time. The node classes are those of TS3W.exe 1.67 (docs/albero-pose.md).
"""
from __future__ import annotations

import struct
import sys
from collections import defaultdict

import ts3rec

# vtable -> type id (vt[0] returns it). Names only where the class is understood.
NODE_TYPES = {
    0xFC210C: 0x13EA6F90, 0xFC2174: 0xF40282A6, 0xFC21A0: 0x33E02B1D, 0xFC21CC: 0xD3DFC020, 0xFC21F8: 0xD4E4CCF8,
    0xFC224C: 0x53DEEC77, 0xFC22B0: 0x9419C8AB, 0xFC2330: 0xF3F23A79, 0xFC238C: 0x93DFFDC3, 0xFC23EC: 0x87EB0331,
    0xFC247C: 0x060D998E, 0xFC24A8: 0x065F6BC2, 0xFC2554: 0xB3F291F8, 0xFC25D8: 0x06662B00, 0xFC2604: 0x06B264EA,
    0xFC2678: 0x073BB514, 0xFC2848: 0x0B1DC7DC, 0xFC2950: 0x0BB6D0A5, 0xFC29A8: 0x0BFF764E,
}
# Two subclasses of the IK node share its evaluate and are told apart by vtable only: 0xFC3488 is the root of a
# sim frame's tree, 0xFC3448 sits under the look-at node.
NODE_NAMES = {0x53DEEC77: 'Clip', 0xF3F23A79: 'IK', 0x93DFFDC3: 'Mixer', 0xF40282A6: 'Additive',
              0x87EB0331: 'LookAt', 0xD4E4CCF8: 'Frames', 0xB3F291F8: 'Cached', 0xFC3488: 'IK:root',
              0xFC3448: 'IK:inner'}
VT_CLIP = 0xFC224C
NODE_WEIGHT = 0x1C
CLIP_KEY, CLIP_KEY2, CLIP_TIME, CLIP_STEP, CLIP_FLAGS = 0x398, 0x3A8, 0x3C0, 0x3C4, 0x3C8


def weight(node: ts3rec.Node) -> float:
    return struct.unpack_from('<f', node.raw, NODE_WEIGHT)[0]


def clip_time(node: ts3rec.Node) -> float:
    return struct.unpack_from('<f', node.raw, CLIP_TIME)[0]


def clip_key(node: ts3rec.Node, at: int = CLIP_KEY) -> bytes:
    return node.raw[at:at + 16]


def describe(node: ts3rec.Node) -> str:
    type_id = NODE_TYPES.get(node.vtable, node.vtable)
    text = f'{NODE_NAMES.get(type_id, f"{type_id:08X}"):8s} w={weight(node):.6f}'
    if node.vtable == VT_CLIP:
        step, = struct.unpack_from('<f', node.raw, CLIP_STEP)
        text += (f' key={clip_key(node).hex()} key2={clip_key(node, CLIP_KEY2).hex()} t={clip_time(node):.6f} '
                 f'step={step:.6f} flags={node.raw[CLIP_FLAGS]:02X}{node.raw[CLIP_FLAGS + 1]:02X}')
    return text


def by_update(rec: ts3rec.Recording) -> dict[int, list[ts3rec.Node]]:
    """Nodes of each traced update, in entry order (parents before children)."""
    out: dict[int, list[ts3rec.Node]] = defaultdict(list)
    for n in rec.nodes:
        out[n.update].append(n)
    for nodes in out.values():
        nodes.sort(key=lambda n: n.enter)
    return out


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    first = int(argv[2]) if len(argv) > 2 else 0
    count = int(argv[3]) if len(argv) > 3 else 3
    nodes = by_update(rec)
    for tree in rec.trees:
        if not first <= tree.update < first + count:
            continue
        print(f'update {tree.update}: frame {tree.sim_frame} interp {tree.interp:.6f} obj 0x{tree.obj:08X} '
              f'cur {len(tree.cur)} B prev {len(tree.prev)} B')
        for n in nodes.get(tree.update, []):
            print(f'  {"  " * n.depth}{describe(n)}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
