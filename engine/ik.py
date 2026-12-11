"""The game's IK node (FUN_00550920) on a local pose: per rig IK chain, the target the clips asked for and the solve.

The clip nodes fill a request per chain: groups (one per clip that reaches the chain) of targets (one per IK target
of the clip with a weight). The node turns each request into one frame in the Sim's model space and solves the
chain towards it: a one-bone chain (the root) takes the frame as is, a three-bone chain (arm, leg) is solved
analytically with the chain's pole bone, then its last bone takes the frame's rotation.

The solver runs in float32 in the game's own operation order: its arc rotation takes the angle from acos of a
float32 cosine, coarse for small angles (about 3e-4 rad near zero), so the game's result is only reproduced by
rounding where it rounds.

Quaternions are (x, y, z, w); a frame is 12 floats: position (w unused), quaternion, scale.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from . import f32
from . import rig as rigmod
from .f32 import F

ZERO, HALF, ONE, TWO, MINUS_ONE = F(0.0), F(0.5), F(1.0), F(2.0), F(-1.0)
SQRT2 = F(1.4142135381698608)       # DAT_00fc3fdc
PI = F(3.1415927410125732)          # DAT_00fcc524
TINY = F(9.999999960041972e-13)     # DAT_00fc229c
SMALL = F(9.999999974752427e-07)    # DAT_00fcc51c
WEIGHT_GATE = F(2.0 ** -16)         # DAT_00fc231c: weights at or under it do not count
EPSILON = F(2.0 ** -23)             # DAT_00fc232c
IDENTITY = (ZERO, ZERO, ZERO, ONE)
WEIGHT_RATE = F(5.0)                # DAT_01150624: the node weight moves by at most this much per second
WEIGHT_MIN, WEIGHT_MAX = F(0.5), ONE    # DAT_01150628, DAT_0115062c (the wish itself is held in 0.5..1.5)
WISH_MAX = F(1.5)                   # DAT_01150634
PELVIS = 'b__Pelvis__'
LEG_CHAINS, ROOT_CHAIN = (2, 3), 4  # rig chain indices the weight acts on


@dataclass
class Target:
    quat: np.ndarray        # (4,)
    pos: np.ndarray         # (3,)
    object_id: int          # 0: the frame is already in the Sim's model space
    slot: int               # bone of the object the frame is relative to, -1: none
    weight: float
    info: int = -1          # the clip's Info bone the target came from (the mixer weighs it there)


@dataclass
class Group:
    targets: list[Target]
    offset_pos: np.ndarray  # the chain's slotOffset bone as the clip had it, applied after the targets are blended
    offset_quat: np.ndarray
    weight: float
    weight_sum: float       # of the targets
    mask: int = -1          # the chain's slotInfo bone (the mixer weighs the group there)


@dataclass
class Request:
    total: float            # of the group weights
    groups: list[Group] = field(default_factory=list)


# (object id, slot bone) -> (world matrix of the object, matrix of the slot in the object), each 4 rows of 4, for a
# target on another object; None when the game did not find the object.
Resolver = Callable[[int, int], tuple | None]


def _counts(w) -> bool:
    return w > ZERO and abs(w) > WEIGHT_GATE


def _unit4(q) -> tuple:
    r = _rsqrt2((q[3] * q[3] + q[1] * q[1]) + (q[2] * q[2] + q[0] * q[0]))
    return r * q[0], r * q[1], r * q[2], r * q[3]


def _blend(acc, q, w) -> tuple:
    """acc plus w times q, q taken on acc's side of the sphere."""
    if acc[3] * q[3] + acc[1] * q[1] + acc[2] * q[2] + acc[0] * q[0] < ZERO:
        return tuple(a - v * w for a, v in zip(acc, q))
    return tuple(v * w + a for a, v in zip(acc, q))


def _qmul(a, b) -> tuple:
    """The rotation b then a, in the node's operation order."""
    return ((a[1] * b[2] - a[2] * b[1]) + a[3] * b[0] + b[3] * a[0],
            (a[2] * b[0] - a[0] * b[2]) + a[3] * b[1] + b[3] * a[1],
            (a[0] * b[1] - a[1] * b[0]) + a[3] * b[2] + b[3] * a[2],
            b[3] * a[3] - (a[2] * b[2] + a[1] * b[1] + a[0] * b[0]))


