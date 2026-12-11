"""The look-at node (class 87EB0331, FUN_00559360 of TS3W.exe 1.67): neck, head and eyes turned to a target.

Float32 in the game's operation order, as engine/ik.py. The node keeps its state in the pose context: the target,
its weight and the smoothed yaw, pitch and roll of the previous update come in, those of this update go out."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from . import f32
from . import rig as rigmod
from .f32 import F
from .ik import compose, rebuild

ZERO, HALF, ONE, TWO = F(0.0), F(0.5), F(1.0), F(2.0)
PI = F(3.1415927410125732)              # DAT_00fc23d4
TWO_PI = F(6.2831854820251465)          # DAT_00fc23d8
INV_TWO_PI = F(0.15915493667125702)     # DAT_00fc2420
RADIANS = F(0.01745329238474369)        # DAT_00fc23d0
SLERP_ANGLE = F(0.0872664675116539)     # DAT_00fc23e4: closer quaternions are blended linearly
EPSILON = F(9.999999747378752e-05)      # DAT_00f998e8
BOX_HEIGHT = F(0.75)                    # DAT_0103fd64
OFFSET_GATE = F(2.0 ** -23)             # DAT_00fc23e8: a smaller offset is none
EYE_LIMIT = F(0.5235987901687622)       # DAT_00fc2438
DEVIATION_GAIN = F(0.6366197466850281)  # DAT_00fc2454
PITCH_AT_FULL_YAW = F(0.10000000149011612)  # DAT_0104487c
WEIGHT_TIME = F(0.5)                    # DAT_011502b0
SMOOTH_TIME = F(0.6000000238418579)     # DAT_011502b4
YAW_LIMIT, PITCH_LIMIT, ROLL_LIMIT = F(65.0), F(20.0), F(10.0)  # DAT_011502b8, bc, c0 (degrees)
ROLL_GAIN, DEVIATION_FADE = F(1.0), F(1.0)                      # DAT_011502d4, d8

X_AXIS, Y_AXIS, Z_AXIS = (ONE, ZERO, ZERO), (ZERO, ONE, ZERO), (ZERO, ZERO, ONE)


@dataclass
class State:
    """What the node leaves in the context for the next update (+0xE0..+0x100, read back at +0x60..+0x80)."""
    target: tuple       # world position
    weight: np.float32
    deviation: np.float32
    yaw: np.float32
    pitch: np.float32
    roll: np.float32


@dataclass
class Aim:
    """The object the node looks at, as the game's lookups returned it."""
    world: np.ndarray               # (4, 4) world matrix of the object
    slot: np.ndarray | None         # (4, 4) matrix of the slot in the object's space, None: the object's origin
    box: np.ndarray | None = None   # (2, 4) the object's bounding box in its own space, min and max


def _step(r, v):
    return (ONE - r * r * v) * HALF * r + r


def _unit1(v, n) -> tuple:
    r = _step(f32.rsqrt(n), n)
    return v[0] * r, v[1] * r, v[2] * r


def _unit2(v, n) -> tuple:
    r = _step(_step(f32.rsqrt(n), n), n)
    return v[0] * r, v[1] * r, v[2] * r


def _sq(v):
    return (v[2] * v[2] + v[1] * v[1]) + v[0] * v[0]


def _dot(a, b):
    return a[2] * b[2] + a[1] * b[1] + a[0] * b[0]


def rot(v, q) -> tuple:
    """FUN_005554a0: v turned by the quaternion q."""
    tx = (v[2] * q[1] - v[1] * q[2]) + q[3] * v[0]
    ty = (v[0] * q[2] - v[2] * q[0]) + q[3] * v[1]
    tz = (v[1] * q[0] - v[0] * q[1]) + q[3] * v[2]
    return ((tz * q[1] - ty * q[2]) * TWO + v[0], (tx * q[2] - tz * q[0]) * TWO + v[1],
            (ty * q[0] - tx * q[1]) * TWO + v[2])


