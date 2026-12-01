"""The heading node (class 073BB514, FUN_0055e8a0 of TS3W.exe 1.67): neck and spine turned towards where the Sim is
going. Float32 in the game's operation order, as engine/ik.py.

The node passes its child's pose on. When the pose context asks for it (byte +0x54, bit 2) it takes the angle it
holds (+0x38), brings it into -pi..pi, keeps it within a quarter turn, approaches it from the angle of the previous
update (context +0x9c) and leaves the result in the context (+0x11c, with byte +0x160 set). In the modes (node
+0x50) 0x100, 0x10000, 0x900, 0xA00 and 0xB00 that angle then turns the neck and the lowest spine bone about their
second axis. Mode 0x800 turns nothing; the other modes (a second angle, node +0x3C, context +0xA0) have not been
met in a recording and are not here."""
from __future__ import annotations

import math

import numpy as np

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


def turn(q: np.ndarray, radians: F) -> np.ndarray:
    """The rotation by radians about the second axis, then q (0055EB91..0055EC1F)."""
    half = float(radians / TWO)
    s, c = F(math.sin(half)), F(math.cos(half))
    ax, ay, az = s * ZERO, ONE * s, s * ZERO
    x, y, z, w = (F(v) for v in q)
    return np.array([c * x + (z * ay - y * az) + w * ax,
                     c * y + (x * az - z * ax) + w * ay,
                     c * z + (y * ax - x * ay) + w * az,
                     w * c - (az * z + ay * y + ax * x)], np.float32)


def evaluate(rig: rigmod.Rig, local: np.ndarray, mode: int, wish: float, previous: float, dt: float,
             active: bool = True) -> tuple[np.ndarray, F | None]:
    """(the node's output, its angle or None when the context does not ask for it) for its child's output."""
    if not active:
        return local, None
    a = angle(wish, previous, dt)
    if mode in TURNING:
        local = local.copy()
        for name, share in TURNS:
            if name in rig.names:
                i = rig.index(name)
                local[i, 4:8] = turn(local[i, 4:8], a * share)
    elif mode != STILL:
        raise NotImplementedError(f'heading mode {mode:#x}')
    return local, a
