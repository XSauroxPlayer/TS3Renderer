"""A clip sampled at a time on a rig: local transforms, then model-space bone matrices in the game's layout
(row vectors, translation in row 3, as the recorder dumps them: p_model = p_local @ M).

Bones without a curve keep the rig's rest pose. Between keys, mode 'hold' is the game's rule, checked against the
clip node's output at the game's own clip times (tools/clipnodes.py): a frame without a key repeats the key before
it, only the last frame before a key blends (lerp positions, normalized lerp of quaternions on the short arc), and
every sampled quaternion is normalised. 'linear' (blend across the whole gap) and 'step' are older guesses, kept for
comparison.
"""
from __future__ import annotations

import numpy as np

from engine import clip as clipmod
from engine import rig as rigmod
from engine import f32
from engine.f32 import F


def sample_curve(curve: clipmod.Curve, frame: float, mode: str = 'hold') -> np.ndarray:
    out = _sample(curve, frame, mode)
    if curve.kind == clipmod.ORIENTATION and mode == 'hold':
        return out / np.linalg.norm(out)    # the game normalises every sampled quaternion, keys included
    return out


def _sample(curve: clipmod.Curve, frame: float, mode: str) -> np.ndarray:
    f, v = curve.frames, curve.values
    if frame <= f[0]:
        return v[0]
    if frame >= f[-1]:
        return v[-1]
    i = int(np.searchsorted(f, frame, side='right')) - 1
    if mode == 'step' or f[i + 1] == f[i]:
        return v[i]
    if mode == 'hold':   # a missing frame repeats the key before it; only the last frame before a key blends
        if frame <= f[i + 1] - 1:
            return v[i]
        a = frame - (f[i + 1] - 1)
    else:
        a = (frame - f[i]) / (f[i + 1] - f[i])
    lo, hi = v[i], v[i + 1]
    if curve.kind == clipmod.ORIENTATION and np.dot(lo, hi) < 0:
        hi = -hi
    out = lo + (hi - lo) * a
    return out / np.linalg.norm(out) if curve.kind == clipmod.ORIENTATION else out


def quat_rows(q: np.ndarray) -> np.ndarray:
    """3x3 rotation of quaternion (x, y, z, w) for row vectors (v' = v @ R)."""
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y + z * w), 2 * (x * z - y * w)],
                     [2 * (x * y - z * w), 1 - 2 * (x * x + z * z), 2 * (y * z + x * w)],
                     [2 * (x * z + y * w), 2 * (y * z - x * w), 1 - 2 * (x * x + y * y)]])


def locals_at(rig: rigmod.Rig, clip: clipmod.Clip, t: float, mode: str = 'hold',
              hashes: list[int] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(positions (n, 3), quaternions (n, 4)) of every rig bone at time t seconds. `hashes` = the bone hashes the
    clip tracks are keyed by (FNV32 of the lower-case bone name), default the rig's own."""
    frame = t / clip.frame_duration
    pos, rot = rig.pos.copy(), rig.rot.copy()
    for i, h in enumerate(hashes if hashes is not None else rig.hashes):
        track = clip.tracks.get(h)
        if not track:
            continue
        if clipmod.POSITION in track:
            pos[i] = sample_curve(track[clipmod.POSITION], frame, mode)
        if clipmod.ORIENTATION in track:
            rot[i] = sample_curve(track[clipmod.ORIENTATION], frame, mode)
    return pos, rot


def model_matrices(rig: rigmod.Rig, pos: np.ndarray, rot: np.ndarray, scale: np.ndarray | None = None) -> np.ndarray:
    """(n, 4, 4) model-space matrices: M[i] = L[i] @ M[parent]. Parents come before children in TS3 rigs.

    A bone's scale (per axis, 1 when not given) multiplies the rows of its rotation and is inherited by its
    children like the rest of the matrix; its own position is not scaled by it.
    """
    n = len(rig.parents)
    out = np.zeros((n, 4, 4))
    for i in range(n):
        local = np.eye(4)
        local[:3, :3] = quat_rows(rot[i])
        if scale is not None:
            local[:3, :3] *= np.asarray(scale[i], dtype=float)[:, None]
        local[3, :3] = pos[i]
        p = rig.parents[i]
        out[i] = local if p < 0 else local @ out[p]
    return out


SQRT2 = F(np.frombuffer(bytes.fromhex('f304b53f'), '<f4')[0])


def matrices(rig: rigmod.Rig, local: np.ndarray) -> np.ndarray:
    """(n, 4, 4) float32 model-space matrices of a local pose (n, 12), bit for bit as the game builds them
    (FUN_00574560: FUN_005775a0 for the bone's own matrix, FUN_00574330 times the parent's).

    The quaternion is first multiplied by sqrt(2), so every product is already doubled: the diagonal is
    (0.5 - a*a) + (0.5 - b*b), the rest sums and differences of two products; each row is then multiplied by its
    scale. The product with the parent adds the four terms of a row from left to right.
    """
    local = np.asarray(local, np.float32)
    n = len(local)
    q = local[:, 4:8] * SQRT2
    x, y, z, w = q[:, 0], q[:, 1], q[:, 2], q[:, 3]
    d = (F(0) - q) * q + F(0.5)
    exy, eyz, ezx = d[:, 1] + d[:, 0], d[:, 2] + d[:, 1], d[:, 0] + d[:, 2]
    xy, yz, zx = y * x, z * y, x * z
    wz, wx, wy = w * z, w * x, w * y
    own = np.zeros((n, 4, 4), np.float32)
    own[:, 0, :3] = np.stack([eyz, wz + xy, zx - wy], axis=1) * local[:, 8:9]
    own[:, 1, :3] = np.stack([xy - wz, ezx, wx + yz], axis=1) * local[:, 9:10]
    own[:, 2, :3] = np.stack([wy + zx, yz - wx, exy], axis=1) * local[:, 10:11]
    own[:, 3, :3] = local[:, 0:3]
    own[:, 3, 3] = 1
    out = np.empty_like(own)
    for i in range(n):
        p = rig.parents[i]
        if p < 0:
            out[i] = own[i]
            continue
        a, m = own[i], out[p]
        out[i] = ((a[:, 0:1] * m[0] + a[:, 1:2] * m[1]) + a[:, 2:3] * m[2]) + a[:, 3:4] * m[3]
    return out


def add_deltas(local: np.ndarray, delta: np.ndarray) -> np.ndarray:
    """The game's additive node (FUN_0054d090) on local poses (n, 12: position, quaternion xyzw, scale, each padded
    to 4), bit for bit: position and scale get the delta added; the quaternion is the component sum times
    (1 - r*r*n) * (0.5*r) + r, with n = (x*x + z*z) + (y*y + w*w) and r = rsqrt(n), left as is when n is not
    positive."""
    out = (np.asarray(local, np.float32) + np.asarray(delta, np.float32)).astype(np.float32)
    q = out[:, 4:8]
    sq = q * q
    n = (sq[:, 0] + sq[:, 2]) + (sq[:, 1] + sq[:, 3])
    ok = n > 0
    r = np.array([f32.rsqrt(v) for v in n[ok]], np.float32)
    q[ok] = q[ok] * ((F(1) - r * r * n[ok]) * (F(0.5) * r) + r)[:, None]
    return out
