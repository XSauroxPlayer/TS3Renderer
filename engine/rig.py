"""Clear rig (0x8EAF13DE): u32 major, u32 minor, u32 bone count, then per bone: float3 position, float4 rotation
(x, y, z, w), float3 scale, u32 name length + name, i32 mirror, i32 parent (-1 root), u32 hash, u32 flags. The rest
pose is local to the parent. Version 4 rigs go on with the skeleton name (u32 length + name) and the IK chains:
i32 count, then per chain i32 bone count + bone indices, 11 info bone indices (-1 unused; the targets a clip
weights, the last one always rootWorld), pole, slotInfo and slotOffset bone indices, and a bone count: how many
bones from the chain's first one the game rebuilds after solving it. A count of 0 (every Sim rig) is replaced on
load, as the game does (FUN_0057b8f0), by the distance from the first bone to the last bone under it.
Layout from TheSimsMedievalGraphics/lib/rig.py (itself from TSMtoTS3/analysis/rig.py).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np


@dataclass
class IkChain:
    bones: list[int]        # three for a limb (upper, lower, end), one for the root
    info: list[int]         # 11 bone indices, -1 unused
    pole: int
    slot_info: int
    slot_offset: int
    span: int               # bones first..first+span-1 are rebuilt after a solve; first+span is the last one under


@dataclass
class Rig:
    names: list[str]
    parents: list[int]
    hashes: list[int]
    pos: np.ndarray     # (n, 3) rest translation, local to the parent
    rot: np.ndarray     # (n, 4) rest rotation x, y, z, w
    scale: np.ndarray   # (n, 3)
    chains: list[IkChain] = field(default_factory=list)
    flags: list[int] = field(default_factory=list)  # per bone, as in the file
    mirrors: list[int] = field(default_factory=list)    # per bone, the bone on the other side (itself in the middle)

    def index(self, name: str) -> int:
        return self.names.index(name)

    def bone_index(self, name: str) -> int:
        """The bone of that name, case ignored, or -1 (the game looks bones up by the hash of the lower-case
        name, Rig::BoneIndexByHash)."""
        if not hasattr(self, '_by_name'):
            self._by_name = {}
            for i, n in enumerate(self.names):
                self._by_name.setdefault(n.lower(), i)
        return self._by_name.get(name.lower(), -1)


GRANNY = bytes.fromhex('b867b0caf86db10f84728c7e5e19001e')     # a Granny 2 file (older pack objects' rigs)


def read(data: bytes) -> Rig:
    if data[:16] == GRANNY:
        raise ValueError('the rig is a Granny 2 file, which is not read')
    major, _minor, n = struct.unpack_from('<III', data, 0)
    o = 12
    names, parents, hashes, flags, mirrors, pos, rot, scale = [], [], [], [], [], [], [], []
    for _ in range(n):
        pos.append(struct.unpack_from('<3f', data, o))
        rot.append(struct.unpack_from('<4f', data, o + 12))
        scale.append(struct.unpack_from('<3f', data, o + 28))
        o += 40
        k = struct.unpack_from('<I', data, o)[0]
        names.append(data[o + 4:o + 4 + k].decode('ascii', 'replace'))
        o += 4 + k
        mirror, parent, h, flag = struct.unpack_from('<iiII', data, o)
        o += 16
        mirrors.append(mirror)
        parents.append(parent)
        hashes.append(h)
        flags.append(flag)
    chains = []
    if major >= 4:
        o += 4 + struct.unpack_from('<I', data, o)[0]
        count = struct.unpack_from('<i', data, o)[0]
        o += 4
        for _ in range(count):
            k = struct.unpack_from('<i', data, o)[0]
            bones = list(struct.unpack_from(f'<{k}i', data, o + 4))
            o += 4 + 4 * k
            rest = struct.unpack_from('<15i', data, o)
            o += 60
            chain = IkChain(bones, list(rest[:11]), *rest[11:])
            if chain.span == 0 and bones:
                under = {bones[0]}
                under.update(i for i in range(bones[0] + 1, n) if parents[i] in under and not under.add(i))
                chain.span = max(under) - bones[0]
            chains.append(chain)
    return Rig(names, parents, hashes, np.array(pos), np.array(rot), np.array(scale), chains, flags, mirrors)
