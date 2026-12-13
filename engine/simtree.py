"""The pose tree the simulation side writes for one object at one frame (engine/tree.py's Node, the TREE record's
tree), from the object's tracks (engine/sequence.py) and the inputs around them: docs/albero-pose.md.

Under a fixed chain, per kind of object (measured on every recording):
- Sim: IK root > look-at > IK > additive > mixer;
- pet: IK root > look-at > FC2848 > root bind > IK > additive > breathing > mixer;
- other objects: the mixer alone.
The mixer holds the tracks' nodes as layers, highest priority first. Every node of the chain weighs 1.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Callable

from . import sequence as sq
from . import tree

SIM, PET, OBJECT = 'sim', 'pet', 'object'
NO_IK = [[(0, 0xFFFFFFFF, 0xFFFFFFFF)]]     # the records of a clip without an IK table
PET_BITS = 32                               # FC2848 and FC29A8 +0x30, in every recording
BREATH_BITS = {0x300: 0x20, 0x400: 0x40}    # FC2950 +0x34 is the species | this (cat, dog)


@dataclass
class Chain:
    """The inputs of the fixed chain."""
    own: int = 0                    # the object's id
    ik_wish: float = 1.0            # IK nodes +0x24: 1 but in walk and turn clips (routing)
    ik_applies: bool = True         # IK nodes byte +0x28
    look_target: int = 0            # look-at +0x40: the object looked at (the script's LookAtManager), 0 none
    look_slot: int = -1             # +0x48: a bone of that object's rig, -1 its origin
    look_offset: tuple = (0.0, 0.0, 0.0)    # +0x30: a point in the target's space
    species: int = 0                # pets: 0x300 cat, 0x400 dog
    breath_rate: float = 1.0        # FC2950 +0x30


def _signed_u32(v: int) -> int:
    return v & 0xFFFFFFFF


def node(out: sq.Out, records_of: Callable[[sq.Out], list],
         other: Callable[[sq.Out], tree.Node] | None = None) -> tree.Node:
    """A track's node. `records_of` gives a clip's IK records ((object id, slot, N) per chain,
    engine/iktargets.py clip_records), or None for a clip without an IK table; `other` the node of a controller that
    is not a clip, a blend or a reset (routing's heading)."""
    w = float(out.weight)
    if out.kind == 'clip':
        flags = tree.KEY | (tree.MASK_KEY if out.mask is not None else 0) | (tree.MIRRORED if out.mirrored else 0)
        records = records_of(out)
        ik = NO_IK if not records else [[(o, _signed_u32(s), _signed_u32(n)) for o, s, n in chain] for chain in records]
        return tree.Node(tree.CLIP, w, {'flags': flags, 'key': struct.pack('<IIQ', *out.key),
                                        'key2': struct.pack('<IIQ', *out.mask) if out.mask is not None else None,
                                        'time': float(out.time), 'step': float(out.step), 'ik': ik})
    if out.kind == 'blend':
        return tree.Node(tree.BLEND, w, {}, [node(c, records_of, other) for c in out.children])
    if out.kind == 'leaving':
        return tree.Node(tree.LEAVING, w, {0x40: (0.0, 0.0, 0.0, 1.0), 0x30: (0.0, 0.0, 0.0)},
                         [node(c, records_of, other) for c in out.children])
    if out.kind == 'reset':
        return tree.Node(tree.RESET, w)
    if other is not None:
        return other(out)
    raise NotImplementedError(f'track node {out.kind}')


def mixer(layers: dict[int, sq.Out], records_of: Callable[[sq.Out], list],
          other: Callable[[sq.Out], tree.Node] | None = None) -> tree.Node:
    """The mixer of the tracks' nodes {priority: node}."""
    m = tree.Node(tree.MIXER, 1.0)
    for priority in sorted(layers, reverse=True):
        m.priorities.append(priority)
        m.children.append(node(layers[priority], records_of, other))
    return m


def wrap(kind: str, below: tree.Node, chain: Chain) -> tree.Node:
    """The fixed chain of an object of `kind` around its mixer."""
    if kind == OBJECT:
        return below
    ik = {0x28: int(chain.ik_applies), 0x29: 0, 0x24: chain.ik_wish}
    inner = [tree.Node(tree.ADDITIVE, 1.0)]
    if kind == PET:
        inner.append(tree.Node(tree.BREATHING, 1.0, {0x30: chain.breath_rate,
                                                      0x34: chain.species | BREATH_BITS[chain.species]}))
    n = below
    for wrapper in reversed(inner):
        wrapper.children = [n]
        n = wrapper
    n = tree.Node(tree.IK_INNER, 1.0, dict(ik), [n])
    if kind == PET:
        pet = {0x30: PET_BITS, 0x34: chain.species, 0x28: chain.own, 0x38: 0}
        n = tree.Node(tree.ROOT_BIND, 1.0, dict(pet), [n])
        n = tree.Node(tree.PET_PASS, 1.0, {**pet, 0x40: (0, 0, 0, 0)}, [n])
    n = tree.Node(tree.LOOK_AT, 1.0, {0x30: tuple(chain.look_offset), 0x40: chain.look_target, 0x48: chain.look_slot},
                  [n])
    return tree.Node(tree.IK_ROOT, 1.0, dict(ik), [n])
