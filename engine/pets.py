"""Pose nodes found only in pets' trees (Pets), bit for bit.

- 0B1DC7DC (vtable FC2848, FUN_00562970), above the IK limbs: passes its child's pose in every recorded node.
- 0BFF764E (vtable FC29A8, FUN_00565980), below it: `root_bind`.
- 0BB6D0A5 (vtable FC2950, FUN_005655e0), between the additive and the mixer: a pet's breathing, `breathing`.
"""
from __future__ import annotations

import numpy as np

from . import rig as rigmod

F = np.float32
ROOT_BIND = 'b__root_bind__'


def root_bind(rig: rigmod.Rig, local: np.ndarray, delta: np.ndarray, active: bool) -> np.ndarray:
    """FUN_00565980: when the context asks (flag byte +0x54, bit 1) and the pose's root delta (RigPose +0x19B10:
    quaternion x y z w, then a vector of four floats) is not the identity, b__root_bind__ turns by it (q ⊗ d)
    and moves by the vector, all four floats."""
    out = np.array(local, np.float32)
    d = [F(v) for v in delta[:8]]
    identity = d[0] == 0 and d[1] == 0 and d[2] == 0 and d[3] == F(1) and d[4] == 0 and d[5] == 0 and d[6] == 0
    if not active or identity:
        return out
    b = rig.bone_index(ROOT_BIND)          # by the hash of the lower-case name: the rigs spell it b__ROOT_bind__
    if b < 0:
        return out
    x, y, z, w = (F(v) for v in out[b, 4:8])
    dx, dy, dz, dw = d[0:4]
    out[b, 4] = (z * dy - y * dz) + x * dw + w * dx
    out[b, 5] = (x * dz - z * dx) + y * dw + w * dy
    out[b, 6] = (y * dx - x * dy) + z * dw + w * dz
    out[b, 7] = w * dw - (z * dz + y * dy + x * dx)
    out[b, 0:4] = out[b, 0:4] + np.array(d[4:8], np.float32)
    return out


SPECIES_DEFINITIONS = 0x095576E0      # "CAS/SpeciesDefinition": one per pack (Pets: group 0x48000000)
CHEST = 'b__Chest__'
TWO_PI = F(6.2831854820251465)         # 0xFC2944
HALF = F(0.5)                          # 0xF9B5B4
DEFAULT_AMPLITUDE, DEFAULT_PERIOD = F(0.08), F(1.0)


def species_breathing(data: bytes) -> dict[int, tuple[F, F, F]]:
    """{age | species flags: (amplitude y, amplitude z, period)} of a SpeciesDefinition resource: u32 version, u32
    count, then per entry u32 flags, the rig name and a clip name (7-bit length strings), 15 floats (the breathing
    at 7, 8, 9: the game's entry +0x3C, +0x40, +0x44) and three resource keys of 16 bytes."""
    import struct
    _version, count = struct.unpack_from('<2I', data, 0)
    at, out = 8, {}
    for _ in range(count):
        flags = struct.unpack_from('<I', data, at)[0]
        at += 4
        for _ in range(2):
            at += 1 + data[at]
        f = struct.unpack_from('<15f', data, at)
        at += 60 + 48
        out.setdefault(flags, (F(f[7]), F(f[8]), F(f[9])))
    return out


def breathing(rig: rigmod.Rig, local: np.ndarray, clock: float, phase: float, rate: float,
              tuning: tuple[F, F, F] | None) -> np.ndarray:
    """FUN_005655e0 (pets only: flags & 0xCF00 != 0x100, when the context asks, +0x54 bit 1): b__Chest__ scale
    becomes (1, v * amplitude y + 1, v * amplitude z + 1, 1) with v = sin(2π / (rate · period) · clock − phase)
    + 0.5. The x87 runs at 24 bits there (Direct3D's setting): the division, product and difference round to
    float each, fsin is exact to the extended format whatever the precision, and the sum with 0.5 rounds once.
    Measured: 1044 of 1044 breaths of the cat equal to the bit."""
    import math
    out = np.array(local, np.float32)
    b = rig.bone_index(CHEST)
    if b <= 0:                         # the game tests 0 < index
        return out
    amp_y, amp_z, period = tuning if tuning is not None else (DEFAULT_AMPLITUDE, DEFAULT_AMPLITUDE, DEFAULT_PERIOD)
    x = F(F(F(TWO_PI / (F(rate) * period)) * F(clock)) - F(phase))
    v = F(math.sin(float(x)) + float(HALF))
    out[b, 8:12] = [F(1), v * amp_y + F(1), v * amp_z + F(1), F(1)]
    return out
