"""A scene played by the engine alone, from the scripts' Jazz calls to the bones each object draws: the chain
`engine/driver.py` (Jazz drivers) -> `engine/sequence.py` (tracks) -> `engine/simtree.py` (the simulation's pose
tree) -> `engine/poser.py` (the drawn pose), each piece checked against the game on its own.

One tick (`Scene.tick`) is the game's simulation frame: the scheduled drivers, then the animation step of every
object's tracks, then the tree each object sends. The scripts' calls (`set_actor`, `set_param`, `enter_state`,
`request_state`) go between ticks, as the game runs them after the step. `draw` gives each object's bone matrices.

What the game would take from elsewhere has a plain default here:
- chance (Random nodes, the choice among paths) is drawn from a seeded generator;
- a clip loads in one tick (the commonest case in the recordings);
- objects stand where they are put: no routing, so no heading node and IK wish weight 1;
- a Sim looks at nothing unless told (`look_at`);
- the record flags follow the measured rule: bit 1 (cache) unless the tree names another object;
- each draw comes right after its tick (interp 1).
"""
from __future__ import annotations

import random
import struct
from dataclasses import dataclass, field

import numpy as np

from . import clip as clipmod
from . import driver as drv
from . import iktargets, jazz, lookat, pkg, pose, poser, simtree, slots, tree
from . import sequence as sq
from .f32 import F

ALWAYS = 8                  # record flag bit 3, set in every record
MOVES = 2                   # bit of a clip resource's flags (header +0x1C): the clip carries its object along
ACTIVE = 2                  # the evaluation context's byte +0x54
LOAD_TICKS = (1, 0, 2)      # ticks a clip load takes, by the index tools/jazzwalk.py prints among its choices


def clip_info(lib: pkg.Library):
    """What the driver needs of a clip: (duration, whether it moves its object, its last needed event)."""
    cache: dict[tuple, tuple] = {}

    def info(key: tuple) -> tuple:
        if key not in cache:
            data = lib.get(key[0], key[2])
            if data is None:
                raise KeyError(f'clip {key[2]:016X} not in the game')
            c = clipmod.read(data)
            moves = bool(struct.unpack_from('<I', data, 0x1C)[0] & MOVES)
            cache[key] = (F(F(c.frame_count - 1) * F(c.frame_duration)), moves, clipmod.last_needed_event(data))
        return cache[key]
    return info


def replay(choices: list[int], fallback) -> tuple:
    """A driver's chance and load times (`choose(kind, weights)`, `load(clip key)`) from a list of outcomes, as
    tools/jazzwalk.py prints them: one per chance and one per load (an index into LOAD_TICKS), in the order the
    driver meets them. Past the list, chance comes from `fallback` and a load takes one tick."""
    given = iter(choices)

    def choose(kind: str, weights: list[float]) -> int:
        choice = next(given, None)
        return fallback(kind, weights) if choice is None else choice

    def load(key: tuple) -> int:
        choice = next(given, None)
        return 1 if choice is None else LOAD_TICKS[choice]
    return choose, load


def actor_name(name: int | str) -> int:
    return name if isinstance(name, int) else pkg.fnv32(name)


@dataclass
class Thing:
    """One object of the scene."""
    object_id: int
    kind: str                           # simtree.SIM, PET or OBJECT
    rig: object
    world: np.ndarray                   # (4, 4) float32, the object's world matrix
    tracks: sq.Tracks
    poser: poser.Poser
    chain: simtree.Chain
    trees: dict[int, tuple[tree.Node, int]] = field(default_factory=dict)     # frame -> (tree, record flags)
    matrices: np.ndarray | None = None  # (n, 4, 4) model matrices of its last draw


