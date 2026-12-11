"""The IK targets a clip node leaves in its pose (FUN_0054e950, TS3W.exe 1.67), for the IK node to solve
(engine/ik.py).

The simulation side gives the clip node, per rig IK chain, up to 11 records `{object id, slot bone, N}`: the targets
of the clip's IK table bound to objects through the Jazz actors (FUN_005695a0). Right after the clip is sampled,
each chain gets one group:

- its offset is the clip's own `<chain>_slotOffset` bone (position and rotation of the local pose), its weight 1 when
  the chain has that bone (0 otherwise), its mask the chain's `slotInfo` bone;
- a record with an object and a slot becomes a target when the chain's `Info<N+1>` bone has a positive local
  position z (times the clip's bone mask at that bone, when it has one; the IK node itself drops weights up to
  2^-16 later): the weight is that z, the rotation that bone's local rotation, the position zero;
- a world target: when the rig has a `world_offset` bone and the record names the Sim itself with the slot
  `rootWorld`, `L_footWorld` or `R_footWorld`, the target is that bone of the clip (with the additive buffer
  added, as the additive node adds it) composed with `world_offset`, on no object and no slot: where the clip puts
  the root and the feet in the Sim's model space;
- the group goes into the table only with a weight and targets.

Not here: the lookup that drops a target on another object the game cannot find (`exists`).
docs/albero-pose.md; `python tools/iktargets.py <rec>` checks every clip node of a recording.
"""
from __future__ import annotations

import numpy as np

from . import f32, ik, pkg
from . import rig as rigmod
from .f32 import F

RECORDS = 11            # per chain in the clip node (+0x28, 0x10 bytes each)
NO_SLOT = -1
WORLD_OFFSET, WORLD_BONES = 'world_offset', ('rootWorld', 'L_footWorld', 'R_footWorld')
HALF, ONE = F(0.5), F(1.0)


def _with_deltas(bone: np.ndarray, delta: np.ndarray) -> list:
    """A world bone plus the additive buffer (FUN_0054e950's own loop): position and scale summed, the quaternion
    summed and normalised by rsqrt with one Newton step when its norm is above 1e-12."""
    out = [F(d) + F(b) for b, d in zip(bone, delta)]
    x, y, z, w = out[4:8]
    n = ((w * w + y * y) + z * z) + x * x
    if ik.TINY < n:
        r = f32.rsqrt(n)
        k = (ONE - r * r * n) * HALF * r + r
        out[4:8] = [k * x, k * y, k * z, k * w]
    return out


def world_frames(rig: rigmod.Rig, local: np.ndarray, additive: np.ndarray | None) -> dict[int, list]:
    """{bone: frame (12 floats)} of the world bones in the Sim's model space, or {} without `world_offset`."""
    names = {name: i for i, name in enumerate(rig.names)}
    offset = names.get(WORLD_OFFSET)
    if offset is None:
        return {}
    out = {}
    for name in WORLD_BONES:
        bone = names.get(name)
        if bone is None:
            continue
        frame = [F(v) for v in local[bone]]
        if additive is not None:
            frame = _with_deltas(frame, additive[bone])
        out[bone] = ik.compose(frame, [F(v) for v in local[offset]])
    return out


def clip_groups(rig: rigmod.Rig, local: np.ndarray, records: list[list[tuple[int, int, int]]], own: int,
                additive: np.ndarray | None = None, exists=lambda object_id: True,
                mask: np.ndarray | None = None) -> dict[int, ik.Group]:
    """{chain index: group} for a clip node's local pose (n, 12) and its records per chain ((object id, slot, N)).
    `own` is the Sim's object id, `additive` the pose's additive buffer (n, 12) if any, `exists` the lookup of a
    target's object, `mask` the clip's per-bone weights when the node has a bone mask."""
    worlds = world_frames(rig, local, additive)
    out = {}
    for c, chain in enumerate(rig.chains):
        offset = chain.slot_offset
        group = ik.Group([], local[offset, 0:3].copy() if offset != -1 else np.zeros(3, np.float32),
                         local[offset, 4:8].copy() if offset != -1 else np.array(ik.IDENTITY, np.float32),
                         ik.ONE if offset != -1 else ik.ZERO, ik.ZERO, chain.slot_info)
        for object_id, slot, n in records[c] if c < len(records) else ():
            if object_id == 0 or slot == NO_SLOT:
                continue
            info = chain.info[n] if 0 <= n < len(chain.info) else -1
            if info == -1:
                continue
            w = F(local[info, 2])
            if mask is not None:
                w = w * (F(mask[info]) if 0 <= info < len(mask) else F(-1.0))
            if not w > ik.ZERO or not (object_id == own or exists(object_id)):
                continue
            if slot in worlds and object_id == own:
                frame = worlds[slot]
                target = ik.Target(np.array(frame[4:8], np.float32), np.array(frame[0:3], np.float32), 0, NO_SLOT, w,
                                   info)
            else:
                target = ik.Target(local[info, 4:8].copy(), np.zeros(3, np.float32), object_id, slot, w, info)
            group.targets.append(target)
            group.weight_sum = F(group.weight_sum + w)
        if group.weight_sum > ik.ZERO and group.weight > ik.ZERO:
            out[c] = group
    return out


