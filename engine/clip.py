"""Animation clip (0x6B20C4F3): the keyed curves of each bone, decoded to floats.

Resource header (from s3pi ClipResource.cs via s3py, `SimsModdingKnowledge/topics/clip-format.md`): u32 type id,
u32 linked clip offset (0), u32 clip size, then self-relative u32 offsets to the clip block, IK table, actor name,
events, two u32, a vector offset and 16 bytes. The clip block starts with '_pilC3S_': u32 version, u32 unknown,
f32 frame duration, u16 max frame count, u16 unknown, u32 curve count, u32 indexed float count, then offsets
(from the magic) to the curve table, frame data, clip name and source file name.

Curve (20 bytes): u32 frame data offset (from the magic), u32 track key (FNV32 of the bone name), f32 offset,
f32 scale, u16 key count, u8 flags (bits 0-2 data type, bit 3 static), u8 curve type (1 position, 2 orientation,
7 morph). Key: u16 frame index, u16 flags (low 4 bits: sign of each value), then by data type:
  2 vector3 packed: one u32, three 10-bit values;
  3 vector3 indexed: three u16 indices into the float table;
  4 vector4 packed: four u16, 12 bits each;
  5 scalar: one u16, 16 bits.
Each value is v / (2^bits - 1) (or the indexed float), negated by its sign bit, then v * scale + offset.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np

MAGIC = b'_pilC3S_'
POSITION, ORIENTATION, MORPH = 1, 2, 7
_LAYOUT = {2: (3, 1, 10), 3: (3, 0, 0), 4: (4, 4, 12), 5: (1, 1, 16)}   # floats, packed words, bits


@dataclass
class Curve:
    kind: int                # POSITION, ORIENTATION, MORPH
    frames: np.ndarray       # (k,) frame index of each key
    values: np.ndarray       # (k, n) decoded values


@dataclass
class Clip:
    name: str
    source: str
    actor: str
    frame_duration: float
    frame_count: int
    tracks: dict[int, dict[int, Curve]] = field(default_factory=dict)   # bone hash -> kind -> curve

    @property
    def duration(self) -> float:
        return (self.frame_count - 1) * self.frame_duration


def _rel(data: bytes, at: int) -> int | None:
    v = struct.unpack_from('<I', data, at)[0]
    return at + v if v else None


def _abs(data: bytes, at: int, base: int) -> int:
    return base + struct.unpack_from('<I', data, at)[0]


def _zs(data: bytes, at: int) -> str:
    return data[at:data.index(b'\0', at)].decode('ascii', 'replace')


def read(data: bytes) -> Clip:
    base = data.index(MAGIC)
    actor_at = _rel(data, 20)
    actor = _zs(data, actor_at) if actor_at else ''
    c = base + 8
    _version, _unk, frame_duration, max_frames, _unk2, n_curves, n_floats = struct.unpack_from('<IIfHHII', data, c)
    curve_at = _abs(data, c + 24, base)
    frame_at = _abs(data, c + 28, base)
    name = _zs(data, _abs(data, c + 32, base))
    source = _zs(data, _abs(data, c + 36, base))
    floats = np.frombuffer(data, '<f4', n_floats, frame_at)
    clip = Clip(name, source, actor, frame_duration, max_frames)
    for k in range(n_curves):
        at = curve_at + 20 * k
        key_at = _abs(data, at, base)
        track, offset, scale, n_keys, flags, kind = struct.unpack_from('<IffHBB', data, at + 4)
        if not n_keys:
            continue
        if flags & 7 not in _LAYOUT:
            raise ValueError(f'{name}: curve {k} has unknown data type {flags & 7}')
        n_floats_key, n_words, bits = _LAYOUT[flags & 7]
        frames = np.empty(n_keys, np.int32)
        values = np.empty((n_keys, n_floats_key))
        p = key_at
        for i in range(n_keys):
            frames[i], signs = struct.unpack_from('<HH', data, p)
            p += 4
            if flags & 7 == 3:
                idx = struct.unpack_from('<3H', data, p)
                p += 6
                v = [floats[j] for j in idx]
            elif flags & 7 == 2:
                w = struct.unpack_from('<I', data, p)[0]
                p += 4
                v = [((w >> (10 * j)) & 0x3FF) / 1023.0 for j in range(3)]
            else:
                words = struct.unpack_from('<%dH' % n_words, data, p)
                p += 2 * n_words
                m = (1 << bits) - 1
                v = [(wd & m) / m for wd in words]
            values[i] = [(-x if signs & (1 << j) else x) * scale + offset for j, x in enumerate(v)]
        clip.tracks.setdefault(track, {})[kind] = Curve(kind, frames, values)
    return clip