def xform(p, f) -> tuple:
    """FUN_00555410: a point through a frame (scale, rotation, translation)."""
    r = rot((f[8] * p[0], f[9] * p[1], f[10] * p[2]), f[4:8])
    return r[0] + f[0], r[1] + f[1], r[2] + f[2]


def _rcp2(v):
    r = f32.rcp(v)
    r = (TWO - v * r) * r
    return (TWO - v * r) * r


def invert(f) -> list:
    """FUN_0054f210: the inverse of a frame; its translation is not scaled."""
    x, y, z, w = f[4:8]
    n = (w * w + y * y) + (z * z + x * x)
    r = f32.rcp(n)
    r = (TWO - r * n) * r
    r = (TWO - r * n) * r
    q = (r * (ZERO - x), r * (ZERO - y), r * (ZERO - z), r * w)
    p = rot(f[0:3], q)
    return [ZERO - p[0], ZERO - p[1], ZERO - p[2], ONE, *q, _rcp2(f[8]), _rcp2(f[9]), _rcp2(f[10]), ONE]


def frame_of(m) -> list:
    """FUN_005776a0: the frame of a matrix of row vectors (16 floats)."""
    m00, m01, m02, m10, m11, m12, m20, m21, m22 = m[0], m[1], m[2], m[4], m[5], m[6], m[8], m[9], m[10]
    trace = m00 + m11 + m22
    if trace > ZERO:
        s = np.sqrt(ONE + trace)
        h = HALF / s
        q = ((m12 - m21) * h, (m20 - m02) * h, (m01 - m10) * h, s * HALF)
    elif m11 < m00 and m22 < m00:
        s = np.sqrt(ONE + (m00 - (m22 + m11)))
        h = HALF / s
        q = (s * HALF, (m10 + m01) * h, (m20 + m02) * h, (m12 - m21) * h)
    elif m11 <= m22:
        s = np.sqrt((m22 - (m00 + m11)) + ONE)
        h = HALF / s
        q = ((m20 + m02) * h, (m21 + m12) * h, s * HALF, (m01 - m10) * h)
    else:
        s = np.sqrt(ONE + (m11 - (m22 + m00)))
        h = HALF / s
        q = ((m10 + m01) * h, s * HALF, (m21 + m12) * h, (m20 - m02) * h)
    n = (q[2] * q[2] + q[0] * q[0]) + (q[3] * q[3] + q[1] * q[1])
    r = _step(_step(f32.rsqrt(n), n), n)
    scale = [np.sqrt(m[i + 2] * m[i + 2] + m[i + 1] * m[i + 1] + m[i] * m[i]) for i in (0, 4, 8)]
    return [m[12], m[13], m[14], ONE, q[0] * r, q[1] * r, q[2] * r, q[3] * r, *scale, scale[2]]


def smooth(prev, want, dt, time, limit):
    """FUN_0055e1a0: prev moved towards want, by at most limit in time seconds."""
    m = (dt / time) * limit
    d = want - prev
    if not (ZERO - m) - d < ZERO:
        d = ZERO - m
    if not m - d >= ZERO:
        d = m
    return d + prev


def _sign(v):
    """FUN_005553c0."""
    return ZERO if v == ZERO else ONE if v >= ZERO else -ONE


def _wrap(a):
    """An angle brought into (-pi, pi]."""
    f = a * INV_TWO_PI
    f = f - F(math.floor(float(f)))
    if f > HALF:
        f = f - ONE
    f = f * TWO_PI
    if f > PI:
        f = f - TWO_PI
    return f


def _angle(a, b, triple):
    """The angle between two unit vectors, past half a turn when the triple product is negative."""
    angle = F(math.acos(float(min(ONE, max(-ONE, _dot(a, b))))))
    return TWO_PI - angle if triple < ZERO else angle


def _sin(v):
    return F(math.sin(float(v)))


def _cos(v):
    return F(math.cos(float(v)))


