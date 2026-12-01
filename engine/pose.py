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


def add_deltas(local: np.ndarray, delta: np.ndarray) -> np.ndarray:
    """The game's additive node on local poses (n, 12: position, quaternion xyzw, scale, each padded to 4): position
    and scale get the delta added, the quaternion is the normalised component sum (left as is when the sum is zero).
    Float32 like the game, except the reciprocal square root (the game: rsqrtps and one Newton step)."""
    out = (local + delta).astype(np.float32)
    q = out[:, 4:8]
    norm2 = (q * q).sum(axis=1, dtype=np.float32)
    ok = norm2 > 0
    q[ok] = q[ok] / np.sqrt(norm2[ok])[:, None]
    return out
