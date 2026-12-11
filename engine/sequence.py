"""The animation tracks of an object (TS3W.exe 1.67): what plays, when it starts and with which weight.

An object's animation component keeps one track per priority; a track is a sequence (SequenceController,
FUN_00567e60) of controllers that play one after the other, cross-fading through a transition
(TransitionController, 0x56C340) and holding the last pose of a clip that asked for it (HoldPoseController).
Everything is float32 in the game's operation order, so times and weights come out bit-equal.

Requests reach a track through `play` (the component's 0x93EBB0) in three modes: after what is queued, as the next
one, now. `update` is one animation step (FUN_0093ee60); `node` is what the track writes in the pose tree.

A request may name a sync master (a controller, usually on another object) and wait for it: the item stays queued
until the master starts. Who waits for whom is kept in `SyncRegistry` (the map at 0x1150690), shared by every
track of the world; after the animation step of all objects, `SyncRegistry.flush` starts the items whose master
started in that step."""
from __future__ import annotations

from dataclasses import dataclass, field

from .f32 import F

UNSET = F(-1.0)                         # DAT_00fc2a58: a blend time nobody gave
FOREVER = F(3.4028234663852886e38)      # DAT_01150594
ZERO, ONE = F(0.0), F(1.0)
QUEUE, NEXT, NOW = 0, 1, 2              # play modes
INTERRUPTIBLE, SLAVE, WAITS, HOLD, FADES = 1, 2, 4, 8, 0x10  # item flags: a request may cut it, has a sync master,
                                                            # waits for it, holds its last pose, fades with nothing


@dataclass
class Out:
    """A node of the pose tree: kind 'clip' (key, time, the seconds played since the tree was last written, mirrored,
    mask), 'blend', 'leaving' or what a foreign controller calls itself."""
    kind: str
    weight: F = ONE
    children: list[Out] = field(default_factory=list)
    key: tuple[int, int, int] | None = None
    time: F = ZERO
    step: F = ZERO
    mirrored: bool = False
    mask: object = None
    source: object = field(default=None, compare=False, repr=False)    # the clip controller that wrote it


class Clip:
    """ClipController (FUN_00569250): a clip played `loops` times, 0 for ever. `moves` is the clip's own flag (bit 1
    of the flags in its resource): it carries its object along."""

    def __init__(self, key, duration: float, loops: int = 1, mirrored: bool = False, mask=None,
                 backwards: bool = False, moves: bool = False):
        self.key, self.duration, self.loops = key, F(duration), loops
        self.mirrored, self.mask, self.backwards, self.moves = mirrored, mask, backwards, moves
        self.local = self.elapsed = self.unwritten = ZERO
        self.done = 0

    def update(self, dt: F) -> None:
        if dt > ZERO:
            self.elapsed = self.elapsed + dt
            self.local = self.local + dt
            if self.duration < self.local and self.loops != 1 and (self.loops == 0 or self.done < self.loops):
                self.done += 1
                self.local = self.local - self.duration
        self.unwritten = self.unwritten + dt

    def total(self) -> F:
        return F(self.loops) * self.duration if self.loops else FOREVER

    def remaining(self) -> F:
        total = self.total()
        return total if total == FOREVER else total - self.elapsed

    def left(self) -> F:
        """What is left of this turn of the clip."""
        return self.duration - self.local

    def end_after_this_turn(self) -> None:
        self.loops = self.done + 1

    def node(self) -> Out:
        """0x569A30. Writing the node takes the seconds played since the last one."""
        step, self.unwritten = self.unwritten, ZERO
        return Out('clip', key=self.key, time=self.duration - self.local if self.backwards else self.local,
                   step=step, mirrored=self.mirrored, mask=self.mask, source=self)


class Hold:
    """HoldPoseController: the pose its controller was left in."""

    def __init__(self, inner):
        self.inner = inner

    def update(self, dt: F) -> None:
        pass

    def remaining(self) -> F:
        return FOREVER

    left = remaining

    def node(self) -> Out | None:
        inner = self.inner.node()
        return Out('leaving', children=[inner]) if inner else None


