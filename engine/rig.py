"""Clear rig (0x8EAF13DE): u32 major, u32 minor, u32 bone count, then per bone: float3 position, float4 rotation
(x, y, z, w), float3 scale, u32 name length + name, i32 mirror, i32 parent (-1 root), u32 hash, u32 flags. The rest
pose is local to the parent. Version 4 rigs go on with the skeleton name and IK chains, not read here.
Layout from TheSimsMedievalGraphics/lib/rig.py (itself from TSMtoTS3/analysis/rig.py).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np


@dataclass
class Rig:
    names: list[str]
    parents: list[int]
    hashes: list[int]
    pos: np.ndarray     # (n, 3) rest translation, local to the parent
    rot: np.ndarray     # (n, 4) rest rotation x, y, z, w
    scale: np.ndarray   # (n, 3)

    def index(self, name: str) -> int:
        return self.names.index(name)


def read(data: bytes) -> Rig:
    _major, _minor, n = struct.unpack_from('<III', data, 0)
    o = 12
    names, parents, hashes, pos, rot, scale = [], [], [], [], [], []
    for _ in range(n):
        pos.append(struct.unpack_from('<3f', data, o))
        rot.append(struct.unpack_from('<4f', data, o + 12))
        scale.append(struct.unpack_from('<3f', data, o + 28))
        o += 40
        k = struct.unpack_from('<I', data, o)[0]
        names.append(data[o + 4:o + 4 + k].decode('ascii', 'replace'))
        o += 4 + k
        _mirror, parent, h, _flags = struct.unpack_from('<iiII', data, o)
        o += 16
        parents.append(parent)
        hashes.append(h)
    return Rig(names, parents, hashes, np.array(pos), np.array(rot), np.array(scale))