CHAINS = 6              # request records in a pose's table (+0x44, 0x3020 bytes each)


def table() -> list[ik.Request]:
    return [ik.Request(ik.ZERO) for _ in range(CHAINS)]


def append(requests: list[ik.Request], chain: int, group: ik.Group) -> None:
    """FUN_005754c0: a group with a weight and targets joins its chain's request."""
    if group.weight > ik.ZERO and group.weight_sum > ik.ZERO:
        r = requests[chain]
        r.groups.append(group)
        r.total = F(r.total + group.weight)


def clip_table(groups: dict[int, ik.Group]) -> list[ik.Request]:
    """The table a clip node leaves: its groups (clip_groups), in chain order."""
    out = table()
    for c, g in sorted(groups.items()):
        append(out, c, g)
    return out


def _copy(g: ik.Group, weight, targets: list[ik.Target]) -> ik.Group:
    total = ik.ZERO
    for t in targets:                       # FUN_00574960: the sum again, in order
        total = F(t.weight + total)
    return ik.Group(targets, g.offset_pos, g.offset_quat, F(weight), total, g.mask)


def mix_in(dst: list[ik.Request], src: list[ik.Request], weight, remaining: np.ndarray | None = None,
           mask: np.ndarray | None = None) -> None:
    """FUN_0057e880, the mixer's copy of one layer's table: a group without a slotInfo bone is dropped; the group's
    weight is multiplied by the layer weight, then by what the layers before left at its slotInfo bone and by the
    layer's mask there; each target's weight by the remaining weight and the mask at its Info bone, then by the
    layer weight."""
    weight = F(weight)
    for c, request in enumerate(src):
        for g in request.groups:
            if g.mask == -1:
                continue
            w = F(g.weight) * weight
            if remaining is not None:
                w = remaining[g.mask] * w
            if mask is not None:
                w = mask[g.mask] * w
            targets = []
            for t in g.targets:
                tw = F(t.weight)
                if remaining is not None:
                    tw = remaining[t.info] * tw
                if mask is not None:
                    tw = mask[t.info] * tw
                targets.append(ik.Target(t.quat, t.pos, t.object_id, t.slot, weight * tw, t.info))
            append(dst, c, _copy(g, w, targets))


def blend_in(dst: list[ik.Request], src: list[ik.Request], weight) -> None:
    """FUN_0057ea50, the two-clip blend's copy of one child's table: each group's weight times the child's."""
    for c, request in enumerate(src):
        for g in request.groups:
            append(dst, c, ik.Group(g.targets, g.offset_pos, g.offset_quat, F(g.weight) * F(weight), g.weight_sum,
                                    g.mask))


def clip_records(ik_table: list[list[tuple[int, str, str]]], actors: dict[int, int], rigs: dict[int, rigmod.Rig],
                 chains: int) -> list[list[tuple[int, int, int]]]:
    """The records the simulation side gives a clip node (FUN_005695a0), per chain in the clip's table order:
    (object bound to the Jazz actor the target names, index of the slot bone in that object's rig, N).
    `ik_table` is engine.clip.ik_table of the clip, `actors` {FNV32 of the actor name: object id} of the driver
    that plays it, `rigs` {object id: rig}. An actor nobody bound gives object 0, a bone the rig lacks slot -1."""
    out = []
    for c in range(chains):
        records = []
        for n, actor, slot in ik_table[c] if c < len(ik_table) else ():
            object_id = actors.get(pkg.fnv32(actor), 0)
            rig = rigs.get(object_id)
            bone = rig.bone_index(slot) if rig is not None else -1
            records.append((object_id, bone, n))
        out.append(records[:RECORDS])
    return out