class Scaled:
    """A controller played at a speed (vtable 0xFC3140, FUN_0056fad0; routing plays one before an idle): its
    update advances the inner one by speed * dt (FUN_0056fb60), and its times are the inner one's times the speed
    (0x56F960, 0x56F980), as the game has them. Its pose node is not read yet: the inner one's."""

    def __init__(self, inner, speed: float):
        self.inner, self.speed = inner, F(speed)
        self.moves = getattr(inner, 'moves', False)

    def update(self, dt: F) -> None:
        self.inner.update(F(self.speed * dt))

    def remaining(self) -> F:
        r = self.inner.remaining()
        return r if r == FOREVER else F(r * self.speed)

    left = remaining

    def node(self) -> Out | None:
        return self.inner.node()


class Reset:
    """The controller of a Jazz Stop node (vtable 0xFC35B0, made at 0x571040): it plays for no time and writes the
    node that resets the pose (33E02B1D)."""

    def update(self, dt: F) -> None:
        pass

    def remaining(self) -> F:
        return ZERO

    left = remaining

    def node(self) -> Out:
        return Out('reset')


class Transition:
    """TransitionController: from one controller to another in `duration` seconds. Not running while weight < 0."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.source = self.target = None
        self.duration = self.weight = UNSET

    def start(self, source, target, duration: F) -> None:
        self.source, self.target, self.duration, self.weight = source, target, F(duration), ZERO

    def running(self) -> bool:
        return self.weight >= ZERO

    def finished(self) -> bool:
        return self.weight >= ONE

    def update(self, dt: F) -> None:
        for c in (self.source, self.target):
            if c is not None:
                c.update(dt)
        if self.duration > ZERO:
            self.weight = min(max(self.weight + dt / self.duration, ZERO), ONE)
        else:
            self.weight = ONE

    def remaining(self) -> F:
        return FOREVER

    left = remaining

    def node(self) -> Out | None:
        rest = ONE - self.weight
        a = self.source.node() if self.source is not None and rest > ZERO else None
        b = self.target.node() if self.target is not None and self.weight > ZERO else None
        if a:
            a.weight = rest
        if b:
            b.weight = self.weight
        return Out('blend', children=[a, b]) if a and b else a or b


@dataclass
class Item:
    controller: object = None
    sync: object = None         # the sync master: a controller (or its address in a recording); None for none
    flags: int = 0
    blend_in: F = ZERO
    blend_out: F = ZERO


class SyncRegistry:
    """The sync masters someone waits for (the map at 0x1150690, FUN_00577560): per master, whether it started
    (+0x18, FUN_005770f0) or went away (+0x19, FUN_00577140) in this step, and the tracks that wait for it.
    `flush` (FUN_005773f0, after the animation step of every component) tells the waiting tracks and forgets the
    masters it told about."""

    def __init__(self):
        self.entries: dict = {}     # master -> [started, gone, waiting tracks]

    def register(self, master, track: Sequence) -> None:
        self.entries.setdefault(master, [False, False, []])[2].append(track)

    def unregister(self, master, track: Sequence) -> None:
        """FUN_00577180 -> FUN_00566990: the first registration of that track."""
        e = self.entries.get(master)
        if e is not None and track in e[2]:
            e[2].remove(track)

    def started(self, master) -> bool:
        e = self.entries.get(master)
        if e is None:
            return False
        e[0] = True
        return True

    def gone(self, master) -> None:
        e = self.entries.get(master)
        if e is not None:
            e[1] = True

    def flush(self) -> None:
        for master in list(self.entries):
            e = self.entries.get(master)
            if e is None or not (e[0] or e[1]):
                continue
            if e[0]:
                for track in list(e[2]):
                    if track in e[2]:
                        track.release(master)
            if e[1]:
                for track in list(e[2]):
                    if track in e[2]:
                        track.cancel(master)
            del self.entries[master]


class Sequence:
    """One track. `fades` is the game's default flag 0x10, which the main track (10000) of a Sim lacks."""

    def __init__(self, fades: bool = True, sync: SyncRegistry | None = None):
        self.default = FADES if fades else 0
        self.sync = sync if sync is not None else SyncRegistry()
        self.transition = Transition()
        self.queue: list[Item] = []
        self.previous, self.current = Item(), Item()
        self.hold_step = False      # the current item's master started in this step: it does not advance in it

    # ---- requests ----
    def play(self, mode: int, controller, blend_in: float, blend_out: float, hold: bool = False, sync=None,
             wait: bool = False, interruptible: bool = False) -> bool:
        """Queue (FUN_00567070), next (FUN_00567c40) or now (FUN_00567db0, which takes no sync master). True if the
        controller started at once. A request that waits stays queued even on an idle track; with a master it
        waits for that master to start."""
        flags = self.default | (HOLD if hold else 0) | (INTERRUPTIBLE if interruptible else 0)
        if mode == NOW:
            self._start(Item(controller, None, flags, F(blend_in), F(blend_out)))
            self._drop_queue()
            controller.update(ZERO)
            return True
        if mode == NEXT:
            self._drop_queue()
        item = Item(controller, sync, flags, F(blend_in), F(blend_out))
        if wait and sync is not None:
            item.flags |= SLAVE | WAITS
            self.sync.register(sync, self)
        idle = self.previous.controller is None and self.current.controller is None and not self.queue
        if not wait and idle:
            self._start(item)
            self.sync.started(sync)
            controller.update(ZERO)
            return True
        if mode == NEXT:
            self.queue.insert(0, item)
        else:
            self.queue.append(item)
        return False

    def stop(self) -> None:
        self.transition.reset()
        self._drop_queue()
        self._clear(self.previous)
        self._clear(self.current)
        self.previous, self.current = Item(), Item()

    def _clear(self, item: Item) -> None:
        """FUN_00566a10 on an item leaving the track: a master that goes away, a wait that ends."""
        if item.controller is None and item.sync is None:
            return
        if not item.flags & SLAVE:
            self.sync.gone(item.sync)
        self.sync.unregister(item.sync, self)

    def _drop_queue(self) -> None:
        """FUN_00567330."""
        for item in self.queue:
            self._clear(item)
        self.queue.clear()

    def release(self, master) -> None:
        """FUN_005674b0, the registry's call when `master` started: the items that wait for it stop waiting, what is
        queued before the first of them is dropped, and that one starts at once (cross-fading by its blend in)."""
        if not any(i.sync == master and i.flags & WAITS for i in self.queue):
            return
        for i in self.queue:
            if i.sync == master:
                i.flags &= ~WAITS
        while not (self.queue[0].sync == master and self.queue[0].flags & SLAVE):
            self._clear(self.queue.pop(0))
        item = self.queue.pop(0)
        self._start(item, from_queue=False)
        item.controller.update(ZERO)

    def cancel(self, master) -> None:
        """0x566930, the registry's call when `master` went away: the items that waited for it play in turn."""
        for i in self.queue:
            if i.sync == master:
                i.flags &= ~WAITS

    def _start(self, item: Item, from_queue: bool = True) -> None:
        """FUN_00566f30 (a request that starts at once); from the registry's release no track counts as idle."""
        idle = from_queue and self.previous.controller is None and self.current.controller is None
        if item.blend_in <= ZERO or (idle and not item.flags & FADES):
            self.transition.reset()
            self._clear(self.previous)
            self._clear(self.current)
            self.previous, self.current = Item(), item
            return
        if self.transition.running():   # the running transition is what the new one leaves from
            source, self.transition = self.transition, Transition()
        else:
            source = self.previous.controller if self.previous.controller is not None else self.current.controller
        self.current = item
        self.previous = Item(source, 0, 0, ZERO, UNSET)
        self.transition.start(source, item.controller, item.blend_in)

    def _pop(self) -> bool:
        """FUN_005673c0: the head of the queue becomes the current item; a held pose ends there. The item starts
        (an update of 0); a master someone waits for is marked started, and does not advance in this step."""
        self._clear(self.current)
        self.current = Item()
        if not self.queue or self.queue[0].flags & WAITS:
            return False
        self.current = self.queue.pop(0)
        if isinstance(self.previous.controller, Hold):
            self.previous = Item()
        self.current.controller.update(ZERO)
        if not self.current.flags & SLAVE and self.sync.started(self.current.sync):
            self.hold_step = True
        return True

    # ---- one step ----
    def update(self, dt: float) -> None:
        dt = F(dt)
        self.hold_step = False
        t, prev, cur = self.transition, self.previous, self.current
        if not t.running():
            if prev.controller is not None and prev.controller.remaining() <= ZERO and not prev.flags & HOLD:
                self._clear(prev)
                self.previous = prev = Item()
            if cur.controller is not None and cur.controller.remaining() <= ZERO:
                self._clear(cur)
                if cur.flags & HOLD:
                    self.previous = prev = Item(Hold(cur.controller), cur.sync, cur.flags, cur.blend_in,
                                                cur.blend_out)
                self.current = cur = Item()
            ready = bool(self.queue) and not self.queue[0].flags & WAITS
            if cur.controller is None:
                if ready:
                    held = False
                    if prev.controller is not None:
                        if not prev.flags & HOLD:
                            self._clear(prev)
                            self.previous = Item()
                        else:
                            held = isinstance(prev.controller, Hold)
                    self._pop()
                    blend = ZERO if held or self.current.blend_in == UNSET else self.current.blend_in
                    t.reset()
                    if blend > ZERO:
                        t.start(self.previous.controller, self.current.controller, blend)
            else:
                remaining, left = cur.controller.remaining(), cur.controller.left()
                if ready:
                    if remaining == FOREVER and isinstance(cur.controller, Clip):
                        cur.controller.end_after_this_turn()
                    times = [x for x in (cur.blend_out, self.queue[0].blend_in) if x != UNSET]
                else:
                    times = [cur.blend_out] if cur.flags & FADES and cur.blend_out != UNSET else []
                blend = min(times) if times else ZERO
                if left <= blend:
                    blend = left
                    if ready:
                        self.previous = cur
                        self._pop()
                        t.start(self.previous.controller, self.current.controller, blend)
                    elif remaining != FOREVER:
                        if left > ZERO:
                            self.previous, self.current = cur, Item()
                            t.start(cur.controller, None, blend)
                        else:
                            self._clear(cur)
                            self.previous, self.current = Item(), Item()
        if not t.running():
            if self.current.controller is not None and not self.hold_step:
                self.current.controller.update(dt)
        else:
            t.update(dt)
            if t.finished():
                t.reset()
                self.previous = Item()

    def moves(self) -> bool:
        return any(getattr(i.controller, 'moves', False) is True for i in (self.previous, self.current))

    def interruptible(self) -> bool:
        """0x566400: whether what this track will play last may be cut."""
        last = self.queue[-1] if self.queue else self.current if self.current.controller is not None else None
        return bool(last and last.flags & INTERRUPTIBLE)

    def left(self) -> F:
        """0x566720: the seconds this track still has to play, each item counted until its fade out begins."""
        def less(t: F, item: Item) -> F:
            return max(t - item.blend_out, ZERO) if item.blend_out > ZERO else t
        t = ZERO
        if self.current.controller is not None:
            t = less(self.current.controller.left(), self.current)
        for item in self.queue:
            d = item.controller.duration if isinstance(item.controller, Clip) else FOREVER
            t = less((ZERO if d == FOREVER else d) + t, item)
        return t

    def idle(self) -> bool:
        return not self.queue and self.previous.controller is None and self.current.controller is None \
            and not self.transition.running()

    def node(self) -> Out | None:
        for c in (self.transition if self.transition.running() else None, self.current.controller,
                  self.previous.controller):
            if c is not None:
                return c.node()
        return None