def _rows(m) -> list:
    return [[F(v) for v in row] for row in np.asarray(m, np.float32).reshape(4, 4)]


def _rotation(m: list) -> tuple:
    return matrix_quat(tuple(tuple(row[:3]) for row in m[:3]))


def foreign_frame(world, obj_world, slot_matrix, quat) -> tuple:
    """(quaternion, position) in the Sim's model space of a target on a slot of another object, from the Sim's world
    matrix, the object's and the slot's matrix in the object (FUN_00550920 at 00551b94..005526d5).

    The position is the slot's origin through the object's world matrix, minus the Sim's position, turned by the
    inverse of the Sim's world rotation. The rotation chains the quaternions of the three matrices, normalised after
    each product."""
    sim, obj, slot = _rows(world), _rows(obj_world), _rows(slot_matrix)
    r = _rotation(sim)
    inv = (ZERO - r[0], ZERO - r[1], ZERO - r[2], r[3])
    q = _unit4(_qmul(inv, _unit4(_qmul(_rotation(obj), _unit4(_qmul(_rotation(slot), quat))))))
    s = slot[3]
    v = tuple(s[3] * obj[3][k] + ((s[0] * obj[0][k] + s[1] * obj[1][k]) + s[2] * obj[2][k]) + sim[3][k] * MINUS_ONE
              for k in range(3))
    t = ((v[2] * inv[1] - v[1] * inv[2]) + v[0] * inv[3],
         (v[0] * inv[2] - v[2] * inv[0]) + v[1] * inv[3],
         (v[1] * inv[0] - v[0] * inv[1]) + v[2] * inv[3])
    return q, ((t[2] * inv[1] - t[1] * inv[2]) * TWO + v[0],
               (t[0] * inv[2] - t[2] * inv[0]) * TWO + v[1],
               (t[1] * inv[0] - t[0] * inv[1]) * TWO + v[2])


def target_frame(request: Request, self_id: int, model: list, resolve: Resolver | None = None, world=None):
    """The frame a chain is solved towards, in the Sim's model space: (position, quaternion), or None when the
    request weighs nothing. model holds the model-space frames of the Sim's bones as they are at that moment.

    Float32 in the node's operation order. A target on a slot takes the slot's position as it is and the slot's
    rotation times its own; a target with no slot is already a model-space frame; a target on another object's slot
    comes through the two world matrices (foreign_frame) and is skipped when the object is not found."""
    if not _counts(F(request.total)):
        return None
    zero4, zero3 = (ZERO,) * 4, (ZERO,) * 3
    acc_q, acc_t = zero4, zero3
    per_total = ONE / F(request.total)
    for g in request.groups:
        if not _counts(F(g.weight_sum)):
            continue
        per_sum = ONE / F(g.weight_sum)
        gq, gt = zero4, zero3
        for e in g.targets:
            a = F(e.weight) * per_sum
            if not _counts(a):
                continue
            if e.object_id == 0 or e.slot == -1:
                fq, ft = tuple(F(v) for v in e.quat), tuple(F(v) for v in e.pos)
            elif e.object_id == self_id:
                slot = model[e.slot]
                fq, ft = _unit4(_qmul(slot[4:8], tuple(F(v) for v in e.quat))), tuple(slot[0:3])
            else:
                found = resolve(e.object_id, e.slot)
                if found is None:
                    continue
                fq, ft = foreign_frame(world, found[0], found[1], tuple(F(v) for v in e.quat))
            gq = _blend(gq, fq, a)
            gt = tuple(a * v + t for t, v in zip(gt, ft))
        gq = _unit4(gq)
        o = tuple(F(v) for v in g.offset_pos)
        t = ((o[2] * gq[1] - o[1] * gq[2]) + o[0] * gq[3],
             (o[0] * gq[2] - o[2] * gq[0]) + o[1] * gq[3],
             (o[1] * gq[0] - o[0] * gq[1]) + o[2] * gq[3])
        ft = ((t[2] * gq[1] - t[1] * gq[2]) * TWO + o[0] + gt[0],
              (t[0] * gq[2] - t[2] * gq[0]) * TWO + o[1] + gt[1],
              (t[1] * gq[0] - t[0] * gq[1]) * TWO + o[2] + gt[2])
        fq = _unit4(_unit4(_qmul(gq, tuple(F(v) for v in g.offset_quat))))
        b = F(g.weight) * per_total
        acc_q = _blend(acc_q, fq, b)
        acc_t = tuple(v * b + t for t, v in zip(acc_t, ft))
    if not any(abs(v) > EPSILON for v in acc_q):
        return None
    return acc_t, _unit4(acc_q)


