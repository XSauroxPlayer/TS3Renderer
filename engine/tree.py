"""The pose tree the simulation thread writes for an object at every simulation frame (TS3W.exe 1.67), as the
drawing side reads it back (FUN_0054c3e0 and each node class's reader, vtable slot 8). docs/albero-pose.md.

A record is `u32 size` (of what follows), `u32 flags` and, when flags bit 0 is set, a tree. A node is `u32 type, f32 weight`, the body
of its type, `u32 children` and the children. A mixer keeps its layers in its body, each `u32 priority` and a node."""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

IK, IK_ROOT, IK_INNER = 0xF3F23A79, 0x7419E37C, 0x5419E34E
LOOK_AT, ADDITIVE, MIXER, HEADING = 0x87EB0331, 0xF40282A6, 0x93DFFDC3, 0x073BB514
BLEND, CLIP, LEAVING, RESET = 0xD3DFC020, 0x53DEEC77, 0x06B264EA, 0x33E02B1D
PET_PASS, ROOT_BIND, BREATHING = 0x0B1DC7DC, 0x0BFF764E, 0x0BB6D0A5     # pets only
HAS_TREE = 1
KEY, MASK_KEY, MIRRORED = 1, 2, 4               # bits of a clip node's first byte


@dataclass
class Node:
    type: int
    weight: float
    body: dict = field(default_factory=dict)    # the fields of the type, named by their offset in the game's node
    children: list[Node] = field(default_factory=list)
    priorities: list[int] = field(default_factory=list)     # mixer: one per child

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


class _Stream:
    def __init__(self, data: bytes, at: int = 0):
        self.data, self.at = data, at

    def take(self, fmt: str):
        values = struct.unpack_from('<' + fmt, self.data, self.at)
        self.at += struct.calcsize('<' + fmt)
        return values[0] if len(values) == 1 else values

    def raw(self, n: int) -> bytes:
        self.at += n
        if self.at > len(self.data):
            raise ValueError('pose tree record cut short')
        return self.data[self.at - n:self.at]


def _clip(s: _Stream) -> dict:
    flags = s.take('B')
    body = {'flags': flags, 'key': s.raw(16) if flags & KEY else None, 'key2': s.raw(16) if flags & MASK_KEY else None,
            'time': s.take('f'), 'step': s.take('f')}
    body['ik'] = [[s.take('QII') for _ in range(s.take('B') + 1)] for _ in range(s.take('B') + 1)]
    return body


BODIES = {
    IK: lambda s: {0x28: s.take('B'), 0x29: s.take('B'), 0x24: s.take('f')},
    LOOK_AT: lambda s: {0x30: s.take('3f'), 0x40: s.take('Q'), 0x48: s.take('i')},
    HEADING: lambda s: {0x38: s.take('f'), 0x3C: s.take('f'), 0x54: s.take('B'), 0x4C: s.take('I'),
                        0x50: s.take('I'), 0x58: s.take('I')},
    LEAVING: lambda s: {0x40: s.take('4f'), 0x30: s.take('3f')},
    CLIP: _clip,
    ADDITIVE: lambda s: {}, BLEND: lambda s: {}, RESET: lambda s: {},
    # FUN_005620d0, FUN_005658b0, FUN_00565560 (vtable slot 8 of FC2848, FC29A8, FC2950)
    PET_PASS: lambda s: {0x30: s.take('I'), 0x34: s.take('I'), 0x28: s.take('Q'), 0x38: s.take('Q'),
                         0x40: s.take('4B')},
    ROOT_BIND: lambda s: {0x30: s.take('I'), 0x34: s.take('I'), 0x28: s.take('Q'), 0x38: s.take('Q')},
    BREATHING: lambda s: {0x30: s.take('f'), 0x34: s.take('I')},
}
BODIES[IK_ROOT] = BODIES[IK_INNER] = BODIES[IK]


def _node(s: _Stream) -> Node:
    kind, weight = s.take('If')
    node = Node(kind, weight)
    if kind == MIXER:
        for _ in range(s.take('I')):
            node.priorities.append(s.take('I'))
            node.children.append(_node(s))
    elif kind in BODIES:
        node.body = BODIES[kind](s)
    else:
        raise NotImplementedError(f'pose tree node type {kind:08X}')
    extra = [_node(s) for _ in range(s.take('I'))]
    if extra and node.children:
        raise NotImplementedError('a mixer with children outside its layers')
    node.children += extra
    return node


def read(record: bytes) -> Node | None:
    """The tree of one object's record of a simulation frame, None when the record carries no tree."""
    if len(record) < 8:
        return None
    s = _Stream(record)
    size, flags = s.take('II')
    if not flags & HAS_TREE:
        return None
    root = _node(s)
    if s.at != size + 4:
        raise ValueError(f'pose tree ends at {s.at}, record of {size + 4} bytes')
    return root