class Scene:
    def __init__(self, seed: int = 0, assets: poser.Assets | None = None) -> None:
        self.assets = assets or poser.Assets()
        self.random = random.Random(seed)
        self.things: dict[int, Thing] = {}
        self.drivers: list[drv.Driver] = []
        self.agenda: list[drv.Driver] = []      # the drivers the manager updates next tick, in order
        self.bound: dict[int, dict[int, int]] = {}      # id(driver) -> {actor name: object id}
        self.sync = sq.SyncRegistry()
        self.frame = 0
        self.slots = slots.Scene()
        self._clip_info = None
        self._has: dict[tuple, bool] = {}
        self._tables: dict[int, list] = {}

    # ---- objects ----
    def add(self, object_id: int, rig_instance: int, kind: str = simtree.SIM, world: np.ndarray | None = None,
            body_shape: np.ndarray | None = None, species: int = 0) -> Thing:
        """An object with the rig of that instance. A Sim or pet without a body shape gets none (zero deltas)."""
        rig = self.assets.rig(rig_instance)
        if kind != simtree.OBJECT and body_shape is None:
            body_shape = np.zeros((len(rig.names), 12), np.float32)
        world = np.eye(4, dtype=np.float32) if world is None else np.asarray(world, np.float32)
        thing = Thing(object_id, kind, rig, world, sq.Tracks(sim=kind != simtree.OBJECT, sync=self.sync),
                      poser.Poser(self.assets, rig, object_id, body_shape), simtree.Chain(object_id, species=species))
        self.things[object_id] = thing
        self.slots.drawn(object_id, world, slots.rest_matrices(rig))
        return thing

    def look_at(self, object_id: int, target: int = 0, slot: int = -1) -> None:
        """What the object looks at: a bone of the target's rig (`slot`), 0 for nothing. The engine reproduces a
        target with a slot (the look-at of a whole object needs its bounding box)."""
        chain = self.things[object_id].chain
        chain.look_target, chain.look_slot = target, slot

    def play(self, object_id: int, clip: int, priority: int = 10000, mode: int = sq.NOW, blend_in: float = -1.0,
             blend_out: float = -1.0, interruptible: bool = True, hold: bool = True, speed: float | None = None,
             age: int | None = None) -> None:
        """A clip played straight on one of the object's tracks, as the game's code does outside Jazz: `clip` is the
        adult instance, `age` (a Jazz age hash) picks the game's variant for that age if there is one; `speed`
        plays it through the controller that scales time (routing's, and a Sim's first idle). Blends of -1 are
        the track's own."""
        key = (pkg.CLIP, 0, clip)
        mask = jazz.age_mask(age, None)
        if mask and self._has_clip(jazz.age_variant(key, mask << 8)):
            key = jazz.age_variant(key, mask << 8)
        if self._clip_info is None:
            self._clip_info = clip_info(self.assets.lib)
        duration, moves, _ = self._clip_info(key)
        controller = sq.Clip(key, duration, 1, moves=moves)
        if speed is not None:
            controller = sq.Scaled(controller, speed)
        self.things[object_id].tracks.play(priority, mode, controller, blend_in, blend_out,
                                           interruptible=interruptible, hold=hold)

    def stop(self, object_id: int, priority: int | None = None) -> None:
        """Stops one of the object's tracks, or all of them (the component's StopAllAnimation)."""
        self.things[object_id].tracks.stop(priority)

    # ---- Jazz ----
    def acquire(self, machine_instance: int, choices: list[int] | None = None) -> drv.Driver:
        """A driver of that machine. `choices` replays a run of tools/jazzwalk.py: the outcomes it printed, in
        order, for every chance the driver meets and every clip load (index into LOAD_TICKS); once they run out,
        chance comes from the seeded generator and loads take one tick."""
        if self._clip_info is None:
            self._clip_info = clip_info(self.assets.lib)
        machine = jazz.read(pkg.jazz().get(pkg.STATE_MACHINE, machine_instance))
        choose, load = (self._choose, lambda key: 1) if choices is None else replay(choices, self._choose)
        d = drv.Driver(machine, self._clip_info, choose, load, self._has_clip)
        d.agenda = self.agenda
        self.drivers.append(d)
        self.bound[id(d)] = {}
        return d

    def set_actor(self, d: drv.Driver, name: int | str, object_id: int) -> drv.Actor:
        thing = self.things[object_id]
        self.bound[id(d)][actor_name(name)] = object_id
        return d.bind(actor_name(name), thing.tracks, thing.kind != simtree.OBJECT)

    def set_param(self, d: drv.Driver, name: int | str, value: int) -> None:
        d.set_param(actor_name(name), value)

    def set_param_string(self, d: drv.Driver, name: int | str, text: str) -> None:
        d.set_param_string(actor_name(name), text)

    def enter_state(self, d: drv.Driver, name: int | str, state: int | str) -> None:
        d.enter_state(d.actor(actor_name(name)), actor_name(state))

    def request_state(self, d: drv.Driver, name: int | str, state: int | str, flags: int = 0,
                      bridge: tuple[drv.Driver, int | str] | None = None) -> None:
        """RequestState. With a bridge (driver, actor), the other driver's actor, waiting for a bridge (its own
        request has flag 0x20), is freed once this actor is in `state`: the Sim's idle hands it to a social."""
        target = actor_name(state)
        b = None
        if bridge is not None:
            other, bridged = bridge
            b = drv.Bridge(target, lambda: self.unbridge(other, bridged))
        d.request_state(d.actor(actor_name(name)), target, flags, b)

    def unbridge(self, d: drv.Driver, name: int | str) -> None:
        """Frees an actor that waits for a bridge (a RequestState with flag 0x20), as a bridge does."""
        d.unbridge(d.actor(actor_name(name)))

    def _choose(self, kind: str, weights: list[float]) -> int:
        return self.random.choices(range(len(weights)), weights)[0]

    def _has_clip(self, key: tuple) -> bool:
        if key not in self._has:
            self._has[key] = self.assets.lib.get(key[0], key[2]) is not None
        return self._has[key]

    # ---- one tick ----
    def tick(self, steps: dict[int, list[float]] | None = None) -> None:
        """One simulation frame. `steps` gives, per object, the animation steps of this frame (a recording's: the
        game may make none, or a long one after a hitch, 0.333 s at 11507 in `20261211-180409_child`); an object
        not in it makes one step of a tick."""
        self.frame += 1
        due = list(self.agenda)                 # in the order they were scheduled since the last turn
        self.agenda.clear()
        for d in due:
            d.tick(self.frame)
        for thing in self.things.values():
            for dt in (steps or {}).get(thing.object_id, [drv.TICK]):
                thing.tracks.update(F(dt))
        self.sync.flush()
        for thing in self.things.values():
            root = simtree.wrap(thing.kind, simtree.mixer(thing.tracks.nodes(), self._records(thing)), thing.chain)
            thing.trees[self.frame] = root, tree.HAS_TREE | ALWAYS | (0 if self._outside(root, thing) else
                                                                         poser.CACHED)
            thing.trees.pop(self.frame - 2, None)

    def _records(self, thing: Thing):
        def records_of(out: sq.Out) -> list | None:
            instance = out.key[2]
            if instance not in self._tables:
                data = self.assets.lib.get(out.key[0], instance)
                self._tables[instance] = clipmod.ik_table(data) if data else []
            table = self._tables[instance]
            if not any(table):
                return None
            watcher = getattr(out.source, 'watcher', None)
            bound = self.bound.get(id(watcher.driver), {}) if watcher is not None else {}
            names = {pkg.fnv32(actor) for chain in table for _, actor, _ in chain}
            # Outside Jazz (no driver) every actor is the object itself; an actor its driver does not bind, no one.
            actors = {n: bound.get(n, 0) for n in names} if watcher is not None else {n: thing.object_id for n in names}
            rigs = {t.object_id: t.rig for t in self.things.values()}
            return iktargets.clip_records(table, actors, rigs, len(table))
        return records_of

    @staticmethod
    def _outside(root: tree.Node, thing: Thing) -> bool:
        """Whether the tree names another object (a look-at target, a clip's IK record)."""
        for n in root.walk():
            if n.type == tree.LOOK_AT and n.body[0x40]:
                return True
            if n.type == tree.CLIP and any(o not in (0, thing.object_id) for chain in n.body['ik'] for o, _, _ in chain):
                return True
        return False

    # ---- drawing ----
    def draw(self, interp: float = 1.0, dt: float = drv.TICK, objects: list[int] | None = None) -> dict[int, np.ndarray]:
        """Model matrices (n, 4, 4) of every object, or of those listed in that order, for the last tick: `interp`
        between the tick before and this one (the game draws about twice a tick, near 0.5 and 1), `dt` the time
        since the object's last draw."""
        out = {}
        for thing in (self.things.values() if objects is None else [self.things[o] for o in objects]):
            newer, newer_flags = thing.trees[self.frame]
            older, older_flags = thing.trees.get(self.frame - 1, (None, 0))
            ctx = poser.Context(thing.world.ravel(), F(dt), ACTIVE, resolve=self.slots.resolve, aim=self._aim)
            local = thing.poser.update(ctx, poser.Frames(self.frame, older, older_flags, newer, newer_flags, interp))
            out[thing.object_id] = pose.matrices(thing.rig, local)
        for object_id, matrices in out.items():     # what other objects' slots are from now on
            thing = self.things[object_id]
            thing.matrices = matrices
            self.slots.drawn(object_id, thing.world, matrices)
        return out

    def _aim(self, object_id: int, slot: int) -> lookat.Aim | None:
        found = self.slots.resolve(object_id, max(slot, 0))
        if found is None:
            return None
        return lookat.Aim(found[0], found[1] if slot != -1 else None)
