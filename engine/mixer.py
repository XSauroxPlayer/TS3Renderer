"""The mixer node (93DFFDC3, vtable FC238C, FUN_00554ca0), bit for bit: its children are layers, taken in list order.

Every bone starts with a remaining weight of 1. For each child and each bone whose rig flag has bit 0x20:
w = child weight (node +0x1C) * remaining, times the child's mask for the bone when the child's pose has one; when
w > 0 the remaining weight drops by w and the child's bone is added to the sum (FUN_00554be0): position and scale
child * w + sum, rotation w * child + sum, or sum - w * child when the dot (x*x' + z*z') + (y*y' + w*w') of child
and sum is negative. The first child without a mask is the last one read.

At the end (FUN_0057d150) a bone whose summed weight is above 0.005 is divided by it (times 1 / weight) and its
rotation normalised with rsqrt and two Newton steps; the others take the rig's rest pose.
"""
from __future__ import annotations

import numpy as np

from . import pose
from .f32 import F
from .rig import Rig

ZERO, ONE = F(0), F(1)
BLENDED = 0x20              # rig bone flag: the bone takes part in a blend
ENOUGH = np.frombuffer(bytes.fromhex('0ad7a33b'), '<f4')[0]      # 0.005 (0xFC24FC)


def evaluate(rig: Rig, layers: list[tuple[np.ndarray, np.float32, np.ndarray | None]]) -> np.ndarray:
    """The mixer's local pose (n, 12) from its children as (local pose, weight, mask or None), in list order."""
    out = pose.rest(rig)
    n = len(out)
    total = np.zeros((n, 12), np.float32)
    summed = np.zeros(n, np.float32)
    remaining = np.ones(n, np.float32)
    blended = (np.array(rig.flags, np.uint32) & BLENDED) != 0
    for local, weight, mask in layers:
        for i in np.nonzero(blended)[0]:
            w = F(weight) * remaining[i]
            if mask is not None:
                w = mask[i] * w
            if not w > ZERO:
                continue
            remaining[i] = remaining[i] - w
            bone, acc = local[i], total[i]
            m = bone[4:8] * acc[4:8]
            q = w * bone[4:8]
            acc[4:8] = acc[4:8] - q if (m[0] + m[2]) + (m[1] + m[3]) < ZERO else q + acc[4:8]
            acc[0:4] = bone[0:4] * w + acc[0:4]
            acc[8:12] = bone[8:12] * w + acc[8:12]
            summed[i] = summed[i] + w
        if mask is None:
            break
    for i in np.nonzero(summed > ENOUGH)[0]:
        inv = ONE / summed[i]
        out[i, 0:4] = inv * total[i, 0:4]
        out[i, 8:12] = total[i, 8:12] * inv
        out[i, 4:8] = pose.unit(inv * total[i, 4:8])
    return out
