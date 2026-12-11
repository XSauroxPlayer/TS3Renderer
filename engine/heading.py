"""The heading node (class 073BB514, FUN_0055e8a0 of TS3W.exe 1.67): neck and spine turned towards where the Sim is
going. Float32 in the game's operation order, as engine/ik.py.

The node passes its child's pose on. When the pose context asks for it (byte +0x54, bit 2) it takes the angle it
holds (+0x38), brings it into -pi..pi, keeps it within a quarter turn, approaches it from the angle of the previous
update (context +0x9c) and leaves the result in the context (+0x11c, with byte +0x160 set). In the modes (node
+0x50) 0x100, 0x10000, 0x900, 0xA00 and 0xB00 that angle then turns the neck and the lowest spine bone about their
second axis. Mode 0x800 turns nothing.

The pets' modes (FUN_0055dd40: 0x200 to 0x700 and 0x4400) also hold a second angle, the side one (node +0x3C):
within an eighth of a turn in modes 0x200 and 0x600, else a quarter, approached in the same way from context +0xA0 and
left at +0x120. Signed by the node's byte +0x54 (0: +), it bends the spine: b__Neck0__ turns by (angle - side / 2) *
0.33, each of b__Spine0__ to b__Spine5__ (to Spine4 in mode 0x4400) by side / their count, and the pose's root delta
(+0x19B10, which the root bind above reads) becomes the turn by -side / 2 (0055EFA6..0055F7BB). Checked on mode 0x300
with byte +0x54 clear; the byte set turns the neck by a fixed pi / 6 and is not here, nor modes 0xD00, 0xE00, 0x4500
and 0x4600, which have paths of their own."""
from __future__ import annotations

import math

import numpy as np

from typing import NamedTuple

from . import rig as rigmod
from .f32 import F

ZERO, HALF, ONE, TWO = F(0.0), F(0.5), F(1.0), F(2.0)
PI = F(3.1415927410125732)              # DAT_00fc265c
TWO_PI = F(6.2831854820251465)          # DAT_00fc2660
INV_TWO_PI = F(0.15915493667125702)     # DAT_00fc2420
LIMIT = F(1.5707963705062866)           # DAT_00fc2664 (copied once to DAT_011ce48c)
TIME = F(0.10000000149011612)           # DAT_0104487c: twice the limit is crossed in this many seconds
TURNS = (('b__Neck__', F(0.6600000262260437)), ('b__Spine0__', F(0.33000001311302185)))   # DAT_00fc274c, 0107215c
TURNING, STILL = (0x100, 0x10000, 0x900, 0xA00, 0xB00), 0x800
ACTIVE = 2                              # the bit of the context's byte +0x54
PETS = (0x200, 0x300, 0x400, 0x500, 0x600, 0x700, 0x4400)   # FUN_0055dd40, less 0x800
NARROW = (0x200, 0x600)                 # their side angle is held to EIGHTH, the others' to LIMIT
EIGHTH = F(0.7853981852531433)          # DAT_00fc273c
NECK_SHARE = F(0.33000001311302185)     # DAT_0107215c, as the human spine's share
SPINE = tuple(f'b__Spine{i}__' for i in range(6))
NO_ROOT_MOVE = np.array([0, 0, 0, 1, 0, 0, 0, 0], np.float32)


class Result(NamedTuple):
    local: np.ndarray       # the node's output
    angle: F | None         # left at context +0x11c; None when the context does not ask for the node
    side: F | None          # pets: left at context +0x120
    root: np.ndarray | None  # pets: the root delta written at the end of the pose: quaternion xyzw, then a vector


def wrap(angle: float) -> F:
    """An angle in radians brought into -pi..pi (0055E910..0055E96B)."""
    turns = F(angle) * INV_TWO_PI
    part = turns - F(math.floor(float(turns)))
    if part > HALF:
        part = part - ONE
    part = part * TWO_PI
    return part - TWO_PI if part > PI else part


def held(value: F, limit: F) -> F:
    """value within -limit..limit, the game's way: by the sign of the differences."""
    low = F(-0.0) - limit
    value = value if low - value < ZERO else low
    return limit if limit - value < ZERO else value


def approach(previous: float, wish: F, dt: float, limit: F) -> F:
    """FUN_0055e1a0: previous moved towards wish by at most dt / TIME * limit."""
    return held(wish - F(previous), F(dt) / TIME * limit) + F(previous)


def angle(wish: float, previous: float, dt: float) -> F:
    """The node's angle for this update: what it leaves at context +0x11c."""
    return approach(previous, held(wrap(wish), LIMIT), dt, LIMIT * TWO)


def rotation(radians: F) -> tuple[F, F, F, F]:
    """The quaternion turning by radians about the second axis, as the game builds it (fsin, fcos of radians / 2)."""
    half = float(radians / TWO)
    s, c = F(math.sin(half)), F(math.cos(half))
    return s * ZERO, ONE * s, s * ZERO, c


def turn(q: np.ndarray, radians: F) -> np.ndarray:
    """The rotation by radians about the second axis, then q (0055EB91..0055EC1F)."""
    ax, ay, az, c = rotation(radians)
    x, y, z, w = (F(v) for v in q)
    return np.array([c * x + (z * ay - y * az) + w * ax,
                     c * y + (x * az - z * ax) + w * ay,
                     c * z + (y * ax - x * ay) + w * az,
                     w * c - (az * z + ay * y + ax * x)], np.float32)


def evaluate(rig: rigmod.Rig, local: np.ndarray, mode: int, wish: float, previous: float, dt: float,
             active: bool = True, side_wish: float = 0.0, side_previous: float = 0.0, flipped: bool = False) -> Result:
    """The node for its child's output. side_wish, side_previous and flipped are the pets' node +0x3C, context +0xA0
    and node byte +0x54."""
    if not active:
        return Result(local, None, None, None)
    a = angle(wish, previous, dt)
    if mode in TURNING:
        local = local.copy()
        for name, share in TURNS:
            if name in rig.names:
                i = rig.index(name)
                local[i, 4:8] = turn(local[i, 4:8], a * share)
        return Result(local, a, None, None)
    if mode == STILL:
        return Result(local, a, None, None)
    if mode not in PETS or flipped:
        raise NotImplementedError(f'heading mode {mode:#x}' + (' with node byte +0x54 set' if flipped else ''))
    limit = EIGHTH if mode in NARROW else LIMIT
    side = approach(side_previous, held(F(side_wish), limit), dt, limit * TWO)
    local = local.copy()
    if 'b__Neck0__' in rig.names:
        i = rig.index('b__Neck0__')
        local[i, 4:8] = turn(local[i, 4:8], (a - side * HALF) * NECK_SHARE)
    spine = SPINE[:5] if mode == 0x4400 else SPINE
    share = side / F(len(spine))
    for name in spine:
        if name in rig.names:
            i = rig.index(name)
            local[i, 4:8] = turn(local[i, 4:8], share)
    root = np.zeros(8, np.float32)
    root[:4] = rotation(side * F(-0.5))
    return Result(local, a, side, root)
