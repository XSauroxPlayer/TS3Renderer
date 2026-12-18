"""Writes curves and an IK table into an animation clip (0x6B20C4F3), the inverse of engine/clip.py for what a fix
adds; every other byte of the clip is kept.

Layout of the resource, as the game's and the converters' clips have it: a 56-byte header (u32 type id, u32 linked
clip offset, u32 clip block size, then self-relative u32 offsets to the clip block, IK table, actor name, events,
two u32, the offset of the closing 16 bytes, 16 bytes), the clip block ('_pilC3S_': 40 bytes of header, the curve
table at 48, the clip and source names, the frame data), '~' up to four bytes, the IK table, the actor name and
everything after it. A clip some tool rewrote with a new curve table after its frame data (and the old one left at 48)
is laid out that way too.

The block is rebuilt: the curve table grows by the curves added (the frame data and names move down by as much,
so every key offset moves too), the keys of the new curves go after the old frame data, and a curve that replaces
one already there takes its table entry (its old keys stay, unused). Positions are written in format 0x12 (three
10-bit values a key), orientations in 0x14 (four 12-bit values), one key a frame, with the curve's offset and scale
chosen so that its values span the encodable range.
"""
from __future__ import annotations

import struct

import numpy as np

from . import clip as cm

HEADER = 56
PAD = b'~'
NAME = 512


def _quantize(values: np.ndarray, bits: int, width: int) -> tuple[float, float, list]:
    """(offset, scale, keys) of a curve: per key its sign flags and raw magnitudes."""
    top = (1 << bits) - 1
    v = values[:, :width].astype(np.float64)
    lo, hi = float(v.min()), float(v.max())
    offset = np.float32((hi + lo) / 2)
    scale = np.float32(max((hi - lo) / 2, 1e-6))
    x = (v - float(offset)) / float(scale)
    raw = np.clip(np.rint(np.abs(x) * top), 0, top).astype(np.int64)
    signs = (x < 0).astype(np.int64) @ (1 << np.arange(width))
    return float(offset), float(scale), list(zip(signs.tolist(), raw.tolist()))


def encode(kind: int, curve: np.ndarray | cm.Curve) -> tuple[int, float, float, int, bytes]:
    """(format, offset, scale, key count, key bytes) of a curve: values (4 floats) one a frame from frame 0, or a
    Curve (its key frames and no-blend flags kept)."""
    if isinstance(curve, cm.Curve):
        values, frames = np.asarray(curve.values, np.float32), [int(f) for f in curve.frames]
        held = [bool(b) for b in curve.no_blend] if curve.no_blend is not None else [False] * len(frames)
    else:
        values = np.asarray(curve, np.float32)
        frames, held = list(range(len(values))), [False] * len(values)
    flag = [cm.NO_BLEND if h else 0 for h in held]
    if kind == cm.ORIENTATION:
        offset, scale, keys = _quantize(values, 12, 4)
        data = b''.join(struct.pack('<6H', f, s | b, *r) for f, b, (s, r) in zip(frames, flag, keys))
        return 0x14, offset, scale, len(keys), data
    offset, scale, keys = _quantize(values, 10, 3)
    data = b''.join(struct.pack('<HHI', f, s | b, r[0] | r[1] << 10 | r[2] << 20)
                    for f, b, (s, r) in zip(frames, flag, keys))
    return 0x12, offset, scale, len(keys), data


def ik_section(table: list[list[tuple[int, str, str]]]) -> bytes:
    """The IK table: u32 chain count, u32 offsets (from byte 4); a chain is '~~~~', u32 target count, u32 offsets
    (from that array), the targets: u32 index, the actor and the bone, each 512 bytes, zero-ended, '#' after."""
    def text(s: str) -> bytes:
        return (s.encode('ascii') + b'\0').ljust(NAME, b'#')
    n = len(table)
    body, offsets = b'', []
    for targets in table:
        offsets.append(4 * n + len(body))
        heads, entries = b'', b''
        for index, actor, bone in targets:
            heads += struct.pack('<I', 4 * len(targets) + len(entries))
            entries += struct.pack('<I', index) + text(actor) + text(bone)
        body += b'~~~~' + struct.pack('<I', len(targets)) + heads + entries
    return struct.pack('<I', n) + struct.pack(f'<{n}I', *offsets) + body


