"""A clip sampled at a time on a rig, the additive node and the model-space bone matrices, each bit for bit as the
game computes them (float32, the game's operation order), in the game's layouts: local poses (n, 12: position,
rotation x y z w, scale, each on four floats, the fourth of position and scale not being data) and matrices with
row vectors and the translation in row 3, as the recorder dumps them (p_model = p_local @ M).

Sampling (FUN_00586760): frame = trunc(t / frame duration), alpha = the rest in frames, clamped to 0..1; every
curve gives its value at the frame and at the next one (clip.Curve.pair) and the node writes A + (B - A) * alpha.
A frame without a key repeats the key before it, so only the last frame before a key blends. Rotations go the
short way (A - (B + A) * alpha when the dot is not positive) and are normalised, keys included. Bones without a
curve keep the rig's rest pose.
"""
from __future__ import annotations

import numpy as np

from engine import clip as clipmod
from engine import f32
from engine import rig as rigmod
from engine.f32 import F

ZERO, ONE, HALF = F(0), F(1), F(0.5)
TINY = F(2.0 ** -16)        # a quaternion pair with every component within this is replaced by the identity


def frame_and_alpha(t, frame_duration) -> tuple[int, np.float32]:
    """The whole frame and the blend toward the next one. The game does this part on the x87 stack, which Direct3D
    keeps at single precision: every step rounds to float32."""
    t, step = F(t), F(frame_duration)
    inv = ONE / step
    frame = int(inv * t)
    alpha = inv * (t - F(frame) * step)
    return frame, min(max(alpha, ZERO), ONE)


def unit(q: np.ndarray) -> np.ndarray:
    """q times 1/sqrt(n), n = (x*x + z*z) + (y*y + w*w), from rsqrt and two Newton steps (1 - r*r*n) * (0.5*r) + r:
    the normalisation of the clip sampler and of the frame blend."""
    s = q * q
    n = (s[0] + s[2]) + (s[1] + s[3])
    r = f32.rsqrt(n)
    r = (ONE - r * r * n) * (HALF * r) + r
    r = (ONE - r * r * n) * (HALF * r) + r
    return (q * r).astype(np.float32)


def blend_rotation(a: np.ndarray, b: np.ndarray, alpha: np.float32) -> np.ndarray:
    m = b * a
    dot = (m[0] + m[2]) + (m[1] + m[3])
    return unit((b - a) * alpha + a if ZERO < dot else a - (b + a) * alpha)


def sample_curve(curve: clipmod.Curve, frame: int, alpha: np.float32) -> np.ndarray:
    """Four float32 of a curve at frame + alpha."""
    a, b = curve.pair(frame)
    if curve.kind != clipmod.ORIENTATION:
        return (b - a) * alpha + a
    if (np.abs(a) <= TINY).all() and (np.abs(b) <= TINY).all():
        a, b = a.copy(), b.copy()
        a[3] = b[3] = ONE
    return blend_rotation(a, b, alpha)


def rest(rig: rigmod.Rig) -> np.ndarray:
    """The rig's rest pose as a local pose."""
    local = np.zeros((len(rig.names), 12), np.float32)
    local[:, 0:3], local[:, 4:8], local[:, 8:11] = rig.pos, rig.rot, rig.scale
    return local


AT = {clipmod.POSITION: 0, clipmod.ORIENTATION: 4, clipmod.SCALE: 8}


SWAP_POSITION, SWAP_ROTATION, SWAP_SCALE, FLIP_POSITION, FLIP_ROTATION = 4, 8, 0x10, 1, 2    # rig bone flags
FLIP = np.array([-1, 1, 1, -1], np.float32)             # DAT_011cebb0
FLIP_OTHER = np.array([1, 1, -1, 1], np.float32)        # DAT_011ceba0
ROOT_BIND = 'b__ROOT_bind__'


def mirror(rig: rigmod.Rig, local: np.ndarray, other_axes: bool = False) -> np.ndarray:
    """FUN_00584470: the pose seen in a mirror, in place. Bone by bone in rig order, as its flags say: position,
    rotation and scale are exchanged with the bone on the other side, then the position and the rotation are
    reflected. other_axes is the game's case for rigs whose flags (FUN_005eccd0 & 0xcf00) are neither 0 nor 0x100,
    never met in a recording."""
    bind = rig.index(ROOT_BIND) if ROOT_BIND in rig.names else -1
    for i, (m, flag) in enumerate(zip(rig.mirrors, rig.flags)):
        if m < 0:
            continue
        for bit, at in ((SWAP_POSITION, 0), (SWAP_ROTATION, 4), (SWAP_SCALE, 8)):
            if flag & bit:
                local[[i, m], at:at + 4] = local[[m, i], at:at + 4]
        if flag & FLIP_POSITION:
            local[i, 0:4] *= FLIP_OTHER if other_axes and i not in (0, bind) else FLIP
        if flag & FLIP_ROTATION:
            x, y, z, w = local[i, 4:8]
            if other_axes and i == bind:
                local[i, 4:8] = (-z, -w, -x, -y)
            elif other_axes and i != 0:
                local[i, 4:8] = (x, y, -z, -w)
            else:
                local[i, 4:8] = (-x, y, z, -w)
    return local


def sample(rig: rigmod.Rig, clip: clipmod.Clip, t, hashes: list[int] | None = None,
           mirrored: bool = False) -> np.ndarray:
    """The local pose (n, 12) the clip node gives at time t seconds. `hashes` = the bone hashes the clip tracks are
    keyed by (FNV32 of the lower-case bone name), default the rig's own. mirrored = the node plays the clip in a
    mirror (its byte +0x3C8)."""
    frame, alpha = frame_and_alpha(t, clip.frame_duration)
    local = rest(rig)
    for i, h in enumerate(hashes if hashes is not None else rig.hashes):
        if h == clipmod.SKIPPED_TRACK:
            continue
        for kind, curve in clip.tracks.get(h, {}).items():
            if kind in AT:
                local[i, AT[kind]:AT[kind] + 4] = sample_curve(curve, frame, alpha)
    return mirror(rig, local) if mirrored else local


def locals_at(rig: rigmod.Rig, clip: clipmod.Clip, t, hashes: list[int] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(positions (n, 3), quaternions (n, 4)) of sample()."""
    local = sample(rig, clip, t, hashes)
    return local[:, 0:3], local[:, 4:8]


def quat_rows(q: np.ndarray) -> np.ndarray:
    """3x3 rotation of quaternion (x, y, z, w) for row vectors (v' = v @ R)."""
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y + z * w), 2 * (x * z - y * w)],
                     [2 * (x * y - z * w), 1 - 2 * (x * x + z * z), 2 * (y * z + x * w)],
                     [2 * (x * z + y * w), 2 * (y * z - x * w), 1 - 2 * (x * x + y * y)]])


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