def compose(l, p) -> list:
    """FUN_0054cbf0: a bone's model frame from its local frame l and its parent's model frame p."""
    px, py, pz, pw = p[4], p[5], p[6], p[7]
    lx, ly, lz, lw = l[4], l[5], l[6], l[7]
    vx, vy, vz = l[0] * p[8], l[1] * p[9], l[2] * p[10]
    tx = (vz * py - vy * pz) + pw * vx
    ty = (vx * pz - vz * px) + pw * vy
    tz = (vy * px - vx * py) + pw * vz
    return [(tz * py - ty * pz) * TWO + vx + p[0], (tx * pz - tz * px) * TWO + vy + p[1],
            (ty * px - tx * py) * TWO + vz + p[2], ONE,
            (lz * py - ly * pz) + lx * pw + px * lw, (lx * pz - lz * px) + ly * pw + py * lw,
            (ly * px - lx * py) + lz * pw + pz * lw, lw * pw - (lz * pz + ly * py + lx * px),
            l[8] * p[8], l[9] * p[9], l[10] * p[10], l[11] * p[11]]


def rebuild(rig: rigmod.Rig, local: list, model: list, bones) -> None:
    """FUN_00574600: the model frames of the given bones (parents first) from the local ones."""
    for i in bones:
        p = rig.parents[i]
        model[i] = list(local[i]) if p < 0 else compose(local[i], model[p])


def matrix(f) -> tuple:
    """FUN_005775a0: the rotation rows of a frame's matrix (row vectors: v M)."""
    a, b, c, d = SQRT2 * f[4], SQRT2 * f[5], SQRT2 * f[6], SQRT2 * f[7]
    aa, bb, cc = (ZERO - a) * a + HALF, (ZERO - b) * b + HALF, (ZERO - c) * c + HALF
    sx, sy, sz = f[8], f[9], f[10]
    return (((cc + bb) * sx, (d * c + b * a) * sx, (a * c - d * b) * sx),
            ((b * a - d * c) * sy, (aa + cc) * sy, (d * a + c * b) * sy),
            ((d * b + a * c) * sz, (c * b - d * a) * sz, (bb + aa) * sz))


def to_local(m: tuple, v: tuple) -> tuple:
    """A model-space direction in the frame of the matrix (its rows dotted with the direction)."""
    return tuple(v[1] * r[1] + v[0] * r[0] + v[2] * r[2] for r in m)


def matrix_quat(m: tuple) -> tuple:
    """The quaternion of a rotation matrix, as the solver's tail converts it."""
    (m00, m01, m02), (m10, m11, m12), (m20, m21, m22) = m
    trace = m00 + m11 + m22
    if trace > ZERO:
        s = np.sqrt(ONE + trace)
        r = HALF / s
        return (m12 - m21) * r, (m20 - m02) * r, (m01 - m10) * r, s * HALF
    if m11 < m00 and m22 < m00:
        s = np.sqrt(ONE + (m00 - (m22 + m11)))
        r = HALF / s
        return s * HALF, (m01 + m10) * r, (m02 + m20) * r, (m12 - m21) * r
    if m22 < m11:
        s = np.sqrt(ONE + (m11 - (m22 + m00)))
        r = HALF / s
        return (m01 + m10) * r, HALF * s, (m12 + m21) * r, (m20 - m02) * r
    s = np.sqrt(ONE + (m22 - (m00 + m11)))
    r = HALF / s
    return (m02 + m20) * r, (m12 + m21) * r, HALF * s, (m01 - m10) * r


