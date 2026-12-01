"""The node that blends two children (D3DFC020, vtable FC21CC, FUN_0054d380): a cross-fade between two clips.

A pose carries an optional mask, one float per bone (RigPose +0x3C, null: every bone counts). A clip node sets it
from its track mask resource (0x033260E3, the clip node's second key at +0x3A8): expression clips have one, body
clips none. The reset node (33E02B1D) sets it to 0 for every bone; 06B264EA hands on its child's.

With children A and B (in list order) of weights wA and wB (node +0x20):

- the output mask exists if either child has one: clamp01(wB * maskB + wA * maskA), a missing mask counting as 1;
- only the bones whose rig flag has bit 0x20 (every bone but the slots) and whose output mask is above 0 are
  written: position and scale A + (B - A) * wB, rotation the same on the four components (A - (B + A) * wB when
  the quaternions' dot is not positive), normalised with rsqrt and two Newton steps.

The other bones are not touched: the output pose keeps whatever its buffer held, which is not data.
"""
from __future__ import annotations

import struct

import numpy as np

from . import f32
from .f32 import F
from .rig import Rig

ONE, HALF, ZERO = F(1), F(0.5), F(0)
BLENDED = 0x20          # rig bone flag: the bone takes part in a blend
MASK_AT = 60            # TkMk chunk: tag, u32 version, rig key (16 bytes), 36 bytes, then one float per bone


def read_mask(data: bytes) -> np.ndarray:
    """Per-bone floats of a track mask resource (an RCOL file with one TkMk chunk), in the order of its rig."""
    at, size = struct.unpack_from('<II', data, 0x24)
    if data[at:at + 4] != b'TkMk':
        raise ValueError('not a track mask')
    return np.frombuffer(data, '<f4', (size - MASK_AT) // 4, at + MASK_AT).copy()


def clip_mask(mask: np.ndarray, bones: int) -> np.ndarray:
    """The mask a clip node gives its pose (FUN_0054e950, not remapped: node +0x3C8 is 0)."""
    out = np.ones(bones, np.float32)
    n = min(bones, len(mask))
    out[:n] = mask[:n]
    return out


def merge_masks(mask_a: np.ndarray | None, weight_a, mask_b: np.ndarray | None, weight_b,
                bones: int) -> np.ndarray | None:
    """The output pose's mask; None when neither child has one."""
    if mask_a is None and mask_b is None:
        return None
    a = np.ones(bones, np.float32) if mask_a is None else mask_a
    b = np.ones(bones, np.float32) if mask_b is None else mask_b
    b_part = (F(weight_b) * b).astype(np.float32)       # stored as a float, then added on the x87 stack
    v = (float(F(weight_a)) * a.astype(np.float64) + b_part).astype(np.float32)
    return np.minimum(np.where(v > ZERO, v, ZERO), ONE).astype(np.float32)


def written(rig: Rig, mask: np.ndarray | None) -> np.ndarray:
    """Which bones the node writes."""
    flagged = (np.array(rig.flags, np.uint32) & BLENDED) != 0
    return flagged if mask is None else flagged & (mask[:len(flagged)] > ZERO)


def evaluate(rig: Rig, a: np.ndarray, b: np.ndarray, weight_b, mask: np.ndarray | None,
             out: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Blend of the local poses a and b (n, 12: position, rotation x y z w, scale, each on four floats).

    Returns the output pose and which bones were written; the others keep `out` (the buffer's old content; NaN
    when not given, as nothing defines them).
    """
    w = F(weight_b)
    a = np.asarray(a, np.float32)
    b = np.asarray(b, np.float32)
    res = np.full_like(a, np.nan) if out is None else np.array(out, np.float32)
    rows = written(rig, mask)
    A, B = a[rows], b[rows]
    blend = np.empty_like(A)
    blend[:, 0:4] = (B[:, 0:4] - A[:, 0:4]) * w + A[:, 0:4]
    blend[:, 8:12] = (B[:, 8:12] - A[:, 8:12]) * w + A[:, 8:12]
    qa, qb = A[:, 4:8], B[:, 4:8]
    dot = (qb[:, 3] * qa[:, 3] + qb[:, 1] * qa[:, 1]) + (qb[:, 2] * qa[:, 2] + qb[:, 0] * qa[:, 0])
    q = np.where((dot > ZERO)[:, None], (qb - qa) * w + qa, qa - (qb + qa) * w).astype(np.float32)
    norm = (q[:, 3] * q[:, 3] + q[:, 1] * q[:, 1]) + (q[:, 2] * q[:, 2] + q[:, 0] * q[:, 0])
    r = np.array([f32.rsqrt(v) for v in norm], np.float32)
    r = (ONE - r * r * norm) * r * HALF + r
    r = (ONE - r * r * norm) * r * HALF + r
    blend[:, 4:8] = q * r[:, None]
    res[rows] = blend
    return res, rows


def frame_blend(a: np.ndarray, b: np.ndarray, weight_b) -> np.ndarray:
    """The node that blends two frames (D4E4CCF8, vtable FC21F8, FUN_0054daf0), bit for bit: every bone, no mask.

    Position and scale A + (B - A) * wB; rotation the same, or A - (B + A) * wB when the dot
    (x*x' + z*z') + (y*y' + w*w') is not positive, times two Newton steps r = (1 - r*r*n) * (0.5*r) + r from
    rsqrt(n), n = (x*x + z*z) + (y*y + w*w). The pairing of the sums and of the Newton products differs from the
    two-children blend's.
    """
    w = F(weight_b)
    a = np.asarray(a, np.float32)
    b = np.asarray(b, np.float32)
    out = np.empty_like(a)
    out[:, 0:4] = (b[:, 0:4] - a[:, 0:4]) * w + a[:, 0:4]
    out[:, 8:12] = (b[:, 8:12] - a[:, 8:12]) * w + a[:, 8:12]
    qa, qb = a[:, 4:8], b[:, 4:8]
    m = qb * qa
    dot = (m[:, 0] + m[:, 2]) + (m[:, 1] + m[:, 3])
    q = np.where((ZERO < dot)[:, None], (qb - qa) * w + qa, qa - (qb + qa) * w).astype(np.float32)
    s = q * q
    n = (s[:, 0] + s[:, 2]) + (s[:, 1] + s[:, 3])
    r = np.array([f32.rsqrt(v) for v in n], np.float32)
    r = (ONE - r * r * n) * (HALF * r) + r
    r = (ONE - r * r * n) * (HALF * r) + r
    out[:, 4:8] = q * r[:, None]
    return out