def write(data: bytes, curves: dict[tuple[int, int], np.ndarray | cm.Curve],
          table: list[list[tuple[int, str, str]]], frames: int | None = None) -> bytes:
    """The clip with `curves` ({(track hash, kind): values (frames, 4) or a Curve}) added or replacing the curve of the same
    track and kind, and `table` as its IK table; `frames`, when given, its new frame count (the keys past it stay,
    never sampled)."""
    base = data.index(cm.MAGIC)
    size = struct.unpack_from('<I', data, 8)[0]
    block = data[base:base + size]
    c = 8
    n_old = struct.unpack_from("<I", block, c + 16)[0]
    curve_at, frames_at, name_at, source_at = struct.unpack_from('<4I', block, c + 24)
    entries = [list(struct.unpack_from('<IIffHBB', block, curve_at + 20 * k)) for k in range(n_old)]
    if curve_at == 48 and name_at == 48 + 20 * n_old and name_at <= source_at <= frames_at:
        tail = block[frames_at:]                   # the old frame data, kept whole
    elif (name_at <= source_at <= frames_at <= curve_at and curve_at + 20 * n_old == len(block)
          and all(frames_at <= e[0] < curve_at or e[0] == curve_at and e[4] == 0 for e in entries)):
        # a clip some tool rewrote by putting a new curve table after the frame data (TS3BustTheDust's, an unused
        # older table at 48): the frame data up to it is kept, the block laid out as above
        tail = block[frames_at:curve_at]
    else:
        raise ValueError('clip block in an unknown layout')
    where = {(e[1], e[6]): k for k, e in enumerate(entries)}
    added = [key for key in curves if key not in where]
    names = block[name_at:frames_at]
    new_frames_at = 48 + 20 * (n_old + len(added)) + len(names)
    delta = new_frames_at - frames_at              # how far the old frame data moves
    for e in entries:
        e[0] += delta
    new_keys = b''
    key_base = new_frames_at + len(tail)
    for key in list(curves):
        fmt, offset, scale, count, keys = encode(key[1], curves[key])
        entry = [key_base + len(new_keys), key[0], offset, scale, count, fmt, key[1]]
        new_keys += keys
        if key in where:
            entries[where[key]] = entry
        else:
            entries.append(entry)
    head = bytearray(block[:48])
    struct.pack_into("<I", head, c + 16, len(entries))
    if frames is not None:
        struct.pack_into('<H', head, c + 12, frames)
    new_name_at = 48 + 20 * len(entries)
    struct.pack_into('<4I', head, c + 24, 48, new_frames_at, new_name_at, new_name_at + source_at - name_at)
    new_block = bytes(head) + b''.join(struct.pack('<IIffHBB', *e) for e in entries) + names + tail + new_keys
    # What follows the block: the IK table (rebuilt), then the actor name and the rest as they were.
    rel = lambda at: (at + struct.unpack_from('<I', data, at)[0]) if struct.unpack_from('<I', data, at)[0] else None
    actor = rel(20)
    if actor is None:
        raise ValueError('clip without an actor name')
    rest = data[actor:]
    out = bytearray(data[:HEADER])
    out[HEADER:] = new_block
    out += PAD * (-len(out) % 4)
    ik_at = len(out)
    out += ik_section(table)
    new_actor = len(out)
    out += rest
    struct.pack_into('<I', out, 8, len(new_block))
    struct.pack_into('<I', out, 16, ik_at - 16)
    struct.pack_into('<I', out, 20, new_actor - 20)
    for at in (24, 36):
        old = rel(at)
        if old is not None:
            struct.pack_into('<I', out, at, old - actor + new_actor - at)
    return bytes(out)
