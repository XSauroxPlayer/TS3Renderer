"""Prints what the simulation thread asked for at each simulation frame of a .ts3rec file: the layers of every
mixer with their clips, times and weights, read from the serialized pose trees (engine/tree.py).

    python tools/timeline.py <file.ts3rec> [first simulation frame] [count]

One block per object and simulation frame. This is what the state machine side of the engine has to produce."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ts3rec
from engine import clip as clipmod
from engine import pkg, tree

NAMES = {tree.IK: 'IK', tree.IK_ROOT: 'IK:root', tree.IK_INNER: 'IK:inner', tree.LOOK_AT: 'LookAt',
         tree.ADDITIVE: 'Additive', tree.MIXER: 'Mixer', tree.HEADING: 'Heading', tree.BLEND: 'Blend',
         tree.CLIP: 'Clip', tree.LEAVING: 'Leaving', tree.RESET: 'Reset'}


def frames(rec: ts3rec.Recording) -> dict[tuple[int, int], tree.Node | None]:
    """(object, simulation frame) -> tree. An update's `cur` record is its simulation frame, `prev` the next one."""
    out: dict[tuple[int, int], tree.Node | None] = {}
    for t in rec.trees:
        for frame, record in ((t.sim_frame, t.cur), (t.sim_frame + 1, t.prev)):
            if record and (t.obj, frame) not in out:
                out[t.obj, frame] = tree.read(record)
    return dict(sorted(out.items()))


class Namer:
    def __init__(self):
        self.lib, self.names = pkg.game(), {}

    def __call__(self, key: bytes | None) -> str:
        if key is None:
            return '-'
        if key not in self.names:
            kind, _, instance = struct.unpack('<IIQ', key)
            data = self.lib.get(kind, instance) if kind == pkg.CLIP else None
            self.names[key] = clipmod.read(data).name if data else f'{kind:08X}:{instance:016X}'
        return self.names[key]


def describe(node: tree.Node, name: Namer) -> str:
    text = f'{NAMES.get(node.type, f"{node.type:08X}")} w={node.weight:.6f}'
    b = node.body
    if node.type == tree.CLIP:
        text += f' {name(b["key"])} t={b["time"]:.6f} step={b["step"]:.6f} flags={b["flags"]:02X}'
        if b['key2']:
            text += f' mask={name(b["key2"])}'
        text += ' ik=' + '/'.join(','.join(f'{obj:X}.{x}.{y}' if obj else '0' for obj, x, y in chain)
                                  for chain in b['ik'])
    else:
        text += ''.join(f' +{at:X}={value}' for at, value in b.items())
    return text


def show(node: tree.Node, name: Namer, depth: int = 0, priority: int | None = None) -> None:
    print('  ' * depth + (f'[{priority}] ' if priority is not None else '') + describe(node, name))
    for i, child in enumerate(node.children):
        show(child, name, depth + 1, node.priorities[i] if node.priorities else None)


def main(argv: list[str]) -> int:
    rec = ts3rec.read(argv[1])
    first = int(argv[2]) if len(argv) > 2 else None
    count = int(argv[3]) if len(argv) > 3 else None
    name, shown = Namer(), 0
    for (obj, frame), root in frames(rec).items():
        if first is not None and frame < first or count is not None and shown >= count:
            continue
        shown += 1
        print(f'object {obj:08X} simulation frame {frame}')
        if root is None:
            print('  no tree')
        else:
            show(root, name, 1)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