def qmul(a, b) -> tuple:
    return ((a[2] * b[1] - a[1] * b[2]) + b[3] * a[0] + a[3] * b[0],
            (a[0] * b[2] - a[2] * b[0]) + b[3] * a[1] + a[3] * b[1],
            (a[1] * b[0] - a[0] * b[1]) + b[3] * a[2] + a[3] * b[2],
            a[3] * b[3] - (a[2] * b[2] + a[1] * b[1] + a[0] * b[0]))


def blend(old, new, w) -> tuple:
    """old towards new by w: slerp, or a normalised lerp when they are closer than SLERP_ANGLE."""
    def dot4(a, b):
        return (a[3] * b[3] + a[1] * b[1]) + (a[2] * b[2] + a[0] * b[0])
    d = dot4(old, new)
    if d < ZERO:
        old, d = tuple(ZERO - v for v in old), ZERO - d
    if d <= _cos(SLERP_ANGLE):
        theta = F(math.acos(float(d)))
        a, b = _sin((ONE - w) * theta) / _sin(theta), _sin(theta * w) / _sin(theta)
        return tuple(a * o + b * n for o, n in zip(old, new))
    if ZERO < dot4(old, new):
        out = [(n - o) * w + o for o, n in zip(old, new)]
    else:
        out = [o - (o + n) * w for o, n in zip(old, new)]
    n = dot4(out, out)
    r = _step(_step(f32.rsqrt(n), n), n)
    return tuple(v * r for v in out)


def _axis_angle(axis, half) -> tuple:
    s = _sin(half)
    return axis[0] * s, axis[1] * s, axis[2] * s, _cos(half)


def _limit(v, limit):
    if limit < abs(v):
        return ZERO - limit if v < ZERO else limit
    return v


def _plane_angle(head, aim, keep, normal, limit):
    """The limited angle from the head's direction to the aim's, both flattened on a plane (keep: its two axes)."""
    h = tuple(head[i] if i in keep else ZERO for i in range(3))
    d = tuple(aim[i] if i in keep else ZERO for i in range(3))
    nh, nd = _sq(h), _sq(d)
    if not (EPSILON < nh and EPSILON < nd):
        return ZERO
    h, d = _unit2(h, nh), _unit2(d, nd)
    h, d = _unit1(h, _sq(h)), _unit1(d, _sq(d))
    triple = ((d[1] * h[0] - d[0] * h[1]) * normal[2] + (d[0] * h[2] - d[2] * h[0]) * normal[1]
              + (d[2] * h[1] - d[1] * h[2]) * normal[0])
    return _limit(_wrap(_angle(d, h, triple)), limit)


def _eye(target, model_eye, local_eye, w) -> tuple:
    """FUN_005556f0 and FUN_00556070: the eye's local rotation turned to the target, within EYE_LIMIT."""
    inv = invert(model_eye)
    d = (target[0] - model_eye[0], target[1] - model_eye[1], target[2] - model_eye[2])
    d = _unit2(d, _sq(d))
    fwd = rot(Z_AXIS, model_eye[4:8])
    axis = (fwd[1] * d[2] - fwd[2] * d[1], fwd[2] * d[0] - fwd[0] * d[2], fwd[0] * d[1] - fwd[1] * d[0])
    axis = _unit2(axis, _sq(axis))
    fwd, d = _unit1(fwd, _sq(fwd)), _unit1(d, _sq(d))
    triple = ((d[1] * fwd[0] - d[0] * fwd[1]) * axis[2] + (d[0] * fwd[2] - d[2] * fwd[0]) * axis[1]
              + (d[2] * fwd[1] - d[1] * fwd[2]) * axis[0])
    angle = _limit(_angle(d, fwd, triple), EYE_LIMIT)
    q = tuple(local_eye[4:8])
    return blend(q, qmul(q, _axis_angle(rot(axis, inv[4:8]), angle / TWO)), w)