def _in_parent(f, t) -> list:
    """The one-bone solve: a model-space position in a parent frame, through FUN_00562220's cofactor inverse of the
    parent's matrix. The game adds the inverse's translation to the position without rotating it, which is the same
    for the root bone's parent, never rotated."""
    (m00, m01, m02), (m10, m11, m12), (m20, m21, m22) = matrix(f)
    m30, m31, m32 = f[0], f[1], f[2]
    m13 = m23 = ZERO
    m33 = ONE
    c0 = (m33 * m22 - m23 * m32) * m11 + (m23 * m31 - m33 * m21) * m12 + (m32 * m21 - m22 * m31) * m13
    c2 = (m31 * m20 - m21 * m30) * m13 + (m21 * m33 - m31 * m23) * m10 + (m30 * m23 - m20 * m33) * m11
    c1 = ZERO - ((m30 * m23 - m20 * m33) * m12 + (m20 * m32 - m30 * m22) * m13 + (m33 * m22 - m23 * m32) * m10)
    x = ZERO - ((m32 * m21 - m22 * m31) * m10 + (m22 * m30 - m32 * m20) * m11 + (m31 * m20 - m21 * m30) * m12)
    y = (m02 * m31 - m32 * m01) * m20 + (m32 * m00 - m02 * m30) * m21 + (m01 * m30 - m31 * m00) * m22
    z = ZERO - ((m12 * m01 - m02 * m11) * m30 + (m02 * m10 - m12 * m00) * m31 + (m11 * m00 - m01 * m10) * m32)
    w = (m22 * m11 - m12 * m21) * m00 + (m12 * m20 - m22 * m10) * m01 + (m21 * m10 - m11 * m20) * m02
    det = m01 * c1 + m02 * c2 + m00 * c0
    w = w / det
    return [x / det + w * t[0], y / det + w * t[1], z / det + w * t[2]]


def _rsqrt2(v):
    """rsqrtps and two Newton steps, as the game normalises."""
    r = f32.rsqrt(v)
    r = (ONE - r * r * v) * HALF * r + r
    return (ONE - r * r * v) * HALF * r + r


def _sq(v):
    return v[2] * v[2] + v[1] * v[1] + v[0] * v[0]


def _cross(a, b) -> tuple:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def mul(q, a) -> tuple:
    """q * a, in the solver's operation order."""
    return ((q[1] * a[2] - q[2] * a[1]) + a[0] * q[3] + a[3] * q[0],
            (q[2] * a[0] - q[0] * a[2]) + a[1] * q[3] + a[3] * q[1],
            (q[0] * a[1] - q[1] * a[0]) + a[2] * q[3] + a[3] * q[2],
            a[3] * q[3] - (a[2] * q[2] + a[1] * q[1] + a[0] * q[0]))


def arc(a, b) -> tuple:
    """FUN_0057d380: the rotation taking the direction of a to the direction of b.

    A cosine that rounds to 1 gives no rotation at all."""
    s = np.sqrt(_sq(a) * _sq(b))
    if max(-s, s) <= SMALL:
        return IDENTITY
    r = f32.rcp(s)
    cosine = (a[2] * b[2] + a[1] * b[1] + a[0] * b[0]) * ((TWO - r * s) * r)
    angle = F(math.acos(float(min(ONE, max(-ONE, cosine)))))
    axis = _cross(a, b)
    if _sq(axis) <= TINY:
        if cosine >= ZERO:
            return IDENTITY
        # Opposite directions: half a turn about an axis across the largest component of a.
        x, y, z = max(-a[0], a[0]), max(-a[1], a[1]), max(-a[2], a[2])
        if x <= y:
            pick = 2 if y <= z else 1
        else:
            pick = 2 if x <= z else 0
        axis = ((ZERO - a[1], a[0], ZERO), (ZERO, ZERO - a[2], a[1]), (a[2], ZERO, ZERO - a[0]))[pick]
        angle = PI
    half = angle / TWO
    sine = F(math.sin(float(half)))
    n = _rsqrt2(_sq(axis))
    return n * axis[0] * sine, n * axis[1] * sine, n * axis[2] * sine, F(math.cos(float(half)))


