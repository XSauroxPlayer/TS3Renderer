"""The drawing side of one object's animation (FUN_00940b10 and the nodes below it), from the pose trees the simulation
sends (engine/tree.py) to the local pose drawn: docs/albero-pose.md, "Dal thread di simulazione al disegno".

Each update receives the records of two simulation frames, the older S - 1 and the newer S, each a `u32 flags` and
a tree, and the interpolation between them:
- the newer record's flag bit 2, a negative interpolation or no older tree: the newer tree alone;
- else the frame blend of the two (FUN_0054daf0), weights 1 - interp and interp;
- record flag bit 1 (the newer record's alone, either record's for the blend): each tree is taken from the object's
  pose cache, evaluated and kept there first when missing. Else each tree is evaluated in the blend.

The cache (FUN_00573ea0, FUN_00573f20) has two places. A lookup of frame f empties every place whose frame u has
f - u > 2; a frame kept takes the place with the oldest frame. A dirty object (FUN_00573820) empties it at the
start of the update (FUN_00573f80).

Context states chain from update to update (docs/albero-pose.md): every node of an update reads what the object's
previous evaluating update left (0 for a state that update left none of); the last node of the update to leave a
state is the one read next. An update that evaluates no tree (cached frames only) keeps them as they were.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from . import blend, heading, ik, iktargets, lookat, mixer, pets, pkg, pose, tree
from . import clip as clipmod
from . import rig as rigmod
from .f32 import F

ALONE, CACHED = 4, 2                    # record flag bits
IK_WEIGHT, HEADING_ANGLE, SIDE_ANGLE, BREATH_PHASE = 0x90, 0x9C, 0xA0, 0xD0     # context states (read offsets)
CACHE_PLACES, CACHE_REACH = 2, 2
BREATH_IDLE = 0x100                     # species flags & 0xCF00: no breathing


class Unsupported(NotImplementedError):
    """A node or input the poser does not reproduce."""


@dataclass
class Context:
    """What the game hands an object's trees in one update: the evaluation context's in half and the lookups."""
    world: np.ndarray                   # 16 floats (+0x00): the object's world matrix
    dt: F                               # +0x50
    flags: int                          # byte +0x54 (bit 1: active)
    clock: float | None = None          # the breathing clock
    drop: F = F(0.0)                    # +0x114 (0 in every recording)
    dirty: bool = False                 # FUN_00573820: the pose cache is emptied first
    # The other objects: (object id, slot) -> (world, slot matrix) or None (engine/ik.py), and the look-at's target.
    resolve: Callable | None = None
    aim: Callable[[int, int], lookat.Aim | None] | None = None
    phase: F | None = None              # the breathing phase the game draws when the state is 0


@dataclass
class Frames:
    """The two simulation frames one update receives (the TREE record: cur is the older, prev the newer)."""
    frame: int                          # S, the newer frame
    older: tree.Node | None
    older_flags: int
    newer: tree.Node | None
    newer_flags: int
    interp: float


@dataclass
class States:
    floats: dict[int, F] = field(default_factory=dict)
    look: lookat.State | None = None

    def float(self, at: int) -> F:
        return self.floats.get(at, F(0.0))


NO_LOOK = lookat.State((F(0.0),) * 3, *(F(0.0),) * 5)


class Assets:
    """The game's resources the nodes read, loaded once."""
    def __init__(self) -> None:
        self._lib: pkg.Library | None = None
        self._jazz: pkg.Library | None = None
        self.rigs: dict[int, rigmod.Rig] = {}
        self.clips: dict[int, clipmod.Clip | None] = {}
        self.masks: dict[int, np.ndarray] = {}
        self._species: dict[int, tuple] | None = None

    @property
    def lib(self) -> pkg.Library:
        if self._lib is None:
            self._lib = pkg.game()
        return self._lib

    def rig(self, instance: int) -> rigmod.Rig:
        if instance not in self.rigs:
            self.rigs[instance] = rigmod.read(self.lib.get(pkg.RIG, instance))
        return self.rigs[instance]

    def clip(self, instance: int) -> clipmod.Clip | None:
        if instance not in self.clips:
            data = self.lib.get(pkg.CLIP, instance)
            self.clips[instance] = clipmod.read(data) if data else None
        return self.clips[instance]

    def mask(self, instance: int) -> np.ndarray:
        if instance not in self.masks:
            if self._jazz is None:
                self._jazz = pkg.jazz()
            data = self._jazz.get(pkg.TRACK_MASK, instance)
            if data is None:
                raise Unsupported(f'track mask {instance:016X} not found')
            self.masks[instance] = blend.read_mask(data)
        return self.masks[instance]

    def breath_tuning(self, flags: int) -> tuple | None:
        if self._species is None:
            self._species = {}
            for path in reversed(pkg.game_packages()):       # a later pack's entry is not wanted over Pets'
                for e in pkg.read_index(path):
                    if e.type == pets.SPECIES_DEFINITIONS and e.group == 0x48000000:
                        self._species.update(pets.species_breathing(pkg.read(e)))
        return self._species.get(flags)