class Tracks:
    """The tracks of one object, by priority (TrackManager, FUN_00584160)."""

    def __init__(self, sim: bool = True, sync: SyncRegistry | None = None):
        self.sim = sim
        self.sync = sync if sync is not None else SyncRegistry()
        self.tracks: dict[int, Sequence] = {}

    def play(self, priority: int, mode: int, controller, blend_in: float, blend_out: float, **how) -> bool:
        if priority not in self.tracks:
            self.tracks[priority] = Sequence(fades=not (self.sim and priority == 10000), sync=self.sync)
        return self.tracks[priority].play(mode, controller, blend_in, blend_out, **how)

    def interruptible(self, priority: int) -> bool:
        """FUN_0093ca00 -> 0x584080: the track is made if missing (0x583DF0), and an empty track may not be cut."""
        track = self.tracks.get(priority)
        return track is not None and track.interruptible()

    def left(self, priority: int) -> F:
        """FUN_0093cb30."""
        track = self.tracks.get(priority)
        return track.left() if track else ZERO

    def stop(self, priority: int | None = None) -> None:
        for p, track in self.tracks.items():
            if priority in (None, p):
                track.stop()

    def update(self, dt: float) -> None:
        for p in [p for p, track in self.tracks.items() if track.idle()]:
            del self.tracks[p]
        for track in self.tracks.values():
            track.update(dt)
        if any(track.moves() for track in self.tracks.values()):
            self.nodes()        # the step itself writes the tree, to move the object by what the clips say

    def nodes(self) -> dict[int, Out]:
        return {p: n for p, track in self.tracks.items() if (n := track.node())}