def solve(rig: rigmod.Rig, chain: rigmod.IkChain, local: list, model: list, target: tuple,
          swivel: float = 0.0, k1: float = 0.001, k2: float = 0.01, pole: tuple | None = None) -> None:
    """FUN_0057d990: one chain towards a model-space frame (position, quaternion), in place on the local frames.
    pole is the position of the chain's pole when it is not the pole bone's own.

    The model frames of the chain's bones follow; those of the bones under them are the caller's to rebuild."""
    tpos, tquat = target
    bones = chain.bones
    first, last = bones[0], bones[-1]
    span = range(first, last + 1)
    if len(bones) == 1:
        local[first][0:3] = _in_parent(model[rig.parents[first]], tpos)
        rebuild(rig, local, model, span)
    elif len(bones) == 3:
        mid = bones[1]
        p0 = model[first][0:3]
        d = (tpos[0] - p0[0], tpos[1] - p0[1], tpos[2] - p0[2])
        d2 = _sq(d)
        e = (model[mid][0] - p0[0], model[mid][1] - p0[1], model[mid][2] - p0[2])
        l1 = _sq(e)
        l2 = _sq((model[last][0] - model[mid][0], model[last][1] - model[mid][1], model[last][2] - model[mid][2]))
        if pole is None:
            pole = model[chain.pole]
        n = _cross((pole[0] - p0[0], pole[1] - p0[1], pole[2] - p0[2]), d)
        r = _rsqrt2(_sq(n))
        n = (r * n[0], r * n[1], r * n[2])
        half = F(swivel) / TWO
        sine, cosine = F(math.sin(float(half))), F(math.cos(float(half)))
        ds = (d[0] * sine, d[1] * sine, d[2] * sine)
        u = _cross(ds, n)
        u = (u[0] + cosine * n[0], u[1] + cosine * n[1], u[2] + cosine * n[2])
        w = _cross(ds, u)
        n = (w[0] * TWO + n[0], w[1] * TWO + n[1], w[2] * TWO + n[2])
        t = ((l1 - l2) / d2 + ONE) * HALF if d2 > TINY else ZERO
        centre = (t * d[0] + p0[0], t * d[1] + p0[1], t * d[2] + p0[2])
        m = _cross(d, n)
        mm = _sq(m)
        h2 = l1 - d2 * t * t
        limit = l1 * F(k1)
        if h2 <= limit:
            h2 = max((h2 - limit) * F(k2) + limit, ZERO)
        frame = matrix(model[first])
        k = np.sqrt(h2 / mm)
        want = ((k * m[0] + centre[0]) - p0[0], (k * m[1] + centre[1]) - p0[1], (k * m[2] + centre[2]) - p0[2])
        local[first][4:8] = mul(local[first][4:8], arc(to_local(frame, e), to_local(frame, want)))
        rebuild(rig, local, model, span)
        frame = matrix(model[mid])
        p1 = model[mid][0:3]
        want = to_local(frame, (tpos[0] - p1[0], tpos[1] - p1[1], tpos[2] - p1[2]))
        have = to_local(frame, (model[last][0] - p1[0], model[last][1] - p1[1], model[last][2] - p1[2]))
        local[mid][4:8] = mul(local[mid][4:8], arc(have, want))
        rebuild(rig, local, model, span)
    else:
        return
    q = matrix_quat(matrix(model[last]))
    inverse = (ZERO - q[0], ZERO - q[1], ZERO - q[2], q[3])
    local[last][4:8] = mul(local[last][4:8], mul(inverse, tquat))


def smooth(wish: float, previous: float, dt: float) -> F:
    """The node's weight for this evaluation (FUN_00550920 at 00550939..00550ad1): the weight the node holds
    (+0x24), kept in 0.5..1.5, approached from the previous evaluation's (context +0x90) by at most 5 per second
    of the context's dt (+0x50), then kept in 0.5..1. The node keeps the result and leaves it at context +0x110."""
    rate = F(dt) * WEIGHT_RATE
    t = F(wish) if WEIGHT_MIN - F(wish) < ZERO else WEIGHT_MIN
    t = WISH_MAX if WISH_MAX - t < ZERO else t
    step = t - F(previous)
    low = F(-0.0) - rate
    step = step if step > low else low
    step = step if rate > step else rate
    w = step + F(previous)
    w = w if WEIGHT_MIN - w < ZERO else WEIGHT_MIN
    return WEIGHT_MAX if WEIGHT_MAX - w < ZERO else w