def _instance(key: bytes) -> int:
    """A key as the record keeps it (type, group, instance) -> the instance."""
    return int.from_bytes(key[8:16], 'little')


def _type(key: bytes) -> int:
    return int.from_bytes(key[0:4], 'little')


def _signed(v: int) -> int:
    return v - (1 << 32) if v & 0x80000000 else v


class Cache:
    """The object's pose cache: two places of (frame, pose)."""
    def __init__(self) -> None:
        self.places: list[tuple[int, np.ndarray | None]] = [(0, None)] * CACHE_PLACES

    def clear(self) -> None:
        self.places = [(0, None)] * CACHE_PLACES

    def find(self, frame: int) -> np.ndarray | None:
        for k, (u, p) in enumerate(self.places):
            if frame >= u and frame - u > CACHE_REACH:
                self.places[k] = (0, None)
            if self.places[k][0] == frame:
                return self.places[k][1]
        return None

    def keep(self, frame: int, local: np.ndarray) -> None:
        oldest = 0
        for k, (u, _) in enumerate(self.places):
            if u <= self.places[oldest][0]:
                oldest = k
        self.places[oldest] = (frame, local)

    def holds(self, frame: int) -> bool:
        return any(u == frame and p is not None for u, p in self.places)


class Poser:
    """One object's drawing side."""
    def __init__(self, assets: Assets, rig: rigmod.Rig, own: int, body_shape: np.ndarray | None = None,
                 states: States | None = None) -> None:
        self.assets, self.rig, self.own, self.body_shape = assets, rig, own, body_shape
        self.bones = len(rig.names)
        self.cache = Cache()
        self.incoming = states or States()      # what the previous evaluating update left
        self.outgoing = States()
        self.started = False                    # this update evaluated a tree
        self.ctx: Context | None = None
        self.evaluated: list[tuple[int, np.ndarray]] = []     # (frame, pose) of the trees this update evaluated

    # -- the update ---------------------------------------------------------------------------------------------------

    def update(self, ctx: Context, frames: Frames) -> np.ndarray:
        """The local pose (n, 12) drawn for this update."""
        self.ctx, self.started, self.evaluated = ctx, False, []
        if ctx.dirty:
            self.cache.clear()
        alone = frames.newer_flags & ALONE or frames.interp < 0 or frames.older is None
        if alone:
            if frames.newer is None:
                raise Unsupported('no tree to draw')
            if frames.newer_flags & CACHED:
                out = self._from_cache(frames.newer, frames.frame)
            else:
                out = self._tree(frames.newer, frames.frame)
        else:
            if (frames.older_flags | frames.newer_flags) & CACHED:
                a = self._from_cache(frames.older, frames.frame - 1)
                b = self._from_cache(frames.newer, frames.frame)
            else:
                a = self._tree(frames.older, frames.frame - 1)
                b = self._tree(frames.newer, frames.frame)
            out = blend.frame_blend(a, b, F(frames.interp))
        if self.started:
            self.incoming, self.outgoing = self.outgoing, States()
        return np.asarray(out, np.float32)

    def _from_cache(self, root: tree.Node, frame: int) -> np.ndarray:
        local = self.cache.find(frame)
        if local is None:
            local = self._tree(root, frame)
            self.cache.keep(frame, local)
        return local

    def _tree(self, root: tree.Node, frame: int) -> np.ndarray:
        if not self.started:
            self.started = True
            self.outgoing = States()
        self.root_deltas: dict[int, np.ndarray] = {}
        self._has_additive = any(n.type == tree.ADDITIVE for n in root.walk())
        local, _ = self._node(root)
        local = np.asarray(local, np.float32)
        self.evaluated.append((frame, local))
        return local

    # -- states -------------------------------------------------------------------------------------------------------

    def _read(self, at: int) -> F:
        return self.incoming.float(at)

    def _leave(self, at: int, value) -> None:
        self.outgoing.floats[at] = F(value)

    # -- masks --------------------------------------------------------------------------------------------------------

    def _mask(self, node: tree.Node) -> np.ndarray | None:
        """The mask of the pose a node returns (FUN_0054e950 and the nodes above a clip)."""
        if node.type == tree.CLIP:
            key2 = node.body.get('key2')
            if not key2 or not _instance(key2):
                return None
            if _type(key2) != pkg.TRACK_MASK or node.body['flags'] & tree.MIRRORED:
                raise Unsupported(f'clip mask of type {_type(key2):08X} or mirrored')
            return blend.clip_mask(self.assets.mask(_instance(key2)), self.bones)
        if node.type == tree.RESET:
            return np.zeros(self.bones, np.float32)
        kids = node.children
        if node.type == tree.BLEND and len(kids) == 2:
            return blend.merge_masks(self._mask(kids[0]), F(kids[0].weight), self._mask(kids[1]), F(kids[1].weight),
                                     self.bones)
        if node.type in (tree.BLEND, tree.LEAVING, tree.HEADING) and len(kids) == 1:
            return self._mask(kids[0])
        raise Unsupported(f'mask of node {node.type:08X}')

    def _layers(self, node: tree.Node) -> list[tuple[tree.Node, np.ndarray | None]]:
        """The mixer's layers it evaluates, with their masks: down to the first without one (FUN_00554ca0)."""
        out = []
        for layer in node.children:
            mask = self._mask(layer)
            out.append((layer, mask))
            if mask is None:
                break
        return out

    # -- nodes --------------------------------------------------------------------------------------------------------

    def _node(self, node: tree.Node) -> tuple[np.ndarray, list[ik.Request]]:
        """(local pose, IK target table) a node returns."""
        kind, kids, rig, ctx = node.type, node.children, self.rig, self.ctx
        if kind == tree.MIXER:
            layers = self._layers(node)
            outs = [self._node(layer) for layer, _ in layers]
            table = iktargets.table()
            remaining = np.ones(self.bones, np.float32)
            blended = (np.array(rig.flags, np.uint32) & mixer.BLENDED) != 0
            for (layer, mask), (_, kid_table) in zip(layers, outs):
                weight = F(layer.weight)
                iktargets.mix_in(table, kid_table, weight, remaining, mask)
                for b in np.nonzero(blended)[0]:
                    w = weight * remaining[b]
                    if mask is not None:
                        w = mask[b] * w
                    if w > mixer.ZERO:
                        remaining[b] = remaining[b] - w
            local = mixer.evaluate(rig, [(o, F(layer.weight), mask) for (layer, mask), (o, _) in zip(layers, outs)])
            return local, table
        if kind == tree.CLIP:
            return self._clip(node)
        if kind == tree.RESET:
            return pose.rest(rig), iktargets.table()      # FUN_005744a0
        outs = [self._node(k) for k in kids]
        if kind == tree.BLEND and len(kids) == 2:
            # The bones the node does not write keep the buffer's old content: NaN here (docs/albero-pose.md).
            local, _ = blend.evaluate(rig, outs[0][0], outs[1][0], F(kids[1].weight), self._mask(node))
            table = iktargets.table()
            for kid, (_, kid_table) in zip(kids, outs):
                iktargets.blend_in(table, kid_table, F(kid.weight))
            return local, table
        if len(kids) != 1:
            raise Unsupported(f'node {kind:08X} with {len(kids)} children')
        below, table = outs[0]
        if kind in (tree.BLEND, tree.LEAVING, tree.PET_PASS):
            return below, table
        if kind == tree.ADDITIVE:
            if self.body_shape is None:
                raise Unsupported('additive node without a body shape')
            return pose.add_deltas(below, self.body_shape), table
        if kind == tree.HEADING:
            return self._heading(node, below), table
        if kind in (tree.IK_ROOT, tree.IK_INNER):
            return self._ik(node, below, table), table
        if kind == tree.LOOK_AT:
            return self._look_at(node, below), table
        if kind == tree.ROOT_BIND:
            delta = next((self.root_deltas[id(n)] for n in node.walk() if id(n) in self.root_deltas),
                         heading.NO_ROOT_MOVE)
            return pets.root_bind(rig, below, delta, bool(ctx.flags & 2)), table
        if kind == tree.BREATHING:
            return self._breathing(node, below), table
        raise Unsupported(f'node {kind:08X}')

    def _clip(self, node: tree.Node) -> tuple[np.ndarray, list[ik.Request]]:
        key = node.body.get('key')
        clip = self.assets.clip(_instance(key)) if key else None
        # Morph curves (kind 7) drive no bone: a clip whose only undecoded curves are those is sampled.
        if clip is None or not all(kind == clipmod.MORPH for _, kind, _ in clip.skipped):
            raise Unsupported(f'clip {_instance(key) if key else 0:016X} not read')
        local = pose.sample(self.rig, clip, F(node.body['time']), mirrored=bool(node.body['flags'] & tree.MIRRORED))
        records = [[(object_id, _signed(slot), n) for object_id, slot, n in chain] for chain in node.body['ik']]
        groups = iktargets.clip_groups(self.rig, local, records, self.own, self._additive, mask=self._mask(node))
        return local, iktargets.clip_table(groups)

    @property
    def _additive(self) -> np.ndarray | None:
        """The buffer a clip's pose carries: the body shape in a tree with an additive node (measured)."""
        return self.body_shape if self._has_additive else None

    def _heading(self, node: tree.Node, below: np.ndarray) -> np.ndarray:
        ctx, b = self.ctx, node.body
        r = heading.evaluate(self.rig, below, b[0x50], b[0x38], self._read(HEADING_ANGLE), ctx.dt,
                             bool(ctx.flags & heading.ACTIVE), b[0x3C], self._read(SIDE_ANGLE), b[0x54] != 0)
        previous = self._read(HEADING_ANGLE)
        self._leave(HEADING_ANGLE, r.angle if r.angle is not None else previous)
        # Only the pets' modes write the side angle; the out half of the context starts at 0.
        self._leave(SIDE_ANGLE, r.side if r.side is not None else
                    self._read(SIDE_ANGLE) if r.angle is None else F(0.0))
        if r.root is not None:
            self.root_deltas[id(node)] = r.root
        return r.local

    def _ik(self, node: tree.Node, below: np.ndarray, table: list[ik.Request]) -> np.ndarray:
        ctx, b = self.ctx, node.body
        weight = ik.smooth(b[0x24], self._read(IK_WEIGHT), ctx.dt)
        self._leave(IK_WEIGHT, weight)
        if ctx.resolve is None and any(r.groups for r in table):
            raise Unsupported('IK targets without a scene')
        return ik.evaluate(self.rig, below, table, self.own, node.type == tree.IK_INNER, ctx.resolve, ctx.world,
                           weight if b[0x28] else None, ctx.drop)

    def _look_at(self, node: tree.Node, below: np.ndarray) -> np.ndarray:
        ctx, b = self.ctx, node.body
        object_id, slot = b[0x40], b[0x48]
        aim = None
        if object_id:
            if ctx.aim is None:
                raise Unsupported('look-at target without a scene')
            aim = ctx.aim(object_id, slot)
        start = self.incoming.look or NO_LOOK
        local, after = lookat.evaluate(self.rig, below, ctx.world, start, ctx.dt, aim, b[0x30])
        self.outgoing.look = after
        return local

    def _breathing(self, node: tree.Node, below: np.ndarray) -> np.ndarray:
        ctx, flags = self.ctx, node.body[0x34]
        previous = self._read(BREATH_PHASE)
        if previous == 0:           # the game draws a random phase
            if ctx.phase is None:
                raise Unsupported('breathing without a phase')
            previous = F(ctx.phase)
        self._leave(BREATH_PHASE, previous)
        if flags & 0xCF00 == BREATH_IDLE or not ctx.flags & 2:
            return below
        if ctx.clock is None:
            raise Unsupported('breathing without a clock')
        return pets.breathing(self.rig, below, ctx.clock, previous, node.body[0x30], self.assets.breath_tuning(flags))