def evaluate(rig: rigmod.Rig, local: np.ndarray, world, prev: State, dt, aim: Aim | None,
             offset=(0.0, 0.0, 0.0)) -> tuple[np.ndarray, State]:
    """The node's output and new state for its child's output (float32 (n, 12)), the Sim's world matrix (16 floats),
    the state the previous update left and the object looked at (None: no target, the weight fades out)."""
    dt, world = F(dt), [F(v) for v in world]
    target = tuple(F(v) for v in prev.target)
    if aim is None:
        w = prev.weight - dt / WEIGHT_TIME
    else:
        m = [[F(v) for v in row] for row in aim.world]
        if aim.slot is None:
            target = tuple(m[3][:3])
            if not any(abs(F(v)) > OFFSET_GATE for v in offset):
                # No slot and no offset: the object's origin, raised to three quarters of its bounding box.
                if aim.box is None:
                    raise NotImplementedError('look-at target on an object without slot, offset and bounding box')
                low, high = ([F(v) for v in row] for row in aim.box)
                base = low[0] * m[0][1] + m[3][1] + low[1] * m[1][1] + low[2] * m[2][1]
                target = (target[0], base + (high[1] - low[1]) * BOX_HEIGHT, target[2])
        else:
            s = [F(v) for v in aim.slot[3]]
            target = tuple(s[0] * m[0][i] + s[1] * m[1][i] + s[2] * m[2][i] + s[3] * m[3][i] for i in range(3))
        if any(abs(F(v)) > OFFSET_GATE for v in offset):
            turned = rot([F(v) for v in offset], frame_of([v for row in m for v in row])[4:8])
            target = tuple(t + o for t, o in zip(target, turned))
        w = dt / WEIGHT_TIME + prev.weight
    w = min(ONE, w if w >= ZERO else ZERO)

    n = len(local)
    frames = [[F(v) for v in row] for row in local]
    model: list = [None] * n
    rebuild(rig, frames, model, range(n))
    rest_local = [[*rig.pos[i], 1.0, *rig.rot[i], *rig.scale[i], 1.0] for i in range(n)]
    rest_local = [[F(v) for v in row] for row in rest_local]
    rest: list = [None] * n
    rebuild(rig, rest_local, rest, range(n))

    if 'b__Neck__' not in rig.names:
        # A rig with b__Neck0..3__ (pets) takes another routine (FUN_00556550), not reproduced yet.
        raise NotImplementedError('look-at on a rig without b__Neck__')
    spine, neck, head = rig.index('b__Spine1__'), rig.index('b__Neck__'), rig.index('b__Head__')
    eye_area = rig.index('b__EyeArea__')
    wf = frame_of(world)
    winv = invert(wf)
    target_model = xform(target, winv)

    # The rest pose's turn from the spine's forward to the head's.
    c, e = rot(Z_AXIS, rest[spine][4:8]), rot(Z_AXIS, rest[head][4:8])
    cross = (e[2] * c[1] - e[1] * c[2], e[0] * c[2] - e[2] * c[0], e[1] * c[0] - e[0] * c[1])
    a, b = _unit1(c, _sq(c)), _unit1(e, _sq(e))
    triple = ((b[1] * a[0] - b[0] * a[1]) * cross[2] + (b[0] * a[2] - b[2] * a[0]) * cross[1]
              + (b[2] * a[1] - b[1] * a[2]) * cross[0])
    q0 = _axis_angle(cross, _angle(b, a, triple) / TWO)

    eye_world = xform(model[eye_area][0:3], wf)
    aim_dir = (target[0] - eye_world[0], target[1] - eye_world[1], target[2] - eye_world[2])
    length = _sq(aim_dir)
    if ZERO < length:
        aim_dir = _unit2(aim_dir, length)
    aim_dir = rot(aim_dir, winv[4:8])
    head_fwd = rot(Z_AXIS, model[head][4:8])
    spine_fwd = rot(rot(Z_AXIS, model[spine][4:8]), q0)
    yaw_limit, pitch_limit, roll_limit = YAW_LIMIT * RADIANS, PITCH_LIMIT * RADIANS, ROLL_LIMIT * RADIANS

    # How far the animation already turns the head from the spine: the look-at fades with it.
    a, b = _unit1(spine_fwd, _sq(spine_fwd)), _unit1(head_fwd, _sq(head_fwd))
    h, s = head_fwd, spine_fwd
    triple = ((h[1] * s[0] - h[0] * s[1]) * (b[1] * a[0] - b[0] * a[1])
              + (h[0] * s[2] - h[2] * s[0]) * (b[0] * a[2] - b[2] * a[0])
              + (h[2] * s[1] - h[1] * s[2]) * (b[2] * a[1] - b[1] * a[2]))
    deviation = _wrap(_angle(b, a, triple))

    pitch = _plane_angle(head_fwd, aim_dir, (1, 2), X_AXIS, pitch_limit)
    yaw = _plane_angle(head_fwd, aim_dir, (0, 2), Y_AXIS, yaw_limit)
    if ZERO < pitch:
        t = abs(yaw) / yaw_limit
        pitch = (pitch * PITCH_AT_FULL_YAW - pitch) * (t * t) + pitch
    k = min(ONE, abs(deviation * DEVIATION_GAIN))
    fade = k * DEVIATION_FADE
    pitch_out = smooth(prev.pitch, (ZERO - pitch) * fade + pitch, dt, SMOOTH_TIME, pitch_limit * TWO)
    yaw_out = smooth(prev.yaw, (ZERO - yaw) * fade + yaw, dt, SMOOTH_TIME, yaw_limit * TWO)
    yaw_out = min(yaw_limit, max(ZERO - yaw_limit, yaw_out))

    # Roll: the head tilts against the yaw, never less than the animation already tilts it that way.
    r = rot(Y_AXIS, frames[head][4:8])
    r = (r[0], r[1], ZERO)
    delta = ZERO
    if EPSILON < _sq(r):
        r = _unit2(r, _sq(r))
        u, r = _unit1(Y_AXIS, _sq(Y_AXIS)), _unit1(r, _sq(r))
        cur = _wrap(_angle(r, u, (r[1] * u[0] - r[0] * u[1]) * ONE))
        f = (yaw_out / YAW_LIMIT) * ROLL_GAIN
        want = ((_sign(f) * -ONE) * (ONE - abs(f))) * roll_limit
        if _sign(want) == _sign(cur):
            want = min(want, cur) if ZERO > _sign(want) else max(want, cur)
        delta = want - cur
    roll_out = smooth(prev.roll, delta, dt, SMOOTH_TIME, roll_limit * TWO)
    weight = w
    if not ONE - fade > w:
        w = ONE - fade

    half_pitch, half_yaw = (pitch_out * HALF) / TWO, (yaw_out * HALF) / TWO
    p = _axis_angle(X_AXIS, half_pitch)
    q = tuple(frames[neck][4:8])
    y = _axis_angle(rot(Y_AXIS, invert(model[neck])[4:8]), half_yaw)
    frames[neck][4:8] = blend(q, qmul(qmul(q, p), y), w)
    rebuild(rig, frames, model, range(neck, head + 1))

    q = tuple(frames[head][4:8])
    y = _axis_angle(rot(Y_AXIS, invert(model[head])[4:8]), half_yaw)
    frames[head][4:8] = blend(q, qmul(qmul(qmul(q, p), y), _axis_angle(Z_AXIS, roll_out / TWO)), w)

    eyes = [rig.index(name) if name in rig.names else -1 for name in ('b__LeftEye__', 'b__RightEye__')]
    if min(eyes) >= 0:
        rebuild(rig, frames, model, range(neck, max(eyes) + 1))
        for eye in eyes:
            frames[eye][4:8] = _eye(target_model, model[eye], frames[eye], w)

    out = np.array(frames, np.float32)
    out[:, 3], out[:, 11] = local[:, 3], local[:, 11]
    return out, State(target, weight, k, yaw_out, pitch_out, roll_out)