def weigh(rig: rigmod.Rig, c: int, pos: tuple, pole: tuple, model: list, weight: F, drop: F) -> tuple:
    """A chain's target position and pole position under a node weight other than 1 (FUN_00550920 at
    00553766..00553991). A leg's third coordinate is taken from the pelvis' towards the target's by the weight, and
    the pole moves by that same weighted difference (not by what the target moved); the target is then lowered by
    the context's +0x114 when that is positive. The root's third coordinate is scaled by the weight."""
    if c in LEG_CHAINS:
        base = model[rig.index(PELVIS)][2] if PELVIS in rig.names else ZERO
        step = ((pos[0] - pos[0]) * weight, (pos[1] - pos[1]) * weight, (pos[2] - base) * weight)
        pos = (pos[0] + step[0], pos[1] + step[1], base + step[2])
        pole = (pole[0] + step[0], pole[1] + step[1], pole[2] + step[2])
        if drop > ZERO:
            pos = (pos[0] - ZERO, pos[1] - drop, pos[2] - ZERO)
    elif (c == ROOT_CHAIN or (c == 0 and len(rig.chains) == 1)) and ONE > weight:
        pos = (pos[0], pos[1], pos[2] * weight)
    return pos, pole


def order(rig: rigmod.Rig, requests: list[Request], self_id: int) -> list[int]:
    """The order the node solves the chains in: by first bone, after the chains with no target on the Sim's own
    bones those that have one, each after the chain its last such target sits under (FUN_0054f720's order)."""
    rows = [[chain.bones[0], c, -1, chain.span] for c, chain in enumerate(rig.chains)]  # first, chain, needs, span
    for c, request in enumerate(requests[:len(rows)]):
        for g in request.groups:
            for e in g.targets:
                if e.object_id != self_id:
                    continue
                for j, row in enumerate(rows):
                    if j != c and row[0] <= e.slot <= row[0] + row[3]:
                        rows[c][2] = j
                        break
    for i in range(1, len(rows)):
        a = rows[i]
        j = i
        while j > 0:
            b = rows[j - 1]
            if a[2] == -1:
                if b[2] == -1 and not a[0] < b[0]:
                    break
            elif b[2] == -1:
                break
            elif a[2] == b[2]:
                if not a[0] < b[0]:
                    break
            elif a[2] == b[1] or (b[2] != a[1] and not b[2] < a[2]):
                break
            rows[j] = b
            j -= 1
        rows[j] = a
    return [row[1] for row in rows]


def evaluate(rig: rigmod.Rig, local: np.ndarray, requests: list[Request], self_id: int, single_bone: bool,
             resolve: Resolver | None = None, world=None, weight: float | None = None,
             drop: float = 0.0) -> np.ndarray:
    """The node's output for its child's output and the requests the child left, both float32 (n, 12). resolve and
    world (the Sim's world matrix, 16 floats) serve the targets on other objects. weight is the node's weight
    (smooth) when the node applies it (its byte +0x28), drop the context's float +0x114.

    single_bone picks the chains the node solves: the inner node (vtable FC3448) takes the chains of one bone, the
    outer one (FC3488) those of more."""
    n = len(local)
    frames = [[F(v) for v in row] for row in local]
    model: list = [None] * n
    rebuild(rig, frames, model, range(n))
    for c in order(rig, requests, self_id):
        chain, request = rig.chains[c], requests[c]
        if (len(chain.bones) == 1) != single_bone:
            continue
        target = target_frame(request, self_id, model, resolve, world)
        if target is None:
            continue
        pole = None
        if weight is not None and F(weight) != ONE:
            at = tuple(model[chain.pole][0:3]) if chain.pole >= 0 else (ZERO,) * 3
            pos, pole = weigh(rig, c, target[0], at, model, F(weight), F(drop))
            target = pos, target[1]
        solve(rig, chain, frames, model, target, pole=pole)
        # The game rebuilds span bones, one short of the last bone under the chain: that one keeps its old frame.
        rebuild(rig, frames, model, range(chain.bones[0], chain.bones[0] + chain.span))
    out = np.array(frames, np.float32)
    out[:, 3], out[:, 11] = local[:, 3], local[:, 11]
    return out
