"""Animation clip (0x6B20C4F3): the keyed curves of each bone, decoded to floats.

Resource header (from s3pi ClipResource.cs via s3py, `SimsModdingKnowledge/topics/clip-format.md`): u32 type id,
u32 linked clip offset (0), u32 clip size, then self-relative u32 offsets to the clip block, IK table, actor name,
events, two u32, a vector offset and 16 bytes. The clip block starts with '_pilC3S_': u32 version, u32 unknown,
f32 frame duration, u16 max frame count, u16 unknown, u32 curve count, u32 indexed float count, then offsets
(from the magic) to the curve table, frame data, clip name and source file name.

Curve (20 bytes): u32 frame data offset (from the magic), u32 track key (FNV32 of the bone name), f32 offset,
f32 scale, u16 key count, u8 format, u8 curve type (1 position, 2 orientation, 3 scale, 7 morph).

Formats, from the game's own decoder (FUN_00585df0, a switch on the format byte):
  0x09-0x0C no keys, every component 0;
  0x0D-0x10 no keys, every component 1;
  0x11      no keys, (0, 0, 0, 1);
  0x03      keys of 10 bytes: u16 frame, u16 flags, three u16 indices in the clip's indexed floats (the start of
            the frame data, as many as the header's indexed float count);
  0x12 0x13 keys of 8 bytes: u16 frame, u16 flags, one u32 with three 10-bit values;
  0x14      keys of 12 bytes: u16 frame, u16 flags, four u16.
Key flags: bits 0-3 the sign of each component; 0x10 all zero; 0x20 the signs alone (+-1); 0x40 (+-0, +-0, +-0,
+-1); 0x80 no blend from the key before into this one. A component is float(raw) * sign * (1/1023 or 1/4095 as a
float32 constant), then scale * v + offset, all in float32. The formats 1, 2 and 4 to 8 have decoders that are not read yet: their curves are listed in Clip.skipped. Format 5 is seen only on morph curves (kind 7: pets' faces, the
petting clip), which move no bone: a clip skipping only those samples to the game's pose bit for bit.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np

MAGIC = b'_pilC3S_'
POSITION, ORIENTATION, SCALE, MORPH = 1, 2, 3, 7
F = np.float32
K10 = np.frombuffer(bytes.fromhex('0820803a'), '<f4')[0]     # 1/1023 as the game holds it (0xFCCB98)
K12 = np.frombuffer(bytes.fromhex('01088039'), '<f4')[0]     # 1/4095 (0xFCCB9C)
ALL_ZERO, SIGNS_ONLY, W_ONLY, NO_BLEND = 0x10, 0x20, 0x40, 0x80
SKIPPED_TRACK = 0x2AF0A8AE                                   # the sampler passes over this track


@dataclass
class Curve:
    kind: int                # POSITION, ORIENTATION, SCALE, MORPH
    frames: np.ndarray       # (k,) frame index of each key
    values: np.ndarray       # (k, 4) float32 decoded values (the fourth is not data but for orientations)
    no_blend: np.ndarray | None = None      # (k,) the key takes no blend from the one before

    def pair(self, frame: int) -> tuple[np.ndarray, np.ndarray]:
        """The values the game samples at a whole frame and at the next one (FUN_005858d0, FUN_00585990): the last
        key at or before the frame (the first key before them all), then the key after it when that falls on the
        next frame and allows the blend, else the same value again."""
        i = max(int(np.searchsorted(self.frames, frame, side='right')) - 1, 0)
        j = i + 1
        if j < len(self.frames) and self.frames[j] <= frame + 1 and not (self.no_blend is not None and self.no_blend[j]):
            return self.values[i], self.values[j]
        return self.values[i], self.values[i]


@dataclass
class Clip:
    name: str
    source: str
    actor: str
    frame_duration: float
    frame_count: int
    tracks: dict[int, dict[int, Curve]] = field(default_factory=dict)   # bone hash -> kind -> curve
    skipped: list[tuple[int, int, int]] = field(default_factory=list)   # (track, kind, format) not decoded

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


def _key(signs: int, raw: tuple[int, ...], k: np.float32) -> list[np.float32]:
    sign = [F(-1) if signs & (1 << j) else F(1) for j in range(4)]
    if signs & ALL_ZERO:
        return [F(0)] * 4
    if signs & SIGNS_ONLY:
        return sign
    if signs & W_ONLY:
        return [sign[0] * F(0), sign[1] * F(0), sign[2] * F(0), sign[3]]
    return [F(v) * sign[j] * k for j, v in enumerate(raw)] + [F(0)] * (4 - len(raw))


EVENTS = b'=CE='
EVENT_MAGIC = 0xC1E4    # the high half of each event's first word
NEEDED = 4              # event flag: the clip is not done before this event (FUN_005801e0)


def last_needed_event(data: bytes) -> F | None:
    """The time of the clip's last needed event, or None without one.

    The resource's event block ('=CE=', u32 version, u32 count, u32 size, u32 4) holds the events one after the
    other, each 4-aligned: u16 type, u16 0xC1E4, u32 id, f32 time, f32 -1, f32 -1, u32 flags, then a name and what
    the type adds. The game keeps time at +0x10 and flags at +0x1C of its event objects: the same fields.
    Only these fields are read; the events are found by their magic. They are not in time order in the resource
    (a_fridge_takeFoodOut: 0.5, 1.13, 2.1, 1.63 needed, ...) but the game fires them in time order: with them in
    resource order its watcher of 4057 would still wait for 2.1."""
    at = _rel(data, 24)
    if not at or data[at:at + 4] != EVENTS:
        return None
    count, size = struct.unpack_from('<2I', data, at + 8)
    events, pos = [], at + 20
    while len(events) < count and pos + 28 <= min(len(data), at + 16 + size):
        kind, magic = struct.unpack_from('<2H', data, pos)
        if magic == EVENT_MAGIC and kind < 0x20:
            time, = struct.unpack_from('<f', data, pos + 8)
            flags, = struct.unpack_from('<I', data, pos + 20)
            events.append((F(time), flags))
            pos += 28
        else:
            pos += 4
    return max((t for t, flags in events if flags & NEEDED), default=None)


def read(data: bytes) -> Clip:
    base = data.index(MAGIC)
    actor_at = _rel(data, 20)
    actor = _zs(data, actor_at) if actor_at else ''
    c = base + 8
    _version, _unk, frame_duration, max_frames, _unk2, n_curves, n_floats = struct.unpack_from('<IIfHHII', data, c)
    curve_at = _abs(data, c + 24, base)
    floats_at = _abs(data, c + 28, base)      # the frame data starts with the indexed floats (format 3)
    indexed = np.frombuffer(data, '<f4', n_floats, floats_at) if n_floats else np.zeros(0, np.float32)
    name = _zs(data, _abs(data, c + 32, base))
    source = _zs(data, _abs(data, c + 36, base))
    clip = Clip(name, source, actor, frame_duration, max_frames)
    for k in range(n_curves):
        at = curve_at + 20 * k
        key_at = _abs(data, at, base)
        track, offset, scale, n_keys, fmt, kind = struct.unpack_from('<IffHBB', data, at + 4)
        frames, flags = [0], [0]
        if 0x09 <= fmt <= 0x0C:
            values = [[F(0)] * 4]
        elif 0x0D <= fmt <= 0x10:
            values = [[F(1)] * 4]
        elif fmt == 0x11:
            values = [[F(0), F(0), F(0), F(1)]]
        elif fmt == 0x03 and n_keys:
            # Keys of 10 bytes: u16 frame, u16 flags, three u16 indices in the clip's indexed floats
            # (FUN_00585450 / FUN_00584ab0); the signs and the flags 0x10, 0x20, 0x40 as in the other formats.
            frames, flags, values = [], [], []
            for i in range(n_keys):
                frame, signs, *index = struct.unpack_from('<5H', data, key_at + 10 * i)
                if signs & (ALL_ZERO | SIGNS_ONLY | W_ONLY):
                    values.append(_key(signs, (), F(0)))
                else:
                    values.append([indexed[j] * (F(-1) if signs & (1 << c) else F(1)) for c, j in enumerate(index)]
                                  + [F(0)])
                frames.append(frame)
                flags.append(signs)
        elif fmt in (0x12, 0x13, 0x14) and n_keys:
            frames, flags, values = [], [], []
            for i in range(n_keys):
                if fmt == 0x14:
                    frame, signs, *raw = struct.unpack_from('<6H', data, key_at + 12 * i)
                    values.append(_key(signs, tuple(raw), K12))
                else:
                    frame, signs, word = struct.unpack_from('<HHI', data, key_at + 8 * i)
                    values.append(_key(signs, (word & 0x3FF, (word >> 10) & 0x3FF, (word >> 20) & 0x3FF), K10))
                frames.append(frame)
                flags.append(signs)
        else:
            clip.skipped.append((track, kind, fmt))
            continue
        decoded = (F(scale) * np.array(values, np.float32) + F(offset)).astype(np.float32)
        clip.tracks.setdefault(track, {})[kind] = Curve(kind, np.array(frames, np.int32), decoded,
                                                        (np.array(flags) & NO_BLEND) != 0)
    return clip


def ik_table(data: bytes) -> list[list[tuple[int, str, str]]]:
    """The clip's IK slot table (ClipIKInfo, at the header's second offset): per rig IK chain, its targets as
    (index N, actor name, slot name), the slot a bone of that actor's rig. Each block is u32 count, then u32
    offsets from after the count; a chain block starts with 0x7E7E7E7E, a target is u32 N and two 512-byte
    zero-terminated names."""
    at = _rel(data, 16)
    if not at:
        return []
    count = struct.unpack_from('<i', data, at)[0]
    chains = []
    for c in range(count):
        chain = at + 4 + struct.unpack_from('<I', data, at + 4 + 4 * c)[0]
        n = struct.unpack_from('<i', data, chain + 4)[0]
        targets = []
        for k in range(n):
            t = chain + 8 + struct.unpack_from('<I', data, chain + 8 + 4 * k)[0]
            name = lambda o: data[o:data.index(b'\0', o)].decode('ascii', 'replace')
            targets.append((struct.unpack_from('<i', data, t)[0], name(t + 4), name(t + 4 + 512)))
        chains.append(targets)
    return chains
